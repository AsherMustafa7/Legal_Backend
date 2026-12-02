"""API endpoints for inspecting and rolling back PDF ingestion batches."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cli.ingest_pdfs import _serialize_batch, rollback_ingestion_batch
from app.core.config import settings
from app.db.database import get_db
from app.db.models import IngestionBatch

router = APIRouter(prefix="/api/ingestion", tags=["Batch Ingestion & Deduplication"])


def _require_admin_if_configured(x_admin_key: Optional[str] = Header(default=None)) -> None:
    expected = settings.admin_api_key.strip()
    if expected and x_admin_key != expected:
        raise HTTPException(status_code=403, detail="Admin API key required for batch rollback.")


@router.get("/batches")
def list_ingestion_batches(db: Session = Depends(get_db)):
    batches = db.scalars(select(IngestionBatch).order_by(IngestionBatch.id.desc()).limit(50)).all()
    return {"batches": [_serialize_batch(b) for b in batches]}


@router.delete("/batches/{batch_id}", dependencies=[Depends(_require_admin_if_configured)])
def delete_ingestion_batch(batch_id: int, db: Session = Depends(get_db)):
    try:
        return rollback_ingestion_batch(db, batch_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
