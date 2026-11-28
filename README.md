# Conlatus AI Interview Platform

A production-grade, full-stack AI technical interview platform featuring dynamic role curriculum generation, adaptive multi-turn audio/text conversational evaluation, deterministic rubric scoring, and an administrative telemetry command center.

---

## Project Structure

```text
├── backend/       # FastAPI application, Groq LLM & Whisper STT, async SQLAlchemy 2.0, pytest suite
├── frontend/      # Next.js App Router (Turbopack, Tailwind CSS, Specular components)
├── docs/          # Architecture, API design, and feature specifications
├── READMEs/       # Feature registry (FEATURES.md)
└── .dev/devlogs/  # Developer logs and technical release narratives
```

---

## Quickstart

### Prerequisites
- **Node.js**: `v20+` and **npm**: `v10+`
- **Python**: `3.11+` with pip

> Dependency management is **npm only** (`package-lock.json` at the root and in
> `frontend/`). Keep a single lockfile ecosystem so `npm ci` is reproducible.
- **Groq API Key**: Set `GROQ_API_KEY` in `backend/.env` (obtainable at [console.groq.com](https://console.groq.com))

---

### 1. Installation

Install Node.js dependencies from the repository root:
```bash
npm install
```

Install Python backend dependencies (create a virtualenv first):
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt
pip install -r backend/requirements-dev.txt   # tests + linters
```

Configure your environment variables:
```bash
# In backend/.env
GROQ_API_KEY=gsk_your_groq_api_key_here
```

---

### 2. Start the Backend (FastAPI on Port 8000)

From the repository root:
```bash
npm run backend
```
*Or directly with Python:*
```bash
python backend/main.py
```
*(Or with pnpm: `pnpm backend`)*

- **API Health Check:** [http://localhost:8000/](http://localhost:8000/)
- **Interactive OpenAPI Documentation:** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Developer Testing Dashboard:** [http://localhost:8000/dev/dashboard](http://localhost:8000/dev/dashboard)

---

### 3. Start the Frontend (Next.js on Port 3000)

From the repository root:
```bash
npm run frontend
```


- **Candidate Room:** [http://localhost:3000/](http://localhost:3000/)
- **Admin Dashboard Overview:** [http://localhost:3000/admin](http://localhost:3000/admin)
- **Candidate Pipeline Tracker:** [http://localhost:3000/admin/candidates](http://localhost:3000/admin/candidates)
- **Model Calibration & Settings:** [http://localhost:3000/admin/settings](http://localhost:3000/admin/settings)
- **Dynamic Interview Builder:** [http://localhost:3000/admin/setup](http://localhost:3000/admin/setup)

---

## Production Deployment

Speed-run (production-like stack with PostgreSQL):

```bash
cp .env.example .env      # fill in GROQ_API_KEY + a strong JWT_SECRET_KEY
docker compose up --build
```

- API health/readiness: `/health`, `/readyz` (liveness: `/livez`)
- Containers: `backend/Dockerfile` (multi-stage, non-root), `frontend/Dockerfile` (standalone output)
- Schema changes: `alembic upgrade head` (run automatically by compose)

**Read [`docs/production-readiness.md`](docs/production-readiness.md) before deploying.**
It covers the security model, the single-worker session-state constraint, the
scaling path, and the full deployment checklist.

---

## Testing & Quality Assurance

- **Run Modular Test Suite (73 automated tests):**
  ```bash
  npm run test:backend
  ```
  *(Or directly: `python -m pytest backend/tests -v`)*

- **Build Frontend Production Bundle:**
  ```bash
  npm run build:frontend
  ```
  *(Or with pnpm: `pnpm build:frontend`)*

- **Lint everything (frontend ESLint + backend Ruff):**
  ```bash
  npm run lint
  ```
