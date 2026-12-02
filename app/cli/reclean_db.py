"""
Fast in-place database re-cleaner:
  1. Deduplicates High Court names into canonical names (e.g. 'High Court of Allahabad' -> 'Allahabad High Court').
  2. Fixes legacy mislocated High Court cases (from the old character-iteration bug) by strictly
     scanning ONLY that High Court's territorial jurisdiction states (zero slow global fuzzy scan).
  3. Re-exports the clean 300-case balanced data/sample_cases.jsonl.
"""
from __future__ import annotations

import re

from sqlalchemy import select

from app.cli.import_legacy import export_balanced_sample
from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import LegalCase
from app.services.cleaners import clean_court_name
from app.services.extractor import _norm, resolve_court_jurisdiction
from app.services.geocoder import get_geocoder


def _fast_scan_allowed_states(text_n: str, allowed_states: list[str], places: dict) -> tuple[str, str | None, str | None]:
    """Scan only the High Court's territorial state(s) for a district or city mention."""
    for st in allowed_states:
        st_info = places.get(st)
        if not isinstance(st_info, dict):
            continue
        districts = st_info.get("districts") or {}
        if isinstance(districts, dict):
            for dname, dinfo in districts.items():
                dn = _norm(dname)
                if dn and re.search(r"\b" + re.escape(dn) + r"\b", text_n):
                    city = None
                    mcs = (dinfo.get("major_cities") or {}) if isinstance(dinfo, dict) else {}
                    for cname in mcs.keys():
                        cn = _norm(cname)
                        if cn and re.search(r"\b" + re.escape(cn) + r"\b", text_n):
                            city = cname
                            break
                    return st, dname, city
        cities = st_info.get("major_cities") or {}
        if isinstance(cities, dict):
            for cname in cities.keys():
                cn = _norm(cname)
                if cn and re.search(r"\b" + re.escape(cn) + r"\b", text_n):
                    return st, None, cname
    return allowed_states[0], None, None


def reclean_database() -> dict:
    geocoder = get_geocoder()
    places = geocoder.places
    courts_normalized = 0
    locations_fixed = 0
    total = 0

    with SessionLocal() as db:
        cases = db.scalars(select(LegalCase)).all()
        total = len(cases)

        for c in cases:
            new_level, new_court = clean_court_name(c.court_name, source_corpus=c.source_corpus)
            if new_court != c.court_name or new_level != c.court_level:
                c.court_level = new_level
                c.court_name = new_court
                courts_normalized += 1

            # Strictly verify High Court territorial jurisdiction
            if c.court_level == "High Court" and c.court_name:
                allowed_states = resolve_court_jurisdiction(c.court_name, "High Court", c.court_name)
                if allowed_states and c.state not in allowed_states:
                    probe_n = _norm(f"{c.case_title or ''} {c.location_context or ''} {c.summary or ''}")
                    st, dist, city = _fast_scan_allowed_states(probe_n, allowed_states, places)
                    resolved = geocoder.resolve(state=st, district=dist, city=city)
                    lat, lon = resolved["latitude"], resolved["longitude"]
                    if lat is not None and lon is not None:
                        lat, lon = geocoder.deterministic_jitter(lat, lon, f"{c.source_corpus}:{c.file_name}")
                    c.state = resolved["state"]
                    c.district = resolved["district"]
                    c.city = resolved["city"]
                    c.latitude = lat
                    c.longitude = lon
                    c.geo_precision = resolved["geo_precision"]
                    c.location_confidence = 0.85 if (dist or city) else 0.72
                    c.location_method = "recleaned_hc_jurisdiction_strict"
                    locations_fixed += 1

        db.commit()
        ns = export_balanced_sample(db, settings.sample_cases_path, target_total=300)

    return {
        "total_cases": total,
        "courts_normalized": courts_normalized,
        "hc_locations_fixed": locations_fixed,
        "sample_exported": ns,
    }


if __name__ == "__main__":
    stats = reclean_database()
    print("Reclean complete:", stats)
