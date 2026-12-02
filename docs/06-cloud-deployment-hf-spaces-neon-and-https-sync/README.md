# Feature 06 — Cloud Deployment (Hugging Face Spaces + Neon PostgreSQL) & Fast HTTPS Bulk Sync

Hey people! Grab some popcorn for this one — `feature/cloud-deploy-gatekeeper-and-threshold-clustering`, `feature/cloud-https-sync`, `fix/fast-multirow-bulk-sync`, plus **seven** heroic Hugging Face Spaces fixes!

If you ever wondered *"Can you really deploy a full FastAPI + ML + 32,910-row PostgreSQL backend 100% for free in 2026 without hitting paywalls?"* — YES, you can, and this folder documents the exact architecture **and every single hilarious cloud quirk we fought along the way!**

---

## What Problem Does This Feature Solve?

1. **Zero-cost cloud hosting:** Run our Python FastAPI + scikit-learn + PyMuPDF backend live on **Hugging Face Spaces** connected to a persistent free **Neon PostgreSQL** database (1 GB free in AWS Singapore), while keeping Docker & GitHub Actions CI ready for any container host too.
2. **Firewall-proof 32,910-case cloud sync:** Upload our locally cleaned, disambiguated, `legal_key`-backfilled SQLite database (`data/legal_cases.db`) straight into Neon PostgreSQL over standard **HTTPS (port 443)** — completely bypassing ISP/Windows port-5432 PostgreSQL SSL headaches!

---

## File-by-File Breakdown

