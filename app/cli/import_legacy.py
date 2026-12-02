"""
CLI importer & auto-seeder for Legal_Backend.

- Imports and re-cleans the legacy Supreme Court (27,483) and High Court (5,427) JSONL corpora
  into SQLite with canonical states, hierarchical coordinates, cleaned IPC sections, cleaned Acts,
  parsed years, and primary crime categories.
- Imports precomputed clustering benchmark evaluations (eval_summary.json + cluster_comparison_summary.xlsx).
- Generates a balanced ~300-case `data/sample_cases.jsonl` committed to Git so fresh clones work
  immediately without needing the 70MB+ local corpora.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable, List, Optional

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import SessionLocal, init_db
from app.db.models import ClusteringRun, LegalCase
from app.services.cleaners import (
    clean_acts,
    clean_court_name,
    clean_ipc_sections,
    clean_party_or_title,
    parse_year,
    pick_primary_crime_label,
)
from app.services.geocoder import get_geocoder


def _transform_legacy_record(raw: dict, source_corpus: str) -> dict:
    geocoder = get_geocoder()

    file_name = str(raw.get("file_name") or "unknown.pdf")
    court_level, court_name = clean_court_name(raw.get("court_name"), source_corpus=source_corpus)

    petitioner = clean_party_or_title(raw.get("petitioner"))
    respondent = clean_party_or_title(raw.get("respondent"))
    case_title = clean_party_or_title(raw.get("case_title"), max_len=380)
    if not case_title and petitioner and respondent:
        case_title = f"{petitioner} vs {respondent}"
    if not case_title:
        # Derive clean title from IndianKanoon filename
        stem = Path(file_name).stem.replace("_", " ")
        case_title = clean_party_or_title(stem, max_len=380) or file_name

    dates_obj = raw.get("dates") or {}
    jdate = dates_obj.get("judgment_date") if isinstance(dates_obj, dict) else raw.get("judgment_date")
    jyear = parse_year(jdate, fallback_text=file_name)

    loc = raw.get("location") or {}
    if not isinstance(loc, dict):
        loc = {"raw": str(loc)}

    resolved = geocoder.resolve(
        state=loc.get("state"),
        district=loc.get("district"),
        city=loc.get("city"),
        raw=loc.get("raw"),
    )

    lat = resolved["latitude"]
    lon = resolved["longitude"]
    if lat is not None and lon is not None:
        lat, lon = geocoder.deterministic_jitter(lat, lon, f"{source_corpus}:{file_name}")

    crime_labels = raw.get("crime_labels") or []
    if not isinstance(crime_labels, list):
        crime_labels = [str(crime_labels)]
    primary_label = pick_primary_crime_label(crime_labels)

    ipc_sections = clean_ipc_sections(raw.get("ipc_sections") or [])
    acts = clean_acts(raw.get("acts") or [])
    keywords = [str(k) for k in (raw.get("keywords") or []) if k][:20]
    entities = raw.get("entities") if isinstance(raw.get("entities"), dict) else {}
    # Trim oversized entity lists for clean DB footprint
    clean_entities = {
        "persons": (entities.get("persons") or [])[:15],
        "gpes": (entities.get("gpes") or [])[:15],
    }

    score_bd = loc.get("score_breakdown") or {}
    loc_method = loc.get("note") or (score_bd.get("method") if isinstance(score_bd, dict) else None) or "regex_gazetteer"

    return {
        "file_name": file_name,
        "source_corpus": source_corpus,
        "court_level": court_level,
        "court_name": court_name,
        "case_title": case_title,
        "petitioner": petitioner,
        "respondent": respondent,
        "judgment_date": str(jdate)[:64] if jdate else None,
        "judgment_year": jyear,
        "state": resolved["state"],
        "district": resolved["district"],
        "city": resolved["city"],
        "location_raw": str(loc.get("raw"))[:180] if loc.get("raw") else None,
        "location_confidence": float(loc.get("confidence") or 0.0),
        "location_method": str(loc_method)[:80],
        "location_context": str(loc.get("match_context") or "")[:400] or None,
        "latitude": lat,
        "longitude": lon,
        "geo_precision": resolved["geo_precision"],
        "primary_crime_label": primary_label,
        "crime_labels_json": json.dumps(crime_labels, ensure_ascii=False),
        "ipc_sections_json": json.dumps(ipc_sections, ensure_ascii=False),
        "acts_json": json.dumps(acts, ensure_ascii=False),
        "keywords_json": json.dumps(keywords, ensure_ascii=False),
        "entities_json": json.dumps(clean_entities, ensure_ascii=False),
        "extraction_tiers_json": json.dumps(["regex_gazetteer", "spacy_ner"]),
        "summary": str(raw.get("summary") or "")[:1200] or None,
    }


def _iter_jsonl(path: Path) -> Iterable[dict]:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def import_jsonl_corpus(
    db: Session,
    jsonl_path: Path,
    source_corpus: str,
    batch_size: int = 1000,
) -> int:
    count = 0
    batch: List[LegalCase] = []
    for raw in _iter_jsonl(jsonl_path):
        rec = _transform_legacy_record(raw, source_corpus=source_corpus)
        batch.append(LegalCase(**rec))
        count += 1
        if len(batch) >= batch_size:
            db.bulk_save_objects(batch)
            db.commit()
            batch.clear()
    if batch:
        db.bulk_save_objects(batch)
        db.commit()
    return count


def import_precomputed_clustering_runs(
    db: Session,
    sc_eval_json: Optional[Path] = None,
    sc_summary_xlsx: Optional[Path] = None,
    hc_summary_xlsx: Optional[Path] = None,
) -> int:
    """Persist precomputed research benchmark metrics from the legacy SC and HC experiments."""
    added = 0
    eval_data = {}
    if sc_eval_json and sc_eval_json.exists():
        eval_data = json.loads(sc_eval_json.read_text(encoding="utf-8"))

    pairwise_sc = eval_data.get("pairwise") or {}

    def _load_xlsx_runs(xlsx_path: Optional[Path], corpus_scope: str, n_cases_default: int):
        nonlocal added
        if not xlsx_path or not xlsx_path.exists():
            return
        df = pd.read_excel(xlsx_path)
        for _, row in df.iterrows():
            algo_raw = str(row.get("Algorithm", "")).replace("output_", "").strip().lower()
            if not algo_raw:
                continue
            eval_entry = eval_data.get(algo_raw, {}) if corpus_scope == "supreme_court" else {}
            sil = row.get("Silhouette")
            ch = row.get("Calinski-Harabasz")
            db_idx = row.get("Davies-Bouldin")
            cov = row.get("Label_Coverage(%)")
            run = ClusteringRun(
                corpus_scope=corpus_scope,
                algorithm=algo_raw,
                num_cases=int(eval_entry.get("n_cases") or n_cases_default),
                num_clusters=int(row.get("Num_Clusters") or 0),
                silhouette_score=float(sil) if pd.notna(sil) else None,
                calinski_harabasz=float(ch) if pd.notna(ch) else None,
                davies_bouldin=float(db_idx) if pd.notna(db_idx) else None,
                label_coverage_pct=float(cov) if pd.notna(cov) else None,
                label_distribution_json=json.dumps(eval_entry.get("labels_counts") or {}),
                pairwise_metrics_json=json.dumps(pairwise_sc if corpus_scope == "supreme_court" else {}),
                notes=f"Precomputed research benchmark ({corpus_scope})",
            )
            db.add(run)
            added += 1
        db.commit()

    _load_xlsx_runs(sc_summary_xlsx, "supreme_court", 27483)
    _load_xlsx_runs(hc_summary_xlsx, "high_court", 5427)
    return added


def seed_default_benchmark_runs(db: Session) -> None:
    """Seed canonical SC/HC benchmark rows if clustering_runs is empty (for fresh clones)."""
    existing = db.scalar(select(func.count()).select_from(ClusteringRun))
    if existing and existing > 0:
        return

    pairwise_sc = {
        "kmeans↔lda": {"ari": 0.2576, "nmi": 0.4023},
        "kmeans↔dbscan": {"ari": 0.0, "nmi": 0.0003},
        "kmeans↔gmm": {"ari": 0.368, "nmi": 0.5536},
        "lda↔dbscan": {"ari": 0.0, "nmi": 0.0001},
        "lda↔gmm": {"ari": 0.4663, "nmi": 0.471},
        "dbscan↔gmm": {"ari": 0.0001, "nmi": 0.0003},
    }

    defaults = [
        # Supreme Court corpus (27,483 cases)
        ClusteringRun(
            corpus_scope="supreme_court",
            algorithm="kmeans",
            num_cases=27483,
            num_clusters=30,
            silhouette_score=0.0473,
            calinski_harabasz=123.99,
            davies_bouldin=5.38,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({
                "property_disputes_and_title_suits": 12635,
                "environmental_offences": 8031,
                "murder": 4230,
                "tax_evasion_and_gst_fraud": 1322,
                "cheque_bounce_ni_act": 534,
                "electoral_offences": 391,
                "smuggling_and_customs_offences": 340,
            }),
            pairwise_metrics_json=json.dumps(pairwise_sc),
            notes="Best overall silhouette and category granularity on Supreme Court corpus",
        ),
        ClusteringRun(
            corpus_scope="supreme_court",
            algorithm="gmm",
            num_cases=27483,
            num_clusters=10,
            silhouette_score=0.0226,
            calinski_harabasz=199.38,
            davies_bouldin=6.69,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({
                "property_disputes_and_title_suits": 19782,
                "murder": 3325,
                "environmental_offences": 1778,
                "tax_evasion_and_gst_fraud": 1566,
                "cheque_bounce_ni_act": 1032,
            }),
            pairwise_metrics_json=json.dumps(pairwise_sc),
            notes="Strong probabilistic soft clusters; moderate ARI agreement with K-Means (0.37) and LDA (0.47)",
        ),
        ClusteringRun(
            corpus_scope="supreme_court",
            algorithm="lda",
            num_cases=27483,
            num_clusters=7,
            silhouette_score=0.0187,
            calinski_harabasz=203.53,
            davies_bouldin=8.16,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({
                "property_disputes_and_title_suits": 17965,
                "environmental_offences": 5729,
                "murder": 3789,
            }),
            pairwise_metrics_json=json.dumps(pairwise_sc),
            notes="Coarse 3-theme topical separation; high Calinski-Harabasz but broader overlap",
        ),
        ClusteringRun(
            corpus_scope="supreme_court",
            algorithm="dbscan",
            num_cases=27483,
            num_clusters=2,
            silhouette_score=0.0124,
            calinski_harabasz=1.42,
            davies_bouldin=3.51,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({
                "property_disputes_and_title_suits": 27475,
                "outlier": 8,
            }),
            pairwise_metrics_json=json.dumps(pairwise_sc),
            notes="Collapses high-dimensional legal TF-IDF space into one giant dense core + 8 outliers",
        ),
        # High Court corpus (5,427 cases)
        ClusteringRun(
            corpus_scope="high_court",
            algorithm="kmeans",
            num_cases=5427,
            num_clusters=25,
            silhouette_score=0.2605,
            calinski_harabasz=30.36,
            davies_bouldin=2.82,
            label_coverage_pct=97.31,
            label_distribution_json=json.dumps({}),
            pairwise_metrics_json=json.dumps({}),
            notes="Highest silhouette (0.2605) on High Court judgments — sharper regional/statutory separation",
        ),
        ClusteringRun(
            corpus_scope="high_court",
            algorithm="gmm",
            num_cases=5427,
            num_clusters=10,
            silhouette_score=0.1825,
            calinski_harabasz=41.67,
            davies_bouldin=2.43,
            label_coverage_pct=97.31,
            label_distribution_json=json.dumps({}),
            pairwise_metrics_json=json.dumps({}),
            notes="Strongest Calinski-Harabasz (41.67) and balanced Davies-Bouldin (2.43) on High Courts",
        ),
        ClusteringRun(
            corpus_scope="high_court",
            algorithm="lda",
            num_cases=5427,
            num_clusters=7,
            silhouette_score=0.1335,
            calinski_harabasz=38.32,
            davies_bouldin=4.68,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({}),
            pairwise_metrics_json=json.dumps({}),
            notes="100% seed label coverage across 7 High Court legal topics",
        ),
        ClusteringRun(
            corpus_scope="high_court",
            algorithm="dbscan",
            num_cases=5427,
            num_clusters=3,
            silhouette_score=0.0801,
            calinski_harabasz=38.21,
            davies_bouldin=1.04,
            label_coverage_pct=100.0,
            label_distribution_json=json.dumps({}),
            pairwise_metrics_json=json.dumps({}),
            notes="Low Davies-Bouldin (1.04) but only 3 coarse density clusters",
        ),
    ]
    db.add_all(defaults)
    db.commit()


def export_balanced_sample(db: Session, output_path: Path, target_total: int = 300) -> int:
    """Export a balanced SC + HC multi-state, multi-crime sample JSONL for Git."""
    cases = db.scalars(
        select(LegalCase).where(LegalCase.latitude.is_not(None), LegalCase.state.is_not(None))
    ).all()

    by_bucket: dict[tuple[str, str], list[LegalCase]] = defaultdict(list)
    for c in cases:
        by_bucket[(c.court_level, c.primary_crime_label)].append(c)

    selected: list[LegalCase] = []
    seen_ids = set()

    # Round-robin across (court_level, crime_label) buckets, preferring diverse states
    state_counts = defaultdict(int)
    bucket_keys = sorted(by_bucket.keys())
    for k in bucket_keys:
        by_bucket[k].sort(key=lambda x: (state_counts[x.state or ""], -(x.location_confidence or 0.0)))

    idx = 0
    while len(selected) < target_total and bucket_keys:
        progressed = False
        for k in list(bucket_keys):
            items = by_bucket[k]
            # Pick item from least represented state in this bucket
            picked = None
            for item in items:
                if item.id not in seen_ids:
                    if picked is None or state_counts[item.state or ""] < state_counts[picked.state or ""]:
                        picked = item
            if picked is not None:
                selected.append(picked)
                seen_ids.add(picked.id)
                state_counts[picked.state or ""] += 1
                items.remove(picked)
                progressed = True
                if len(selected) >= target_total:
                    break
            else:
                bucket_keys.remove(k)
        if not progressed:
            break
        idx += 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        for c in selected:
            row = {
                "file_name": c.file_name,
                "source_corpus": c.source_corpus,
                "court_level": c.court_level,
                "court_name": c.court_name,
                "case_title": c.case_title,
                "petitioner": c.petitioner,
                "respondent": c.respondent,
                "judgment_date": c.judgment_date,
                "judgment_year": c.judgment_year,
                "state": c.state,
                "district": c.district,
                "city": c.city,
                "location_raw": c.location_raw,
                "location_confidence": c.location_confidence,
                "location_method": c.location_method,
                "location_context": c.location_context,
                "latitude": c.latitude,
                "longitude": c.longitude,
                "geo_precision": c.geo_precision,
                "primary_crime_label": c.primary_crime_label,
                "crime_labels": json.loads(c.crime_labels_json),
                "ipc_sections": json.loads(c.ipc_sections_json),
                "acts": json.loads(c.acts_json),
                "keywords": json.loads(c.keywords_json),
                "entities": json.loads(c.entities_json),
                "extraction_tiers": json.loads(c.extraction_tiers_json),
                "summary": c.summary,
            }
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(selected)


def auto_seed_if_empty(db: Session) -> int:
    """Seed from bundled data/sample_cases.jsonl if DB has 0 cases."""
    seed_default_benchmark_runs(db)
    existing = db.scalar(select(func.count()).select_from(LegalCase))
    if existing and existing > 0:
        return 0
    if not settings.auto_seed_sample or not settings.sample_cases_path.exists():
        return 0

    batch = []
    for row in _iter_jsonl(settings.sample_cases_path):
        batch.append(
            LegalCase(
                file_name=row.get("file_name", "sample.pdf"),
                source_corpus=row.get("source_corpus", "sample"),
                court_level=row.get("court_level", "High Court"),
                court_name=row.get("court_name"),
                case_title=row.get("case_title"),
                petitioner=row.get("petitioner"),
                respondent=row.get("respondent"),
                judgment_date=row.get("judgment_date"),
                judgment_year=row.get("judgment_year"),
                state=row.get("state"),
                district=row.get("district"),
                city=row.get("city"),
                location_raw=row.get("location_raw"),
                location_confidence=float(row.get("location_confidence") or 0.0),
                location_method=row.get("location_method"),
                location_context=row.get("location_context"),
                latitude=row.get("latitude"),
                longitude=row.get("longitude"),
                geo_precision=row.get("geo_precision", "none"),
                primary_crime_label=row.get("primary_crime_label", "unlabeled"),
                crime_labels_json=json.dumps(row.get("crime_labels") or [], ensure_ascii=False),
                ipc_sections_json=json.dumps(row.get("ipc_sections") or [], ensure_ascii=False),
                acts_json=json.dumps(row.get("acts") or [], ensure_ascii=False),
                keywords_json=json.dumps(row.get("keywords") or [], ensure_ascii=False),
                entities_json=json.dumps(row.get("entities") or {}, ensure_ascii=False),
                extraction_tiers_json=json.dumps(row.get("extraction_tiers") or ["regex_gazetteer"]),
                summary=row.get("summary"),
            )
        )
    if batch:
        db.bulk_save_objects(batch)
        db.commit()
    return len(batch)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import legacy SC/HC JSONL corpora into Legal_Backend SQLite.")
    parser.add_argument("--sc-jsonl", type=Path, default=None, help="Path to Supreme Court cases.jsonl")
    parser.add_argument("--hc-jsonl", type=Path, default=None, help="Path to High Court cases.jsonl")
    parser.add_argument("--sc-eval", type=Path, default=None, help="Path to SC eval_summary.json")
    parser.add_argument("--sc-summary", type=Path, default=None, help="Path to SC cluster_comparison_summary.xlsx")
    parser.add_argument("--hc-summary", type=Path, default=None, help="Path to HC cluster_comparison_summary.xlsx")
    parser.add_argument("--reset", action="store_true", help="Clear existing cases and runs before import")
    parser.add_argument("--export-sample", type=int, default=300, help="Export N balanced sample cases to data/sample_cases.jsonl")
    args = parser.parse_args()

    init_db()
    with SessionLocal() as db:
        if args.reset:
            db.query(LegalCase).delete()
            db.query(ClusteringRun).delete()
            db.commit()

        total_imported = 0
        if args.sc_jsonl and args.sc_jsonl.exists():
            n = import_jsonl_corpus(db, args.sc_jsonl, source_corpus="supreme_court")
            print(f"Imported {n:,} Supreme Court cases from {args.sc_jsonl}")
            total_imported += n

        if args.hc_jsonl and args.hc_jsonl.exists():
            n = import_jsonl_corpus(db, args.hc_jsonl, source_corpus="high_court")
            print(f"Imported {n:,} High Court cases from {args.hc_jsonl}")
            total_imported += n

        runs_added = import_precomputed_clustering_runs(
            db,
            sc_eval_json=args.sc_eval,
            sc_summary_xlsx=args.sc_summary,
            hc_summary_xlsx=args.hc_summary,
        )
        if runs_added == 0:
            seed_default_benchmark_runs(db)
        else:
            print(f"Imported {runs_added} precomputed clustering benchmark runs")

        if args.export_sample > 0 and total_imported > 0:
            ns = export_balanced_sample(db, settings.sample_cases_path, target_total=args.export_sample)
            print(f"Exported {ns} balanced sample cases to {settings.sample_cases_path}")

        print(f"Done. Total cases imported: {total_imported:,}")


if __name__ == "__main__":
    main()
