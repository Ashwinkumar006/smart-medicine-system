---
name: real-camera-test
description: Test a real physical camera and real medicine strip/label with Live Quality and Live Expiry. Use when asked for real camera verification. A generated fake feed is not real camera verification.
---

# real-camera-test

## Rules

- Use only a real camera device (for example `/dev/video0`) and a real medicine
  strip or printed label.
- Never use a generated video/image feed and call it real camera verification.
- Never fake or hand-edit service results.
- If there is no camera or no permission, report the exact error and mark the
  manual test PENDING.
- Do not commit or push.

## Steps

1. List video devices.

```bash
ls -l /dev/video* 2>&1
ffmpeg -hide_banner -f v4l2 -list_formats all -i /dev/video0 2>&1
```

2. Capture one frame from the default camera.

```bash
ffmpeg -hide_banner -loglevel error -y -f v4l2 -i /dev/video0 -frames:v 1 -q:v 2 /tmp/real_cam.jpg
echo "exit=$?"
python3 -c "import cv2; im=cv2.imread('/tmp/real_cam.jpg'); print('shape', None if im is None else im.shape)"
```

3. In the browser, log in as admin and allow camera permission. Follow
   `REAL_CAMERA_TEST.md` for Live Quality and Live Expiry manual checks.

4. To run the services on the captured real frame, post the same frame to the
   live endpoints with a valid admin token and batch id. Record real JSON results.

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/login/ \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123"}' | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")
BATCH=$(curl -s http://127.0.0.1:8000/api/batches/ -H "Authorization: Token $TOKEN" | python3 -c "import json,sys; print(json.load(sys.stdin)[0]['id'])")
curl -s -X POST http://127.0.0.1:8000/api/live/quality/ \
  -H "Authorization: Token $TOKEN" -F "file=@/tmp/real_cam.jpg" -F "batch_id=$BATCH"
curl -s -X POST http://127.0.0.1:8000/api/live/expiry/ \
  -H "Authorization: Token $TOKEN" -F "file=@/tmp/real_cam.jpg" -F "batch_id=$BATCH"
```

## PASS/FAIL report format

```text
Device: /dev/videoN
Resolution: WxH
Live Quality: PASS|DEFECT|REVIEW, confidence=<x>, latency_ms=<x>
Live Expiry: expiry=<date|null>, days_left=<n|null>, risk=<risk>, confidence=<x>, latency_ms=<x>
Manual browser camera checklist: PENDING BY USER | <n> PASS / <n> FAIL
Generated feed used as real camera: NO
Error (if any): <exact error>
```
