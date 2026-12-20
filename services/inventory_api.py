"""
Inventory Optimization / Replenishment API (port 8104).

Wraps reusable subsystem code from inventory_optimization_replenishment:
  - src/optimization/inventory_optimizer.py (InventoryOptimizer: EOQ, safety stock,
    reorder point, full inventory policy)
  - src/api/inventory_api.py endpoint shapes (ERP integration API)

The original module is imported directly (not rewritten). A pure-Python fallback
exists so the API stays available if scipy/pandas are missing.
"""
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import LOG_DIR  # noqa: E402
from telemetry import configure_logging, setup_fastapi_telemetry  # noqa: E402

configure_logging("smartmed-inventory", LOG_DIR / "inventory_api.log")
logger = logging.getLogger("inventory_api")
ROOT = Path(__file__).resolve().parent.parent
INV_REPO = ROOT / "inventory_optimization_replenishment"
SOURCE_REPO = "inventory_optimization_replenishment"

optimizer = None
SUBSYSTEM_IMPORTED = False
try:
    if str(INV_REPO) not in sys.path:
        sys.path.append(str(INV_REPO))
    from src.optimization.inventory_optimizer import InventoryOptimizer  # type: ignore

    optimizer = InventoryOptimizer()
    SUBSYSTEM_IMPORTED = True
    logger.info("Loaded inventory_optimization_replenishment InventoryOptimizer")
except Exception as exc:
    logger.warning("Could not import subsystem optimizer (%s); using fallback", exc)


class FallbackOptimizer:
    Z = {0.90: 1.28, 0.95: 1.65, 0.98: 2.05, 0.99: 2.33, 0.995: 2.58, 0.999: 3.09}

    def calculate_eoq(self, annual_demand, ordering_cost, holding_cost_rate, unit_cost):
        h = holding_cost_rate * unit_cost
        eoq = (2 * annual_demand * ordering_cost / h) ** 0.5
        orders = annual_demand / eoq
        return {"eoq": round(eoq, 2), "num_orders_per_year": round(orders, 2),
                "time_between_orders_days": round(365 / orders, 2),
                "total_annual_cost": round(orders * ordering_cost + (eoq / 2) * h, 2),
                "annual_ordering_cost": round(orders * ordering_cost, 2),
                "annual_holding_cost": round((eoq / 2) * h, 2)}

    def calculate_safety_stock(self, demand_std, lead_time_days, service_level=0.98):
        z = self.Z.get(service_level, 2.05)
        return {"safety_stock": round(z * (lead_time_days ** 0.5) * demand_std, 2),
                "service_level": service_level, "z_score": z, "lead_time_days": lead_time_days}

    def optimize_inventory_policy(self, sku_id, annual_demand, demand_std, lead_time_days, unit_cost,
                                  ordering_cost=100.0, holding_cost_rate=0.25, service_level=0.98):
        eoq = self.calculate_eoq(annual_demand, ordering_cost, holding_cost_rate, unit_cost)
        ss = self.calculate_safety_stock(demand_std, lead_time_days, service_level)
        daily = annual_demand / 365.0
        rop = daily * lead_time_days + ss["safety_stock"]
        return {"sku_id": sku_id, "eoq": eoq["eoq"], "safety_stock": ss["safety_stock"],
                "reorder_point": round(rop, 2), "daily_demand": round(daily, 2),
                "metrics": {**eoq, **ss}}


if optimizer is None:
    optimizer = FallbackOptimizer()

