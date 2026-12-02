"""
Fast, idempotent, 3-layer-deduplicated Batch PDF Ingestion & Rollback CLI.

Usage:
  python -m app.cli.ingest_pdfs --folder "D:/Legal_Data_PDF/Allahabad High Court" --limit 100
  python -m app.cli.ingest_pdfs --rollback 1
  python -m app.cli.ingest_pdfs --backfill-keys
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.database import SessionLocal, init_db
from app.db.models import IngestionBatch, LegalCase
from app.services.dedup import (
    backfill_missing_dedup_keys,
    compute_content_fingerprint,
    compute_file_hash,
    upsert_extracted_case,
)
from app.services.extractor import extract_case_from_text, extract_text_from_pdf_bytes


def _parse_single_pdf_worker(pdf_path_str: str) -> dict:
    """Pure worker function safe for multiprocessing."""
    p = Path(pdf_path_str)
    try:
        raw_bytes = p.read_bytes()
        if not raw_bytes:
            return {"ok": False, "file_name": p.name, "error": "empty_file"}
        file_hash = compute_file_hash(raw_bytes)
        text, backend = extract_text_from_pdf_bytes(raw_bytes)
        if not text.strip():
            return {"ok": False, "file_name": p.name, "error": "no_text_extracted"}
        content_fp = compute_content_fingerprint(text)
        result = extract_case_from_text(text=text, file_name=p.name, use_ollama=False)
        result["extraction_tiers"] = [f"pdf_{backend}"] + result["extraction_tiers"]
        return {
            "ok": True,
            "file_name": p.name,
            "file_hash": file_hash,
            "content_fingerprint": content_fp,
            "result": result,
        }
    except Exception as exc:
        return {"ok": False, "file_name": p.name, "error": str(exc)}


def ingest_pdf_folder(
    db: Session,
    folder: Path,
    *,
    limit: Optional[int] = None,
    workers: int = 1,
    source_corpus: str = "batch_pdf",
) -> dict:
    """Ingest PDFs from a folder with 3-layer deduplication and full batch audit tracking."""
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"PDF folder not found: {folder}")

    pdf_paths = sorted(folder.glob("*.pdf"))
    if limit is not None and limit > 0:
        pdf_paths = pdf_paths[:limit]

    batch = IngestionBatch(
        source_name=str(folder),
        total_scanned=len(pdf_paths),
        status="running",
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)

    if not pdf_paths:
        batch.status = "completed"
        db.commit()
        return _serialize_batch(batch)

    path_strs = [str(p) for p in pdf_paths]
    if workers > 1 and len(path_strs) >= 4:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            parsed_items = list(pool.map(_parse_single_pdf_worker, path_strs))
    else:
        parsed_items = [_parse_single_pdf_worker(ps) for ps in path_strs]

    inserted = 0
    enriched = 0
    skipped = 0
    failed = 0

    for item in parsed_items:
        if not item.get("ok"):
            failed += 1
            continue
        outcome = upsert_extracted_case(
            db,
            item["result"],
            file_hash=item["file_hash"],
            content_fingerprint=item["content_fingerprint"],
            batch_id=batch.id,
            source_corpus=source_corpus,
            commit=False,
        )
        action = outcome["action"]
        if action == "inserted":
            inserted += 1
        elif action == "enriched":
            enriched += 1
        else:
            skipped += 1

    batch.inserted_count = inserted
    batch.enriched_count = enriched
    batch.duplicates_skipped = skipped
    batch.failed_count = failed
    batch.status = "completed"
    db.commit()
    db.refresh(batch)
    return _serialize_batch(batch)


def rollback_ingestion_batch(db: Session, batch_id: int) -> dict:
    """Delete all newly inserted cases belonging to batch_id and mark batch rolled_back."""
    batch = db.get(IngestionBatch, batch_id)
    if not batch:
        raise ValueError(f"Ingestion batch #{batch_id} not found")

    res = db.execute(delete(LegalCase).where(LegalCase.batch_id == batch_id))
    deleted_rows = int(res.rowcount or 0)
    batch.status = "rolled_back"
    db.commit()
    db.refresh(batch)
    return {
        "batch_id": batch.id,
        "deleted_cases": deleted_rows,
        "status": batch.status,
    }


def _serialize_batch(b: IngestionBatch) -> dict:
    return {
        "id": b.id,
        "source_name": b.source_name,
        "total_scanned": b.total_scanned,
        "inserted_count": b.inserted_count,
        "enriched_count": b.enriched_count,
        "duplicates_skipped": b.duplicates_skipped,
        "failed_count": b.failed_count,
        "status": b.status,
        "created_at": b.created_at.isoformat() if b.created_at else "",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Idempotent 3-layer-deduplicated PDF batch ingestor.")
    parser.add_argument("--folder", type=Path, default=None, help="Directory of .pdf judgments to ingest")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on PDFs to process")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes (default 4)")
    parser.add_argument("--rollback", type=int, default=None, help="Roll back all cases from a given batch_id")
    parser.add_argument("--backfill-keys", action="store_true", help="Backfill legal_key on legacy DB rows")
    args = parser.parse_args()

    init_db()
    with SessionLocal() as db:
        if args.backfill_keys:
            n = backfill_missing_dedup_keys(db)
            print(f"Backfilled legal_key on {n:,} existing cases.")
            return
        if args.rollback is not None:
            out = rollback_ingestion_batch(db, args.rollback)
            print("Rollback complete:", out)
            return
        if args.folder:
            out = ingest_pdf_folder(db, args.folder, limit=args.limit, workers=args.workers)
            print("Batch ingestion complete:", out)
            return
        parser.print_help()


if __name__ == "__main__":
    main()
