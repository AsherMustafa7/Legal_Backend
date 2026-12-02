"""
Threshold-Triggered Single-Lock Automatic ML Re-Clustering Service.

Tracks `new_cases_since_last_cluster` in `system_state`. Whenever new unique
cases inserted across single or batch uploads reach `settings.recluster_threshold`,
a single locked background job re-runs K-Means, GMM, LDA, and DBSCAN, stamps
per-case cluster & consensus labels back onto `legal_cases`, saves new benchmarks,
and resets the counter to 0.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import SystemState
from app.services.clustering import run_comparative_clustering

PENDING_COUNTER_KEY = "new_cases_since_last_cluster"
LAST_RUN_KEY = "last_auto_cluster_at"

_CLUSTER_LOCK = threading.Lock()
_IS_RUNNING = False


def _get_or_create_state(db: Session, key: str) -> SystemState:
    row = db.get(SystemState, key)
    if row is None:
        row = SystemState(key=key, value_int=0, value_text=None)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def get_auto_cluster_status(db: Session) -> dict:
    counter = _get_or_create_state(db, PENDING_COUNTER_KEY)
    last_run = db.get(SystemState, LAST_RUN_KEY)
    threshold = max(1, int(settings.recluster_threshold))
    pending = max(0, int(counter.value_int or 0))
    return {
        "pending_new_cases": pending,
        "threshold": threshold,
        "progress_pct": round(min(100.0, (pending / threshold) * 100.0), 1),
        "is_clustering_running": _IS_RUNNING,
        "last_clustered_at": last_run.value_text if last_run else None,
        "admin_key_required": bool(settings.admin_api_key.strip()),
    }


def _execute_locked_recluster(corpus_scope: str = "combined", max_cases: int = 1000) -> bool:
    global _IS_RUNNING
    if not _CLUSTER_LOCK.acquire(blocking=False):
        return False
    _IS_RUNNING = True
    try:
        with SessionLocal() as db:
            run_comparative_clustering(
                db=db,
                corpus_scope=corpus_scope,
                algorithms=["kmeans", "gmm", "lda", "dbscan"],
                k=8,
                max_cases=max_cases,
            )
            counter = _get_or_create_state(db, PENDING_COUNTER_KEY)
            counter.value_int = 0
            counter.updated_at = datetime.now(timezone.utc)

            last_run = _get_or_create_state(db, LAST_RUN_KEY)
            last_run.value_text = datetime.now(timezone.utc).isoformat()
            last_run.updated_at = datetime.now(timezone.utc)
            db.commit()
        return True
    except Exception:
        return False
    finally:
        _IS_RUNNING = False
        _CLUSTER_LOCK.release()


def record_new_unique_cases(
    db: Session,
    newly_inserted_count: int,
    background_tasks: Optional[BackgroundTasks] = None,
    run_sync_if_no_bg: bool = False,
) -> dict:
    """
    Increment pending unique-case counter and auto-trigger locked background ML
    re-clustering once `pending >= settings.recluster_threshold`.
    """
    counter = _get_or_create_state(db, PENDING_COUNTER_KEY)
    if newly_inserted_count > 0:
        counter.value_int = int(counter.value_int or 0) + int(newly_inserted_count)
        counter.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(counter)

    threshold = max(1, int(settings.recluster_threshold))
    triggered = False

    if counter.value_int >= threshold and not _IS_RUNNING:
        triggered = True
        if background_tasks is not None:
            background_tasks.add_task(_execute_locked_recluster)
        elif run_sync_if_no_bg:
            _execute_locked_recluster()
            db.expire_all()

    status = get_auto_cluster_status(db)
    status["recluster_triggered"] = triggered
    return status
