"""Geospatial map, GeoJSON boundary, state choropleth, and case detail endpoints."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.bns_crosswalk import enrich_ipc_with_bns
from app.core.config import settings
from app.core.crime_taxonomy import GEOJSON_STATE_ALIASES, format_crime_label, get_crime_color
from app.core.state_populations import STATE_POPULATION_MILLIONS, compute_rate_per_10m
from app.db.database import get_db
from app.db.models import LegalCase

router = APIRouter(tags=["Geospatial & Cases"])


@lru_cache(maxsize=1)
def _load_canonical_geojson() -> dict:
    with open(settings.geojson_path, "r", encoding="utf-8") as f:
        geo = json.load(f)
    for feat in geo.get("features", []):
        props = feat.setdefault("properties", {})
        raw_name = props.get("ST_NM") or props.get("st_nm") or props.get("NAME_1") or ""
        canon = GEOJSON_STATE_ALIASES.get(raw_name, raw_name)
        props["canonical_state"] = canon
    return geo


def _apply_case_filters(
    stmt,
    court_level: Optional[str] = None,
    court_name: Optional[str] = None,
    crime_labels: Optional[List[str]] = None,
    state: Optional[str] = None,
    ipc_section: Optional[str] = None,
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    search: Optional[str] = None,
):
    if court_level and court_level != "all":
        stmt = stmt.where(LegalCase.court_level == court_level)
    if court_name and court_name != "all":
        stmt = stmt.where(LegalCase.court_name == court_name)
    if state and state != "all":
        stmt = stmt.where(LegalCase.state == state)
    if crime_labels:
        clean_labels = [c for c in crime_labels if c and c != "all"]
        if clean_labels:
            # Match either primary_crime_label OR presence in crime_labels_json
            conds = [LegalCase.primary_crime_label.in_(clean_labels)]
            for lbl in clean_labels:
                conds.append(LegalCase.crime_labels_json.contains(f'"{lbl}"'))
            stmt = stmt.where(or_(*conds))
    if ipc_section and ipc_section.strip():
        sec = ipc_section.strip().upper().replace("IPC", "").replace("SECTION", "").strip()
        if sec:
            stmt = stmt.where(LegalCase.ipc_sections_json.contains(f'"{sec}"'))
    if year_from is not None:
        stmt = stmt.where(LegalCase.judgment_year >= year_from)
    if year_to is not None:
        stmt = stmt.where(LegalCase.judgment_year <= year_to)
    if search and search.strip():
        q_str = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                LegalCase.case_title.ilike(q_str),
                LegalCase.district.ilike(q_str),
                LegalCase.city.ilike(q_str),
                LegalCase.court_name.ilike(q_str),
                LegalCase.summary.ilike(q_str),
            )
        )
    return stmt


@router.get("/api/map/geojson")
def get_india_geojson():
    return _load_canonical_geojson()


@router.get("/api/map/cases")
def get_map_cases(
    court_level: Optional[str] = Query(default=None),
    court_name: Optional[str] = Query(default=None),
    crime_label: Optional[List[str]] = Query(default=None),
    state: Optional[str] = Query(default=None),
    ipc_section: Optional[str] = Query(default=None),
    year_from: Optional[int] = Query(default=None),
    year_to: Optional[int] = Query(default=None),
    search: Optional[str] = Query(default=None),
    min_lat: Optional[float] = Query(default=None),
    max_lat: Optional[float] = Query(default=None),
    min_lon: Optional[float] = Query(default=None),
    max_lon: Optional[float] = Query(default=None),
    limit: int = Query(default=2500, ge=50, le=8000),
    db: Session = Depends(get_db),
):
    base_where = [LegalCase.latitude.is_not(None), LegalCase.longitude.is_not(None)]
    if min_lat is not None:
        base_where.append(LegalCase.latitude >= min_lat)
    if max_lat is not None:
        base_where.append(LegalCase.latitude <= max_lat)
    if min_lon is not None:
        base_where.append(LegalCase.longitude >= min_lon)
    if max_lon is not None:
        base_where.append(LegalCase.longitude <= max_lon)

    base_count = _apply_case_filters(
        select(func.count()).select_from(LegalCase).where(*base_where),
        court_level=court_level,
        court_name=court_name,
        crime_labels=crime_label,
        state=state,
        ipc_section=ipc_section,
        year_from=year_from,
        year_to=year_to,
        search=search,
    )
    total_matching = int(db.scalar(base_count) or 0)

    cols_stmt = _apply_case_filters(
        select(
            LegalCase.id,
            LegalCase.case_title,
            LegalCase.court_level,
            LegalCase.court_name,
            LegalCase.judgment_year,
            LegalCase.judgment_date,
            LegalCase.state,
            LegalCase.district,
            LegalCase.city,
            LegalCase.latitude,
            LegalCase.longitude,
            LegalCase.geo_precision,
            LegalCase.primary_crime_label,
            LegalCase.crime_labels_json,
            LegalCase.ipc_sections_json,
        ).where(*base_where),
        court_level=court_level,
        court_name=court_name,
        crime_labels=crime_label,
        state=state,
        ipc_section=ipc_section,
        year_from=year_from,
        year_to=year_to,
        search=search,
    )

    # Evenly sample across IDs when matching count exceeds display limit so all states & courts remain represented
    if total_matching > limit:
        stride = max(2, total_matching // limit)
        cols_stmt = cols_stmt.where((LegalCase.id % stride) == 0)

    rows = db.execute(cols_stmt.limit(limit)).all()

    selected_crime_set = set(crime_label or [])
    points = []
    for r in rows:
        all_labels = json.loads(r.crime_labels_json or "[]")
        # If user specifically filtered for a crime (e.g. "murder"), color by that crime if present
        display_slug = r.primary_crime_label
        if selected_crime_set:
            if display_slug not in selected_crime_set:
                match = next((lbl for lbl in all_labels if lbl in selected_crime_set), display_slug)
                display_slug = match

        points.append(
            {
                "id": r.id,
                "case_title": r.case_title or "Untitled Case",
                "court_level": r.court_level,
                "court_name": r.court_name,
                "judgment_year": r.judgment_year,
                "judgment_date": r.judgment_date,
                "state": r.state,
                "district": r.district,
                "city": r.city,
                "latitude": r.latitude,
                "longitude": r.longitude,
                "geo_precision": r.geo_precision,
                "primary_crime_label": display_slug,
                "primary_crime_display": format_crime_label(display_slug),
                "color": get_crime_color(display_slug),
                "crime_labels": all_labels[:6],
                "ipc_sections": json.loads(r.ipc_sections_json or "[]")[:8],
            }
        )

    return {
        "total_matching": total_matching,
        "returned": len(points),
        "points": points,
    }


@router.get("/api/map/choropleth")
def get_state_choropleth(
    court_level: Optional[str] = Query(default=None),
    court_name: Optional[str] = Query(default=None),
    crime_label: Optional[List[str]] = Query(default=None),
    ipc_section: Optional[str] = Query(default=None),
    year_from: Optional[int] = Query(default=None),
    year_to: Optional[int] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = _apply_case_filters(
        select(
            LegalCase.state,
            LegalCase.court_level,
            LegalCase.primary_crime_label,
            func.count().label("cnt"),
        ).where(LegalCase.state.is_not(None)),
        court_level=court_level,
        court_name=court_name,
        crime_labels=crime_label,
        ipc_section=ipc_section,
        year_from=year_from,
        year_to=year_to,
        search=search,
    ).group_by(LegalCase.state, LegalCase.court_level, LegalCase.primary_crime_label)

    rows = db.execute(stmt).all()

    state_totals: Counter = Counter()
    state_sc: Counter = Counter()
    state_hc: Counter = Counter()
    state_crimes: dict[str, Counter] = defaultdict(Counter)

    for st, clvl, crime, cnt in rows:
        if not st:
            continue
        state_totals[st] += cnt
        if clvl == "Supreme Court":
            state_sc[st] += cnt
        elif clvl == "High Court":
            state_hc[st] += cnt
        if crime:
            state_crimes[st][crime] += cnt

    result = []
    for st, total in state_totals.most_common():
        top5 = state_crimes[st].most_common(5)
        dom_slug, dom_cnt = top5[0] if top5 else ("unlabeled", 0)
        result.append(
            {
                "state": st,
                "total_cases": total,
                "population_millions": STATE_POPULATION_MILLIONS.get(st),
                "cases_per_10m": compute_rate_per_10m(total, st),
                "dominant_crime": dom_slug,
                "dominant_crime_display": format_crime_label(dom_slug),
                "dominant_crime_color": get_crime_color(dom_slug),
                "dominant_crime_count": dom_cnt,
                "supreme_court_count": state_sc[st],
                "high_court_count": state_hc[st],
                "top_crimes": [
                    {
                        "slug": s,
                        "label": format_crime_label(s),
                        "color": get_crime_color(s),
                        "count": c,
                    }
                    for s, c in top5
                ],
            }
        )

    return {"states": result}


@router.get("/api/map/clusters")
def get_semantic_zoom_clusters(
    level: str = Query(default="state", pattern="^(state|district)$"),
    court_level: Optional[str] = Query(default=None),
    court_name: Optional[str] = Query(default=None),
    crime_label: Optional[List[str]] = Query(default=None),
    state: Optional[str] = Query(default=None),
    ipc_section: Optional[str] = Query(default=None),
    year_from: Optional[int] = Query(default=None),
    year_to: Optional[int] = Query(default=None),
    search: Optional[str] = Query(default=None),
    min_lat: Optional[float] = Query(default=None),
    max_lat: Optional[float] = Query(default=None),
    min_lon: Optional[float] = Query(default=None),
    max_lon: Optional[float] = Query(default=None),
    db: Session = Depends(get_db),
):
    """
    Server-side SQL aggregation for Semantic Zoom bubbles (zero sampling, zero pin clutter).
      - level='state': aggregates all matching cases into 1 bubble per Indian State/UT.
      - level='district': aggregates all matching cases into 1 bubble per (State, District).
    """
    where_clauses = [LegalCase.latitude.is_not(None), LegalCase.longitude.is_not(None), LegalCase.state.is_not(None)]
    if min_lat is not None:
        where_clauses.append(LegalCase.latitude >= min_lat)
    if max_lat is not None:
        where_clauses.append(LegalCase.latitude <= max_lat)
    if min_lon is not None:
        where_clauses.append(LegalCase.longitude >= min_lon)
    if max_lon is not None:
        where_clauses.append(LegalCase.longitude <= max_lon)

    if level == "state":
        stmt = _apply_case_filters(
            select(
                LegalCase.state,
                LegalCase.primary_crime_label,
                func.count().label("cnt"),
                func.avg(LegalCase.latitude).label("avg_lat"),
                func.avg(LegalCase.longitude).label("avg_lon"),
            ).where(*where_clauses),
            court_level=court_level,
            court_name=court_name,
            crime_labels=crime_label,
            state=state,
            ipc_section=ipc_section,
            year_from=year_from,
            year_to=year_to,
            search=search,
        ).group_by(LegalCase.state, LegalCase.primary_crime_label)

        rows = db.execute(stmt).all()
        agg: dict[str, dict] = {}
        for st, crime, cnt, lat, lon in rows:
            if not st:
                continue
            entry = agg.setdefault(
                st,
                {"state": st, "district": None, "count": 0, "lat_w": 0.0, "lon_w": 0.0, "crimes": Counter()},
            )
            entry["count"] += cnt
            entry["lat_w"] += float(lat) * cnt
            entry["lon_w"] += float(lon) * cnt
            if crime:
                entry["crimes"][crime] += cnt
    else:
        stmt = _apply_case_filters(
            select(
                LegalCase.state,
                LegalCase.district,
                LegalCase.primary_crime_label,
                func.count().label("cnt"),
                func.avg(LegalCase.latitude).label("avg_lat"),
                func.avg(LegalCase.longitude).label("avg_lon"),
            ).where(*where_clauses),
            court_level=court_level,
            court_name=court_name,
            crime_labels=crime_label,
            state=state,
            ipc_section=ipc_section,
            year_from=year_from,
            year_to=year_to,
            search=search,
        ).group_by(LegalCase.state, LegalCase.district, LegalCase.primary_crime_label)

        rows = db.execute(stmt).all()
        agg = {}
        for st, dist, crime, cnt, lat, lon in rows:
            if not st:
                continue
            key = f"{st}::{dist or '(State-Level)'}"
            entry = agg.setdefault(
                key,
                {
                    "state": st,
                    "district": dist,
                    "count": 0,
                    "lat_w": 0.0,
                    "lon_w": 0.0,
                    "crimes": Counter(),
                },
            )
            entry["count"] += cnt
            entry["lat_w"] += float(lat) * cnt
            entry["lon_w"] += float(lon) * cnt
            if crime:
                entry["crimes"][crime] += cnt

    selected_crime_set = set(crime_label or [])
    clusters = []
    total_cases = 0
    for key, e in sorted(agg.items(), key=lambda kv: -kv[1]["count"]):
        cnt = e["count"]
        total_cases += cnt
        dom_slug = e["crimes"].most_common(1)[0][0] if e["crimes"] else "unlabeled"
        if len(selected_crime_set) == 1:
            dom_slug = next(iter(selected_crime_set))
        label = f"{e['district']}, {e['state']}" if e["district"] else e["state"]
        clusters.append(
            {
                "key": key,
                "level": level,
                "label": label,
                "state": e["state"],
                "district": e["district"],
                "latitude": round(e["lat_w"] / cnt, 5),
                "longitude": round(e["lon_w"] / cnt, 5),
                "count": cnt,
                "dominant_crime": dom_slug,
                "dominant_crime_display": format_crime_label(dom_slug),
                "color": get_crime_color(dom_slug),
            }
        )

    return {
        "level": level,
        "total_cases": total_cases,
        "num_clusters": len(clusters),
        "clusters": clusters,
    }


@router.get("/api/cases/{case_id}")
def get_case_detail(case_id: int, db: Session = Depends(get_db)):
    case = db.get(LegalCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found")
    ipc_secs = json.loads(case.ipc_sections_json or "[]")
    return {
        "id": case.id,
        "file_name": case.file_name,
        "source_corpus": case.source_corpus,
        "court_level": case.court_level,
        "court_name": case.court_name,
        "case_title": case.case_title,
        "petitioner": case.petitioner,
        "respondent": case.respondent,
        "judgment_date": case.judgment_date,
        "judgment_year": case.judgment_year,
        "state": case.state,
        "district": case.district,
        "city": case.city,
        "location_raw": case.location_raw,
        "location_confidence": case.location_confidence,
        "location_method": case.location_method,
        "location_context": case.location_context,
        "latitude": case.latitude,
        "longitude": case.longitude,
        "geo_precision": case.geo_precision,
        "primary_crime_label": case.primary_crime_label,
        "primary_crime_display": format_crime_label(case.primary_crime_label),
        "color": get_crime_color(case.primary_crime_label),
        "crime_labels": json.loads(case.crime_labels_json or "[]"),
        "ipc_sections": ipc_secs,
        "ipc_bns_mappings": enrich_ipc_with_bns(ipc_secs),
        "acts": json.loads(case.acts_json or "[]"),
        "keywords": json.loads(case.keywords_json or "[]"),
        "entities": json.loads(case.entities_json or "{}"),
        "extraction_tiers": json.loads(case.extraction_tiers_json or "[]"),
        "cluster_kmeans": case.cluster_kmeans,
        "cluster_gmm": case.cluster_gmm,
        "cluster_lda": case.cluster_lda,
        "cluster_dbscan": case.cluster_dbscan,
        "consensus_label": case.consensus_label,
        "summary": case.summary,
    }
