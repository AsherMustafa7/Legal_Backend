"""API endpoints for live PDF and judgment text extraction with 3-layer deduplication."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.services.dedup import (
    compute_content_fingerprint,
    compute_file_hash,
    upsert_extracted_case,
)
from app.services.extractor import extract_case_from_text, extract_text_from_pdf_bytes

router = APIRouter(prefix="/api/extract", tags=["Extraction Pipeline"])


class TextExtractRequest(BaseModel):
    text: str = Field(..., min_length=20, description="Raw Indian court judgment text")
    file_name: str = Field(default="pasted_judgment.txt")
    use_ollama: bool = Field(default=True, description="Enable optional Tier-3 Ollama LLM fallback")
    save_to_db: bool = Field(default=False, description="Persist extracted case to SQLite database (with 3-layer dedup)")


@router.post("/text")
def extract_from_text_endpoint(payload: TextExtractRequest, db: Session = Depends(get_db)):
    result = extract_case_from_text(
        text=payload.text,
        file_name=payload.file_name,
        use_ollama=payload.use_ollama,
    )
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
    return result


@router.post("/pdf")
async def extract_from_pdf_endpoint(
    file: UploadFile = File(...),
    use_ollama: bool = Form(True),
    save_to_db: bool = Form(False),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a valid .pdf file.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")

    text, pdf_backend = extract_text_from_pdf_bytes(pdf_bytes)
    if not text.strip():
        raise HTTPException(
            status_code=422,
            detail="Could not extract text from PDF. If scanned, ensure Tesseract OCR is installed.",
        )

    result = extract_case_from_text(
        text=text,
        file_name=file.filename,
        use_ollama=use_ollama,
    )
    result["extraction_tiers"] = [f"pdf_{pdf_backend}"] + result["extraction_tiers"]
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
    return result
