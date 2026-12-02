"""
Hugging Face Spaces (Free Gradio / ZeroGPU SDK) entrypoint.

Launches via Gradio's native `demo.launch()` so ZeroGPU registers `@spaces.GPU` cleanly,
while intercepting `uvicorn.Config` with a lightweight ASGI router so all `/api/*`, `/docs`,
and `/openapi.json` traffic goes directly to our FastAPI app (with full CORSMiddleware)
and `/` goes to the Gradio status page.
"""
import os

import gradio as gr
import uvicorn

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


class _HybridASGI:
    """Routes `/api/*` and Swagger `/docs` directly to FastAPI; everything else to Gradio."""

    def __init__(self, api_app, gradio_app):
        self.api_app = api_app
        self.gradio_app = gradio_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path = scope.get("path", "")
            if path.startswith("/api") or path in ("/docs", "/openapi.json", "/redoc"):
                await self.api_app(scope, receive, send)
                return
        await self.gradio_app(scope, receive, send)


# Wrap uvicorn.Config so Gradio's native launch() serves our _HybridASGI dispatcher
_orig_uvicorn_config_init = uvicorn.Config.__init__


def _patched_uvicorn_config_init(self, app, *args, **kwargs):
    if not isinstance(app, _HybridASGI):
        app = _HybridASGI(fastapi_app, app)
    return _orig_uvicorn_config_init(self, app, *args, **kwargs)


uvicorn.Config.__init__ = _patched_uvicorn_config_init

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
        - **Interactive Swagger Docs:** [`/docs`](/docs)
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
    # ssr_mode=False disables Gradio 6's SvelteKit Node proxy so uvicorn serves port 7860 directly
    demo.launch(server_name="0.0.0.0", server_port=port, ssr_mode=False)
