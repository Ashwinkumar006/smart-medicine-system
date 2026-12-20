#!/usr/bin/env bash
# Verify auth hardening (item 12) + OpenObserve observability (item 13).
# Requires: Docker stack up (core:8000, services:8101-8104, openobserve:5080).
set -u
CORE="${CORE_URL:-http://127.0.0.1:8000}"
O2="${O2_URL:-http://127.0.0.1:5080}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT="${VERIFY_OUT:-$SCRIPT_DIR/verify_result.txt}"
PY="${PYTHON_BIN:-/tmp/smartmed-venv/bin/python}"
[ -x "$PY" ] || PY=python3
TMP="$(mktemp -d)"
PASS=0
FAIL=0
STOPPED_O2=0
: > "$OUT"

# Load .env for OpenObserve credentials (never printed).
set -a
# shellcheck disable=SC1091
. "$ROOT_DIR/.env"
set +a
O2_EMAIL="${O2_ROOT_USER_EMAIL}"
O2_PASSWORD="${O2_ROOT_USER_PASSWORD}"
export O2_EMAIL O2_PASSWORD

log() { echo "$*" | tee -a "$OUT"; }
step() { log ""; log "=== $* ==="; }
ok() { PASS=$((PASS+1)); log "PASS: $*"; }
fail() { FAIL=$((FAIL+1)); log "FAIL: $*"; }

field() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {'d': d}))" "$1"; }
code() { curl -s -o "$TMP/body.json" -w '%{http_code}' "$@"; }
# Wait for core to be ready (container startup: migrate + seed + collectstatic + gunicorn).
for _ in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "$CORE/api/health/")" = "200" ] && break
  sleep 1
done
restore_o2() {
  if [ "$STOPPED_O2" = "1" ]; then
    docker start smartmed-openobserve >/dev/null 2>&1 || true
    for _ in $(seq 1 30); do
      [ "$(curl -s -o /dev/null -w '%{http_code}' "$O2/healthz")" = "200" ] && break
      sleep 1
    done
  fi
}
trap restore_o2 EXIT

o2_search_count() {
  "$PY" - "$1" "$2" <<'PYEOF'
import base64, json, os, sys, time, urllib.error, urllib.request
typ, sql = sys.argv[1], sys.argv[2]
auth = "Basic " + base64.b64encode(
    f"{os.environ['O2_EMAIL']}:{os.environ['O2_PASSWORD']}".encode()
).decode()
now = int(time.time() * 1_000_000)
body = json.dumps({"query": {"sql": sql, "start_time": now - 3600 * 1_000_000,
                             "end_time": now, "from": 0, "size": 50}}).encode()
req = urllib.request.Request(
    f"{os.environ.get('O2_URL', 'http://127.0.0.1:5080')}/api/default/_search?type={typ}",
    data=body, headers={"Authorization": auth, "Content-Type": "application/json"},
)
try:
    with urllib.request.urlopen(req, timeout=15) as r:
        print(len(json.loads(r.read()).get("hits", [])))
except Exception as exc:
    print("ERR " + str(exc))
PYEOF
}

step "12. Auth hardening"
# --- Anonymous API blocked (login + health allowed) ---
C=$(code "$CORE/api/dashboard/")
[ "$C" = "401" ] && ok "anonymous GET /api/dashboard/ -> 401" || fail "anonymous dashboard expected 401 got $C"
C=$(code "$CORE/api/batches/")
[ "$C" = "401" ] && ok "anonymous GET /api/batches/ -> 401" || fail "anonymous batches expected 401 got $C"
C=$(code "$CORE/api/health/")
[ "$C" = "200" ] && ok "anonymous GET /api/health/ -> 200 (health public)" || fail "health expected 200 got $C"
C=$(code "$CORE/")
[ "$C" = "200" ] && ok "login page / -> 200" || fail "login page expected 200 got $C"

# --- Login helper ---
login() {
  curl -s -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
    -d "{\"username\":\"$1\",\"password\":\"$2\"}"
}

# --- Viewer POST 403 ---
VTOKEN=$(login viewer viewer123 | field "d.get('token','')")
[ -n "$VTOKEN" ] && ok "viewer login works" || fail "viewer login failed"
C=$(code -X POST "$CORE/api/sensors/reading/" -H "Authorization: Token $VTOKEN" \
  -H 'Content-Type: application/json' -d '{"storage_unit_id":1,"value":5.0,"unit":"C"}')
