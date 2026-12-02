"""API endpoints for single & multi-PDF extraction with Legal Gatekeeper, 3-layer dedup, and threshold auto-clustering."""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import get_db
from app.db.models import IngestionBatch
from app.services.auto_cluster import get_auto_cluster_status, record_new_unique_cases
from app.services.dedup import (
    compute_content_fingerprint,
    compute_file_hash,
    upsert_extracted_case,
)
from app.services.extractor import extract_case_from_text, extract_text_from_pdf_bytes
from app.services.legal_validator import validate_indian_legal_document

router = APIRouter(prefix="/api/extract", tags=["Extraction Pipeline"])


class TextExtractRequest(BaseModel):
    text: str = Field(..., min_length=20, description="Raw Indian court judgment text")
    file_name: str = Field(default="pasted_judgment.txt")
    use_ollama: bool = Field(default=True, description="Enable optional Tier-3 Ollama LLM fallback")
    save_to_db: bool = Field(default=False, description="Persist extracted case to DB (with 3-layer dedup)")
    validate_legal: bool = Field(default=True, description="Enforce Indian legal document authenticity check")


@router.post("/text")
def extract_from_text_endpoint(
    payload: TextExtractRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    validation = validate_indian_legal_document(payload.text)
    if payload.validate_legal and not validation["is_valid"]:
        raise HTTPException(
            status_code=422,
            detail={
                "message": validation["reason"],
                "validation": validation,
            },
        )

    result = extract_case_from_text(
        text=payload.text,
        file_name=payload.file_name,
        use_ollama=payload.use_ollama,
    )
    result["legal_validation"] = validation
    result["dedup_action"] = None
    result["dedup_match_layer"] = None

    if payload.save_to_db:
        fp = compute_content_fingerprint(payload.text)
        upsert = upsert_extracted_case(
            db,
            result,
            content_fingerprint=fp,
            source_corpus="uploaded",
        )
        result["saved_case_id"] = upsert["case_id"]
        result["dedup_action"] = upsert["action"]
        result["dedup_match_layer"] = upsert["match_layer"]
        if upsert["action"] == "inserted":
            result["auto_cluster_status"] = record_new_unique_cases(
                db, 1, background_tasks=background_tasks
            )
        else:
            result["auto_cluster_status"] = get_auto_cluster_status(db)
    return result


@router.post("/pdf")
async def extract_from_pdf_endpoint(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    use_ollama: bool = Form(True),
    save_to_db: bool = Form(False),
    validate_legal: bool = Form(True),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a valid .pdf file.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    if len(pdf_bytes) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds maximum allowed size of {settings.max_pdf_size_mb} MB.",
        )

    text, pdf_backend = extract_text_from_pdf_bytes(pdf_bytes)
    if not text.strip():
        raise HTTPException(
            status_code=422,
            detail="Could not extract text from PDF. If scanned, ensure Tesseract OCR is installed.",
        )

    validation = validate_indian_legal_document(text)
    if validate_legal and not validation["is_valid"]:
        raise HTTPException(
            status_code=422,
            detail={
                "message": validation["reason"],
                "validation": validation,
            },
        )

    result = extract_case_from_text(
        text=text,
        file_name=file.filename,
        use_ollama=use_ollama,
    )
    result["extraction_tiers"] = [f"pdf_{pdf_backend}"] + result["extraction_tiers"]
    result["legal_validation"] = validation
    result["dedup_action"] = None
    result["dedup_match_layer"] = None

    if save_to_db:
        fhash = compute_file_hash(pdf_bytes)
        fp = compute_content_fingerprint(text)
        upsert = upsert_extracted_case(
            db,
            result,
            file_hash=fhash,
            content_fingerprint=fp,
            source_corpus="uploaded",
        )
        result["saved_case_id"] = upsert["case_id"]
        result["dedup_action"] = upsert["action"]
        result["dedup_match_layer"] = upsert["match_layer"]
        if upsert["action"] == "inserted":
            result["auto_cluster_status"] = record_new_unique_cases(
                db, 1, background_tasks=background_tasks
            )
        else:
            result["auto_cluster_status"] = get_auto_cluster_status(db)
    return result


@router.post("/batch")
async def extract_batch_pdfs_endpoint(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    save_to_db: bool = Form(True),
    validate_legal: bool = Form(True),
    db: Session = Depends(get_db),
):
    """
    Public multi-PDF / folder upload endpoint.
    Processes PDFs strictly in memory (zero raw PDFs retained on disk), runs the Page-1 Indian Legal
    Document Gatekeeper, applies 3-layer deduplication, and triggers background ML re-clustering
    once cumulative newly inserted unique cases cross `RECLUSTER_THRESHOLD`.
    """
    if not files:
        raise HTTPException(status_code=400, detail="Please select at least one PDF file.")
    if len(files) > settings.max_batch_upload_files:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {settings.max_batch_upload_files} PDFs allowed per upload batch.",
        )

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    batch = IngestionBatch(
        source_name=f"web_upload ({len(files)} files)",
        total_scanned=len(files),
        status="running",
    )
    if save_to_db:
        db.add(batch)
        db.commit()
        db.refresh(batch)

    inserted = 0
    enriched = 0
    skipped = 0
    rejected_non_legal = 0
    failed = 0
    items = []

    for up in files:
        fname = up.filename or "unnamed.pdf"
        if not fname.lower().endswith(".pdf"):
            failed += 1
            items.append({"file_name": fname, "status": "failed", "reason": "Not a .pdf file"})
            continue

        pdf_bytes = await up.read()
        if not pdf_bytes:
            failed += 1
            items.append({"file_name": fname, "status": "failed", "reason": "Empty file"})
            continue

        if len(pdf_bytes) > max_bytes:
            failed += 1
            items.append(
                {
                    "file_name": fname,
                    "status": "failed",
                    "reason": f"Exceeds {settings.max_pdf_size_mb} MB limit",
                }
            )
            continue

        text, pdf_backend = extract_text_from_pdf_bytes(pdf_bytes)
        if not text.strip():
            failed += 1
            items.append({"file_name": fname, "status": "failed", "reason": "No extractable text"})
            continue

        validation = validate_indian_legal_document(text)
        if validate_legal and not validation["is_valid"]:
            rejected_non_legal += 1
            items.append(
                {
                    "file_name": fname,
                    "status": "rejected_non_legal",
                    "reason": validation["reason"],
                    "validation_score": validation["score"],
                }
            )
            continue

        result = extract_case_from_text(text=text, file_name=fname, use_ollama=False)
        result["extraction_tiers"] = [f"pdf_{pdf_backend}"] + result["extraction_tiers"]

        if save_to_db:
            fhash = compute_file_hash(pdf_bytes)
            fp = compute_content_fingerprint(text)
            upsert = upsert_extracted_case(
                db,
                result,
                file_hash=fhash,
                content_fingerprint=fp,
                batch_id=batch.id,
                source_corpus="uploaded",
                commit=False,
            )
            action = upsert["action"]
            if action == "inserted":
                inserted += 1
            elif action == "enriched":
                enriched += 1
            else:
                skipped += 1
            items.append(
                {
                    "file_name": fname,
                    "status": action,
                    "case_id": upsert["case_id"],
                    "match_layer": upsert["match_layer"],
                    "court_name": result["court_name"],
                    "state": result["location"]["state"],
                    "district": result["location"]["district"],
                    "primary_crime_display": result["primary_crime_display"],
                }
            )
        else:
            items.append(
                {
                    "file_name": fname,
                    "status": "preview_only",
                    "court_name": result["court_name"],
                    "state": result["location"]["state"],
                    "district": result["location"]["district"],
                    "primary_crime_display": result["primary_crime_display"],
                }
            )

    if save_to_db:
        batch.inserted_count = inserted
        batch.enriched_count = enriched
        batch.duplicates_skipped = skipped
        batch.failed_count = failed + rejected_non_legal
        batch.status = "completed"
        db.commit()
        auto_status = record_new_unique_cases(db, inserted, background_tasks=background_tasks)
    else:
        auto_status = get_auto_cluster_status(db)

    return {
        "batch_id": batch.id if save_to_db else None,
        "summary": {
            "total_uploaded": len(files),
            "inserted": inserted,
            "enriched": enriched,
            "duplicates_skipped": skipped,
            "rejected_non_legal": rejected_non_legal,
            "failed": failed,
        },
        "auto_cluster_status": auto_status,
        "items": items,
    }
