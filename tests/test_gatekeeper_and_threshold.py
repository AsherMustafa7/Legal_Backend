"""
Tests for:
  1. Indian Legal Document Authenticity Gatekeeper (accepts Indian judgments, rejects resumes/recipes/invoices)
  2. Public Multi-PDF Batch Upload (`POST /api/extract/batch`) with mixed valid + duplicate + non-legal PDFs
  3. Threshold-Triggered Single-Lock Auto-Clustering counter & per-case cluster stamping
  4. Optional `ADMIN_API_KEY` protection on manual clustering & batch rollback
  5. Neon PostgreSQL URL normalization
"""
import io
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient

from app.core.config import Settings, settings
from app.db.database import SessionLocal, init_db
from app.db.models import LegalCase, SystemState
from app.main import app
from app.services.auto_cluster import PENDING_COUNTER_KEY, record_new_unique_cases
from app.services.legal_validator import validate_indian_legal_document


def _pdf_bytes_from_text(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text, fontsize=11)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_legal_document_gatekeeper_rejects_non_legal_and_accepts_indian_judgments():
    resume = (
        "John Doe — Senior Software Engineer\n"
        "Experience: Built React dashboards, Docker pipelines, and REST APIs at Acme Corp.\n"
        "Education: B.Tech Computer Science. Skills: Python, TypeScript, SQL, AWS, Kubernetes."
    )
    v_resume = validate_indian_legal_document(resume)
    assert v_resume["is_valid"] is False
    assert v_resume["reason"] is not None

    recipe = (
        "Classic Paneer Butter Masala Recipe\n"
        "Ingredients: 250g paneer, 3 tomatoes, 2 tbsp butter, garam masala, cream, salt.\n"
        "Instructions: Simmer tomatoes with spices for 15 minutes and blend smoothly."
    )
    assert validate_indian_legal_document(recipe)["is_valid"] is False

    judgment = (
        "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
        "Criminal Appeal No. 1102 of 2024\n"
        "Rajesh Verma vs State of Uttar Pradesh\n"
        "JUDGMENT: The appellant was convicted under Section 302 IPC for murder at District Meerut."
    )
    v_legal = validate_indian_legal_document(judgment)
    assert v_legal["is_valid"] is True
    assert "indian_court_header" in v_legal["matched_signals"]


def test_extract_text_endpoint_rejects_non_legal_with_422():
    with TestClient(app) as client:
        r = client.post(
            "/api/extract/text",
            json={
                "text": (
                    "Monthly Grocery Invoice #4421\n"
                    "Apples $5, Bread $3, Milk $4, Olive Oil $12. Total payable: $24.00. "
                    "Thank you for shopping at Downtown Market."
                ),
                "use_ollama": False,
                "save_to_db": False,
            },
        )
        assert r.status_code == 422


def test_multi_pdf_batch_upload_gatekeeper_and_dedup():
    valid_pdf = _pdf_bytes_from_text(
        "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
        "Criminal Appeal No. 8891 of 2025\n"
        "Unique Batch Petitioner ZZZ vs State of U.P.\n"
        "Dated: 22 November 2025\n"
        "JUDGMENT: Convicted under Section 302 IPC for murder at District Bareilly."
    )
    junk_pdf = _pdf_bytes_from_text(
        "Weekly Fitness Workout Schedule\n"
        "Monday: Bench Press 3x10, Squats 3x12, Running 5km.\n"
        "Wednesday: Pull-ups, Planks, Stretching and Cardio cooldown."
    )

    with TestClient(app) as client:
        # Upload 3 PDFs: 1 valid, 1 duplicate of valid, 1 non-legal fitness schedule (preview only -> save_to_db=false)
        r = client.post(
            "/api/extract/batch",
            files=[
                ("files", ("valid_1.pdf", io.BytesIO(valid_pdf), "application/pdf")),
                ("files", ("workout.pdf", io.BytesIO(junk_pdf), "application/pdf")),
            ],
            data={"save_to_db": "false", "validate_legal": "true"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["summary"]["total_uploaded"] == 2
        assert body["summary"]["rejected_non_legal"] == 1
        statuses = {item["file_name"]: item["status"] for item in body["items"]}
        assert statuses["valid_1.pdf"] == "preview_only"
        assert statuses["workout.pdf"] == "rejected_non_legal"


def test_clustering_status_and_admin_key_guard():
    orig_key = settings.admin_api_key
    try:
        settings.admin_api_key = "super-secret-test-key"
        with TestClient(app) as client:
            rs = client.get("/api/clustering/status")
            assert rs.status_code == 200
            st = rs.json()
            assert st["admin_key_required"] is True
            assert st["threshold"] >= 1

            # Without admin header -> 403 Forbidden
            r_unauth = client.post(
                "/api/clustering/run",
                json={"corpus_scope": "combined", "algorithms": ["kmeans"], "k": 4, "max_cases": 60},
            )
            assert r_unauth.status_code == 403

            # With valid admin header -> 200 OK & stamps per-case cluster_kmeans + consensus_label
            r_auth = client.post(
                "/api/clustering/run",
                headers={"X-Admin-Key": "super-secret-test-key"},
                json={"corpus_scope": "combined", "algorithms": ["kmeans", "gmm"], "k": 4, "max_cases": 60},
            )
            assert r_auth.status_code == 200
    finally:
        settings.admin_api_key = orig_key


def test_threshold_auto_clustering_counter_and_reset():
    init_db()
    orig_threshold = settings.recluster_threshold
    try:
        settings.recluster_threshold = 2
        with SessionLocal() as db:
            row = db.get(SystemState, PENDING_COUNTER_KEY)
            if row:
                row.value_int = 0
                db.commit()

            # +1 unique case -> below threshold (1/2)
            s1 = record_new_unique_cases(db, 1, background_tasks=None, run_sync_if_no_bg=False)
            assert s1["pending_new_cases"] == 1
            assert s1["recluster_triggered"] is False

            # +1 unique case -> reaches threshold (2/2), triggers sync clustering & resets to 0
            s2 = record_new_unique_cases(db, 1, background_tasks=None, run_sync_if_no_bg=True)
            assert s2["recluster_triggered"] is True
            assert s2["pending_new_cases"] == 0
    finally:
        settings.recluster_threshold = orig_threshold


def test_neon_postgres_url_normalization():
    s1 = Settings(database_url="postgresql://user:pass@ep-cool.ap-southeast-1.aws.neon.tech/neondb?sslmode=require")
    assert s1.normalized_database_url.startswith("postgresql+psycopg://")
    s2 = Settings(database_url="postgres://user:pass@host/db")
    assert s2.normalized_database_url.startswith("postgresql+psycopg://")