[ "$C" = "403" ] && ok "Viewer POST /api/sensors/reading/ -> 403" || fail "Viewer POST expected 403 got $C"

# --- Store Manager POST ok ---
MTOKEN=$(login manager manager123 | field "d.get('token','')")
[ -n "$MTOKEN" ] && ok "store manager login works" || fail "store manager login failed"
ASSET_ID=$(curl -s "$CORE/api/assets/" -H "Authorization: Token $MTOKEN" | field "d[0]['id']")
MBATCH="MGR-$RANDOM"
C=$(code -X POST "$CORE/api/consignments/receive/" -H "Authorization: Token $MTOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"supplier\":\"Verify Manager\",\"invoice_no\":\"V-$RANDOM\",\"batches\":[{\"asset_id\":$ASSET_ID,\"batch_no\":\"$MBATCH\",\"quantity\":5,\"mfg_date\":\"2026-01-01\",\"expiry_date\":\"2028-12-31\"}]}")
[ "$C" = "201" ] && ok "Store Manager POST /api/consignments/receive/ -> 201" || fail "Store Manager POST expected 201 got $C: $(cat "$TMP/body.json")"
C=$(code -X POST "$CORE/api/consignments/receive/" -H "Authorization: Token $VTOKEN" \
  -H 'Content-Type: application/json' -d '{}')
[ "$C" = "403" ] && ok "Viewer POST /api/consignments/receive/ -> 403" || fail "Viewer receive expected 403 got $C"

# --- Admin token ---
ATOKEN=$(login admin admin123 | field "d.get('token','')")
AUTH="Authorization: Token $ATOKEN"
[ -n "$ATOKEN" ] && ok "admin login works" || fail "admin login failed"

