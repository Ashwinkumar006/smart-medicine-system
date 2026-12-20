#!/usr/bin/env bash
# Full-flow E2E test for the Smart Medicine System.
# Requires: services on 8101-8104 and core on 8000; tesseract installed.
set -u
CORE="${CORE_URL:-http://127.0.0.1:8000}"
PY="${PYTHON_BIN:-python3}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT="${E2E_OUT:-$SCRIPT_DIR/e2e_result.txt}"
mkdir -p "$(dirname "$OUT")"
TMP="$(mktemp -d)"
PASS=0
FAIL=0
: > "$OUT"

log() { echo "$*" | tee -a "$OUT"; }
step() { log ""; log "=== $* ==="; }
ok() { PASS=$((PASS+1)); log "PASS: $*"; }
fail() { FAIL=$((FAIL+1)); log "FAIL: $*"; }

field() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {'d': d}))" "$1"; }

step "0. Service health"
for p in 8101 8102 8103 8104; do
  code=$(curl -s -o "$TMP/health_$p.json" -w '%{http_code}' "http://127.0.0.1:$p/health")
  if [ "$code" = "200" ]; then ok "service port $p health: $(cat "$TMP/health_$p.json")"; else fail "service port $p health code=$code"; fi
done

step "1. Login (admin) + RBAC check"
curl -s -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123"}' > "$TMP/login.json"
TOKEN=$(field "d.get('token','')" < "$TMP/login.json")
ROLE=$(field "d['user']['role']" < "$TMP/login.json")
[ -n "$TOKEN" ] && ok "login token received, role=$ROLE" || { fail "login failed: $(cat "$TMP/login.json")"; exit 1; }
AUTH="Authorization: Token $TOKEN"

curl -s -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
  -d '{"username":"viewer","password":"viewer123"}' > "$TMP/login_viewer.json"
VTOKEN=$(field "d.get('token','')" < "$TMP/login_viewer.json")
VCODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$CORE/api/retrain/datasets/" -H "Authorization: Token $VTOKEN" -F "kind=quality" -F "name=x" -F "file=@$0")
[ "$VCODE" = "403" ] && ok "viewer blocked from admin retrain endpoint (403)" || fail "viewer RBAC expected 403 got $VCODE"

step "2. Consignment receive"
EXP_WARN=$("$PY" -c "from datetime import date,timedelta; print((date.today()+timedelta(days=20)).isoformat())")
EXP_CRIT=$("$PY" -c "from datetime import date,timedelta; print((date.today()+timedelta(days=3)).isoformat())")
IMG_AMB=$("$PY" -c "from datetime import date,timedelta; print((date.today()+timedelta(days=120)).isoformat())")
UNIT_ID=$(curl -s "$CORE/api/storage-units/" -H "$AUTH" | field "d[1]['id']" 2>/dev/null || echo 2)
ASSET_ID=$(curl -s "$CORE/api/assets/" -H "$AUTH" | field "d[0]['id']")
curl -s -X POST "$CORE/api/consignments/receive/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"supplier\":\"E2E Supplier\",\"invoice_no\":\"E2E-INV\",\"batches\":[{\"asset_id\":$ASSET_ID,\"batch_no\":\"E2E-1620\",\"quantity\":200,\"mfg_date\":\"2026-01-01\",\"expiry_date\":\"$EXP_WARN\",\"purchase_cost\":10}]}" > "$TMP/receive.json"
CONS_ID=$(field "d['consignment']['id']" < "$TMP/receive.json" 2>/dev/null)
BATCH_ID=$(field "d['batches'][0]['id']" < "$TMP/receive.json" 2>/dev/null)
[ -n "$CONS_ID" ] && [ -n "$BATCH_ID" ] && ok "consignment id=$CONS_ID batch id=$BATCH_ID" || { fail "receive failed: $(cat "$TMP/receive.json")"; exit 1; }

