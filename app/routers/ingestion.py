"""API endpoints for inspecting, rolling back, and admin-syncing legal case datasets."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.cli.ingest_pdfs import _serialize_batch, rollback_ingestion_batch
from app.core.config import settings
from app.db.database import get_db
from app.db.models import ClusteringRun, IngestionBatch, LegalCase, SystemState
from app.services.auto_cluster import PENDING_COUNTER_KEY

router = APIRouter(prefix="/api/ingestion", tags=["Batch Ingestion & Deduplication"])

_CASE_SYNC_COLUMNS = {
    "file_name",
    "source_corpus",
    "court_level",
    "court_name",
    "case_title",
    "petitioner",
    "respondent",
    "judgment_date",
    "judgment_year",
    "state",
    "district",
    "city",
    "location_raw",
    "location_confidence",
    "location_method",
    "location_context",
    "latitude",
    "longitude",
    "geo_precision",
    "primary_crime_label",
    "crime_labels_json",
    "ipc_sections_json",
    "acts_json",
    "keywords_json",
    "entities_json",
    "extraction_tiers_json",
    "cluster_kmeans",
    "cluster_gmm",
    "cluster_lda",
    "cluster_dbscan",
    "consensus_label",
    "file_hash",
    "content_fingerprint",
    "legal_key",
    "batch_id",
    "summary",
}

_CASE_NON_NULL_DEFAULTS: dict[str, Any] = {
    "file_name": "synced_case.pdf",
    "source_corpus": "legacy",
    "court_level": "High Court",
    "location_confidence": 0.0,
    "geo_precision": "none",
    "primary_crime_label": "unlabeled",
    "crime_labels_json": "[]",
    "ipc_sections_json": "[]",
    "acts_json": "[]",
    "keywords_json": "[]",
    "entities_json": "{}",
    "extraction_tiers_json": "[]",
}

_RUN_SYNC_COLUMNS = {
    "corpus_scope",
    "algorithm",
    "num_cases",
    "num_clusters",
    "silhouette_score",
    "calinski_harabasz",
    "davies_bouldin",
    "label_coverage_pct",
    "label_distribution_json",
    "pairwise_metrics_json",
    "top_terms_json",
    "notes",
}

_RUN_NON_NULL_DEFAULTS: dict[str, Any] = {
    "corpus_scope": "combined",
    "algorithm": "kmeans",
    "num_cases": 0,
    "num_clusters": 0,
    "label_distribution_json": "{}",
    "pairwise_metrics_json": "{}",
    "top_terms_json": "{}",
}


class BulkSyncRequest(BaseModel):
    reset_cases: bool = False
    reset_clustering_runs: bool = False
    reset_pending_counter: bool = False
    cases: list[dict[str, Any]] = Field(default_factory=list, max_length=2500)
    clustering_runs: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


def _require_admin_if_configured(x_admin_key: Optional[str] = Header(default=None)) -> None:
    expected = settings.admin_api_key.strip()
    if expected and x_admin_key != expected:
        raise HTTPException(status_code=403, detail="Admin API key required for this operation.")


def _sanitize_rows(
    rows: list[dict[str, Any]],
    allowed_cols: set[str],
    non_null_defaults: dict[str, Any],
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    ordered_cols = sorted(allowed_cols)
    cleaned: list[dict[str, Any]] = []
    for raw in rows:
        item = {k: raw.get(k) for k in ordered_cols}
        for col, default_val in non_null_defaults.items():
            if item.get(col) is None:
                item[col] = default_val
        item["created_at"] = now
        cleaned.append(item)
    return cleaned


def _bulk_insert_multirow(db: Session, model: Any, rows: list[dict[str, Any]], sub_batch: int = 500) -> int:
    """Execute single-roundtrip multi-row INSERT ... VALUES (...), (...) statements."""
    if not rows:
        return 0
    for i in range(0, len(rows), sub_batch):
        db.execute(insert(model).values(rows[i : i + sub_batch]))
    return len(rows)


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


@router.post("/bulk-sync", dependencies=[Depends(_require_admin_if_configured)])
def bulk_sync_dataset(payload: BulkSyncRequest, db: Session = Depends(get_db)):
    """
    Admin-only HTTPS bulk loader for syncing pre-cleaned local SQLite corpora
    to a cloud database (e.g., Neon PostgreSQL via Hugging Face Spaces) when
    direct TCP port 5432 is blocked or undesirable.
    """
    if payload.reset_cases:
        db.execute(delete(LegalCase))
    if payload.reset_clustering_runs:
        db.execute(delete(ClusteringRun))

    inserted_cases = 0
    if payload.cases:
        rows = _sanitize_rows(payload.cases, _CASE_SYNC_COLUMNS, _CASE_NON_NULL_DEFAULTS)
        inserted_cases = _bulk_insert_multirow(db, LegalCase, rows, sub_batch=500)

    inserted_runs = 0
    if payload.clustering_runs:
        runs = _sanitize_rows(payload.clustering_runs, _RUN_SYNC_COLUMNS, _RUN_NON_NULL_DEFAULTS)
        inserted_runs = _bulk_insert_multirow(db, ClusteringRun, runs, sub_batch=100)

    if payload.reset_pending_counter:
        row = db.get(SystemState, PENDING_COUNTER_KEY)
        if row is None:
            db.add(SystemState(key=PENDING_COUNTER_KEY, value_int=0, value_text="synced"))
        else:
            row.value_int = 0
            row.value_text = "synced"
            row.updated_at = datetime.now(timezone.utc)

    db.commit()
    total_cases = int(db.scalar(select(func.count()).select_from(LegalCase)) or 0)
    total_runs = int(db.scalar(select(func.count()).select_from(ClusteringRun)) or 0)
    return {
        "inserted_cases": inserted_cases,
        "inserted_runs": inserted_runs,
        "total_cases_in_db": total_cases,
        "total_runs_in_db": total_runs,
    }
