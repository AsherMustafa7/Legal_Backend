"""
Hugging Face Spaces (Free Gradio / ZeroGPU SDK) entrypoint.

Launches via Gradio's native `demo.launch()` so ZeroGPU registers `@spaces.GPU` cleanly,
then mounts our full FastAPI application (including CORSMiddleware and all `/api/*` routes)
at `/api` via a lightweight ASGI prefix-restoring wrapper.
"""
import os
import time

import gradio as gr
from starlette.routing import Mount

from app.cli.import_legacy import auto_seed_if_empty
from app.db.database import SessionLocal, init_db
from app.main import app as fastapi_app

try:
    import spaces  # type: ignore

    @spaces.GPU
    def _zerogpu_health_probe(note: str = "ok") -> str:
        return f"NyayaGeo ZeroGPU probe: {note}"
except Exception:
    def _zerogpu_health_probe(note: str = "ok") -> str:
        return f"NyayaGeo probe: {note}"


class _PrefixRestoreASGI:
    """Restores `/api` onto ASGI scope['path'] when mounted on Gradio's Starlette app at `/api`."""

    def __init__(self, asgi_app, prefix: str = "/api"):
        self.asgi_app = asgi_app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            scope = dict(scope)
            scope["path"] = self.prefix + scope.get("path", "")
            scope["root_path"] = ""
        await self.asgi_app(scope, receive, send)


# Ensure Neon PostgreSQL / SQLite tables exist & auto-seed sample data on Space startup
init_db()
with SessionLocal() as _db:
    auto_seed_if_empty(_db)

with gr.Blocks(title="NyayaGeo — Indian Judicial Crime Analytics API") as demo:
    gr.Markdown(
        """
        # NyayaGeo — Legal_Backend API (Live on Hugging Face Spaces)

        This Space serves the **FastAPI** backend for the Indian Judicial Crime Analytics & Geospatial Intelligence platform.

        - **Health Check:** [`/api/health`](/api/health)
        - **Semantic Zoom Map Clusters:** [`/api/map/clusters?level=state`](/api/map/clusters?level=state)
        - **Auto-Clustering Status:** [`/api/clustering/status`](/api/clustering/status)
        """
    )
    with gr.Accordion("API Diagnostics", open=False):
        probe_btn = gr.Button("Run Runtime Probe")
        probe_out = gr.Textbox(label="Status")
        probe_btn.click(fn=_zerogpu_health_probe, outputs=probe_out)

if __name__ == "__main__":
    port = int(os.environ.get("PORT") or os.environ.get("GRADIO_SERVER_PORT") or 7860)
    launched_app, _, _ = demo.launch(
        server_name="0.0.0.0",
        server_port=port,
        prevent_thread_lock=True,
    )
    target_app = (
        launched_app
        or getattr(demo, "app", None)
        or (getattr(getattr(demo, "server", None), "config", None) and demo.server.config.app)
    )
    if target_app is not None and hasattr(target_app, "router"):
        target_app.router.routes.insert(0, Mount("/api", app=_PrefixRestoreASGI(fastapi_app, "/api")))
        print(f"[NyayaGeo] Mounted FastAPI /api onto Gradio app ({len(target_app.router.routes)} routes)")
    else:
        print(f"[NyayaGeo] WARNING: Could not locate Gradio FastAPI app object: {type(target_app)}")
    while True:
        time.sleep(3600)
