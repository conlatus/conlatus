# Conlatus AI — Unified Proctored Technical Screening Platform

Conlatus is a full-stack, autonomous technical screening and AI-proctored interview platform built for high-scale recruitment and academic examination. It empowers HR and engineering hiring teams to dynamically configure adaptive AI interviews, issue secure candidate invite URLs, and conduct real-time conversational technical screenings locked down by **Safe Exam Browser (SEB)** enforcement and **Computer Vision Proctoring** (eye-gaze tracking, multi-face detection, head-pose telemetry).

---

## 🌟 Key Capabilities

- **Adaptive AI Interviewer**: Multi-turn dialogue powered by Groq LLMs (`openai/gpt-oss-120b` / `llama-3.3-70b-versatile`) with Whisper STT voice transcription.
- **Safe Exam Browser (SEB) Lockdown**: Prevents background overlay AI tools (e.g. Cluely, ChatGPT desktop) by cryptographically validating the `X-SafeExamBrowser-RequestHash` and browser headers.
- **Developer Bypass Toggle**: Instant switch (`BYPASS_SEB_CHECK=true`) allowing full local testing in standard Chrome/Firefox without installing SEB.
- **Real-Time Proctoring Telemetry**: Web-worker computer vision monitoring for off-screen gaze, multiple faces, and tab transitions.
- **Deterministic Rubric Scoring & Reporting**: Automated post-interview evaluation reports with strengths, weaknesses, rubric metrics, and hiring recommendations.
- **Modular Data Access Layer (DAL)**: Production-ready SQLite with WAL concurrency mode, cleanly decoupled to allow one-click migration to Firebase or PostgreSQL.
- **Unified Observability & Structured Logging**: High-throughput rotating request logger writing to `logs/conlatus.log`.

---

## 📁 Repository Architecture

```text
conlatus-v2/
├── .env                  # Single unified environment configuration for entire project
├── .env.example          # Environment variable template
├── backend/              # FastAPI application (Async SQLAlchemy 2.0, Groq client, DAL)
│   ├── api/              # Dependencies and authentication guards
│   ├── core/             # Database engine, SEB middleware, logging, session management
│   ├── dal/              # Modular Data Access Layer (SQLite & Firebase implementations)
│   ├── models/           # SQLAlchemy models (User, Interview, Report, Transcript, Telemetry)
│   ├── routers/          # API endpoints (Auth, Interview, Admin, Reports)
│   ├── services/         # Scoring pipeline, LLM client, Whisper STT, report generator
│   └── tests/            # Automated test suite (68 passing integration/unit tests)
├── frontend/             # Next.js 15 App Router (Tailwind CSS, Turbopack, Framer Motion)
│   ├── src/app/          # Admin command center, interview room, report analytics
│   ├── src/components/   # Interview room, audio visualizer, radar charts, modals
│   └── src/lib/          # API client, audio utilities, types
├── docs/                 # Engineering documentation and feature specs
├── READMEs/              # Feature registry and changelog (FEATURES.md)
├── logs/                 # Persistent rotating server logs (conlatus.log)
└── seb/                  # Pre-configured Safe Exam Browser (.seb) config files
```

---

## 🚀 Quickstart & Installation

### Prerequisites
- **Operating System**: Windows 11 / macOS / Linux
- **Node.js**: `v18.17+` or `v20+`
- **pnpm**: `v8+` or `v9+` (install via `npm install -g pnpm`)
- **Python**: `v3.10+` or `v3.11+` / `v3.12+` / `v3.14+`

---

### Step 1: Clone and Install Dependencies

1. **Install Frontend Dependencies:**
   ```bash
   cd frontend
   pnpm install
   cd ..
   ```

2. **Install Backend Dependencies:**
   ```bash
   pip install -r backend/requirements.txt
   ```

---

### Step 2: Environment Configuration (.env)

Conlatus uses a **single root `.env` file** located at the top-level directory (`conlatus-v2/.env`). Both the backend and frontend automatically read configuration from this file.

Copy the template:
```bash
cp .env.example .env
```

---

## 🔑 How to Obtain API Keys

### 1. Groq API Key (`GROQ_API_KEY`) — Required
The AI interviewer dialogue engine and voice transcription (Whisper STT) run on ultra-low latency Groq LPUs.

