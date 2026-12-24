# SEB Camera Capture, ConfigKey Sync & Telemetry Endpoint Fix

## Overview
This document summarizes the fixes applied to resolve Safe Exam Browser (SEB) camera/microphone capture blocking, `403 Forbidden` ConfigKeyHash mismatches, `404 Not Found` visual proctoring telemetry requests, and React StrictMode duplicate session start calls.

---

## Fixes Applied

### 1. SEB ConfigKey Synchronization (`.env` & `seb/conlatus.seb`)
- `seb/conlatus.seb` had `allowVideoCapture` and `allowAudioCapture` enabled (`<true />`).
- Because SEB computes its `X-SafeExamBrowser-ConfigKeyHash` from the canonical JSON of the `.seb` plist (excluding `originatorVersion`, keys sorted case-insensitively), modifying `seb/conlatus.seb` invalidated the previous `SEB_CONFIG_KEY` in `.env`.
- Recomputed the SHA-256 ConfigKey for the updated `seb/conlatus.seb` and updated `SEB_CONFIG_KEY` in `.env` so `SEBMiddleware` (`backend/core/seb.py`) validates SEB requests properly.

### 2. Visual Proctoring Telemetry Route (`frontend/src/hooks/useVisualProctoring.ts`)
- **Issue:** `flushTelemetryBatch` posted to `${apiBaseUrl}/api/v1/interview/${sessionId}/telemetry`, which returned `404 Not Found` because `backend/routers/interview.py` mounts the router at `/interview` with route `/{session_id}/telemetry`.
- **Fix:** Updated the fetch URL to `${apiBaseUrl}/interview/${sessionId}/telemetry`.

### 3. React StrictMode Guards (`frontend/src/components/interview/InterviewRoom.tsx`)
- Added `startRequestedRef` to prevent duplicate `POST /interview/start` calls during React StrictMode double-invocation in development.
- Stopped orphaned `MediaStream` tracks if `enableInitialDevices` resolves after component unmount.
