# Production Readiness & Performance Guide

This document describes the hardening and performance work applied to the
Conlatus platform, the operating constraints you must respect when deploying it,
and the remaining work required to reach a fully multi-instance production
topology.

---

## 1. What changed (and why)

### Security

| Area | Before | Now |
| --- | --- | --- |
| Candidate token cookie | `HttpOnly=False` — readable by any injected script (XSS token theft) | `HttpOnly`, `Secure` in production, explicit `SameSite` |
| Staff auth cookie | No `secure` flag, silent 1h expiry | `Secure` in production, centralised `set_auth_cookie`/`clear_auth_cookie` |
| Token purpose | Access tokens accepted where refresh/interview tokens are expected | Every token carries a `type` claim and `decode_token(..., expected_type=...)` enforces it |
| Public registration | Caller could self-assign `role: "admin"` | Always provisioned as `recruiter`; promotion requires an existing admin |
| Candidate session access | Any valid interview token could drive any session id | Sessions are bound to the issuing interview; mismatches return 403 |
| JWT secret | Insecure default accepted everywhere | Process **refuses to boot** in `ENVIRONMENT=production` with a placeholder or short (<32 char) secret |
| Login timing | Early return exposed whether an email exists | Constant-work hash comparison on every attempt |
| Upload size | Unbounded `await file.read()` | Streamed with a hard `MAX_AUDIO_UPLOAD_BYTES` cap → 413 |
| Audio uploads | `make_public()` — candidate recordings world-readable | Private objects + signed URLs |
| Error leakage | Raw exception text returned to clients (`detail=f"...{str(e)}"`) | Generic client messages, full detail logged server-side |
| Rate limiter | Client-controlled `X-Forwarded-For` could bypass limits | Proxy headers honoured only with `TRUST_PROXY_HEADERS=true`; single shared limiter instance |
| Admin settings | Writes were unauthenticated-by-role in practice and un-scoped | Staff-only (recruiter/admin) with explicit note that settings are process-wide, not per-tenant |
| Tenant isolation | Any recruiter could list/read another company's candidates | Interview queries scoped by the caller's `company_id` (cross-tenant ids return 404) |
| Docs surface | `/docs`, `/dev/dashboard` exposed in production | Disabled when `ENVIRONMENT=production` |
| Host header | Unvalidated | `TrustedHostMiddleware` driven by `ALLOWED_HOSTS` |
| Security headers | Static, `unsafe-eval` always allowed | HSTS, `Referrer-Policy`, `Permissions-Policy`, CSP without `unsafe-eval` in production |

### Reliability

* **Background Firestore writes** — the previous code created a new thread per
  turn with `loop.run_in_executor(None, ...)`. Under load that scales threads
  with traffic and can starve the pool. Replaced with a bounded 2-worker
  executor that is skipped entirely when Firestore is not configured.
* **Session/config stores** — `dict`s that grew forever and were mutated without
  locks. Now a thread-safe TTL + LRU cache (`core/cache.py`) with a periodic
  janitor task. Sessions keep a short grace window if they expire mid-interview.
* **Blocking I/O in async handlers** — Whisper transcription and Cloud Storage
  uploads now run via `asyncio.to_thread`, so a slow STT call no longer blocks
  the event loop for every other candidate.
* **LLM client** — added explicit timeouts, exponential backoff with jitter,
  correct fallback-model logic (a primary-model 404 previously poisoned the
  fallback because the cleaned exception message was re-inspected), JSON fence
  stripping and a short TTL cache for identical prompts. Auth errors fail fast;
  only transient/rate-limit errors retry.
* **Telemetry writes** — a foreign-key failure (e.g. demo sessions, expired
  interviews) previously raised a 500 mid-interview. Persistence failures are
  now logged and swallowed; the client still gets `200`.
* **DB pooling** — added `pool_recycle` + `pool_pre_ping` and a SQLite
  `busy_timeout`/WAL tuning so managed-Postgres restarts do not surface as
  random 500s.
* **Graceful shutdown** — lifespan teardown cancels the janitor and disposes the
  engine.

### Performance

* **Admin overview N+1** — the endpoint loaded *every* interview with
  `selectinload(role→company, report)`. Now: two SQL aggregates for KPIs plus a
  bounded `LIMIT 50` slice for the dashboard stream.
* **Candidate list** — search/status filtering moved into SQL with
  `limit`/`offset` pagination (previously full-table scan into Python on every
  keystroke).
* **Hot-path caching** — interview configs are read-through cached (DB lookup +
  join avoided per turn).
* **HTTP compression** — `GZipMiddleware` for JSON/large responses.
* **Frontend bundle** — `optimizePackageImports` for icon/animation barrels,
  `console` stripping in production, and the WebGL effects (`ogl` shader
  background, handwriting effect, sign-in mesh) loaded via `next/dynamic` so
  they stay out of the initial bundle.
* **Fonts** — replaced `next/font/google` (build-time fetch to Google, a
  render-blocking third-party request, and cross-origin dependency) with the
  self-hosted `geist` package. Builds no longer need network access.
* **Static assets** — `/mediapipe/*` (≈45 MB of WASM) is served with
  `Cache-Control: public, max-age=31536000, immutable`.
* **Frontend API client** — single `request()` helper with `AbortController`
  timeouts (20 s default), `credentials: "include"`, typed `ApiError`, and no
  duplicate fetch/error-handling blocks.
* **Broken telemetry URL** — the proctoring hook posted to
  `/api/v1/interview/{id}/telemetry` (a route that does not exist), so **all
  proctoring events were silently dropped** with a 404. Fixed to
  `/interview/{id}/telemetry` (and candidate cookies are now sent).

