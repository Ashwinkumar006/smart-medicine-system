"""Admin retraining loop: upload dataset -> DatasetVersion -> train -> ModelVersion
-> run algorithm (evaluate) -> activate."""
import hashlib
import io
import json
import zipfile
from pathlib import Path

import cv2
import joblib
import numpy as np
from django.conf import settings
from django.utils import timezone
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from .models import DatasetVersion, ModelVersion
from .risk import log_action

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
MODELS_DIR = Path(settings.MODELS_DIR)
DATASETS_DIR = Path(settings.DATASETS_DIR)


# --- Feature extraction (same algorithm as services/quality_api.py) -----------
def extract_features_bgr(bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    small = cv2.resize(gray, (64, 64))
    hist = cv2.calcHist([small], [0], None, [32], [0, 256]).flatten()
    hist = hist / (hist.sum() + 1e-6)
    edges = cv2.Canny(small, 50, 150)
    edge_density = float(edges.mean() / 255.0)
    dark = float((small < 60).mean())
    bright = float((small > 220).mean())
    std = float(small.std() / 255.0)
    lap = float(cv2.Laplacian(small, cv2.CV_64F).var() / 1000.0)
    grid = cv2.resize(small, (4, 4), interpolation=cv2.INTER_AREA).flatten() / 255.0
    return np.concatenate([hist, [edge_density, dark, bright, std, lap], grid]).astype(np.float32)


def preprocess_for_features(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        from PIL import Image

        pil = Image.open(io.BytesIO(data)).convert("RGB")
        img = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    img = cv2.fastNlMeansDenoisingColored(img, None, 5, 5, 7, 21)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    img = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)
    img = cv2.resize(img, (640, 640))
    return img


def _label_from_name(name: str):
    parts = [p.lower() for p in Path(name).parts]
    tokens = []
    for p in parts:
        tokens.extend(t for t in p.replace("-", "_").replace(" ", "_").split("_") if t)
    tokens.append(Path(name).stem.lower())
    bad = {"defect", "defective", "bad", "fail", "failed", "ng", "crack", "cracked",
           "broken", "missing", "contam", "contamination", "scratch"}
    good = {"good", "pass", "passed", "ok", "normal", "clean"}
    for p in parts[:-1]:
        if p in bad:
            return 1
        if p in good:
            return 0
    for t in tokens:
        if t in bad:
            return 1
        if t in good:
            return 0
    return None


def _label_from_value(val):
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "defect", "defective", "bad", "fail", "flagged"):
        return 1
    if s in ("0", "false", "no", "pass", "good", "ok", "normal", "clean"):
        return 0
    return None


