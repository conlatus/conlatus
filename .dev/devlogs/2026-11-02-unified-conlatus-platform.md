# Devlog: The Great Unification — Merging Three Branches Into One Ironclad Platform ⚔️🛡️

**Date:** November 2, 2026  
**Author:** Pair Programming Agent & Core Engineer  
**Mood:** Triple-shot espresso, zero merge conflicts left standing, 68/68 green backend tests, and Next.js Turbopack compiling without a single complaint! ☕✨

---

### What's The Big Story?

Grab a chair and a mug, because today was the day we brought **three separate, scattered universes of Conlatus** together into one unified, production-ready codebase for our college project submission and live presentation!

For the past couple of weeks, Conlatus lived across three fragmented branches and repos:
1. **`conlatus/main`**: Our sturdy MVP rock — the core Groq conversational interview loop, FastAPI backend, SQLite persistence, and slick dark-mode admin dashboards.
2. **`conlatus/stash`**: The computer vision laboratory — packing real-time MediaPipe face landmarking, un-inverted iris gaze tracking, head pose detection, HUD overlays, and warning chimes. But it was tightly entangled with Firebase Firestore calls!
3. **`conlatus-seb`**: The lockdown security bunker — containing Safe Exam Browser (`.seb`) configurations, HMAC cryptographic header verification middleware, branded gateway screens, and single-use candidate access codes.

Our mission: **Unify all three without dropping a single feature, eliminate the hardcoded Firebase lock-in, wire up an end-to-end proctoring integrity pipeline into SQLite, and make sure everything can be tested locally in Google Chrome with a simple environment variable switch.**

Let's dive into how we pulled it off!

---

### 1. The Modular Data Access Layer (Farewell, Hardcoded Cloud DBs! 📦)

The `stash` branch had hardcoded Firebase Firestore calls scattered across the interview routing logic. If someone didn't have Google Cloud credentials configured, everything exploded. 

We solved this with a clean **Repository Pattern / Data Access Layer (DAL)**:
- **`backend/dal/base.py` (`BaseDAL`)**: A pure abstract async interface specifying every CRUD operation for interviews, candidate access codes, turns, transcripts, telemetry events, and assessment reports.
- **`backend/dal/sqlite_dal.py` (`SQLiteDAL`)**: 100% native SQLAlchemy 2.0 async implementation. It keeps everything local, fast, and completely zero-config inside `conlatus.db`.
- **`backend/dal/firebase_dal.py` (`FirebaseDAL`)**: We didn't throw Firebase away! We cleanly isolated it into a modular adapter. If a team ever wants to deploy to Google Cloud Firestore in the future, they literally just change `DATABASE_PROVIDER="firebase"` in `.env` and walk away.
- **`backend/dal/__init__.py`**: Injects `get_dal` dynamically into FastAPI endpoints via dependency injection.

No more direct cloud coupling. Clean, swappable, beautiful.

---

### 2. Safe Exam Browser (SEB) & The Lifesaver Dev Bypass 🛡️🔓

Safe Exam Browser is essential for preventing overlay AI cheating tools (like Cluely or transparent cheat notes) during exams. It strictly locks the candidate's browser window, prevents switching tasks, and blocks screen-recording tools.

Under the hood:
- **`backend/core/seb.py` (`SEBMiddleware`)**: Inspects every request hitting `/interview` for `X-SafeExamBrowser-RequestHash` and `X-SafeExamBrowser-ConfigKeyHash`, validating SHA-256 HMAC signatures against our `conlatus.seb` configuration file.
- **`frontend/src/components/interview/SebGate.tsx`**: When a candidate opens an interview URL in a regular browser, this branded gateway checks their environment, provides a pre-flight checklist, and gives them a one-click `seb://` launcher.

#### The Developer Hiccup & The Bypass Switch 🕹️
*"Wait, I don't have Safe Exam Browser installed on my machine right now!"*

If we left SEB strictly enforced, testing UI changes in Chrome would be a nightmare of 403 Forbidden errors. So we built the ultimate developer toggle:
- Backend `.env`: `BYPASS_SEB_CHECK=true` & `DEV_SKIP_SEB=true`
- Frontend `.env.local`: `NEXT_PUBLIC_BYPASS_SEB_CHECK=true`

When active, `SEBMiddleware` logs a friendly warning and lets standard browsers pass through with simulated SEB credentials. Flip them to `false`, and the zero-trust security gate snaps shut for presentation day!

---

### 3. Computer Vision & Integrity Telemetry Pipeline 👁️📐

From the `stash` branch, we brought over the entire client-side proctoring engine powered by `@mediapipe/tasks-vision` (running 478 3D facial landmarks via WebAssembly directly in the browser):
- **Iris Gaze Tracking**: Calculates eye vector ratios with un-inverted horizontal coordinates so we can detect when candidates look sideways at secondary monitors or notes.
- **Head Pose Estimation**: Uses landmark trigonometry (yaw, pitch, roll) to detect when a candidate turns their head away.
- **Audio & Visual Warnings**: If a candidate looks away for more than 3 seconds, a subtle Web Audio API chime sounds, and a yellow/red HUD banner guides them back.
- **Telemetry Ingestion**: Telemetry anomalies are batched and posted to `POST /interview/{session_id}/telemetry` where our `SQLiteDAL` persists them into the `interview_telemetry` table.

#### The Scoring Pipeline Formula 🧮
During the post-interview report synthesis in `backend/services/report_generator.py`, we analyze all logged anomalies and compute a dedicated **Integrity Score**:
$$\text{Integrity Score} = \max\left(0,\, \min\left(100,\, 100 - (15 \times \text{critical} + 4 \times \text{medium} + 1 \times \text{low})\right)\right)$$

The recruiter report modal in the admin suite displays this score alongside clear, synthesized flag summaries (e.g. *"Candidate looked away from screen for >15s during Question 2"*), giving HR complete confidence in candidate authenticity.

---

### 4. Single-Use Access Codes & Admin Flexibility ⏳🔑

We updated the admin interview creator (`/admin/setup`):
- Recruiters can specify the candidate's name, email, and a configurable **Access Code Expiration Duration** (defaulting to **24 hours** as requested).
- The system generates both a direct invite URL (`/interview/[token]`) AND a clean 10-character alphanumeric access code (`ABC123XYZ0`).
- Once a candidate launches their session, `access_code_used` is permanently marked `true` in SQLite, preventing code sharing or session hijacking.

---

### 5. The Build & Test Victory Lap 🏁

We ran the complete verification battery across both stacks:
1. **Backend Pytest**:
   - `test_access_code_security.py` (3 passed)
   - `test_database_dal.py` (4 passed)
   - `test_seb_enforcement.py` (4 passed)
   - `test_scoring_pipeline.py` (2 passed)
   - `test_database.py` (4 passed)
   - `test_audio_tts.py` (6 passed)
   - `test_dialogue_engine.py` (7 passed)
   - `test_interview_loop.py` (7 passed)
   - `test_auth.py` (12 passed)
   - `test_reports.py` (5 passed)
   - `test_question_generator.py` (3 passed)
   - `test_rubric_scoring.py` (4 passed)
   - `test_admin_api.py` (7 passed)
   - **Total: 68 / 68 Tests Green!** 💚
2. **Frontend Turbopack Build**:
   - Upgraded `@mediapipe/tasks-vision`, linked all API client methods, and built all 10 routes.
   - Result: `✓ Generating static pages using 7 workers (10/10) in 944ms` — **0 errors**!

Staging folders are wiped, documentation is registered, and Conlatus is now a single, cohesive, rock-solid application ready to ace the college evaluation and live demo! 🎓🚀