### Observability & operations

* `GET /livez` — pure liveness (no dependency I/O).
* `GET /readyz` — readiness (checks the database).
* `GET /health` — version, uptime, environment, dependency checks, session stats.
* `X-Request-ID` accepted/generated/echoed and attached to every log line.
* Structured JSON logging in production, compact text logs in development.
* Access logs with method, path, and latency for every request; unhandled
  exceptions are logged with the request id.

### Migrations & CI

* Added the missing `interview_telemetry` migration — databases provisioned via
  `alembic upgrade head` previously lacked the table entirely.
* Added composite indexes: `interviews(status, created_at)` and
  `interview_telemetry(interview_id, timestamp)`.
* `backend/pyproject.toml` configures Ruff (correctness rules: `E,F,B,ASYNC`)
  and pytest; `requirements.txt` is fully pinned, with dev tooling in
  `requirements-dev.txt`.
* `.github/workflows/ci.yml`: backend lint + tests + migration check, frontend
  lint + typecheck + production build, and Docker image builds.

---

## 1b. Hosted previews / dev-server asset blocking

Next.js 16 blocks cross-origin requests to `/_next/*` in **development** unless the
requesting origin is allowlisted. Behind a preview proxy (or any tunnel/Codespaces
domain) this shows up as a page that loads but renders unstyled with no JS.

* Fixed in `frontend/next.config.mjs` via `allowedDevOrigins` (defaults cover
  `*.e2b.app`, `*.e2b.dev`, `*.vercel.app`, ngrok, Cloudflare tunnels, Gitpod and
  Codespaces). Extend with `ALLOWED_DEV_ORIGINS="host1,host2"`.
* Production builds are unaffected by this option.
* Browser requests go to the same-origin `/api/backend` proxy, so no CORS setup
  is needed. For cross-origin API deployments, set `ALLOWED_ORIGINS` or the
  optional `ALLOWED_ORIGIN_REGEX` (wildcard subdomains) instead of localhost
  regexes.

## 2. Known constraint: in-process session state

Interview sessions (`core/session.py`) and cached interview configs
(`core/interview_store.py`) live in process memory.

**Consequences**

* Run **one** uvicorn worker per instance (`--workers 1`). Multiple workers on
  the same host would each hold a disjoint set of sessions.
* Horizontal scaling requires either sticky routing keyed on the session id or a
  shared store.

**Path to multi-instance (recommended next step)**

1. Introduce a `SessionRepository` interface with in-memory and Redis
   implementations (sessions serialise cleanly to JSON via `SessionState`).
2. Select the backend with `SESSION_STORE_BACKEND=redis` + `REDIS_URL`.
3. Move rate limiting to Redis (`RATELIMIT_STORAGE_URI`) so limits are global.
4. Replace FastAPI `BackgroundTasks` for report synthesis with a durable queue
   (Celery/RQ/Arq) so a pod restart cannot lose a report.

Until then, the Docker image and compose file use one worker, and replicas
should be sticky by candidate session.

---

## 3. Deployment checklist

1. **Secrets** — set a 48-char `JWT_SECRET_KEY`
   (`python -c "import secrets; print(secrets.token_urlsafe(48))"`), provider
   keys, and Firebase credentials via your secret manager (`FIREBASE_SERVICE_ACCOUNT_JSON`
   works well with container secrets).
2. **Environment** — `ENVIRONMENT=production`, `ALLOWED_HOSTS` set to your real
   API hostname(s), `ALLOWED_ORIGINS` set to your web origin(s) (no wildcard when
   `allow_credentials=True`).
3. **Database** — use PostgreSQL; run `alembic upgrade head` as a release step and
   keep `DB_AUTO_CREATE_TABLES=false`.
4. **TLS termination** — cookies are `Secure` in production; terminate TLS in
   front of the API and set `TRUST_PROXY_HEADERS=true` only if that proxy sets
   `X-Forwarded-For` reliably.
5. **Probes** — point liveness at `/livez` and readiness at `/readyz`.
6. **Scaling** — keep `--workers 1`; scale replicas with sticky sessions (see
   section 2).
7. **Frontend** — `NEXT_PUBLIC_API_URL` points at the public API origin;
   `output: "standalone"` is enabled for the container build.
8. **Media** — the MediaPipe WASM/model files under `frontend/public/mediapipe`
   are ~45 MB. Serve them from a CDN or object store in production and keep the
   long-lived cache header.

---

## 4. Verification commands

```bash
# Backend
cd backend
../.venv/bin/ruff check .
../.venv/bin/python -m pytest tests -q          # 73 tests

# Migrations from scratch
DATABASE_URL=sqlite+aiosqlite:////tmp/check.db alembic upgrade head

# Frontend
cd frontend
npx tsc --noEmit
npx next lint
npm run build

# Containers
docker compose build
docker compose up
```

---

## 5. Deliberately deferred

* **No global exception-to-JSON middleware for unhandled 500s** — Starlette's
  default is already generic; adding a handler would hide stack traces from the
  structured logs during rollout.
* **Algorithmic JWT (`HS256`)** — symmetric signing is fine for a single
  service; move to `RS256`/JWKS if other services must verify tokens.
* **Refresh-token revocation list** — rotation is implemented and token purpose
  is enforced, but there is no server-side denylist yet (add a `jti` denylist in
  Redis when multi-instance work lands).
* **Style-wide Ruff autoformatting** — only correctness rules are enforced so
  behavioural diffs stay reviewable.