- **`hf_app.py`**
  - The clever bridge that lets our full FastAPI app run on Hugging Face Spaces' **Gradio 6 + ZeroGPU Free** tier!
  - Declares a tiny `@spaces.GPU` probe (required by ZeroGPU startup validation) and a clean Gradio status dashboard at `/` with direct links to `/docs` and `/api/health`.
  - Runs `init_db()` + balanced sample auto-seeding explicitly at startup (since Gradio's sub-mount doesn't always fire FastAPI's lifespan hook automatically).
  - Wraps Uvicorn's ASGI entrypoint via `_HybridASGI`: intercepts `/api/*`, `/docs`, `/redoc`, and `/openapi.json` at the very top of the ASGI stack and dispatches them straight to our FastAPI `app`, forwarding everything else to Gradio!
  - Launches with `demo.launch(..., ssr_mode=False)` so Gradio 6 doesn't spin up a SvelteKit Node.js SSR proxy in front of port 7860!
- **`app/routers/ingestion.py` (`POST /api/ingestion/bulk-sync`)**
  - Admin-only (`X-Admin-Key`) HTTPS bulk loader accepting up to 2,500 pre-cleaned cases + clustering runs per request.
  - Sanitizes columns against strict allow-lists and writes rows using single-round-trip **multi-row `INSERT INTO ... VALUES (...), (...)`** (500 rows per SQL statement!) so cross-region US ↔ Singapore Neon writes fly at ~5 seconds per 1,000 cases!
- **`app/cli/sync_to_cloud.py`**
  - Local CLI that reads `data/legal_cases.db`, filters out tiny `<500`-case pytest runs while preserving our authoritative SC (27,483) & HC (5,427) research benchmarks, streams all 32,910 cleaned cases in chunks over HTTPS with automatic retry logic, and verifies `GET /api/health` at the end.
- **`Dockerfile` & `.dockerignore`**
  - Production multi-layer Python 3.12 container reading `${PORT:-8000}` dynamically (works on Render, Railway, Fly.io, Cloud Run, or local `docker-compose`).
- **`requirements.txt` & `requirements-ml-optional.txt`**
  - Core lean requirements (including `psycopg[binary]` for Neon PostgreSQL v3 driver) separated from heavy optional local-only NLP/OCR packages (`spacy`, `pytesseract`) so cloud builds stay fast and small.
- **`pytest.ini` & `.github/workflows/ci.yml`**
  - `pytest.ini` sets `pythonpath = .` so `pytest` always finds `app.*` cleanly; GitHub Actions CI automatically runs our full 20-test `pytest` suite on every push/PR to `develop`.
- **`DEPLOY.md`**
  - Quick-reference deployment checklist for Neon + Hugging Face Spaces + Vercel + Docker Compose.
- **`tests/test_bulk_sync.py`**
  - Verifies `POST /api/ingestion/bulk-sync` enforces `403` without `X-Admin-Key`, inserts sanitized rows cleanly without touching unrelated DB rows, and filters test clustering runs properly.

---

## Real Issues We Hit (and How We Tackled Every Single One!)

This part alone could be a mini documentary — here are all **7 real cloud battles** we won:

### 1. Hugging Face Locked Docker SDK & CPU Basic Behind Paid Tiers
- **What went wrong:** New free Hugging Face Spaces wouldn't let us select Docker SDK or CPU Basic without upgrading to PRO.
- **How we tackled it:** Pivoted to **Gradio SDK (Free) + ZeroGPU Free**, wrapping FastAPI inside `hf_app.py`!

### 2. `NO_APP_FILE` Error on First Deploy
- **What went wrong:** HF Space's generated `README.md` YAML header already specified `app_file: app.py`, so our script skipped adding `app_file: hf_app.py`.
- **How we tackled it:** Updated the Space's `README.md` frontmatter explicitly to `app_file: hf_app.py`.

### 3. ZeroGPU Startup Crash: `No @spaces.GPU function detected`
- **What went wrong:** Hugging Face's ZeroGPU runtime refuses to boot unless it detects at least one `@spaces.GPU`-decorated function launched through Gradio's native `demo.launch()`.
- **How we tackled it:** Added a lightweight `@spaces.GPU` health probe and launched via native `demo.launch()` in `hf_app.py`.

### 4. Gradio 6 Returning SvelteKit HTML Instead of JSON for `/api/health`!
- **What went wrong:** Even after mounting FastAPI on Gradio, `GET /api/health` returned `200 text/html` (Gradio's SvelteKit frontend!) because Gradio 6 runs a **Node.js SvelteKit SSR proxy** on port `7860` and proxies Gradio routes internally!
- **How we tackled it:** Two-part knockout:
  1. Added `_HybridASGI` wrapping `uvicorn.Config.__init__` so `/api/*` and `/docs` dispatch directly to FastAPI before Gradio ever sees the request.
  2. Passed `ssr_mode=False` to `demo.launch()` so Uvicorn binds directly to port `7860` without SvelteKit hijacking API routes! Instantly got crisp `200 application/json`!

### 5. Local Windows `SSL SYSCALL error` Connecting to Neon Port `5432`
- **What went wrong:** Trying to run `import_legacy.py` from a Windows laptop straight to Neon's `-pooler` endpoint with `&channel_binding=require` hit `SSL SYSCALL error: Connection reset by peer (10054)` — AND re-importing raw JSONLs would have required re-running `reclean_db` and `backfill-keys` remotely!
- **How we tackled it:** Built `POST /api/ingestion/bulk-sync` + `app/cli/sync_to_cloud.py`, which streams our **already-cleaned** local SQLite database directly over standard **HTTPS port 443** to our Hugging Face Space (which already has a rock-solid connection to Neon!).

### 6. Cross-Ocean Latency Turning 1,000-Row Chunks Into 130-Second Timeouts!
- **What went wrong:** Our first `bulk-sync` used `db.execute(insert(LegalCase), rows)` (`executemany`). Between Hugging Face (US-East) and Neon (Singapore, ~230ms round-trip), 1,000 individual statements took **~130 seconds per chunk**, timing out the 120s HTTP client!
- **How we tackled it:** Replaced `executemany` with single-round-trip **multi-row `INSERT ... VALUES (...), (...)`** (`insert(model).values(sub_batch)` in slices of 500 rows = 18,500 params, well under PostgreSQL's 65,535 limit). Chunk time plummeted from **130s → ~5s** (over 25× faster!), syncing all **32,910 cases + 12 benchmarks** cleanly!

### 7. `pytest` `ModuleNotFoundError: No module named 'app'`
- **What went wrong:** Running `pytest` directly from the repo root didn't add `.` to `sys.path` on Windows.
- **How we tackled it:** Added `pytest.ini` with `pythonpath = .` and `testpaths = tests` — now `pytest -v` passes **20/20** cleanly locally and in GitHub Actions CI!
