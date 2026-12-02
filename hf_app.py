"""
Hugging Face Spaces (Free Gradio SDK) entrypoint.

Mounts a lightweight status/docs Gradio landing page onto our full FastAPI application
so all REST endpoints (`/api/health`, `/api/map/clusters`, `/api/extract/batch`, `/docs`, etc.)
are served natively at `https://<username>-<space>.hf.space/api/...` on port 7860.
"""
import os
import gradio as gr
import uvicorn

from app.main import app as fastapi_app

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

app = gr.mount_gradio_app(fastapi_app, landing, path="/")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 7860)))
