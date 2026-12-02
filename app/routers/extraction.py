"""API endpoints for live PDF and judgment text extraction."""
from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import LegalCase
from app.services.extractor import extract_case_from_text, extract_text_from_pdf_bytes
from app.services.geocoder import get_geocoder

router = APIRouter(prefix="/api/extract", tags=["Extraction Pipeline"])


class TextExtractRequest(BaseModel):
    text: str = Field(..., min_length=20, description="Raw Indian court judgment text")
    file_name: str = Field(default="pasted_judgment.txt")
    use_ollama: bool = Field(default=True, description="Enable optional Tier-3 Ollama LLM fallback")
    save_to_db: bool = Field(default=False, description="Persist extracted case to SQLite database")


def _persist_extracted_case(db: Session, result: dict) -> int:
    geocoder = get_geocoder()
    loc = result["location"]
    lat, lon = loc.get("latitude"), loc.get("longitude")
    if lat is not None and lon is not None:
        lat, lon = geocoder.deterministic_jitter(lat, lon, f"uploaded:{result['file_name']}:{result['case_title']}")

    case = LegalCase(
        file_name=result["file_name"],
        source_corpus="uploaded",
        court_level=result["court_level"],
        court_name=result["court_name"],
        case_title=result["case_title"],
        petitioner=result["petitioner"],
        respondent=result["respondent"],
        judgment_date=result["judgment_date"],
        judgment_year=result["judgment_year"],
        state=loc.get("state"),
        district=loc.get("district"),
        city=loc.get("city"),
        location_raw=loc.get("raw"),
        location_confidence=float(loc.get("confidence") or 0.0),
        location_method=loc.get("method"),
        location_context=loc.get("context"),
        latitude=lat,
        longitude=lon,
        geo_precision=loc.get("geo_precision") or "none",
        primary_crime_label=result["primary_crime_label"],
        crime_labels_json=json.dumps(result["crime_labels"], ensure_ascii=False),
        ipc_sections_json=json.dumps(result["ipc_sections"], ensure_ascii=False),
        acts_json=json.dumps(result["acts"], ensure_ascii=False),
        keywords_json=json.dumps(result["keywords"], ensure_ascii=False),
        entities_json=json.dumps(result["entities"], ensure_ascii=False),
        extraction_tiers_json=json.dumps(result["extraction_tiers"]),
        summary=result["summary"],
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case.id


@router.post("/text")
def extract_from_text_endpoint(payload: TextExtractRequest, db: Session = Depends(get_db)):
    result = extract_case_from_text(
        text=payload.text,
        file_name=payload.file_name,
        use_ollama=payload.use_ollama,
    )
    if payload.save_to_db:
        result["saved_case_id"] = _persist_extracted_case(db, result)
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

    if save_to_db:
        result["saved_case_id"] = _persist_extracted_case(db, result)
    return result
