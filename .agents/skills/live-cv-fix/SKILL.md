---
name: live-cv-fix
description: Fix Live Quality and Live Expiry browser-camera bugs in the Smart Medicine core and frontend, then run focused regression tests and suites. Use when live commit loop, duplicate logs/alerts, or camera overlay issues are reported.
---

# live-cv-fix

## Rules

- Do not redo auth, OpenObserve, or unrelated live tab work.
- Use real service results only. No fake readings in the app.
- Do not call a generated feed real camera verification.
- Keep Viewer read-only (live endpoints return 403).
- Do not commit or push.

## Key files

- `core/smartmed/views.py` — `live_quality_frame`, `live_expiry_frame`, `live_expiry_commit`
- `core/smartmed/urls.py` — `/api/live/quality/`, `/api/live/expiry/`, `/api/live/expiry/commit/`
- `core/static/js/app.js` — live state, loop, overlay, voting, commit, buttons
- `core/templates/index.html` — live tab sections
- `core/static/css/app.css` — live overlay styles
- `core/smartmed/tests.py` — focused regression tests

## Fix checklist

- Post-commit: set `running=false`, `committed=true`, increment epoch, clear timer.
  In-flight frame responses must be ignored. Keep the final overlay visible.
- Do not reset votes after commit. Keep expiry date, days left, risk, confidence,
  3/3 vote, batch saved, and alert info visible.
- Show `Scan Next Medicine` (reset vote + restart loop) and `Stop Camera` buttons.
- Commit button: disable while in flight (`committing` guard). Backend commit is
  idempotent: repeated commit for same batch/date creates no second QualityCheck,
  batch update, or alert.
- Live Quality: one defect log/alert per continuous defect episode per stream
  (`LiveQualityEpisode`). A PASS/REVIEW frame clears the episode. Keep 4s guard.
- Live Expiry blank frame: `expiry_date=null`, no batch-date fallback.

## Commands

```bash
# Rebuild core after code changes
docker compose build core && docker compose up -d core
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/health/

# Focused regression tests
docker exec smartmed-core python manage.py test smartmed.tests -v 2

# Full suites
bash scripts/verify_production.sh
PYTHON_BIN=python3 bash scripts/e2e_test.sh
```

## PASS/FAIL report format

```text
Chosen fix: <one line>
Regression tests: Ran <n> PASS=<n> FAIL=<n>
verify_production.sh: PASS=<n> FAIL=<n> (exit <code>)
e2e_test.sh: PASS=<n> FAIL=<n> (exit <code>)
Browser check: <what was verified | NOT VERIFIED>
Files changed: <list>
Nothing committed.
```