# --- Admin create user, role change, password change, deactivate ---
UNAME="verify_$RANDOM"
UPASS="Str0ng!Pass2345"
C=$(code -X POST "$CORE/api/users/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$UNAME\",\"password\":\"$UPASS\",\"email\":\"$UNAME@example.com\",\"role\":\"viewer\"}")
USER_ID=$(field "d.get('user',{}).get('id','')" < "$TMP/body.json" 2>/dev/null)
[ "$C" = "201" ] && [ -n "$USER_ID" ] && ok "Admin create user -> 201 (id=$USER_ID role=viewer)" || fail "Admin create user failed: $C $(cat "$TMP/body.json")"
# weak password rejected by validators
C=$(code -X POST "$CORE/api/users/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"username":"weakuser","password":"12345678","role":"viewer"}')
[ "$C" = "400" ] && ok "Weak/numeric password rejected by validators (400)" || fail "Weak password expected 400 got $C"

C=$(code -X POST "$CORE/api/users/$USER_ID/role/" -H "$AUTH" -H 'Content-Type: application/json' -d '{"role":"store_manager"}')
NROLE=$(field "d.get('user',{}).get('role','')" < "$TMP/body.json" 2>/dev/null)
[ "$C" = "200" ] && [ "$NROLE" = "store_manager" ] && ok "Admin role change viewer -> store_manager" || fail "Role change failed: $C $(cat "$TMP/body.json")"

UTOKEN=$(login "$UNAME" "$UPASS" | field "d.get('token','')")
[ -n "$UTOKEN" ] && ok "New user login works before deactivate" || fail "New user login failed"
NEWPASS="N3w!Str0ngPass987"
C=$(code -X POST "$CORE/api/auth/change-password/" -H "Authorization: Token $UTOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"old_password\":\"$UPASS\",\"new_password\":\"$NEWPASS\"}")
NEWTOKEN=$(field "d.get('token','')" < "$TMP/body.json" 2>/dev/null)
[ "$C" = "200" ] && [ -n "$NEWTOKEN" ] && ok "Change password -> 200 and returns new token" || fail "Change password failed: $C $(cat "$TMP/body.json")"
C=$(code "$CORE/api/auth/me/" -H "Authorization: Token $UTOKEN")
[ "$C" = "401" ] && ok "Old token rejected after password change (401)" || fail "Old token expected 401 got $C"
C=$(code "$CORE/api/auth/me/" -H "Authorization: Token $NEWTOKEN")
[ "$C" = "200" ] && ok "New token works after password change" || fail "New token expected 200 got $C"

C=$(code -X POST "$CORE/api/users/$USER_ID/deactivate/" -H "$AUTH")
ACT=$(field "d.get('user',{}).get('is_active','')" < "$TMP/body.json" 2>/dev/null)
[ "$C" = "200" ] && [ "$ACT" = "False" ] && ok "Admin deactivate user -> is_active=false" || fail "Deactivate failed: $C $(cat "$TMP/body.json")"
C=$(code -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$UNAME\",\"password\":\"$NEWPASS\"}")
[ "$C" = "401" ] && ok "Deactivated user blocked from login (401)" || fail "Deactivated login expected 401 got $C"
C=$(code "$CORE/api/auth/me/" -H "Authorization: Token $NEWTOKEN")
[ "$C" = "401" ] && ok "Deactivated user existing token blocked (401)" || fail "Deactivated token expected 401 got $C"

# --- 5 bad logins lockout ---
LNAME="lock_$RANDOM"
LPASS="Str0ng!Pass2345"
C=$(code -X POST "$CORE/api/users/" -H "$AUTH" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$LNAME\",\"password\":\"$LPASS\",\"role\":\"viewer\"}")
[ "$C" = "201" ] && ok "Created lockout test user ($LNAME)" || fail "Could not create lockout test user: $C"
CODES=""
for i in 1 2 3 4 5; do
  C=$(code -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
    -d "{\"username\":\"$LNAME\",\"password\":\"wrongpass\"}")
  CODES="$CODES $C"
done
log "bad login status codes:$CODES"
echo "$CODES" | grep -q "401 401 401 401 429" && ok "5 bad logins: 4x401 then lockout 429" || fail "lockout codes wrong:$CODES"
C=$(code -X POST "$CORE/api/auth/login/" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$LNAME\",\"password\":\"$LPASS\"}")
[ "$C" = "429" ] && ok "Correct password blocked while locked (429)" || fail "Locked correct password expected 429 got $C"

# --- Logout token reuse 401 ---
M2TOKEN=$(login manager manager123 | field "d.get('token','')")
C=$(code -X POST "$CORE/api/auth/logout/" -H "Authorization: Token $M2TOKEN")
[ "$C" = "200" ] && ok "Logout -> 200" || fail "Logout expected 200 got $C"
C=$(code "$CORE/api/auth/me/" -H "Authorization: Token $M2TOKEN")
[ "$C" = "401" ] && ok "Logged-out token reuse -> 401" || fail "Logged-out token expected 401 got $C"

# --- Audit log entries with user/IP/time ---
curl -s "$CORE/api/audit-logs/" -H "$AUTH" > "$TMP/audit.json"
AUDIT_CHECK=$("$PY" - "$TMP/audit.json" <<'PYEOF'
import json, sys
logs = json.load(open(sys.argv[1]))
actions = {l["action"] for l in logs}
required = ["LOGIN", "LOGIN_FAILED", "LOGOUT", "PASSWORD_CHANGED", "USER_CREATED", "USER_DEACTIVATED", "ROLE_CHANGED"]
missing = [a for a in required if a not in actions]
with_ip = sum(1 for l in logs if l.get("ip_address"))
print(f"missing={missing} with_ip={with_ip} total={len(logs)}")
PYEOF
)
echo "$AUDIT_CHECK" | grep -q "missing=\[\]" && echo "$AUDIT_CHECK" | grep -Eq "with_ip=[1-9]" \
  && ok "Audit log has all auth actions with IP: $AUDIT_CHECK" \
  || fail "Audit log check failed: $AUDIT_CHECK"

# --- Production settings ---
SETTINGS_CHECK=$(docker exec smartmed-core python -c "
import os; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django; django.setup()
from django.conf import settings
print('DEBUG', settings.DEBUG, 'ALLOWED', settings.ALLOWED_HOSTS, 'CSRF', settings.CSRF_COOKIE_SECURE, 'SESSION', settings.SESSION_COOKIE_SECURE, 'VALIDATORS', len(settings.AUTH_PASSWORD_VALIDATORS), 'AUTH', settings.REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES'][0].split('.')[-1])
" 2>/dev/null)
echo "$SETTINGS_CHECK"
echo "$SETTINGS_CHECK" | grep -q "DEBUG False" && echo "$SETTINGS_CHECK" | grep -q "VALIDATORS 4" \
  && echo "$SETTINGS_CHECK" | grep -q "ExpiringTokenAuthentication" \
  && ok "Production settings: DEBUG=False, 4 password validators, expiring token auth" \
  || fail "Production settings check failed"

step "13. OpenObserve observability"
O2CODE=$(curl -s -o /dev/null -w '%{http_code}' "$O2/healthz")
[ "$O2CODE" = "200" ] && ok "OpenObserve /healthz -> 200" || fail "OpenObserve healthz got $O2CODE"
DHEALTH=$(docker inspect --format '{{.State.Health.Status}}' smartmed-openobserve 2>/dev/null)
[ "$DHEALTH" = "healthy" ] && ok "docker service smartmed-openobserve health=$DHEALTH" || fail "OpenObserve docker health=$DHEALTH"
docker compose -f "$ROOT_DIR/docker-compose.yml" ps openobserve | grep -q "5080" && ok "OpenObserve port 5080 mapped" || fail "OpenObserve port 5080 mapping missing"
docker volume ls --format '{{.Name}}' | grep -q "openobserve_data" && ok "OpenObserve persistent volume openobserve_data exists" || fail "OpenObserve volume missing"

# Dashboards + alert rules provisioned
PROV=$("$PY" - <<'PYEOF'
import base64, json, os, urllib.request
auth = "Basic " + base64.b64encode(
    f"{os.environ['O2_EMAIL']}:{os.environ['O2_PASSWORD']}".encode()
).decode()
def get(path):
    req = urllib.request.Request(f"http://127.0.0.1:5080{path}", headers={"Authorization": auth})
    return json.loads(urllib.request.urlopen(req, timeout=15).read())
dash = get("/api/default/dashboards").get("dashboards", [])
titles = {(d.get("v8") or d).get("title") for d in dash}
alerts = get("/api/v2/default/alerts").get("list", [])
names = {a.get("name") for a in alerts}
want_d = {"System Health", "CV Quality", "Expiry Alerts", "Hardware Telemetry"}
want_a = {"SmartMed_Core_Down", "SmartMed_Service_5xx_Spike", "SmartMed_CV_Defect_Rate_High",
          "SmartMed_Expired_Batch", "SmartMed_Sensor_Failure_60s"}
print(f"dash={len(titles & want_d)}/4 alerts={len(names & want_a)}/5 missing_dash={sorted(want_d - titles)} missing_alerts={sorted(want_a - names)}")
PYEOF
)
echo "$PROV"
echo "$PROV" | grep -q "dash=4/4 alerts=5/5" && ok "Dashboards 4/4 and alert rules 5/5 provisioned" || fail "OpenObserve provisioning incomplete: $PROV"

# Generate logs/traces from core + quality + expiry + temperature
ATOKEN=$(login admin admin123 | field "d.get('token','')")
AUTH="Authorization: Token $ATOKEN"
BID=$(curl -s "$CORE/api/batches/" -H "$AUTH" | field "d[0]['id']")
"$PY" - "$TMP/probe_label.png" "$TMP/probe_good.png" <<'PYEOF'
import sys
from PIL import Image, ImageDraw, ImageFont
im = Image.new("RGB", (900, 300), "white")
d = ImageDraw.Draw(im)
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
except Exception:
    font = ImageFont.load_default()
d.text((40, 60), "DOLO 650", fill="black", font=font)
d.text((40, 160), "EXP 12/2029", fill="black", font=font)
im.save(sys.argv[1])
try:
    import cv2, numpy as np
    img = np.full((640, 640, 3), 245, np.uint8)
    cv2.circle(img, (320, 320), 180, (235, 235, 235), -1)
    cv2.imwrite(sys.argv[2], img)
except Exception:
    im2 = Image.new("RGB", (640, 640), "white")
    im2.save(sys.argv[2])
PYEOF
C=$(code -X POST "$CORE/api/batches/$BID/expiry-scan/" -H "$AUTH" -F "file=@$TMP/probe_label.png")
[ "$C" = "201" ] && ok "Expiry upload for telemetry -> 201" || fail "Expiry upload expected 201 got $C"
C=$(code -X POST "$CORE/api/batches/$BID/quality-check/" -H "$AUTH" -F "file=@$TMP/probe_good.png" -F "category=pill")
[ "$C" = "201" ] && ok "Quality CV upload for telemetry -> 201" || fail "Quality upload expected 201 got $C"
C=$(code -X POST "$CORE/api/sensors/reading/" -H "$AUTH" -H 'Content-Type: application/json' -d '{"storage_unit_id":1,"value":5.0,"unit":"C"}')
[ "$C" = "201" ] && ok "Sensor reading for telemetry -> 201" || fail "Sensor reading expected 201 got $C"
sleep 8

for svc in smartmed-core smartmed-quality smartmed-expiry smartmed-temperature; do
  N=$(o2_search_count logs "select * from \"default\" where service_name='$svc' order by _timestamp desc limit 20")
  [ "${N:-0}" -gt 0 ] 2>/dev/null && ok "OpenObserve logs visible for $svc (hits=$N)" || fail "OpenObserve logs missing for $svc (got $N)"
done
for svc in smartmed-core smartmed-quality smartmed-expiry; do
  N=$(o2_search_count traces "select * from \"default\" where service_name='$svc' order by _timestamp desc limit 20")
  [ "${N:-0}" -gt 0 ] 2>/dev/null && ok "OpenObserve traces visible for $svc (hits=$N)" || fail "OpenObserve traces missing for $svc (got $N)"
done
METRIC_HITS=$(o2_search_count logs "select * from \"default\" where trace_id != '' order by _timestamp desc limit 5")
[ "${METRIC_HITS:-0}" -gt 0 ] 2>/dev/null && ok "Structured logs include trace_id (hits=$METRIC_HITS)" || fail "No logs with trace_id"
# Metrics streams exist
METRICS_CHECK=$("$PY" - <<'PYEOF'
import base64, json, os, urllib.request
auth = "Basic " + base64.b64encode(
    f"{os.environ['O2_EMAIL']}:{os.environ['O2_PASSWORD']}".encode()
).decode()
req = urllib.request.Request("http://127.0.0.1:5080/api/default/streams", headers={"Authorization": auth})
streams = json.loads(urllib.request.urlopen(req, timeout=15).read()).get("list", [])
names = {s["name"] for s in streams if s.get("stream_type") == "metrics"}
wanted = [n for n in ("smartmed_requests_total", "smartmed_request_duration_ms",
                      "smartmed_cv_frames_analyzed_total", "smartmed_hardware_readings_total",
                      "smartmed_queue_depth") if n in names]
print("metrics_present=" + str(len(wanted)) + "/5 " + ",".join(wanted))
PYEOF
)
echo "$METRICS_CHECK"
echo "$METRICS_CHECK" | grep -q "metrics_present=5/5" && ok "OpenObserve metric streams present (5/5): $METRICS_CHECK" || fail "Metric streams incomplete: $METRICS_CHECK"

# App still works with OpenObserve stopped
step "13b. App works while OpenObserve is stopped"
docker stop smartmed-openobserve >/dev/null 2>&1 && STOPPED_O2=1
C=$(code "$CORE/")
[ "$C" = "200" ] && ok "Core / -> 200 with OpenObserve stopped" || fail "Core / expected 200 with O2 stopped got $C"
C=$(code -X POST "$CORE/api/batches/$BID/expiry-scan/" -H "$AUTH" -F "file=@$TMP/probe_label.png")
[ "$C" = "201" ] && ok "Expiry upload -> 201 with OpenObserve stopped" || fail "Expiry upload with O2 stopped expected 201 got $C"
C=$(code -X POST "$CORE/api/batches/$BID/quality-check/" -H "$AUTH" -F "file=@$TMP/probe_good.png" -F "category=pill")
[ "$C" = "201" ] && ok "Quality CV upload -> 201 with OpenObserve stopped" || fail "Quality upload with O2 stopped expected 201 got $C"
restore_o2
STOPPED_O2=0
C=$(code "$O2/healthz")
[ "$C" = "200" ] && ok "OpenObserve restarted healthy -> 200" || fail "OpenObserve restart health got $C"

step "SUMMARY"
log "PASS=$PASS FAIL=$FAIL"
rm -rf "$TMP"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