def save_dataset(uploaded_file, name, kind, user):
    version = f"v{timezone.now().strftime('%Y%m%d%H%M%S')}"
    safe_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:60] or "dataset"
    dest = DATASETS_DIR / f"{version}_{safe_name}{Path(uploaded_file.name).suffix.lower()}"
    raw = uploaded_file.read()
    dest.write_bytes(raw)
    checksum = hashlib.sha256(raw).hexdigest()
    rows = 0
    if dest.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                rows = sum(1 for n in zf.namelist() if Path(n).suffix.lower() in IMAGE_EXTS)
        except zipfile.BadZipFile:
            rows = 0
    elif dest.suffix.lower() in (".csv", ".txt"):
        rows = max(0, len(raw.decode("utf-8", errors="ignore").splitlines()) - 1)
    # account for zip images only; fall back to line count for csv
    if rows == 0 and dest.suffix.lower() not in (".zip",):
        rows = max(0, len(raw.decode("utf-8", errors="ignore").splitlines()) - 1)
    ds = DatasetVersion.objects.create(
        name=name, kind=kind, version=version, file=str(dest), rows=rows, checksum=checksum,
        status="uploaded", created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    log_action(user, "DATASET_UPLOADED", "DatasetVersion", ds.id, f"{name} {version} rows={rows}")
    return ds


def load_quality_dataset(ds: DatasetVersion):
    path = Path(ds.file)
    X, y = [], []
    label_map = {}
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "labels.csv" in names:
                import csv

                reader = csv.DictReader(io.StringIO(zf.read("labels.csv").decode("utf-8")))
                for row in reader:
                    fname = row.get("filename") or row.get("file") or row.get("image")
                    lbl = _label_from_value(row.get("label") or row.get("class") or row.get("target"))
                    if fname and lbl is not None:
                        label_map[fname] = lbl
            for name in names:
                if Path(name).suffix.lower() not in IMAGE_EXTS:
                    continue
                lbl = label_map.get(name) or label_map.get(Path(name).name)
                if lbl is None:
                    lbl = _label_from_name(name)
                if lbl is None:
                    continue
                try:
                    img = preprocess_for_features(zf.read(name))
                    X.append(extract_features_bgr(img))
                    y.append(lbl)
                except Exception:
                    continue
    else:
        raise ValueError("Quality dataset must be a .zip of labeled images (good/ and defect/ folders or labels.csv)")
    return np.array(X, dtype=np.float32), np.array(y, dtype=np.int32)


def load_temperature_dataset(ds: DatasetVersion):
    import pandas as pd

    df = pd.read_csv(ds.file)
    cols = {c.lower(): c for c in df.columns}
    if "value" not in cols and "temperature" not in cols:
        raise ValueError("Temperature CSV needs a 'value' or 'temperature' column")
    vcol = cols.get("value") or cols.get("temperature")
    values = pd.to_numeric(df[vcol], errors="coerce").dropna().tolist()
    if not values:
        raise ValueError("No numeric temperature values in dataset")
    if max(values) > 45:
        values = [(v - 32) * 5 / 9 for v in values]
    ts = None
    if "timestamp" in cols:
        parsed = pd.to_datetime(df[cols["timestamp"]], errors="coerce").dropna()
        if len(parsed) == len(values):
            ts = [p.to_pydatetime() for p in parsed]
    return values, ts


def _split(X, y):
    try:
        return train_test_split(X, y, test_size=0.25, random_state=42, stratify=y)
    except Exception:
        return train_test_split(X, y, test_size=0.25, random_state=42)


def train_quality(ds: DatasetVersion, user):
    X, y = load_quality_dataset(ds)
    if len(y) < 4 or len(set(y.tolist())) < 2:
        raise ValueError("Need at least 4 images with both good and defect labels")
    X_train, X_test, y_train, y_test = _split(X, y)
    clf = RandomForestClassifier(n_estimators=120, random_state=42, class_weight="balanced")
    clf.fit(X_train, y_train)
    pred = clf.predict(X_test)
    metrics = {
        "samples": int(len(y)),
        "train_samples": int(len(y_train)),
        "test_samples": int(len(y_test)),
        "classes": ["pass", "defect"],
        "accuracy": round(float(accuracy_score(y_test, pred)), 4),
        "precision": round(float(precision_score(y_test, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_test, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_test, pred, zero_division=0)), 4),
    }
    version = f"v{ModelVersion.objects.filter(kind='quality').count() + 1}.{timezone.now().strftime('%Y%m%d%H%M%S')}"
    artifact_name = f"quality_model_{version}.joblib"
    artifact_path = MODELS_DIR / artifact_name
    joblib.dump({"model": clf, "classes": ["pass", "defect"]}, artifact_path)
    mv = ModelVersion.objects.create(
        name=f"quality-rf-{ds.name}"[:150], kind="quality", version=version,
        algorithm="RandomForestClassifier(features: histogram+edges+grid)", dataset=ds,
        artifact=artifact_name, metrics=metrics, status="trained", is_active=False,
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    ds.status = "trained"
    ds.metrics = metrics
    ds.save(update_fields=["status", "metrics"])
    log_action(user, "MODEL_TRAINED", "ModelVersion", mv.id, f"{mv.name} acc={metrics['accuracy']}")
    return mv


def train_temperature(ds: DatasetVersion, user):
    import importlib.util

    values, ts = load_temperature_dataset(ds)
    if len(values) < 20:
        raise ValueError("Need at least 20 temperature rows to train")
    # reuse the subsystem algorithms wrapped in services/temperature_api.py
    svc_path = Path(settings.BASE_DIR).parent / "services" / "temperature_api.py"
    spec = importlib.util.spec_from_file_location("temperature_api_train", svc_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fitted = mod.fit_models(values, ts)
    anomaly_rate = 0.0
    try:
        arr = np.array([mod.build_features(ts[i] if ts else timezone.now(), v) for i, v in enumerate(values[:200])])
        xs = fitted["scaler"].transform(arr)
        anomaly_rate = float((fitted["isolation_forest"].predict(xs) == -1).mean())
    except Exception:
        pass
    metrics = {
        "samples": len(values),
        "algorithms": ["IsolationForest", "EllipticEnvelope", "OneClassSVM"],
        "temperature_min": round(float(min(values)), 2),
        "temperature_max": round(float(max(values)), 2),
        "mean": round(float(np.mean(values)), 2),
        "anomaly_rate": round(anomaly_rate, 4),
        "contamination": fitted.get("contamination", 0.01),
    }
    version = f"v{ModelVersion.objects.filter(kind='temperature').count() + 1}.{timezone.now().strftime('%Y%m%d%H%M%S')}"
    artifact_name = f"temperature_model_{version}.joblib"
    joblib.dump(fitted, MODELS_DIR / artifact_name)
    mv = ModelVersion.objects.create(
        name=f"temperature-anomaly-{ds.name}"[:150], kind="temperature", version=version,
        algorithm="IsolationForest+EllipticEnvelope+OneClassSVM", dataset=ds,
        artifact=artifact_name, metrics=metrics, status="trained", is_active=False,
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    ds.status = "trained"
    ds.metrics = metrics
    ds.save(update_fields=["status", "metrics"])
    log_action(user, "MODEL_TRAINED", "ModelVersion", mv.id, f"{mv.name} samples={len(values)}")
    return mv


def run_model(mv: ModelVersion, user):
    """Evaluate the trained artifact on its dataset (run algorithm) -> status evaluated."""
    if not mv.dataset_id:
        raise ValueError("Model has no dataset")
    ds = mv.dataset
    artifact_path = MODELS_DIR / mv.artifact
    if not artifact_path.exists():
        raise ValueError("Model artifact missing on disk")
    if mv.kind == "quality":
        X, y = load_quality_dataset(ds)
        _, X_test, _, y_test = _split(X, y)
        bundle = joblib.load(artifact_path)
        clf = bundle["model"] if isinstance(bundle, dict) else bundle
        pred = clf.predict(X_test)
        evaluation = {
            "test_samples": int(len(y_test)),
            "accuracy": round(float(accuracy_score(y_test, pred)), 4),
            "precision": round(float(precision_score(y_test, pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y_test, pred, zero_division=0)), 4),
            "f1": round(float(f1_score(y_test, pred, zero_division=0)), 4),
            "run_at": timezone.now().isoformat(),
        }
    else:
        values, ts = load_temperature_dataset(ds)
        import importlib.util

        svc_path = Path(settings.BASE_DIR).parent / "services" / "temperature_api.py"
        spec = importlib.util.spec_from_file_location("temperature_api_eval", svc_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fitted = joblib.load(artifact_path)
        votes = 0
        sample = list(zip(values[:100], (ts or [timezone.now()] * len(values))[:100]))
        for v, t in sample:
            res = mod.evaluate_point(fitted, t, v)
            votes += int(res["anomaly"])
        evaluation = {
            "evaluated_samples": len(sample),
            "anomalies_detected": votes,
            "anomaly_rate": round(votes / max(len(sample), 1), 4),
            "run_at": timezone.now().isoformat(),
        }
    mv.metrics = {**(mv.metrics or {}), "evaluation": evaluation}
    mv.status = "evaluated"
    mv.save(update_fields=["metrics", "status"])
    log_action(user, "MODEL_EVALUATED", "ModelVersion", mv.id, json.dumps(evaluation))
    return mv


def activate_model(mv: ModelVersion, user):
    """Activate the evaluated artifact so the FastAPI services use it."""
    if mv.status == "trained":
        run_model(mv, user)
    artifact_path = MODELS_DIR / mv.artifact
    if not artifact_path.exists():
        raise ValueError("Model artifact missing on disk")
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / ("active_quality.joblib" if mv.kind == "quality" else "active_temperature.joblib")
    target.write_bytes(artifact_path.read_bytes())
    if mv.kind == "quality":
        meta = {"id": mv.id, "name": mv.name, "version": mv.version, "algorithm": mv.algorithm,
                "metrics": mv.metrics, "activated_at": timezone.now().isoformat()}
        (MODELS_DIR / "active_quality.json").write_text(json.dumps(meta, indent=2))
    ModelVersion.objects.filter(kind=mv.kind, is_active=True).exclude(pk=mv.pk).update(is_active=False, status="archived")
    mv.is_active = True
    mv.status = "active"
    mv.activated_at = timezone.now()
    mv.save(update_fields=["is_active", "status", "activated_at"])
    log_action(user, "MODEL_ACTIVATED", "ModelVersion", mv.id, f"{mv.kind}:{mv.name}:{mv.version}")
    return mv