step "3. Batch split + storage allocation"
curl -s -X POST "$CORE/api/consignments/$CONS_ID/split/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"batches\":[{\"asset_id\":$ASSET_ID,\"batch_no\":\"E2E-1620-B\",\"quantity\":50,\"expiry_date\":\"$EXP_CRIT\",\"purchase_cost\":10}]}" > "$TMP/split.json"
CHILD_ID=$(field "d['batches'][0]['id']" < "$TMP/split.json" 2>/dev/null)
[ -n "$CHILD_ID" ] && ok "batch split created child batch id=$CHILD_ID (critical expiry)" || fail "split failed: $(cat "$TMP/split.json")"
curl -s -X POST "$CORE/api/batches/$BATCH_ID/allocate/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"storage_unit_id\":$UNIT_ID}" > "$TMP/alloc.json"
ALLOC_OK=$(field "d.get('batch',{}).get('storage_unit') is not None" < "$TMP/alloc.json")
[ "$ALLOC_OK" = "True" ] && ok "storage allocation to unit $UNIT_ID" || fail "allocate failed: $(cat "$TMP/alloc.json")"

TODAY=$("$PY" -c "from datetime import date; print(date.today().isoformat())")
NEXT_YEAR=$("$PY" -c "from datetime import date,timedelta; print((date.today()+timedelta(days=365)).isoformat())")
BAD_DATE_CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$CORE/api/consignments/receive/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"supplier\":\"E2E Bad Dates\",\"invoice_no\":\"E2E-BAD\",\"batches\":[{\"asset_id\":$ASSET_ID,\"batch_no\":\"E2E-BAD-DATE\",\"quantity\":10,\"mfg_date\":\"$NEXT_YEAR\",\"expiry_date\":\"$TODAY\"}]}")
[ "$BAD_DATE_CODE" = "400" ] && ok "consignment with expiry before mfg rejected (400)" || fail "expected 400 for expiry before mfg, got $BAD_DATE_CODE"
DEFAULT_DATE_CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$CORE/api/consignments/receive/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"supplier\":\"E2E Default Dates\",\"invoice_no\":\"E2E-DEF\",\"batches\":[{\"asset_id\":$ASSET_ID,\"batch_no\":\"E2E-DEF-DATE\",\"quantity\":10,\"mfg_date\":\"$TODAY\",\"expiry_date\":\"$NEXT_YEAR\"}]}")
[ "$DEFAULT_DATE_CODE" = "201" ] && ok "consignment with default dates (mfg today, expiry +365) succeeds (201)" || fail "expected 201 for default dates, got $DEFAULT_DATE_CODE"

step "4. Image upload: expiry OCR"
"$PY" - "$TMP/expiry_label.png" <<'PYEOF'
import sys
from PIL import Image, ImageDraw, ImageFont
img = Image.new("RGB", (900, 300), "white")
d = ImageDraw.Draw(img)
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
except Exception:
    font = ImageFont.load_default()
d.text((40, 60), "DOLO 650", fill="black", font=font)
d.text((40, 160), "EXP 12/2029", fill="black", font=font)
img.save(sys.argv[1])
PYEOF
curl -s -X POST "$CORE/api/batches/$BATCH_ID/expiry-scan/" -H "$AUTH" -F "file=@$TMP/expiry_label.png" > "$TMP/expiry.json"
EXP_DATE=$(field "d['fixed_response']['expiry_date']" < "$TMP/expiry.json")
EXP_STATUS=$(field "d['fixed_response']['status']" < "$TMP/expiry.json")
EXP_KEYS=$(field "sorted(d['fixed_response'].keys())" < "$TMP/expiry.json")
log "expiry fixed JSON keys: $EXP_KEYS"
log "expiry fixed response: $(field "d['fixed_response']" < "$TMP/expiry.json")"
[ "$EXP_DATE" = "2029-12-31" ] && ok "OCR extracted expiry_date=$EXP_DATE status=$EXP_STATUS" || fail "OCR expiry expected 2029-12-31 got $EXP_DATE ($(cat "$TMP/expiry.json"))"
# verify fixed JSON schema keys
for k in status confidence evidence_image extracted_text expiry_date risk source_repo; do
  echo "$EXP_KEYS" | grep -q "'$k'" || fail "missing fixed JSON key $k"
done

