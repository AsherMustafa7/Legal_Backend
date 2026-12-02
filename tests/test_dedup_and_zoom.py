"""
Tests for:
  1. 3-Layer Deduplication (file_hash -> content_fingerprint -> legal_key) + smart enrichment
  2. Batch PDF Ingestion idempotency (run twice -> 0 duplicates) & Batch Rollback
  3. Semantic Zoom SQL Clusters (state & district levels) & Viewport Bounding-Box Loading
"""
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.cli.ingest_pdfs import ingest_pdf_folder, rollback_ingestion_batch
from app.db.database import Base
from app.db.models import LegalCase
from app.main import app
from app.services.dedup import (
    compute_content_fingerprint,
    compute_file_hash,
    upsert_extracted_case,
)
from app.services.extractor import extract_case_from_text


def _make_temp_session(tmp_path: Path):
    db_path = tmp_path / "test_dedup.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", future=True)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False)()


def _create_sample_pdf(path: Path, text: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()


def test_three_layer_deduplication_and_enrichment(tmp_path: Path):
    db = _make_temp_session(tmp_path)
    try:
        judgment_text = (
            "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
            "Criminal Appeal No. 701 of 2024\n"
            "Vikram Singh vs State of U.P.\n"
            "Dated: 15 April 2024\n"
            "JUDGMENT: Accused convicted under Section 302 IPC for murder committed at District Varanasi."
        )
        extracted = extract_case_from_text(judgment_text, file_name="case_a.pdf", use_ollama=False)
        raw_bytes = b"%PDF-1.4 fake bytes for layer 1 test"
        fhash = compute_file_hash(raw_bytes)
        fp = compute_content_fingerprint(judgment_text)

        # 1st insert -> inserted
        r1 = upsert_extracted_case(db, extracted, file_hash=fhash, content_fingerprint=fp)
        assert r1["action"] == "inserted"
        first_id = r1["case_id"]

        # Layer 1: exact same PDF bytes -> duplicate_skipped via file_hash
        r2 = upsert_extracted_case(db, extracted, file_hash=fhash, content_fingerprint=fp)
        assert r2["action"] == "duplicate_skipped"
        assert r2["match_layer"] == "file_hash"
        assert r2["case_id"] == first_id

        # Layer 2: different file_hash & filename, same normalized text -> duplicate_skipped via content_fingerprint
        extracted_renamed = dict(extracted, file_name="totally_different_name.pdf")
        r3 = upsert_extracted_case(
            db,
            extracted_renamed,
            file_hash=compute_file_hash(b"different pdf container bytes"),
            content_fingerprint=fp,
        )
        assert r3["action"] == "duplicate_skipped"
        assert r3["match_layer"] == "content_fingerprint"
        assert r3["case_id"] == first_id

        # Layer 3: different text/OCR noise & different file_hash, same court + title + date -> legal_key match
        ocr_noisy_text = (
            "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
            "Vikram Singh vs State of U.P.\n"
            "Dated: 15 April 2024\n"
            "JUDGMENT: Re-scanned copy with extra OCR header noise discussing Section 302 IPC at Varanasi."
        )
        extracted_noisy = extract_case_from_text(ocr_noisy_text, file_name="ocr_copy.pdf", use_ollama=False)
        r4 = upsert_extracted_case(
            db,
            extracted_noisy,
            file_hash=compute_file_hash(b"third pdf bytes"),
            content_fingerprint=compute_content_fingerprint(ocr_noisy_text),
        )
        assert r4["action"] == "duplicate_skipped"
        assert r4["match_layer"] == "legal_key"
        assert r4["case_id"] == first_id

        # Confirm strictly 1 row in DB despite 4 ingestion attempts!
        assert db.scalar(select(func.count()).select_from(LegalCase)) == 1

        # Test smart enrichment: lower confidence on existing row, then re-ingest higher-confidence copy
        existing_row = db.get(LegalCase, first_id)
        existing_row.district = None
        existing_row.location_confidence = 0.40
        db.commit()

        r5 = upsert_extracted_case(db, extracted, file_hash=fhash, content_fingerprint=fp)
        assert r5["action"] == "enriched"
        assert r5["case_id"] == first_id
        db.refresh(existing_row)
        assert existing_row.district == "Varanasi"
    finally:
        db.close()


def test_batch_pdf_ingestion_idempotency_and_rollback(tmp_path: Path):
    db = _make_temp_session(tmp_path)
    pdf_dir = tmp_path / "sample_pdfs"
    pdf_dir.mkdir()

    try:
        _create_sample_pdf(
            pdf_dir / "hc_case_1.pdf",
            "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
            "Anil Kumar vs State of U.P.\nDated: 05 January 2025\n"
            "JUDGMENT: Convicted under Section 302 IPC for murder in District Agra.",
        )
        _create_sample_pdf(
            pdf_dir / "hc_case_2.pdf",
            "IN THE HIGH COURT OF JUDICATURE AT PATNA\n"
            "Sunil Yadav vs State of Bihar\nDated: 11 February 2025\n"
            "JUDGMENT: Convicted under Section 420 IPC for cheating and fraud in District Gaya.",
        )
        # Duplicate content under a different filename inside the SAME folder!
        _create_sample_pdf(
            pdf_dir / "hc_case_1_copy.pdf",
            "IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD\n"
            "Anil Kumar vs State of U.P.\nDated: 05 January 2025\n"
            "JUDGMENT: Convicted under Section 302 IPC for murder in District Agra.",
        )

        # First batch run: 3 PDFs scanned -> 2 inserted, 1 duplicate skipped automatically!
        b1 = ingest_pdf_folder(db, pdf_dir, workers=1)
        assert b1["total_scanned"] == 3
        assert b1["inserted_count"] == 2
        assert b1["duplicates_skipped"] == 1
        assert b1["failed_count"] == 0
        assert db.scalar(select(func.count()).select_from(LegalCase)) == 2

        # Second batch run on the EXACT same folder: 0 inserted, all 3 skipped!
        b2 = ingest_pdf_folder(db, pdf_dir, workers=1)
        assert b2["inserted_count"] == 0
        assert b2["duplicates_skipped"] == 3
        assert db.scalar(select(func.count()).select_from(LegalCase)) == 2

        # Rollback batch 1 -> cleanly deletes the 2 inserted cases!
        rb = rollback_ingestion_batch(db, b1["id"])
        assert rb["deleted_cases"] == 2
        assert rb["status"] == "rolled_back"
        assert db.scalar(select(func.count()).select_from(LegalCase)) == 0
    finally:
        db.close()


def test_semantic_zoom_clusters_and_viewport_bounding_box_api():
    with TestClient(app) as client:
        # 1. State-level semantic zoom clusters
        rs = client.get("/api/map/clusters", params={"level": "state"})
        assert rs.status_code == 200
        sdata = rs.json()
        assert sdata["level"] == "state"
        assert sdata["num_clusters"] >= 10
        assert sdata["total_cases"] > 100
        assert sum(c["count"] for c in sdata["clusters"]) == sdata["total_cases"]

        # 2. District-level semantic zoom clusters inside Uttar Pradesh
        rd = client.get("/api/map/clusters", params={"level": "district", "state": "Uttar Pradesh"})
        assert rd.status_code == 200
        ddata = rd.json()
        assert ddata["level"] == "district"
        assert ddata["num_clusters"] >= 5
        assert all(c["state"] == "Uttar Pradesh" for c in ddata["clusters"])

        # 3. Viewport bounding-box filtering on /api/map/cases (roughly Uttar Pradesh box)
        min_lat, max_lat, min_lon, max_lon = 24.0, 29.5, 77.0, 84.0
        rv = client.get(
            "/api/map/cases",
            params={
                "min_lat": min_lat,
                "max_lat": max_lat,
                "min_lon": min_lon,
                "max_lon": max_lon,
                "limit": 200,
            },
        )
        assert rv.status_code == 200
        vdata = rv.json()
        assert vdata["returned"] > 0
        for pt in vdata["points"]:
            assert min_lat <= pt["latitude"] <= max_lat
            assert min_lon <= pt["longitude"] <= max_lon

        # 4. Ingestion batches audit endpoint
        rb = client.get("/api/ingestion/batches")
        assert rb.status_code == 200
        assert "batches" in rb.json()
