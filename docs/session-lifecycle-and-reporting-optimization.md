# Session Lifecycle, Logging & Performance Optimization

## Overview
This document specifies the architectural fixes and enhancements made to resolve interview session lifecycle inconsistencies, eliminate database contention and frontend latency, and introduce comprehensive structured request logging.

---

## 1. Problem Statement & Root Cause Analysis

### A. The "Active Sessions" & Perpetual "Evaluating..." Bug
1. **In-Memory vs. Database State Desynchronization**: When a candidate completed an interview or clicked "End Interview", the frontend updated its local state, but no concluding signal was dispatched to the backend. The backend session remained in `in_progress`, and the corresponding SQLite `Interview.status` column was never updated to `completed`.
2. **Foreign Key Mismatch in Report Generation**: The background report task previously passed the temporary session identifier instead of the primary key `interview_id`, preventing SQLite from saving the generated report due to foreign key constraints.
3. **Admin Query Disconnect**: In `routers/admin.py`, the candidate status normalizer checked `inv.status == "in_progress"` without inspecting whether `inv.report` already existed. Consequently, the admin overview counted completed interviews as "Active Sessions", and the candidate table displayed "Evaluating..." indefinitely.

### B. Event Loop Freezing During Audio Turns
Groq Whisper STT and LLM turn evaluations were previously executed synchronously on FastAPI's main asyncio event loop. During peak speech processing, the event loop froze for 2–8 seconds, causing incoming admin telemetry and dashboard requests to queue up and lag.

---

## 2. Architecture & Implementation

### A. Explicit Session Finalization (`_finalize_interview_session`)
We introduced an atomic finalization routine in `backend/routers/interview.py`:
- **Endpoint**: `POST /interview/{session_id}/end` (also available via prefix `/api/v1/interview/{session_id}/end`).
- **Transcript Persistence**: Extracts all conversation turns from in-memory `SessionState` and commits them to the `transcripts` table using `dal.save_transcripts()`.
- **Status Transition**: Atomically marks `Interview.status = 'completed'` and records `completed_at` timestamp.
- **Asynchronous Report Generation**: Dispatches `report_generator.generate_report_background` with the verified canonical UUID.

```python
async def _finalize_interview_session(session_id: str, bg_tasks: BackgroundTasks):
    session = session_store.get_session(session_id)
    if not session:
        return
    session.status = "completed"
    target_uuid = uuid.UUID(str(session.interview_id or session_id))
    async with AsyncSessionLocal() as db_session:
        dal = get_dal(db_session)
        if session.transcripts:
            await dal.save_transcripts(target_uuid, session.transcripts)
        await dal.mark_interview_completed(target_uuid)
    bg_tasks.add_task(report_generator.generate_report_background, target_uuid)
```

### B. Admin Aggregation & Normalization Fix
In `backend/routers/admin.py`:
- `is_completed` is now defined as `inv.report is not None or status_norm in ("completed", "length_limited")`.
- Completed candidates are immediately assigned `norm_status = "completed"` with their numerical overall score and recommendation badges.
- `in_progress_interviews` strictly reflects interviews currently ongoing without a generated report.

### C. Offloading Heavy Computation to Worker Threads
To prevent event loop blockage:
- Whisper audio transcription and LLM response evaluations are wrapped in `asyncio.to_thread(...)`.
- SQLite query PRAGMAs (`PRAGMA busy_timeout=10000;`, `PRAGMA journal_mode=WAL;`, `PRAGMA cache_size=-64000;`) ensure concurrent non-blocking reads during background report generation.

### D. Comprehensive Structured Logging Subsystem
- **Rotating Log File**: Automatically rotates at 10 MB per file, retaining 5 backups at `logs/conlatus.log`.
- **Request Middleware (`RequestLoggingMiddleware`)**: Intercepts all incoming requests and logs:
  - Client IP, HTTP Method, Endpoint Path
  - Authenticated Actor / Subject
  - Status Code and Processing Latency (ms)
  - Tracebacks for unhandled exceptions.

---

## 3. Verification & Results

- **Admin Dashboard**: `Active Sessions` accurately displays `0`, and completed candidates immediately show their scores and hiring recommendations.
- **Candidate Scorecard**: Full transcripts, rubric charts, and synthesis notes render smoothly without perpetual loading spinners.
- **Automated Test Coverage**: 68/68 unit and integration tests passing (`pytest backend/tests`).

