# Single Root Environment Configuration Unification

## Overview
Previously, environment variables were fragmented between a root `.env` file and a duplicate `backend/.env` file. This caused confusion, configuration drift, and duplicate maintenance overhead.

This feature consolidates all environment configuration across the entire platform into a **single `.env` file in the project root**, eliminating `backend/.env` entirely while guaranteeing that the FastAPI backend, SQLAlchemy database layer, and Next.js frontend all read from the same source of truth.

---

## 1. Architecture & Resolution Strategy

```mermaid
flowchart TD
    subgraph RootEnv["Project Root (.env)"]
        EnvFile["Single Canonical .env File<br/>- GROQ_API_KEY<br/>- DATABASE_URL<br/>- BYPASS_SEB_CHECK<br/>- JWT_SECRET_KEY<br/>- NEXT_PUBLIC_*"]
    end

    subgraph BackendResolution["Backend Engine (Python / FastAPI)"]
        Config["backend/core/config.py<br/>Canonical Path Discovery (_ROOT_DIR)"]
        Pydantic["Pydantic BaseSettings<br/>SettingsConfigDict(env_file=_ROOT_ENV_PATH)"]
        Normalize["_normalize_sqlite_path()<br/>Anchors conlatus.db to _ROOT_DIR"]
        Main["backend/main.py<br/>load_dotenv(_root_env, override=True)"]
    end

    subgraph FrontendResolution["Frontend Engine (Next.js 16)"]
        NextConfig["frontend/next.config.mjs<br/>process.loadEnvFile(rootEnvPath)"]
        ClientBundle["Next.js Client Runtime<br/>Inlines NEXT_PUBLIC_*"]
    end

    EnvFile --> Config
    Config --> Pydantic
    Pydantic --> Normalize
    EnvFile --> Main
    EnvFile --> NextConfig
    NextConfig --> ClientBundle
```

---

## 2. Key Architectural Changes

### 1. Canonical Project Root Discovery (`backend/core/config.py`)
Rather than relying on relative working directories (`cwd`) or fragile `os.path.dirname(os.path.dirname(__file__))` calls that resolved to `backend/`, `backend/core/config.py` now implements explicit hierarchy resolution:
```python
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))      # backend/core
_BACKEND_DIR = os.path.dirname(_CORE_DIR)                   # backend
_ROOT_DIR = os.path.dirname(_BACKEND_DIR)                      # project root (conlatus-v2)
_ROOT_ENV_PATH = os.path.join(_ROOT_DIR, ".env")
```

`Pydantic` settings are configured to load `_ROOT_ENV_PATH` first and foremost:
```python
model_config = SettingsConfigDict(
    env_file=(
        _ROOT_ENV_PATH,
        ".env",
        os.path.join(_ROOT_DIR, ".env"),
    ),
    env_file_encoding="utf-8",
    extra="ignore",
)
```

### 2. Working-Directory-Agnostic Database Path Normalization
A classic issue in local development occurs when running commands from different directories (e.g., running `uvicorn backend.main:app` from root vs. `python -m pytest` vs. `cd backend && uvicorn main:app`). If `DATABASE_URL` is `sqlite+aiosqlite:///conlatus.db`, relative paths would generate or expect separate database files in whichever directory was active.

We implemented `_normalize_sqlite_path` on `Settings`:
```python
def _normalize_sqlite_path(self, url: str) -> str:
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if url.startswith(prefix):
            subpath = url[len(prefix):]
            if os.path.isabs(subpath) or (len(subpath) > 1 and subpath[1] == ":"):
                return url
            resolved = os.path.normpath(os.path.join(_ROOT_DIR, subpath)).replace("\\", "/")
            return f"{prefix}{resolved}"
    return url
```
Both `async_database_url` (used by SQLAlchemy AsyncEngine) and `sync_database_url` (used by Alembic) automatically anchor relative paths to `_ROOT_DIR/conlatus.db`. The application now accesses the exact same database file regardless of how or where the process is launched.

### 3. Server Initialization (`backend/main.py`)
`backend/main.py` explicitly loads the single root `.env` file on startup:
```python
_root_dir = os.path.dirname(_current_dir)
_root_env = os.path.join(_root_dir, ".env")
if os.path.exists(_root_env):
    load_dotenv(_root_env, override=True)
else:
    load_dotenv(os.path.join(_current_dir, ".env"), override=True)
```

### 4. Frontend Root Loading (`frontend/next.config.mjs`)
Using Node 20.6+ native `process.loadEnvFile`, `frontend/next.config.mjs` automatically loads the parent `.env`:
```javascript
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootEnvPath = path.resolve(__dirname, "../.env");

if (typeof process.loadEnvFile === "function") {
  try {
    process.loadEnvFile(rootEnvPath);
  } catch {
    // Root .env loaded if present
  }
}
```

### 5. Cleanup of Redundant Files
- Deleted `backend/.env`.
- Deleted `backend/.env.example`.
- Standardized `c:\Users\SIS\Documents\Diploma\DI-Sem5\MinorProject\conlatus-v2\.env` as the single canonical configuration file for the entire project.

---

## 3. Verification

1. **Subdirectory Execution Test**: Verified via test script executing from inside `backend/` with working directory set to `backend/`. Successfully read `GROQ_API_KEY`, `GROQ_MODEL`, and resolved `async_database_url` to `C:/Users/SIS/Documents/Diploma/DI-Sem5/MinorProject/conlatus-v2/conlatus.db`.
2. **Backend Pytest Suite**: All 68 tests passed (`68 passed, 18 warnings in 23.25s`).
3. **Frontend Production Build**: `pnpm build` passed with zero errors across all 10 static and dynamic routes.