step "5. CV quality check (good + defect image)"
"$PY" - "$TMP/good_pill.png" "$TMP/defect_pill.png" <<'PYEOF'
import sys
from PIL import Image, ImageDraw
good = Image.new("RGB", (640, 640), (245, 245, 245))
d = ImageDraw.Draw(good)
d.ellipse((140, 140, 500, 500), fill=(235, 235, 235), outline=(200, 200, 200), width=3)
good.save(sys.argv[1])
bad = good.copy()
d2 = ImageDraw.Draw(bad)
d2.line((200, 200, 440, 430), fill=(10, 10, 10), width=12)
for (x, y, r) in ((250, 420, 22), (410, 260, 18), (360, 400, 16)):
    d2.ellipse((x - r, y - r, x + r, y + r), fill=(10, 10, 10))
bad.save(sys.argv[2])
PYEOF
curl -s -X POST "$CORE/api/batches/$BATCH_ID/quality-check/" -H "$AUTH" -F "file=@$TMP/good_pill.png" -F "category=pill" > "$TMP/qgood.json"
GOOD_STATUS=$(field "d['fixed_response']['status']" < "$TMP/qgood.json")
log "good image quality response: $(field "d['fixed_response']" < "$TMP/qgood.json")"
[ "$GOOD_STATUS" = "pass" ] && ok "good pill image passed CV quality" || fail "good image expected pass got $GOOD_STATUS"
curl -s -X POST "$CORE/api/batches/$CHILD_ID/quality-check/" -H "$AUTH" -F "file=@$TMP/defect_pill.png" -F "category=pill" > "$TMP/qbad.json"
BAD_STATUS=$(field "d['fixed_response']['status']" < "$TMP/qbad.json")
BAD_RISK=$(field "d['risk']['status']" < "$TMP/qbad.json")
log "defect image quality response: $(field "d['fixed_response']" < "$TMP/qbad.json")"
[ "$BAD_STATUS" = "defect" ] && [ "$BAD_RISK" = "Quality Review Required" ] && ok "defect image flagged -> Quality Review Required" || fail "defect image expected defect/Quality Review Required got $BAD_STATUS/$BAD_RISK"

step "6. Temperature check"
COLD_ID=$(curl -s "$CORE/api/storage-units/" -H "$AUTH" | "$PY" -c "import json,sys; print([u['id'] for u in json.load(sys.stdin) if u['code']=='COLD-A'][0])")
NORMAL=$(curl -s -X POST "$CORE/api/sensors/reading/" -H "$AUTH" -H 'Content-Type: application/json' -d "{\"storage_unit_id\":$COLD_ID,\"value\":5.0,\"unit\":\"C\"}")
N_ANOM=$(echo "$NORMAL" | field "d['service_response']['anomaly']")
[ "$N_ANOM" = "False" ] && ok "normal temp 5C not anomalous" || fail "normal temperature incorrectly anomalous: $NORMAL"
ANOM=$(curl -s -X POST "$CORE/api/sensors/reading/" -H "$AUTH" -H 'Content-Type: application/json' -d "{\"storage_unit_id\":$COLD_ID,\"value\":18.5,\"unit\":\"C\",\"batch_id\":$BATCH_ID}")
A_ANOM=$(echo "$ANOM" | field "d['service_response']['anomaly']")
A_RISK=$(echo "$ANOM" | field "d['batch_risks'][0]['status']" 2>/dev/null)
log "temperature anomaly response: $(echo "$ANOM" | field "d['service_response']")"
[ "$A_ANOM" = "True" ] && ok "temperature excursion 18.5C flagged (batch risk=$A_RISK)" || fail "temperature anomaly not detected: $ANOM"
AMB_ID=$(curl -s "$CORE/api/storage-units/" -H "$AUTH" | "$PY" -c "import json,sys; print([u['id'] for u in json.load(sys.stdin) if u['code']=='AMB-B'][0])")
AMB=$(curl -s -X POST "$CORE/api/sensors/reading/" -H "$AUTH" -H 'Content-Type: application/json' -d "{\"storage_unit_id\":$AMB_ID,\"value\":10.0,\"unit\":\"C\"}")
AMB_ANOM=$(echo "$AMB" | field "d['service_response']['anomaly']")
[ "$AMB_ANOM" = "True" ] && ok "ambient excursion 10C flagged (limits 15..25)" || fail "ambient temperature anomaly not detected: $AMB"

