# 2026-12-24 — Fixing the SEB Camera Blackout, ConfigKey 403, and Telemetry 404

Grab a coffee — this one was a classic three-layered mystery that all clicked together once we peeled back the layers!

## What Happened
1. **The Silent Camera Block:** `seb/conlatus.seb` originally had `allowVideoCapture` and `allowAudioCapture` set to `false`, so SEB's embedded Chromium browser quietly rejected `getUserMedia()` while MediaPipe was busy logging normal XNNPACK/OpenGL warnings.
2. **The ConfigKey Plot Twist:** Flipping `allowVideoCapture` and `allowAudioCapture` to `true` fixed the camera permission, *but* editing `conlatus.seb` changed its SEB Config Key! That's why `SEBMiddleware` in `backend/core/seb.py` suddenly started returning `403 Forbidden` with `header_present=True` on `POST /interview/join`. We verified SEB's exact ConfigKey algorithm (plist -> strip `originatorVersion` -> case-insensitive sorted compact JSON -> SHA-256) against the old key and updated `SEB_CONFIG_KEY` in `.env` to match the new `.seb` file.
3. **The Phantom `/api/v1` Prefix:** `useVisualProctoring.ts` was posting telemetry batches to `/api/v1/interview/{session_id}/telemetry`, whereas `backend/routers/interview.py` serves it at `/interview/{session_id}/telemetry`. One quick trim of `/api/v1` and those 404s are gone.
4. **StrictMode Cleanup:** Added a `startRequestedRef` guard and cleanup for `getUserMedia` tracks in `InterviewRoom.tsx` so React dev mode doesn't double-fire `/interview/start` or leak camera tracks.

## Verification
- `python -m pytest backend\tests\test_seb_enforcement.py`: 4/4 passed.
- Remember to restart the backend (`uvicorn`) if `.env` wasn't reloaded, and re-open SEB via `seb://localhost:8000/seb/config.seb` (or reload the updated `.seb`) so SEB uses the updated config with camera/mic enabled!
