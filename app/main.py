"""FastAPI application entrypoint."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select

from app.cli.import_legacy import auto_seed_if_empty
from app.core.config import settings
from app.db.database import SessionLocal, init_db
from app.db.models import LegalCase
from app.routers import analytics, clustering, extraction, geospatial, ingestion
from app.services.extractor import is_ollama_available, is_spacy_available


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with SessionLocal() as db:
        auto_seed_if_empty(db)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Unified Indian Supreme Court & High Court legal judgment extraction, "
            "court-aware geospatial disambiguation, comparative clustering, and "
            "lawmaker crime intelligence API."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health", tags=["Health"])
    def health_check():
        with SessionLocal() as db:
            total_cases = db.scalar(select(func.count()).select_from(LegalCase)) or 0
        return {
            "status": "ok",
            "app": settings.app_name,
            "version": settings.app_version,
            "total_cases": total_cases,
            "ollama_available": is_ollama_available(),
            "spacy_available": is_spacy_available(),
        }

    app.include_router(extraction.router)
    app.include_router(clustering.router)
    app.include_router(geospatial.router)
    app.include_router(analytics.router)
    app.include_router(ingestion.router)

    return app


app = create_app()
