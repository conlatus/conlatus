# Devlog: One .env To Rule Them All 🧙‍♂️✨

**Date:** November 2, 2026  
**Author:** Pair Programming Agent & Core Engineer  
**Mood:** Fresh pour-over coffee, clean root workspace, zero duplicated configs, 68/68 green tests! ☕🎯

---

### The "Wait, Which .env Am I Editing?!" Dilemma 🔍

Have you ever updated an API key in your root `.env` file, restarted your backend, and wondered why on earth it's still telling you your old key is active or throwing a 401?

You open your editor, look at the sidebar, and realize:
*There were two `.env` files staring right back at you.*
One in the root folder, and another sneaky one sitting inside the `backend/` directory!

Our user hit the nail on the head:
> *"I think that there are multiple ENV files in the project. There is one that needs to sit in the backend folder so backend can start and there are the ones in the root folder (root directory)... Instead of placing the ENV file in a backend directory, just place everything in a root directory, all in a single .env file."*

Challenge accepted! Today we permanently evicted duplicate config files and made the **root `.env` file the sole, undisputed single source of truth** for both backend and frontend.

---

### How We Wired It Under The Hood 🛠️

#### 1. Calculating Canonical Roots Instead of Guessing (`backend/core/config.py`)
Previously, `config.py` was trying to locate the root using relative path heuristics that accidentally treated `backend/` as the root when launched from certain directories.

We fixed this by establishing absolute directory hierarchy discovery relative to `__file__`:
```python
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))      # backend/core
_BACKEND_DIR = os.path.dirname(_CORE_DIR)                   # backend
_ROOT_DIR = os.path.dirname(_BACKEND_DIR)                      # project root (conlatus-v2)
_ROOT_ENV_PATH = os.path.join(_ROOT_DIR, ".env")
```
Now, whether Pydantic Settings is invoked from the workspace root, inside `backend/`, or inside a test harness, `_ROOT_ENV_PATH` is always the first file it reads.

#### 2. The Floating SQLite Trap & The Anchor Fix ⚓
Here was a classic gotcha:
If `DATABASE_URL=sqlite+aiosqlite:///conlatus.db` is a relative path, running `python -m uvicorn backend.main:app` from the project root opens `conlatus-v2/conlatus.db`. BUT if a developer runs `cd backend && python -m uvicorn main:app`, SQLite would innocently create a *brand new, empty* `backend/conlatus.db`!

To make this completely bulletproof, we engineered `_normalize_sqlite_path()` inside `backend/core/config.py`.
Whenever a relative SQLite path is encountered in `async_database_url` or `sync_database_url`, it automatically anchors it to `_ROOT_DIR`:
```python
resolved = os.path.normpath(os.path.join(_ROOT_DIR, subpath)).replace("\\", "/")
return f"{prefix}{resolved}"
```
Now, whether you are running from root or `cd backend`, the backend ALWAYS connects to the exact same physical database: `C:/.../conlatus-v2/conlatus.db`!

#### 3. Startup Injection in `backend/main.py`
We updated the FastAPI server initialization in `backend/main.py` to directly load `_root_dir/.env` using `python-dotenv` with `override=True`. No more searching for or creating `backend/.env`.

#### 4. Frontend Harmony with Node Native Env Loading 🌐
In `frontend/next.config.mjs`, we hooked into Node 20.6+ native `process.loadEnvFile(path.resolve(__dirname, '../.env'))`. Next.js picks up `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_BYPASS_SEB_CHECK` directly from the root `.env` without breaking a sweat!

#### 5. The Spring Cleaning 🧹
We deleted `backend/.env` and `backend/.env.example` from disk. There is now only **one `.env`** and **one `.env.example`** in the entire repository, right at the root.

---

### Verification: The Double Green Light 🚦

1. **Subdirectory Verification Test**:
   We ran a test with `os.chdir("backend")` to verify that `settings` accurately loads `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-120b`, `BYPASS_SEB_CHECK=True`, and anchors the database to `conlatus-v2/conlatus.db`. Result: **Passed instantly!**
2. **Backend Pytest**:
   All **68 backend tests passed** with flying colors!
3. **Frontend Turbopack Build**:
   All 10 routes compiled and built statically in `8.1s` with zero errors!

No more config confusion. One file, one truth, zero headache! 🚀