1. Visit [https://console.groq.com](https://console.groq.com) and create a free account.
2. In the left navigation menu, click **API Keys**.
3. Click **Create API Key**, enter a friendly name (e.g. `conlatus-dev`), and click **Submit**.
4. Copy the key (starts with `gsk_...`).
5. Open your `.env` file and set:
   ```env
   GROQ_API_KEY=gsk_your_actual_key_here
   ```

### 2. JWT Secret Key (`JWT_SECRET_KEY`) — Required
Used to sign stateless administrative and candidate session tokens.

Generate a secure 64-character random hex string:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```
Copy the generated string into your `.env`:
```env
JWT_SECRET_KEY=paste_generated_64_character_hex_string_here
```

### 3. Firebase Credentials (Optional)
If you wish to switch the active Data Access Layer from SQLite to Firebase:
1. Go to the [Firebase Console](https://console.firebase.google.com/).
2. Create a Project and generate a Service Account Private Key (`serviceAccountKey.json`).
3. Set `DATABASE_PROVIDER=firebase` and provide the JSON path in `.env`.
*(By default, Conlatus runs out-of-the-box on high-performance SQLite without any Firebase setup required).*

---

## 🛡️ Safe Exam Browser (SEB) Setup Guide

Safe Exam Browser turns any computer into a secured workstation by locking down the screen, preventing switching to external applications or opening browser tabs, and disabling shortcut keys (PrintScreen, Alt+Tab, Cmd+Tab).

### Option A: Local Development & Debugging (Bypass Mode)
If you **do not** have Safe Exam Browser installed, or want to test candidate interviews directly in **Google Chrome / Brave / Edge**:

1. Ensure the following flags are set in your root `.env`:
   ```env
   BYPASS_SEB_CHECK=true
   DEV_SKIP_SEB=true
   NEXT_PUBLIC_BYPASS_SEB_CHECK=true
   ```
2. You can now launch and conduct candidate interviews at `http://localhost:3000/interview` in any normal web browser!

---

### Option B: Production / Presentation Mode (SEB Enforced)

#### 1. Download and Install SEB
- **Windows**: Download from [Safe Exam Browser Windows Releases](https://safeexambrowser.org/download_en.html) (SEB 3.4+ recommended).
- **macOS**: Download from the Mac App Store or the official SEB download page.

#### 2. Obtain / Calculate the `SEB_CONFIG_KEY`
The `SEB_CONFIG_KEY` is a cryptographic SHA-256 hash generated from the configuration file that proves the candidate is running your authorized configuration.

**Method 1: Using the SEB Configuration Tool (Recommended)**
1. Launch the **SEB Config Tool** (installed automatically with SEB).
2. Click **File -> Open Settings** and select `seb/conlatus.seb` located in this project repository.
3. In the Settings window:
   - Set **Start URL** to `http://localhost:3000/interview` (or your production domain).
4. Navigate to the **Exam** tab.
5. In the **Browser Exam Key / Config Key** box, look for **Configuration Key**.
6. Click **Copy Key to Clipboard**.
7. Paste this hash into your root `.env`:
   ```env
   SEB_CONFIG_KEY=your_copied_sha256_hash_here
   BYPASS_SEB_CHECK=false
   NEXT_PUBLIC_BYPASS_SEB_CHECK=false
   ```

**Method 2: Automatic Server Configuration Download**
- The backend serves the active pre-configured file directly at:
  `http://localhost:8000/seb/config.seb`
- Candidates can click **"Download Config"** on the portal landing page to automatically import the configuration into their local Safe Exam Browser.

---

## 🏃 Running the Application

### 1. Launch the Backend Server
From the project root:
```bash
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```
*Backend will start at **http://localhost:8000***
- **API Health:** `GET http://localhost:8000/`
- **Swagger Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Live Logs:** `logs/conlatus.log`

### 2. Launch the Frontend
In a separate terminal, navigate to the `frontend` folder:
```bash
cd frontend
pnpm dev
```
*Frontend will start at **http://localhost:3000***

---

## 📋 Walkthrough & Default Credentials

### Administrator Portal
- **URL**: [http://localhost:3000/admin](http://localhost:3000/admin)
- **Default Email**: `admin@conlatus.co`
- **Default Password**: `admin123`
*(Database seeds an active admin user automatically upon initial startup).*

From the Command Center, you can:
- **View Real-Time Metrics**: Total interviews, average assessment score, completion rate, and completed candidate scorecards.
- **Manage Candidates**: View transcripts, AI assessment summaries, and record recruiter verdicts (`STRONG HIRE`, `HIRE`, `NO HIRE`).
- **Create Interviews**: Configure custom job titles, required competencies, and generate unique access codes.

### Demo Interview Test Run
- **Candidate Direct Access**: [http://localhost:3000/interview](http://localhost:3000/interview)
- **Access Code**: Enter `demo` to begin an instant test interview.
- **Audio / Push-to-Talk**: Click and hold the microphone button to respond verbally, or type your answer in the fallback message box.
- **Conclude Interview**: Click **"End Interview"** in the top navigation bar at any time to immediately save transcripts, update status to `completed`, and generate the assessment scorecard.

---

## 🧪 Automated Testing

Conlatus features an automated pytest suite covering access code security, dialogue engines, scoring pipelines, and SEB middleware.

Run the test suite:
```bash
python -m pytest backend/tests -v
```
*(All 68 tests run against the SQLite database in strict mode).*

---

## 📝 License & College Submission
Built for Minor Project / Capstone Evaluation.
Conlatus Architecture & Engineering Team.
