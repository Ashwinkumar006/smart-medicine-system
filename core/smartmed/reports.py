"""Reports (CSV + PDF) and inventory replenishment."""
import csv
import io
import logging
from datetime import date
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .clients import ServiceError, call_reorder
from .models import Alert, Asset, Batch, QualityCheck
from .risk import get_active_industry, labels_for, rules_for

logger = logging.getLogger("smartmed.reports")


def expiry_report_rows():
    rows = []
    for b in Batch.objects.select_related("asset", "storage_unit").all():
        rows.append({
            "Batch No": b.batch_no,
            "Asset": b.asset.name,
            "Asset Code": b.asset.code,
            "Quantity": b.quantity,
            "Storage Unit": b.storage_unit.name if b.storage_unit else "-",
            "Mfg Date": str(b.mfg_date or "-"),
            "Expiry Date": str(b.expiry_date),
            "Days Left": b.days_until_expiry,
            "Quality Status": b.quality_status,
            "Risk Status": b.risk_status,
            "Risk Reason": b.risk_reason,
        })
    return rows


def build_replenishment_items():
    items = []
    for asset in Asset.objects.prefetch_related("batches").all():
        batches = list(asset.batches.all())
        current = sum(b.quantity for b in batches if b.expiry_date >= date.today())
        expiry_waste = sum(b.quantity for b in batches if b.expiry_date < date.today())
        avg_cost = asset.unit_cost or (sum(b.purchase_cost for b in batches) / len(batches) if batches else 0.0)
        annual = max(current * 12, 120.0)
        items.append({
            "sku_id": asset.code,
            "product_name": asset.name,
            "current_stock": int(current),
            "annual_demand": float(annual),
            "demand_std": float(max(annual / 365.0, 1.0)),
            "lead_time_days": float(asset.lead_time_days),
            "unit_cost": float(avg_cost or 10.0),
            "min_stock": int(asset.min_stock),
            "_expired_qty": expiry_waste,
        })
    return items


def get_replenishment(include_all=True):
    items = build_replenishment_items()
    extra = {i["sku_id"]: i.pop("_expired_qty") for i in items}
    try:
        resp = call_reorder({"items": items, "min_priority": "LOW" if include_all else "HIGH"})
        recs = resp.get("data", [])
        source = "inventory_optimization_replenishment (service)"
    except ServiceError as exc:
        logger.warning("Inventory service unavailable, using local fallback: %s", exc)
        recs = []
        for item in items:
            h = 0.25 * item["unit_cost"]
            eoq = (2 * item["annual_demand"] * 100 / max(h, 0.01)) ** 0.5
            ss = 2.05 * (item["lead_time_days"] ** 0.5) * item["demand_std"]
            rop = item["annual_demand"] / 365.0 * item["lead_time_days"] + ss
            if item["current_stock"] <= ss:
                priority, status = "CRITICAL", "CRITICAL"
            elif item["current_stock"] <= rop or item["current_stock"] <= item["min_stock"]:
                priority, status = "HIGH", "LOW"
            else:
                priority, status = "LOW", "OK"
            qty = int(max(round(eoq), 1)) if priority != "LOW" else 0
            recs.append({
                "sku_id": item["sku_id"], "product_name": item["product_name"],
                "current_stock": item["current_stock"], "reorder_point": round(rop, 2),
                "safety_stock": round(ss, 2), "optimal_order_qty": qty,
                "estimated_cost": round(qty * item["unit_cost"], 2), "priority": priority,
                "status": status, "lead_time_days": item["lead_time_days"],
            })
        source = "core local fallback"
    order = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
    recs.sort(key=lambda r: -order.get(r.get("priority", "LOW"), 0))
    for r in recs:
        r["expired_quantity"] = extra.get(r.get("sku_id"), 0)
    return {"source": source, "items": recs}


def inventory_report_rows():
    rep = get_replenishment()
    rows = []
    for r in rep["items"]:
        rows.append({
            "SKU": r["sku_id"],
            "Product": r["product_name"],
            "Current Stock": r["current_stock"],
            "Reorder Point": r["reorder_point"],
            "Safety Stock": r["safety_stock"],
            "Optimal Order Qty": r["optimal_order_qty"],
            "Estimated Cost": r["estimated_cost"],
            "Priority": r["priority"],
            "Status": r["status"],
            "Lead Time (days)": r["lead_time_days"],
            "Expired Qty": r.get("expired_quantity", 0),
        })
    return rows


def _csv_response(rows, filename):
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    if not rows:
        resp.write("no data\n")
        return resp
    writer = csv.DictWriter(resp, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return resp


def _pdf_response(title, rows, filename, industry=None):
    labels = labels_for(industry or get_active_industry())
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm)
    styles = getSampleStyleSheet()
    story = [
        Paragraph(title, styles["Title"]),
        Paragraph(
            f"Industry: {industry.name if industry else 'N/A'} | Labels: asset={labels.get('asset')}, "
            f"batch={labels.get('batch')} | Generated: {timezone.now().isoformat()}",
            styles["Normal"],
        ),
        Spacer(1, 6 * mm),
    ]
    if rows:
        headers = list(rows[0].keys())
        data = [headers] + [[str(r.get(h, "")) for h in headers] for r in rows]
        col_width = (doc.width) / len(headers)
        table = Table(data, colWidths=[col_width] * len(headers), repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f0fdfa")]),
        ]))
        story.append(table)
    else:
        story.append(Paragraph("No data available.", styles["Normal"]))
    doc.build(story)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def expiry_report_response(fmt):
    rows = expiry_report_rows()
    if fmt == "pdf":
        return _pdf_response("Expiry & Risk Report", rows, "expiry_report.pdf")
    return _csv_response(rows, "expiry_report.csv")


def inventory_report_response(fmt):
    rows = inventory_report_rows()
    if fmt == "pdf":
        return _pdf_response("Inventory & Replenishment Report", rows, "inventory_report.pdf")
    return _csv_response(rows, "inventory_report.csv")