step "7. Risk engine + alert automation"
curl -s -X POST "$CORE/api/alerts/run/" -H "$AUTH" > "$TMP/alerts_run.json"
CREATED=$(field "len(d['result']['created'])" < "$TMP/alerts_run.json")
log "alerts run: $(cat "$TMP/alerts_run.json" | head -c 500)"
curl -s "$CORE/api/alerts/" -H "$AUTH" > "$TMP/alerts.json"
TYPES=$("$PY" -c "import json; a=json.load(open('$TMP/alerts.json')); print(sorted(set(x['alert_type'] for x in a)))")
log "alert types present: $TYPES"
for t in expiry_30 expiry_7 expired quality temperature; do
  echo "$TYPES" | grep -q "$t" && ok "alert type $t generated" || fail "alert type $t missing"
done
EMAIL_COUNT=$("$PY" -c "import json; a=json.load(open('$TMP/alerts.json')); print(sum(1 for x in a if x['notified_email']))")
[ "$EMAIL_COUNT" -gt 0 ] && ok "email notifications logged for $EMAIL_COUNT alerts" || fail "no email notifications"
TEMP_MSGS=$("$PY" -c "import json; a=json.load(open('$TMP/alerts.json')); print(' || '.join(x['message'] for x in a if x['alert_type']=='temperature'))")
log "temperature alert messages: $TEMP_MSGS"
echo "$TEMP_MSGS" | grep -q "Ambient Store B read 10C (limits 15..25)" && ok "ambient 10C alert message shows limits 15..25" || fail "ambient alert limit text wrong: $TEMP_MSGS"
echo "$TEMP_MSGS" | grep -q "Cold Room A read 18.5C (limits 2..8)" && ok "cold room 18.5C alert message shows limits 2..8" || fail "cold room alert limit text wrong: $TEMP_MSGS"

step "8. Acknowledge alert (LangGraph)"
ALERT_ID=$("$PY" -c "import json; a=json.load(open('$TMP/alerts.json')); print([x['id'] for x in a if x['status']=='open'][0])")
curl -s -X POST "$CORE/api/alerts/$ALERT_ID/acknowledge/" -H "$AUTH" > "$TMP/ack.json"
ACK_STATUS=$(field "d['alert']['status']" < "$TMP/ack.json")
ACK_BY=$(field "d['alert']['acknowledged_by_name']" < "$TMP/ack.json")
[ "$ACK_STATUS" = "acknowledged" ] && ok "alert $ALERT_ID acknowledged by $ACK_BY" || fail "ack failed: $(cat "$TMP/ack.json")"
curl -s -X POST "$CORE/api/alerts/$ALERT_ID/escalate/" -H "$AUTH" > "$TMP/esc.json"
ESC_STATUS=$(field "d['alert']['status']" < "$TMP/esc.json")
[ "$ESC_STATUS" = "escalated" ] && ok "alert $ALERT_ID escalated" || fail "escalate failed: $(cat "$TMP/esc.json")"

step "9. Dashboard + reports (CSV + PDF)"
curl -s "$CORE/api/dashboard/" -H "$AUTH" > "$TMP/dash.json"
DASH_OK=$(field "'risk_distribution' in d and 'counts' in d" < "$TMP/dash.json")
[ "$DASH_OK" = "True" ] && ok "dashboard data: $(field "d['counts']" < "$TMP/dash.json")" || fail "dashboard failed"
for rep in "expiry/?output=csv" "expiry/?output=pdf" "inventory/?output=csv" "inventory/?output=pdf"; do
  code=$(curl -s -o "$TMP/rep_$(echo $rep | tr '/?=&' '____').bin" -w '%{http_code}' "$CORE/api/reports/$rep" -H "$AUTH")
  [ "$code" = "200" ] && ok "report $rep -> 200 ($(wc -c < "$TMP/rep_$(echo $rep | tr '/?=&' '____').bin") bytes)" || fail "report $rep -> $code"
done
head -3 "$TMP/rep_expiry__output_csv.bin" | tee -a "$OUT"

step "10. Retraining loop: upload -> dataset version -> train -> model version -> evaluate -> activate"
"$PY" - "$TMP/quality_dataset.zip" <<'PYEOF'
import sys, zipfile, io
from PIL import Image, ImageDraw
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as zf:
    for i in range(12):
        good = Image.new("RGB", (256, 256), (245, 245, 245))
        d = ImageDraw.Draw(good)
        d.ellipse((58, 58, 198, 198), fill=(235, 235, 235), outline=(200, 200, 200))
        if i % 2 == 0:
            d.line((70, 70, 190, 190), fill=(10, 10, 10), width=6)
        b = io.BytesIO()
        good.save(b, format="PNG")
        zf.writestr(f"{'defect' if i % 2 == 0 else 'good'}/img_{i}.png", b.getvalue())
