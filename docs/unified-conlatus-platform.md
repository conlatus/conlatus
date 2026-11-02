# Unified Conlatus Platform Architecture

## Overview
The **Unified Conlatus Platform** combines three previously fragmented codebases into a single, cohesive, production-grade AI-powered technical screening and proctored interview system. It brings together the adaptive conversational MVP flow, advanced computer-vision anti-cheating telemetry (eye and head pose tracking), and Safe Exam Browser (SEB) lockdown enforcement, all running on a decoupled, modular Data Access Layer (DAL) powered by SQLite.

---

## 1. High-Level System Architecture

```mermaid
flowchart TD
    subgraph Client["Frontend (Next.js 16 + React 19 + Tailwind v4)"]
        Landing["Landing Page (/)"]
        AdminDashboard["Admin Suite (/admin)"]
        SebGateScreen["SEB Gate Screen (<SebGate />)"]
        InterviewRoom["Proctored Interview Room (/interview/[code])"]
        MediaPipe["MediaPipe Face Landmarker (WASM)"]
    end

    subgraph Security["Security & Access Layer"]
        SEBMw["SEBMiddleware (HMAC Config-Key & Request-Hash)"]
        AccessGuard["Single-Use 24h Access Code Validator"]
        BypassCheck["BYPASS_SEB_CHECK Toggle"]
    end

    subgraph Backend["FastAPI Core Engine (Python 3.14)"]
        AdminRouter["Admin Router (/admin)"]
        InterviewRouter["Interview Router (/interview)"]
        DialogueEngine["Adaptive Dialogue Engine (Groq / gpt-oss-120b)"]
        TelemetryIngestion["Telemetry Ingestion (/telemetry)"]
        ReportGenerator["Dual-Pass Report & Integrity Scorer"]
        LocalAudio["Local Disk Audio Store (uploads/audio/)"]
    end

    subgraph Storage["Modular Data Access Layer (DAL)"]
        BaseDAL["BaseDAL Interface (dal/base.py)"]
        SQLiteDAL["SQLiteDAL (Active Provider)"]
        FirebaseDAL["FirebaseDAL (Modularized Adapter)"]
        DB[(SQLite conlatus.db)]
    end

    InterviewRoom -->|Video Frames| MediaPipe
    MediaPipe -->|Gaze & Pose Events| InterviewRoom
    InterviewRoom -->|Telemetry & Audio Chunks| Security
    AdminDashboard --> AdminRouter
    Security --> Backend
    Backend --> BaseDAL
    BaseDAL --> SQLiteDAL
    SQLiteDAL --> DB
    BaseDAL -.-> FirebaseDAL
```

---

## 2. Modular Data Access Layer (DAL)

To eliminate hardcoded database coupling (previously split between SQLite and Firebase Firestore), the unified architecture introduces a clean Repository/DAL abstraction:

- **`backend/dal/base.py` (`BaseDAL`)**: Defines abstract asynchronous CRUD signatures for interviews, candidate access codes, telemetry events, transcripts, turns, and assessment reports.
- **`backend/dal/sqlite_dal.py` (`SQLiteDAL`)**: The active, production-ready implementation utilizing SQLAlchemy 2.0 and `AsyncSession`. It stores all application state, JSON telemetry aggregates, and scoring rubrics locally in `conlatus.db`.
- **`backend/dal/firebase_dal.py` (`FirebaseDAL`)**: Fully modularized and decoupled adapter preserved for future cloud scalability. Swapping from SQLite to Firebase requires changing only `DATABASE_PROVIDER="firebase"` in `.env` without modifying any business or routing logic.
- **`backend/dal/__init__.py` (`get_dal`)**: Factory method providing dependency injection into FastAPI routes via `Depends(get_dal)`.

---

## 3. Database Schema & Alembic Migration

The data models have been unified under `backend/models/`:

### `Interview` Model Updates
- `access_code`: Alphanumeric single-use token (e.g. `ABC123XYZ0`) generated at interview creation.
- `access_code_expires_at`: Timestamp (defaults to 24 hours from creation; customizable during admin setup).
- `access_code_used`: Boolean tracking single-use status.
- `access_code_used_at`: Timestamp of initial candidate session launch.
- `telemetry_events`: One-to-many relationship linking proctoring metrics directly to the interview session.

### `InterviewTelemetry` Model
Stores proctoring anomalies streamed during the session:
- `id`: Primary key (UUID string).
- `interview_id`: Foreign key to `interviews.id`.
- `session_id`: Client session identifier.
- `event_type`: Categorical label (`gaze_diverted`, `head_turned`, `no_face_detected`, `multiple_faces_detected`).
- `severity`: Anomaly weighting (`low`, `medium`, `critical`).
- `timestamp`: Event occurrence timestamp.
- `duration_seconds`: Float duration of the anomaly.
- `metadata_json`: Raw diagnostic data (yaw, pitch, roll, gaze vector).

---

