"""
3-Layer Legal Judgment Deduplication & Upsert Service.

Layers checked in order:
  1. Exact file_hash (SHA-256 of raw PDF bytes)
  2. Normalized content_fingerprint (SHA-256 of normalized judgment text)
  3. Composite legal_key (canonical court_name + normalized case_title + judgment_date/year)

When a duplicate is detected:
  - If the incoming extraction has meaningfully better location confidence or fills missing
    metadata, the existing record is enriched in place ('enriched').
  - Otherwise insertion is skipped ('duplicate_skipped') to keep the corpus clean.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import LegalCase
from app.services.geocoder import get_geocoder


def _norm_dedup(text: Optional[str]) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", str(text)).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def compute_file_hash(raw_bytes: Optional[bytes]) -> Optional[str]:
    if not raw_bytes:
        return None
    return hashlib.sha256(raw_bytes).hexdigest()


def compute_content_fingerprint(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    normed = _norm_dedup(text)[:4000]
    if len(normed) < 40:
        return None
    return hashlib.sha256(normed.encode("utf-8")).hexdigest()


def compute_legal_key(
    court_name: Optional[str],
    case_title: Optional[str],
    judgment_date: Optional[str] = None,
    judgment_year: Optional[int] = None,
) -> Optional[str]:
    c_norm = _norm_dedup(court_name)
    t_norm = _norm_dedup(case_title)
    if not t_norm or len(t_norm) < 6:
        return None
    d_norm = _norm_dedup(judgment_date) or (str(judgment_year) if judgment_year else "")
    return f"{c_norm[:60]}|{t_norm[:140]}|{d_norm[:32]}"


def find_existing_duplicate(
    db: Session,
    file_hash: Optional[str] = None,
    content_fingerprint: Optional[str] = None,
    legal_key: Optional[str] = None,
) -> Tuple[Optional[LegalCase], Optional[str]]:
    """Return (existing_case, matched_layer) or (None, None)."""
    if file_hash:
        hit = db.scalar(select(LegalCase).where(LegalCase.file_hash == file_hash).limit(1))
        if hit:
            return hit, "file_hash"
    if content_fingerprint:
        hit = db.scalar(
            select(LegalCase).where(LegalCase.content_fingerprint == content_fingerprint).limit(1)
        )
        if hit:
            return hit, "content_fingerprint"
    if legal_key:
        hit = db.scalar(select(LegalCase).where(LegalCase.legal_key == legal_key).limit(1))
        if hit:
            return hit, "legal_key"
    return None, None


def upsert_extracted_case(
    db: Session,
    result: dict,
    *,
    file_hash: Optional[str] = None,
    content_fingerprint: Optional[str] = None,
    batch_id: Optional[int] = None,
    source_corpus: str = "uploaded",
    commit: bool = True,
) -> dict:
    """
    Insert a newly extracted case OR deduplicate/enrich against an existing DB row.
    Returns dict: {action: 'inserted'|'enriched'|'duplicate_skipped', case_id, match_layer}
    """
    geocoder = get_geocoder()
    loc = result["location"]
    legal_key = compute_legal_key(
        result.get("court_name"),
        result.get("case_title"),
        result.get("judgment_date"),
        result.get("judgment_year"),
    )

    existing, match_layer = find_existing_duplicate(
        db,
        file_hash=file_hash,
        content_fingerprint=content_fingerprint,
        legal_key=legal_key,
    )

    if existing is not None:
        improved = False
        new_conf = float(loc.get("confidence") or 0.0)
        old_conf = float(existing.location_confidence or 0.0)

        # Backfill missing hashes on legacy records so future exact re-uploads hit Layer 1/2 instantly
        if file_hash and not existing.file_hash:
            existing.file_hash = file_hash
        if content_fingerprint and not existing.content_fingerprint:
            existing.content_fingerprint = content_fingerprint
        if legal_key and not existing.legal_key:
            existing.legal_key = legal_key

        # Enrich location if new extraction is strictly stronger or fills missing coordinates/district
        if (
            loc.get("latitude") is not None
            and (
                existing.latitude is None
                or (not existing.district and loc.get("district"))
                or (new_conf > old_conf + 0.08)
            )
        ):
            lat, lon = geocoder.deterministic_jitter(
                float(loc["latitude"]),
                float(loc["longitude"]),
                f"{existing.source_corpus}:{existing.file_name}",
            )
            existing.state = loc.get("state") or existing.state
            existing.district = loc.get("district") or existing.district
            existing.city = loc.get("city") or existing.city
            existing.latitude = lat
            existing.longitude = lon
            existing.geo_precision = loc.get("geo_precision") or existing.geo_precision
            existing.location_confidence = new_conf
            existing.location_method = loc.get("method") or existing.location_method
            existing.location_context = loc.get("context") or existing.location_context
            improved = True

        # Enrich IPC / crime labels if existing was unlabeled
        if existing.primary_crime_label == "unlabeled" and result.get("primary_crime_label") != "unlabeled":
            existing.primary_crime_label = result["primary_crime_label"]
            existing.crime_labels_json = json.dumps(result.get("crime_labels") or [], ensure_ascii=False)
            improved = True

        if commit:
            db.commit()

        return {
            "action": "enriched" if improved else "duplicate_skipped",
            "case_id": existing.id,
            "match_layer": match_layer,
        }

    lat, lon = loc.get("latitude"), loc.get("longitude")
    if lat is not None and lon is not None:
        lat, lon = geocoder.deterministic_jitter(
            float(lat), float(lon), f"{source_corpus}:{result['file_name']}:{result['case_title']}"
        )

    case = LegalCase(
        file_name=result["file_name"],
        source_corpus=source_corpus,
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
        crime_labels_json=json.dumps(result.get("crime_labels") or [], ensure_ascii=False),
        ipc_sections_json=json.dumps(result.get("ipc_sections") or [], ensure_ascii=False),
        acts_json=json.dumps(result.get("acts") or [], ensure_ascii=False),
        keywords_json=json.dumps(result.get("keywords") or [], ensure_ascii=False),
        entities_json=json.dumps(result.get("entities") or {}, ensure_ascii=False),
        extraction_tiers_json=json.dumps(result.get("extraction_tiers") or []),
        file_hash=file_hash,
        content_fingerprint=content_fingerprint,
        legal_key=legal_key,
        batch_id=batch_id,
        summary=result.get("summary"),
    )
    db.add(case)
    if commit:
        db.commit()
        db.refresh(case)
    else:
        db.flush()
    return {
        "action": "inserted",
        "case_id": case.id,
        "match_layer": None,
    }


def backfill_missing_dedup_keys(db: Session, batch_size: int = 2000) -> int:
    """Populate legal_key & summary fingerprint for legacy rows so new PDF uploads catch overlap."""
    rows = db.scalars(select(LegalCase).where(LegalCase.legal_key.is_(None))).all()
    updated = 0
    for i, c in enumerate(rows, 1):
        lk = compute_legal_key(c.court_name, c.case_title, c.judgment_date, c.judgment_year)
        if lk:
            c.legal_key = lk
            updated += 1
        if i % batch_size == 0:
            db.commit()
    db.commit()
    return updated
