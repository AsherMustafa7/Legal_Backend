"""API endpoints for comparative clustering benchmarks, 2D projection, live runs, and auto-clustering status."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import get_db
from app.db.models import ClusteringRun
from app.services.auto_cluster import get_auto_cluster_status
from app.services.clustering import (
    compute_2d_cluster_projection,
    run_comparative_clustering,
    serialize_clustering_run,
)

router = APIRouter(prefix="/api/clustering", tags=["Clustering Engine"])


def _require_admin_if_configured(x_admin_key: Optional[str] = Header(default=None)) -> None:
    expected = settings.admin_api_key.strip()
    if expected and x_admin_key != expected:
        raise HTTPException(
            status_code=403,
            detail="Admin API key required for manual clustering on this hosted instance.",
        )


class RunClusteringRequest(BaseModel):
    corpus_scope: str = Field(default="combined", pattern="^(supreme_court|high_court|combined)$")
    algorithms: List[str] = Field(default=["kmeans", "gmm", "lda", "dbscan"])
    k: int = Field(default=8, ge=2, le=30)
    max_cases: int = Field(default=800, ge=50, le=3000)


@router.get("/status")
def clustering_auto_status(db: Session = Depends(get_db)):
    return get_auto_cluster_status(db)


@router.get("/runs")
def list_clustering_runs(
    corpus_scope: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    q = select(ClusteringRun).order_by(ClusteringRun.id.desc())
    if corpus_scope and corpus_scope != "all":
        q = q.where(ClusteringRun.corpus_scope == corpus_scope)
    runs = db.scalars(q).all()
    return {"runs": [serialize_clustering_run(r) for r in runs]}


@router.get("/projection")
def get_cluster_projection_2d(
    corpus_scope: str = Query(default="high_court", pattern="^(supreme_court|high_court|combined)$"),
    algorithm: str = Query(default="kmeans", pattern="^(kmeans|gmm|lda|dbscan)$"),
    k: int = Query(default=8, ge=2, le=20),
    max_cases: int = Query(default=300, ge=30, le=600),
    db: Session = Depends(get_db),
):
    try:
        return compute_2d_cluster_projection(
            db=db,
            corpus_scope=corpus_scope,
            algorithm=algorithm,
            k=k,
            max_cases=max_cases,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/run", dependencies=[Depends(_require_admin_if_configured)])
def execute_clustering_experiment(payload: RunClusteringRequest, db: Session = Depends(get_db)):
    try:
        return run_comparative_clustering(
            db=db,
            corpus_scope=payload.corpus_scope,
            algorithms=payload.algorithms,
            k=payload.k,
            max_cases=payload.max_cases,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
