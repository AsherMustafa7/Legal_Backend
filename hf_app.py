"""
Hugging Face Spaces (Free Gradio / ZeroGPU SDK) entrypoint.

Mounts a lightweight status/docs Gradio landing page onto our full FastAPI application
so all REST endpoints (`/api/health`, `/api/map/clusters`, `/api/extract/batch`, `/docs`, etc.)
are served natively at `https://<username>-<space>.hf.space/api/...` on port 7860.
"""
import os

import gradio as gr
import uvicorn

from app.cli.import_legacy import auto_seed_if_empty
from app.db.database import SessionLocal, init_db
from app.main import app as fastapi_app

# ZeroGPU Free Spaces require at least one @spaces.GPU decorated function at startup
try:
    import spaces  # type: ignore

    @spaces.GPU
    def _zerogpu_health_probe(note: str = "ok") -> str:
        return f"NyayaGeo ZeroGPU probe: {note}"
except Exception:
    def _zerogpu_health_probe(note: str = "ok") -> str:
        return f"NyayaGeo probe: {note}"

# Ensure PostgreSQL/SQLite tables exist & auto-seed sample data on Space startup
init_db()
with SessionLocal() as _db:
    auto_seed_if_empty(_db)

with gr.Blocks(title="NyayaGeo — Indian Judicial Crime Analytics API") as landing:
    gr.Markdown(
        """
        # NyayaGeo — Legal_Backend API (Live on Hugging Face Spaces)

        This Space serves the **FastAPI** backend for the Indian Judicial Crime Analytics & Geospatial Intelligence platform.

        - **Health Check:** [`/api/health`](/api/health)
        - **Interactive Swagger API Docs:** [`/docs`](/docs)
        - **Semantic Zoom Map Clusters:** [`/api/map/clusters?level=state`](/api/map/clusters?level=state)
        - **Auto-Clustering Status:** [`/api/clustering/status`](/api/clustering/status)
        """
    )
    with gr.Accordion("API Diagnostics", open=False):
        probe_btn = gr.Button("Run Runtime Probe")
        probe_out = gr.Textbox(label="Status")
        probe_btn.click(fn=_zerogpu_health_probe, outputs=probe_out)

app = gr.mount_gradio_app(fastapi_app, landing, path="/")

if __name__ == "__main__":
    port = int(os.environ.get("PORT") or os.environ.get("GRADIO_SERVER_PORT") or 7860)
    uvicorn.run(app, host="0.0.0.0", port=port)
