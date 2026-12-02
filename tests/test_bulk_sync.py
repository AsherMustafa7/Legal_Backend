"""Tests for the admin-protected HTTPS bulk-sync endpoint and CLI helpers."""
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.cli.sync_to_cloud import _filter_clean_runs
from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import LegalCase
from app.main import app


def test_bulk_sync_requires_admin_key_and_inserts_sanitized_rows():
    orig_key = settings.admin_api_key
    marker_file = "__pytest_bulk_sync_sentinel__.pdf"
    try:
        settings.admin_api_key = "bulk-sync-secret"
        with TestClient(app) as client:
            # Unauthorized request -> 403
            r_unauth = client.post(
                "/api/ingestion/bulk-sync",
                json={"cases": [{"file_name": marker_file}]},
            )
            assert r_unauth.status_code == 403

            # Authorized request -> 200 & inserts row without wiping existing DB
            r_auth = client.post(
                "/api/ingestion/bulk-sync",
                headers={"X-Admin-Key": "bulk-sync-secret"},
                json={
                    "reset_cases": False,
                    "reset_clustering_runs": False,
                    "cases": [
                        {
                            "id": 9999999,
                            "file_name": marker_file,
                            "source_corpus": "legacy",
                            "court_level": "High Court",
                            "court_name": "Allahabad High Court",
                            "state": "Uttar Pradesh",
                            "district": "Lucknow",
                            "primary_crime_label": "murder",
                            "unknown_extra_col": "ignored",
                        }
                    ],
                },
            )
            assert r_auth.status_code == 200, r_auth.text
            body = r_auth.json()
            assert body["inserted_cases"] == 1
            assert body["total_cases_in_db"] >= 1
    finally:
        settings.admin_api_key = orig_key
        with SessionLocal() as db:
            db.execute(delete(LegalCase).where(LegalCase.file_name == marker_file))
            db.commit()


def test_filter_clean_runs_drops_tiny_test_runs_and_keeps_latest_benchmarks():
    sample = [
        {"corpus_scope": "supreme_court", "algorithm": "kmeans", "num_cases": 27483},
        {"corpus_scope": "high_court", "algorithm": "kmeans", "num_cases": 5427},
        {"corpus_scope": "combined", "algorithm": "kmeans", "num_cases": 60},
        {"corpus_scope": "combined", "algorithm": "kmeans", "num_cases": 1000, "notes": "old"},
        {"corpus_scope": "combined", "algorithm": "kmeans", "num_cases": 1000, "notes": "latest"},
    ]
    cleaned = _filter_clean_runs(sample, include_test_runs=False)
    assert len(cleaned) == 3
    notes_by_scope = {r["corpus_scope"]: r.get("notes") for r in cleaned}
    assert notes_by_scope["combined"] == "latest"
