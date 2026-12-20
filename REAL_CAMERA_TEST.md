# Real Camera Test Checklist

Status: **MANUAL TEST PENDING BY USER**

A generated fake video feed (Chrome fake camera or ffmpeg test video) is **NOT**
real camera verification. Only a physical medicine strip or label shown to the
real camera counts as real camera verification.

## Setup

1. Start the stack: `docker compose up -d`
2. Check containers: `docker ps` (core 8000, services 8101-8104)
3. Open `http://127.0.0.1:8000/` in Chrome.
4. Log in as `admin` (or a Store Manager). Viewer must stay read-only.
5. Allow camera permission in the browser.

## Live Quality (real medicine strip)

- [ ] Select the target batch, open **Live Quality**, click **Start Camera**.
- [ ] Camera preview shows the real medicine strip.
- [ ] Overlay updates about every 1000 ms.
- [ ] Overlay shows PASS, DEFECT, or REVIEW with confidence % and latency ms.
- [ ] Move a good strip in front of the camera: overlay shows **PASS**.
- [ ] Show a damaged / cut / stained strip: overlay changes to **DEFECT**.
- [ ] First DEFECT auto-logs exactly one defect check and flags the batch.
- [ ] Keep the same defect steady for several frames: no duplicate defect check
      and no duplicate quality alert.
- [ ] Show the good strip again (PASS), then the defect again: one new defect
      check is logged.
- [ ] Click **Stop Camera**: loop stops, camera turns off.

## Live Expiry (real printed expiry date)

- [ ] Select the target batch, open **Live Expiry**, click **Start Camera**.
- [ ] Camera preview shows the real medicine label.
- [ ] Frames are sent about every 2000 ms.
- [ ] Overlay shows the OCR expiry date, days left, risk, confidence, latency.
- [ ] OCR reads the real printed expiry date correctly.
- [ ] After 3 frames with the same date, overlay shows `3-frame vote: YYYY-MM-DD (3/3)`
      and **Commit** is enabled.
- [ ] Click **Commit**: click it once only.
- [ ] Camera frame loop stops immediately (no new OCR requests in the network tab).
- [ ] Final overlay stays visible with: expiry date, days left, risk, confidence,
      3/3 vote, batch saved, and alert created in app.
- [ ] Batch expiry date is updated in the app.
- [ ] **Scan Next Medicine** and **Stop Camera** buttons are visible.
- [ ] Only one expiry QualityCheck, one batch update and one alert are created for
      that commit. No duplicate alert appears.
- [ ] Open **Alerts** tab: the new expiry alert is visible in the app.
- [ ] Click **Scan Next Medicine**: vote resets (0/3), commit is disabled, and the
      camera loop restarts cleanly.
- [ ] Click **Stop Camera**: loop stops and camera turns off.

## Report format

Record a PASS/FAIL line for each item above. Also record:

- Date and time:
- Operator:
- Camera device (for example `/dev/video0`):
- Browser and version:
- Live Quality result (PASS/DEFECT/REVIEW, confidence, latency):
- Live Expiry result (expiry date, days left, risk, confidence, vote 3/3, latency):
- Alerts tab alert ID / type:
- Any failure notes:

## Terminal real-camera check

```bash
ls -l /dev/video*
ffmpeg -hide_banner -f v4l2 -list_formats all -i /dev/video0
ffmpeg -hide_banner -loglevel error -y -f v4l2 -i /dev/video0 -frames:v 1 -q:v 2 /tmp/real_cam.jpg
```

If no device or permission error, record the exact error. Do not replace it with a
generated feed and call it real camera verification.