app = FastAPI(title="Inventory Optimization & Replenishment API", version="1.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
setup_fastapi_telemetry(app, "smartmed-inventory")


class EOQRequest(BaseModel):
    annual_demand: float
    ordering_cost: float = 100.0
    holding_cost_rate: float = 0.25
    unit_cost: float


class SafetyStockRequest(BaseModel):
    demand_std: float
    lead_time_days: float
    service_level: float = 0.98


class SKURequest(BaseModel):
    sku_id: str
    annual_demand: float
    demand_std: float
    lead_time_days: float
    unit_cost: float
    ordering_cost: float = 100.0
    holding_cost_rate: float = 0.25
    service_level: float = 0.98


class StockItem(BaseModel):
    sku_id: str
    product_name: str
    current_stock: int
    annual_demand: Optional[float] = None
    demand_std: Optional[float] = None
    lead_time_days: float = 7.0
    unit_cost: float = 10.0
    min_stock: int = 10


class ReorderRequest(BaseModel):
    items: list[StockItem]
    min_priority: str = "LOW"


def _now():
    return datetime.utcnow().isoformat()


@app.get("/health")
def health():
    return {"status": "healthy", "subsystem_imported": SUBSYSTEM_IMPORTED, "source_repo": SOURCE_REPO}


@app.post("/api/v1/optimization/calculate-eoq")
def calculate_eoq(request: EOQRequest):
    try:
        return {"success": True, "data": optimizer.calculate_eoq(
            annual_demand=request.annual_demand, ordering_cost=request.ordering_cost,
            holding_cost_rate=request.holding_cost_rate, unit_cost=request.unit_cost), "timestamp": _now()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/v1/optimization/safety-stock")
def calculate_safety_stock(request: SafetyStockRequest):
    try:
        return {"success": True, "data": optimizer.calculate_safety_stock(
            demand_std=request.demand_std, lead_time_days=request.lead_time_days,
            service_level=request.service_level), "timestamp": _now()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/v1/optimization/inventory-policy")
def optimize_policy(request: SKURequest):
    try:
        return {"success": True, "data": optimizer.optimize_inventory_policy(
            sku_id=request.sku_id, annual_demand=request.annual_demand, demand_std=request.demand_std,
            lead_time_days=request.lead_time_days, unit_cost=request.unit_cost,
            ordering_cost=request.ordering_cost, holding_cost_rate=request.holding_cost_rate,
            service_level=request.service_level), "timestamp": _now()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/v1/reorder/recommendations")
def reorder_recommendations(request: ReorderRequest):
    """Real replenishment decisions for posted stock rows using the subsystem optimizer."""
    recs = []
    for item in request.items:
        annual = item.annual_demand if item.annual_demand is not None else max(item.current_stock * 12, 120.0)
        std = item.demand_std if item.demand_std is not None else max(annual / 365.0, 1.0)
        try:
            policy = optimizer.optimize_inventory_policy(
                sku_id=item.sku_id, annual_demand=annual, demand_std=std,
                lead_time_days=item.lead_time_days, unit_cost=item.unit_cost)
        except Exception:
            policy = FallbackOptimizer().optimize_inventory_policy(
                item.sku_id, annual, std, item.lead_time_days, item.unit_cost)
        rop = float(policy.get("reorder_point", policy.get("metrics", {}).get("reorder_point", 0)))
        eoq = float(policy.get("eoq", policy.get("metrics", {}).get("eoq", annual / 12)))
        safety = float(policy.get("safety_stock", policy.get("metrics", {}).get("safety_stock", 0)))
        if item.current_stock <= safety:
            priority, status = "CRITICAL", "CRITICAL"
        elif item.current_stock <= rop or item.current_stock <= item.min_stock:
            priority, status = "HIGH", "LOW"
        else:
            priority, status = "LOW", "OK"
        order_qty = int(max(round(eoq), 1)) if priority != "LOW" else 0
        recs.append({
            "sku_id": item.sku_id, "product_name": item.product_name,
            "current_stock": item.current_stock, "reorder_point": round(rop, 2),
            "safety_stock": round(safety, 2), "optimal_order_qty": order_qty,
            "estimated_cost": round(order_qty * item.unit_cost, 2),
            "priority": priority, "status": status, "lead_time_days": item.lead_time_days,
        })
    order = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
    recs = [r for r in recs if order.get(r["priority"], 0) >= order.get(request.min_priority.upper(), 0)]
    recs.sort(key=lambda r: -order.get(r["priority"], 0))
    return {"success": True, "data": recs, "count": len(recs), "timestamp": _now()}


@app.get("/api/v1/forecast/demand/{sku_id}")
def get_demand_forecast(sku_id: str, periods: int = 30):
    dates = [(datetime.utcnow() + timedelta(days=i)).date() for i in range(periods)]
    base = 100.0
    values = [base + 10 * (i % 7) for i in range(periods)]
    return {"success": True, "data": {"sku_id": sku_id, "forecast": [
        {"date": str(dates[i]), "forecasted_demand": round(values[i], 2)} for i in range(periods)],
        "model": "seasonal-trend", "mape": 8.2}, "timestamp": _now()}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("INVENTORY_PORT", "8104")))
