---
name: verify-production
description: Run production verification and full E2E checks for the Smart Medicine stack. Use before reporting any auth, API, service, or integration result. Reports PASS/FAIL from real script output only.
---

# verify-production

## Rules

- Run the real scripts. Do not fake results.
- Do not call a generated feed real camera verification.
- Do not commit or push.
- Report exact PASS/FAIL counts and exit codes.

## Steps

1. Check containers and health.

```bash
docker ps --format '{{.Names}} {{.Status}}'
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/health/
```

2. Run production verification. System python3 has cv2/PIL/numpy/requests.

```bash
bash scripts/verify_production.sh
echo "verify exit=$?"
tail -5 scripts/verify_result.txt
```

3. Run full E2E.

```bash
PYTHON_BIN=python3 bash scripts/e2e_test.sh
echo "e2e exit=$?"
tail -5 scripts/e2e_result.txt
```

4. Run focused live-camera regression tests (container must have current code).

```bash
docker exec smartmed-core python manage.py test smartmed.tests -v 2
```

## PASS/FAIL report format

```text
verify_production.sh: PASS=<n> FAIL=<n> (exit <code>)
e2e_test.sh: PASS=<n> FAIL=<n> (exit <code>)
live regression tests: Ran <n> tests, PASS=<n> FAIL=<n>
Files changed: <list>
Not verified: <items not checked>
Nothing committed.
```
