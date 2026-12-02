"""Analytics facets and Lawmaker Regional Policy Insights endpoints."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.bns_crosswalk import IPC_TO_BNS
from app.core.crime_taxonomy import format_crime_label, get_crime_color
from app.core.state_populations import STATE_POPULATION_MILLIONS, compute_rate_per_10m
from app.db.database import get_db
from app.db.models import LegalCase
from app.services.extractor import is_ollama_available, is_spacy_available

router = APIRouter(prefix="/api/analytics", tags=["Analytics & Policy Insights"])


@router.get("/filters")
def get_filter_metadata(db: Session = Depends(get_db)):
    total_cases = int(db.scalar(select(func.count()).select_from(LegalCase)) or 0)
    geocoded_cases = int(
        db.scalar(select(func.count()).select_from(LegalCase).where(LegalCase.latitude.is_not(None))) or 0
    )

    court_levels = [
        {"name": name, "count": cnt}
        for name, cnt in db.execute(
            select(LegalCase.court_level, func.count())
            .group_by(LegalCase.court_level)
            .order_by(func.count().desc())
        ).all()
        if name
    ]

    top_courts = [
        {"name": name, "count": cnt}
        for name, cnt in db.execute(
            select(LegalCase.court_name, func.count())
            .where(LegalCase.court_name.is_not(None))
            .group_by(LegalCase.court_name)
            .order_by(func.count().desc())
            .limit(30)
        ).all()
    ]

    states = [
        {"name": name, "count": cnt}
        for name, cnt in db.execute(
            select(LegalCase.state, func.count())
            .where(LegalCase.state.is_not(None))
            .group_by(LegalCase.state)
            .order_by(func.count().desc())
        ).all()
    ]

    crimes = [
        {
            "slug": slug,
            "label": format_crime_label(slug),
            "color": get_crime_color(slug),
            "count": cnt,
        }
        for slug, cnt in db.execute(
            select(LegalCase.primary_crime_label, func.count())
            .group_by(LegalCase.primary_crime_label)
            .order_by(func.count().desc())
        ).all()
        if slug
    ]

    min_y, max_y = db.execute(
        select(func.min(LegalCase.judgment_year), func.max(LegalCase.judgment_year)).where(
            LegalCase.judgment_year.is_not(None)
        )
    ).one()

    return {
        "total_cases": total_cases,
        "geocoded_cases": geocoded_cases,
        "court_levels": court_levels,
        "top_courts": top_courts,
        "states": states,
        "crime_categories": crimes,
        "year_range": {"min": int(min_y or 1950), "max": int(max_y or 2025)},
        "ollama_available": is_ollama_available(),
        "spacy_available": is_spacy_available(),
    }


@router.get("/insights")
def get_regional_policy_insights(
    court_level: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = select(
        LegalCase.state,
        LegalCase.court_level,
        LegalCase.primary_crime_label,
        LegalCase.judgment_year,
        LegalCase.ipc_sections_json,
    )
    if court_level and court_level != "all":
        stmt = stmt.where(LegalCase.court_level == court_level)
    if state and state != "all":
        stmt = stmt.where(LegalCase.state == state)

    rows = db.execute(stmt).all()

    total_cases = len(rows)
    sc_cases = 0
    hc_cases = 0
    state_totals: Counter = Counter()
    state_sc: Counter = Counter()
    state_hc: Counter = Counter()
    state_crimes: dict[str, Counter] = defaultdict(Counter)
    state_ipcs: dict[str, Counter] = defaultdict(Counter)
    crime_totals: Counter = Counter()
    ipc_totals: Counter = Counter()
    year_totals: dict[int, dict[str, int]] = defaultdict(lambda: {"total": 0, "supreme_court": 0, "high_court": 0})

    for st, clvl, crime, yr, ipc_json in rows:
        if clvl == "Supreme Court":
            sc_cases += 1
        elif clvl == "High Court":
            hc_cases += 1

        if crime:
            crime_totals[crime] += 1

        if st:
            state_totals[st] += 1
            if clvl == "Supreme Court":
                state_sc[st] += 1
            elif clvl == "High Court":
                state_hc[st] += 1
            if crime:
                state_crimes[st][crime] += 1

        if yr and 1950 <= yr <= 2026:
            year_totals[yr]["total"] += 1
            if clvl == "Supreme Court":
                year_totals[yr]["supreme_court"] += 1
            elif clvl == "High Court":
                year_totals[yr]["high_court"] += 1

        if ipc_json and ipc_json != "[]":
            try:
                secs = json.loads(ipc_json)
            except Exception:
                secs = []
            for sec in secs[:10]:
                ipc_totals[sec] += 1
                if st:
                    state_ipcs[st][sec] += 1

    top_states = []
    policy_recs = []
    for st, tot in state_totals.most_common(15):
        top5 = state_crimes[st].most_common(5)
        dom_slug, dom_cnt = top5[0] if top5 else ("unlabeled", 0)
        dom_disp = format_crime_label(dom_slug)
        top_states.append(
            {
                "state": st,
                "total_cases": tot,
                "population_millions": STATE_POPULATION_MILLIONS.get(st),
                "cases_per_10m": compute_rate_per_10m(tot, st),
                "dominant_crime": dom_slug,
                "dominant_crime_display": dom_disp,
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
        if tot >= 5 and len(policy_recs) < 8:
            share = round(100.0 * dom_cnt / max(1, tot), 1)
            top_ipcs = [f"IPC §{sec}" for sec, _ in state_ipcs[st].most_common(3)]
            ipc_note = f" (frequently citing {', '.join(top_ipcs)})" if top_ipcs else ""
            policy_recs.append(
                {
                    "state": st,
                    "dominant_crime": dom_slug,
                    "dominant_crime_display": dom_disp,
                    "share_pct": share,
                    "case_count": dom_cnt,
                    "top_ipc": top_ipcs,
                    "insight": (
                        f"{dom_disp} accounts for {share}% ({dom_cnt:,} of {tot:,}) of resolved judicial filings in {st}{ipc_note}. "
                        f"Prioritize targeted enforcement, fast-track benches, and statutory review for this category."
                    ),
                }
            )

    top_crimes = [
        {
            "slug": slug,
            "label": format_crime_label(slug),
            "color": get_crime_color(slug),
            "count": cnt,
        }
        for slug, cnt in crime_totals.most_common(15)
    ]

    top_ipc_sections = [
        {
            "section": f"IPC §{sec}",
            "ipc": sec,
            "bns": f"BNS §{IPC_TO_BNS[sec]['bns']}" if sec in IPC_TO_BNS else None,
            "offence": IPC_TO_BNS[sec]["offence"] if sec in IPC_TO_BNS else None,
            "count": cnt,
        }
        for sec, cnt in ipc_totals.most_common(15)
    ]

    yearly_trend = [
        {"year": yr, **vals}
        for yr, vals in sorted(year_totals.items())
        if yr >= 1980
    ]

    return {
        "total_cases": total_cases,
        "supreme_court_cases": sc_cases,
        "high_court_cases": hc_cases,
        "states_covered": len(state_totals),
        "top_states": top_states,
        "top_crimes": top_crimes,
        "top_ipc_sections": top_ipc_sections,
        "yearly_trend": yearly_trend,
        "policy_recommendations": policy_recs,
    }