## 4. Safe Exam Browser (SEB) Enforcement & Dev Bypass

Safe Exam Browser locks the candidate environment to prevent third-party AI overlay tools (such as Cluely or cheat sheets) by preventing window switching, screen recording, and unauthorized applications.

### Enforcement Architecture
1. **Cryptographic Validation (`backend/core/seb.py`)**:
   `SEBMiddleware` inspects incoming requests to `/interview` for:
   - `X-SafeExamBrowser-RequestHash`: SHA-256 HMAC of URL + SEB Request Key.
   - `X-SafeExamBrowser-ConfigKeyHash`: SHA-256 HMAC of URL + SEB Config Key (`conlatus.seb`).
   - Requests without valid SEB signatures receive HTTP 403 Forbidden with instructions to launch via SEB.
2. **Deep-Link Protocol & Gateway (`frontend/src/components/interview/SebGate.tsx`)**:
   When candidates navigate to `/interview/[code]` in a standard browser, they are presented with a branded SEB Gate providing:
   - Live system pre-flight checklist.
   - One-click `seb://` launcher linking directly to `/seb/config.seb`.
   - Download link for the Safe Exam Browser installer.

### Critical Development Bypass Toggle
To facilitate rapid local development, testing, and UI debugging without requiring Safe Exam Browser installed:
- **Backend Toggle (`.env`)**:
  ```env
  BYPASS_SEB_CHECK=true
  DEV_SKIP_SEB=true
  ```
- **Frontend Toggle (`frontend/.env.local`)**:
  ```env
  NEXT_PUBLIC_BYPASS_SEB_CHECK=true
  ```
When set to `true`, the SEB middleware and client route guards allow seamless direct access in standard Google Chrome, Edge, or Firefox. Setting both to `false` re-arms the zero-trust lockdown for production presentations.

---

## 5. Computer Vision Proctoring Pipeline

The candidate interface integrates an in-browser computer vision pipeline using `@mediapipe/tasks-vision` running via WebAssembly (`face_landmarker.task`):

1. **478 3D Facial Landmarks**: Real-time extraction at 30 FPS directly within the candidate's browser (zero video stream sent over the network to protect privacy).
2. **Iris Gaze Tracking**: Un-inverted horizontal and vertical ratios tracking whether the candidate is looking off-screen at secondary monitors or devices.
3. **Head Pose Estimation**: Direct calculation of Euler angles (Yaw, Pitch, Roll) using landmark trigonometry (nose tip, chin, eye corners, and temple points).
4. **Interactive HUD Overlay & Warnings**:
   - Visual targeting reticle and gaze vector rays rendered on an HTML5 canvas overlay.
   - Real-time warning toasts for looking away or posture deviations.
   - Subtle Web Audio API warning chime alerting candidates to re-center.
5. **Telemetry Ingestion**: Anomaly events are batched and posted to `POST /interview/{session_id}/telemetry` and persisted to SQLite via `SQLiteDAL`.

---

## 6. End-to-End Scoring & Evaluation Engine

When an interview completes, `backend/services/report_generator.py` executes a comprehensive dual-pass synthesis:

1. **Pass 1 - Dialogue & Competency Scoring**: Evaluates candidate responses against topic-specific rubrics using LLM analysis (Groq `openai/gpt-oss-120b`).
2. **Pass 2 - Proctoring Integrity Analysis**: Queries SQLite for all `InterviewTelemetry` events associated with the interview and calculates an objective **Integrity Score**:
   $$\text{Integrity Score} = \max\left(0,\, \min\left(100,\, 100 - (15 \times \text{critical} + 4 \times \text{medium} + 1 \times \text{low})\right)\right)$$
3. **Flag Synthesis**: Generates human-readable integrity flags (e.g., *"Candidate looked away from screen for >15s during Question 2"*).
4. **Candidate Assessment Report**: Persisted to SQLite and accessible via the Recruiter Admin Portal (`/admin/candidates/[id]`), featuring:
   - Overall Weighted Score & Hire/No-Hire Recommendation.
   - Competency Radar Chart & Rubric Breakdown.
   - Proctoring Integrity Telemetry Card & Flag Alerts.
   - Verbatim Transcript with Synchronized Audio Playback.
   - Recruiter Human Decision Overrides (`Hired`, `Rejected`, `Next Round`).

---

## 7. Verification & Test Coverage

- **Backend Pytest Suite**: **68 / 68 Tests Passed** (`test_access_code_security.py`, `test_database_dal.py`, `test_seb_enforcement.py`, `test_scoring_pipeline.py`, `test_database.py`, `test_audio_tts.py`, `test_dialogue_engine.py`, `test_interview_loop.py`, `test_auth.py`, `test_reports.py`, `test_question_generator.py`, `test_rubric_scoring.py`, `test_admin_api.py`).
- **Frontend Turbopack Production Build**: **Zero errors**, 10 dynamic and static routes compiled and optimized.

