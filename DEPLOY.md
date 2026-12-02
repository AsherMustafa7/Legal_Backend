# Cloud Deployment Guide (100% Free Stack: Neon + Hugging Face Spaces + Vercel)

## 1. Database — Neon PostgreSQL (Free 1 GB)
1. Open your project (`nyayageo-db`) on https://console.neon.tech/.
2. Click the green **Connect** button (top-left) and copy your `postgresql://...` connection string.
3. *(Optional)* To push your full 32,910 local cases from your PC into Neon PostgreSQL once:
   ```powershell
   cd D:\LegalProjectConsilidatedProperly\Legal_Backend
   $env:DATABASE_URL = "postgresql://YOUR_NEON_CONNECTION_STRING"
   .\.venv\Scripts\python.exe -m app.cli.import_legacy `
     --sc-jsonl "D:\legaldatadajonextract\outputs\cases.jsonl" `
     --hc-jsonl "D:\legaldatadajonextract2\outputs\cases.jsonl" `
     --sc-eval "D:\legaldatadajonextract\outputs\eval_summary.json" `
     --sc-summary "D:\legaldatadajonextract\outputs\cluster_comparison_summary.xlsx" `
     --hc-summary "D:\legaldatadajonextract2\outputs\cluster_comparison_summary.xlsx" `
     --reset --export-sample 0
   .\.venv\Scripts\python.exe -m app.cli.reclean_db
   .\.venv\Scripts\python.exe -m app.cli.ingest_pdfs --backfill-keys
   ```
   *(If you skip this step, the backend automatically seeds Neon with the 300-case balanced sample on first boot!)*

---

## 2. Backend — Hugging Face Spaces (Free Gradio SDK mounting FastAPI)
1. In your Hugging Face Space (`https://huggingface.co/spaces/AsherMustafa7/legal-backend`), open **Settings → Variables and secrets**:
   - **Secret `DATABASE_URL`**: your Neon `postgresql://...` connection string
   - **Secret `ADMIN_API_KEY`**: any strong random password (protects manual clustering & batch rollback)
   - **Variable `CORS_ORIGINS`**: `https://<your-vercel-domain>.vercel.app,http://localhost:5173`
   - **Variable `OLLAMA_ENABLED`**: `false`
   - **Variable `RECLUSTER_THRESHOLD`**: `50`
2. In the Space's `README.md` YAML header, ensure:
   ```yaml
   sdk: gradio
   app_file: hf_app.py
   ```
3. Push `Legal_Backend/develop` to your Hugging Face Space Git remote (and ensure `gradio` is included in `requirements.txt` on the Space repo, or add `gradio>=5.0.0` there).
4. Once built, verify `https://ashermustafa7-legal-backend.hf.space/api/health` returns `{"status": "ok", ...}`!

---

## 3. Frontend — Vercel (Free Hobby Tier)
1. Go to https://vercel.com/new and import `AsherMustafa7/Legal_Frontend`.
2. Under **Git Branch / Production Branch**, select **`develop`** (since `main` is README-only).
3. Add 1 Environment Variable:
   - `VITE_API_BASE_URL` = `https://ashermustafa7-legal-backend.hf.space`
4. Click **Deploy**! Copy your live `https://....vercel.app` URL and add it to `CORS_ORIGINS` in your Hugging Face Space Variables.
