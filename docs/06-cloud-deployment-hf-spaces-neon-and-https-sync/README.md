# Feature 06 — Free Cloud Deployment (Hugging Face Spaces + Neon) & 100× Faster HTTPS Bulk Sync

Hey people! Grab some popcorn, because this is the **wildest engineering story** in the entire repository — covering `feature/cloud-deploy-gatekeeper-and-threshold-clustering`, `feature/cloud-https-sync`, `fix/fast-multirow-bulk-sync`, plus **SEVEN** back-to-back Hugging Face Spaces production fixes!

Someone once asked: *"Can you really deploy a full Python FastAPI + PyMuPDF + scikit-learn ML backend with **32,910** PostgreSQL rows 100% for FREE — zero credit card, zero AWS bill — and have it serve a live Vercel frontend globally?"*

YES! We did it using **Neon PostgreSQL (1 GB free, Singapore)** + **Hugging Face Spaces (Gradio 6 + ZeroGPU Free)** + **Vercel (Hobby Free)**. And below is every single file that makes it work — plus every hilarious cloud trap we ran straight into and crushed!

---

## The Zero-Cost Cloud Architecture

```text
  User's Browser
        │
        ▼  HTTPS
  Vercel (https://legal-frontend-eta.vercel.app)
  Static React 19 + Vite SPA built automatically from `Legal_Frontend/develop`
        │
        ▼  HTTPS CORS (`Access-Control-Allow-Origin: https://legal-frontend-eta.vercel.app`)
  Hugging Face Space (https://ashermustafa7-legal-backend.hf.space)
  Gradio 6 + ZeroGPU Free (`hf_app.py` -> `_HybridASGI` -> FastAPI on port 7860, `ssr_mode=False`)
        │
        ▼  TLS PostgreSQL (`postgresql+psycopg://`, `pool_pre_ping=True`)
  Neon Serverless PostgreSQL (`nyayageo-db`, AWS ap-southeast-1 Singapore, 1 GB free)
  32,910 cleaned legal_cases + 12 clustering_runs + persistent system_state counter!
```

---

## Deep File-by-File Walkthrough

### 1. `hf_app.py` — The FastAPI-Inside-Gradio-6 Bridge (Magic File!)
Why couldn't we just run `uvicorn app.main:app` directly on Hugging Face Spaces? Because Hugging Face currently locks **Docker SDK** and **CPU Basic** behind Paid/PRO tiers on new Spaces — the free tier is **Gradio SDK + ZeroGPU Free**! Here is how `hf_app.py` turns a Gradio ZeroGPU Space into a first-class FastAPI server:
1. **Explicit DB Boot:** Runs `init_db()` + balanced 300-case auto-seed explicitly on startup (because sub-mounted FastAPI apps don't always trigger Starlette's `lifespan` hook under Gradio!).
2. **`@spaces.GPU` Probe:** Declares a lightweight `@spaces.GPU`-decorated helper function so Hugging Face's ZeroGPU runtime validator passes startup cleanly.
3. **`_HybridASGI` Top-Level Dispatcher:** Wraps `uvicorn.Config.__init__` so the very first ASGI layer receiving HTTP requests inspects `scope["path"]`:
   - If the path starts with `/api`, `/docs`, `/redoc`, or `/openapi.json` → **dispatches directly to our FastAPI `app`!**
   - Otherwise → forwards to Gradio's friendly status landing page at `/`.
4. **`demo.launch(..., ssr_mode=False)`:** Disables Gradio 6's default SvelteKit Node.js SSR proxy on port `7860`, letting Uvicorn + `_HybridASGI` handle every request directly with pure JSON!

### 2. `app/routers/ingestion.py` (`POST /api/ingestion/bulk-sync`)
- Admin-only (`X-Admin-Key`) HTTPS bulk-sync endpoint accepting chunks of up to `2,500` pre-cleaned cases + `100` clustering runs per request.
- **`_sanitize_rows()`:** Enforces strict allow-listed column sets (`_CASE_SYNC_COLUMNS`, `_RUN_SYNC_COLUMNS`) and fills uniform keys + non-null defaults so SQLAlchemy generates clean uniform multi-row SQL.
- **`_bulk_insert_multirow(db, model, rows, sub_batch=500)`:**
  - Uses SQLAlchemy 2.0's `insert(model).values(rows[i : i + 500])` to compile **500 rows into ONE single SQL statement** (`INSERT INTO legal_cases (...) VALUES (...), (...), ...`) — `500 × 37 = 18,500` bind parameters (safely under PostgreSQL's `65,535` limit and SQLite's `32,766` limit)!
  - Supports `reset_cases=True`, `reset_clustering_runs=True` (on Chunk 1), and `reset_pending_counter=True` (on the final chunk).

### 3. `app/cli/sync_to_cloud.py` — One-Command Local-SQLite → Cloud HTTPS Sync
- Reads our already-cleaned local `data/legal_cases.db` (`32,910` cases + clustering runs).
- **`_filter_clean_runs()`:** Automatically drops tiny `<500`-case pytest runs while keeping our authoritative SC (`27,483`) and HC (`5,427`) research benchmarks!
- Streams chunks over standard **HTTPS port 443** with automatic exponential retry on transient 502/503/timeout hiccups, printing live progress (`Chunk 1/22 ... Chunk 22/22`) and finishing with a live `/api/health` check!

### 4. `Dockerfile`, `.dockerignore`, `requirements.txt`, `requirements-ml-optional.txt`, `pytest.ini`, `.github/workflows/ci.yml`, `DEPLOY.md`
- **`Dockerfile`:** Production Python 3.12 container binding dynamically to `${PORT:-8000}` (ready for Render, Railway, Cloud Run, Fly.io, or local `docker-compose.yml`).
- **`requirements.txt` vs `requirements-ml-optional.txt`:** Keeps cloud installs lean (`psycopg[binary]`, `fastapi`, `pymupdf`, `scikit-learn`) without multi-GB optional GPU/OCR wheels.
- **`pytest.ini`:** Sets `pythonpath = .` and `testpaths = tests` so `pytest` always resolves `app.*` cleanly.
- **`.github/workflows/ci.yml`:** Runs our full **20-test `pytest` suite** automatically on every push/PR to `develop`.
- **`tests/test_bulk_sync.py`:** Tests `403` admin guard, safe row sanitization (unknown columns ignored, existing DB untouched), and `_filter_clean_runs()`.

---

## The 7 Real Cloud Battles We Fought (and Won!)

If you ever deploy FastAPI on Hugging Face Spaces + Neon, save yourself 5 hours by reading our battle scars:

### Battle 1: `NO_APP_FILE` on First Push to Hugging Face Space
- **Symptom:** Space immediately errored with `NO_APP_FILE`.
- **Root Cause:** HF's auto-generated `README.md` YAML header already contained `app_file: app.py`, so our initial regex check skipped updating it!
- **Fix:** Replaced `app_file: app.py` directly with `app_file: hf_app.py`.

### Battle 2: `No @spaces.GPU function detected during startup`
- **Symptom:** ZeroGPU Free Space refused to boot our pure FastAPI server.
- **Root Cause:** ZeroGPU requires at least one `@spaces.GPU` decorated function AND launching through Gradio's native `demo.launch()`.
- **Fix (`fix/hf-zerogpu-decorator` + `fix/hf-zerogpu-gradio-launch`):** Added a lightweight `@spaces.GPU` probe and switched to native `demo.launch()`.

### Battle 3: Gradio 6 Hijacking `/api/health` and Returning SvelteKit HTML!
- **Symptom:** Calling `GET https://ashermustafa7-legal-backend.hf.space/api/health` returned `200 text/html` (Gradio's SvelteKit app!) instead of JSON — even after mounting FastAPI at route index 0!
- **Root Cause:** Gradio 6 runs a **Node.js SvelteKit SSR proxy** on port `7860` that intercepts requests *before* Python's Uvicorn app sees them!
- **Fix (`fix/hf-hybrid-asgi-dispatcher` + `fix/hf-disable-gradio-ssr`):** Added `_HybridASGI` wrapping `uvicorn.Config.__init__` AND passed `ssr_mode=False` to `demo.launch()`. Boom — instant `200 application/json` on every `/api/*` route and interactive `/docs`!

### Battle 4: Windows Local `SSL SYSCALL error (10054)` Talking to Neon Port `5432`
- **Symptom:** Running `import_legacy.py` from Windows straight to Neon's `-pooler` URL (`&channel_binding=require`) died with `SSL SYSCALL error: Connection reset by peer`. Plus, re-importing raw JSONLs would have required remotely re-running `reclean_db` and `--backfill-keys`!
- **Fix (`feature/cloud-https-sync`):** Built `POST /api/ingestion/bulk-sync` + `app/cli/sync_to_cloud.py` to stream our **already-cleaned** local SQLite DB straight over HTTPS port `443` via the Hugging Face Space!

### Battle 5: Cross-Ocean Latency Causing 130-Second Timeouts per Chunk!
- **Symptom:** Chunk 1 of `sync_to_cloud` timed out at `120s`!
- **Root Cause:** Hugging Face Spaces runs in **US-East** while Neon runs in **Singapore** (~230ms round-trip). SQLAlchemy's `db.execute(insert(LegalCase), rows)` ran `executemany` (1,000 separate round-trips × 230ms ≈ **230 seconds per chunk**)!
- **Fix (`fix/fast-multirow-bulk-sync`):** Switched to single-round-trip **multi-row `INSERT ... VALUES (...), (...)`** (500 rows per SQL statement). Each 1,000-row chunk dropped from **130+ seconds → ~5 seconds** — syncing all **32,910** cases cleanly!

### Battle 6: Two Sync Scripts Running at Once (`64,820` Doubled Rows!)
- **Symptom:** Watching live logs showed cloud counts climbing by `+2,000` per chunk (`64,820` total)!
- **Root Cause:** An earlier PowerShell terminal and our automated sync ran simultaneously!
- **Fix:** Verified the first process finished, then ran one solo clean pass (`reset_cases=True` on Chunk 1), ending at **exact `32,910` cases + `12` clustering runs**!

### Battle 7: `pytest` `ModuleNotFoundError: No module named 'app'`
- **Symptom:** Running `pytest` on Windows couldn't import `app.main`.
- **Fix:** Added `pytest.ini` with `pythonpath = .` — **20/20 tests** now pass cleanly locally and in GitHub Actions!

---

## Try It Yourself!

```bash
# Run all 20 backend tests (including bulk-sync, Neon URL normalization & gatekeeper)
pytest -v

# Sync a local cleaned SQLite DB to your deployed cloud backend over HTTPS
python -m app.cli.sync_to_cloud \
  --target-url https://ashermustafa7-legal-backend.hf.space \
  --admin-key "YOUR_ADMIN_API_KEY"
```