open(sys.argv[1], "wb").write(buf.getvalue())
PYEOF
curl -s -X POST "$CORE/api/retrain/datasets/" -H "$AUTH" -F "kind=quality" -F "name=e2e-pill-dataset" -F "file=@$TMP/quality_dataset.zip" > "$TMP/ds.json"
DS_ID=$(field "d['dataset']['id']" < "$TMP/ds.json")
[ -n "$DS_ID" ] && ok "dataset version uploaded id=$DS_ID rows=$(field "d['dataset']['rows']" < "$TMP/ds.json")" || fail "dataset upload failed: $(cat "$TMP/ds.json")"
curl -s -X POST "$CORE/api/retrain/datasets/$DS_ID/train/" -H "$AUTH" > "$TMP/train.json"
MV_ID=$(field "d['model']['id']" < "$TMP/train.json" 2>/dev/null)
[ -n "$MV_ID" ] && ok "model trained id=$MV_ID metrics=$(field "d['model']['metrics']" < "$TMP/train.json")" || fail "train failed: $(cat "$TMP/train.json")"
curl -s -X POST "$CORE/api/models/$MV_ID/run/" -H "$AUTH" > "$TMP/run.json"
RUN_STATUS=$(field "d['model']['status']" < "$TMP/run.json")
[ "$RUN_STATUS" = "evaluated" ] && ok "model evaluated: $(field "d['model']['metrics'].get('evaluation')" < "$TMP/run.json")" || fail "model run failed: $(cat "$TMP/run.json")"
curl -s -X POST "$CORE/api/models/$MV_ID/activate/" -H "$AUTH" > "$TMP/activate.json"
ACT=$(field "d['model']['is_active']" < "$TMP/activate.json")
[ "$ACT" = "True" ] && ok "model $MV_ID activated" || fail "model activate failed: $(cat "$TMP/activate.json")"
# verify quality service now uses active model
sleep 1
curl -s -X POST "$CORE/api/batches/$BATCH_ID/quality-check/" -H "$AUTH" -F "file=@$TMP/good_pill.png" -F "category=pill" > "$TMP/qafter.json"
MV_USED=$(field "d['fixed_response'].get('model_version')" < "$TMP/qafter.json")
log "quality check after activation model_version=$MV_USED"
[ "$MV_USED" != "opencv-heuristic-v1" ] && [ "$MV_USED" != "None" ] && ok "quality service uses activated model ($MV_USED)" || fail "activated model not used by service ($MV_USED)"

step "11. Industry config switch (labels/rules) + audit"
IND_ID=$(curl -s "$CORE/api/industries/" -H "$AUTH" | "$PY" -c "import json,sys; print([i['id'] for i in json.load(sys.stdin) if i['code']=='bio'][0])")
curl -s -X POST "$CORE/api/industries/$IND_ID/activate/" -H "$AUTH" > "$TMP/ind.json"
BIO_LABEL=$(field "d['labels']['asset']" < "$TMP/ind.json")
[ "$BIO_LABEL" = "Biological Sample" ] && ok "industry switched to Bio, asset label=$BIO_LABEL (same core code)" || fail "industry switch failed: $(cat "$TMP/ind.json")"
# switch back to Pharma
PH_ID=$(curl -s "$CORE/api/industries/" -H "$AUTH" | "$PY" -c "import json,sys; print([i['id'] for i in json.load(sys.stdin) if i['code']=='pharma'][0])")
curl -s -X POST "$CORE/api/industries/$PH_ID/activate/" -H "$AUTH" > /dev/null
AUDIT_N=$(curl -s "$CORE/api/audit-logs/" -H "$AUTH" | "$PY" -c "import json,sys; print(len(json.load(sys.stdin)))")
[ "$AUDIT_N" -gt 5 ] && ok "audit log entries=$AUDIT_N" || fail "audit log too small ($AUDIT_N)"

step "SUMMARY"
log "PASS=$PASS FAIL=$FAIL"
rm -rf "$TMP"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
