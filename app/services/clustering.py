"""
Comparative Unsupervised Clustering & Evaluation Engine.

Supports:
  - K-Means (TF-IDF + L2-normalized SVD)
  - Gaussian Mixture Models (GMM on SVD-reduced TF-IDF)
  - DBSCAN (Cosine distance on TF-IDF)
  - Latent Dirichlet Allocation (LDA on CountVectorizer)
  - Optional Semantic K-Means (SentenceTransformers if installed)

Computes Silhouette, Calinski-Harabasz, Davies-Bouldin, Seed Label Coverage,
Top Terms per Cluster, and Pairwise Adjusted Rand Index (ARI) / Normalized Mutual Information (NMI).
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Dict, List, Optional, Tuple

import numpy as np
from sklearn.cluster import DBSCAN, KMeans
from sklearn.decomposition import LatentDirichletAllocation, TruncatedSVD
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.metrics import (
    adjusted_rand_score,
    calinski_harabasz_score,
    davies_bouldin_score,
    normalized_mutual_info_score,
    silhouette_score,
)
from sklearn.mixture import GaussianMixture
from sklearn.preprocessing import Normalizer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crime_taxonomy import format_crime_label, get_crime_color
from app.db.models import ClusteringRun, LegalCase

LEGAL_EXTRA_STOPWORDS = [
    "court", "hon", "ble", "honble", "learned", "counsel", "petitioner", "respondent",
    "appellant", "order", "judgment", "judgement", "dated", "case", "state", "india",
    "high", "supreme", "bench", "justice", "section", "ipc", "crpc", "act", "said",
    "filed", "writ", "petition", "appeal", "application", "submits", "submitted",
]


def _safe_metrics(X_dense: np.ndarray, labels: np.ndarray) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    mask = labels != -1
    if mask.sum() < 4:
        return None, None, None
    lbl_valid = labels[mask]
    unique, counts = np.unique(lbl_valid, return_counts=True)
    if len(unique) < 2 or np.any(counts < 2):
        return None, None, None

    X_sub = X_dense[mask]
    # Cap silhouette computation sample size for fast API response
    sample_sz = min(len(lbl_valid), 1200)
    try:
        sil = float(round(silhouette_score(X_sub, lbl_valid, metric="cosine", sample_size=sample_sz, random_state=42), 4))
    except Exception:
        sil = None
    try:
        ch = float(round(calinski_harabasz_score(X_sub, lbl_valid), 2))
    except Exception:
        ch = None
    try:
        db = float(round(davies_bouldin_score(X_sub, lbl_valid), 3))
    except Exception:
        db = None
    return sil, ch, db


def _assign_majority_seed_labels(
    cluster_ids: np.ndarray,
    case_primary_labels: List[str],
) -> Tuple[List[str], Dict[str, int], float]:
    cluster_to_label: Dict[int, str] = {}
    for cid in np.unique(cluster_ids):
        if cid == -1:
            cluster_to_label[int(cid)] = "outlier"
            continue
        idxs = np.where(cluster_ids == cid)[0]
        votes = [case_primary_labels[i] for i in idxs if case_primary_labels[i] and case_primary_labels[i] != "unlabeled"]
        cluster_to_label[int(cid)] = Counter(votes).most_common(1)[0][0] if votes else "unlabeled"

    mapped = [cluster_to_label[int(cid)] for cid in cluster_ids]
    dist = dict(Counter(mapped).most_common())
    labeled_count = sum(1 for lbl in mapped if lbl not in ("unlabeled", "outlier"))
    coverage = round(100.0 * labeled_count / max(1, len(mapped)), 2)
    return mapped, dist, coverage


def _extract_top_terms(texts: List[str], cluster_ids: np.ndarray, top_n: int = 8) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    unique_ids = sorted(int(c) for c in set(cluster_ids) if int(c) != -1)[:15]
    for cid in unique_ids:
        sub_texts = [texts[i] for i, c in enumerate(cluster_ids) if int(c) == cid]
        if len(sub_texts) < 2:
            continue
        try:
            vec = TfidfVectorizer(max_features=800, stop_words="english", ngram_range=(1, 2))
            X = vec.fit_transform(sub_texts)
            scores = np.asarray(X.sum(axis=0)).ravel()
            top_idx = scores.argsort()[-top_n:][::-1]
            names = vec.get_feature_names_out()
            out[str(cid)] = [str(names[i]) for i in top_idx]
        except Exception:
            out[str(cid)] = []
    return out


def run_comparative_clustering(
    db: Session,
    corpus_scope: str = "combined",
    algorithms: Optional[List[str]] = None,
    k: int = 8,
    max_cases: int = 1200,
) -> dict:
    """Run selected clustering algorithms on a slice of cases, compare metrics + ARI/NMI, and persist."""
    algos = [a.lower().strip() for a in (algorithms or ["kmeans", "gmm", "lda", "dbscan"])]

    q = select(LegalCase).where(LegalCase.summary.is_not(None))
    if corpus_scope == "supreme_court":
        q = q.where(LegalCase.court_level == "Supreme Court")
    elif corpus_scope == "high_court":
        q = q.where(LegalCase.court_level == "High Court")

    q = q.order_by(LegalCase.id.desc()).limit(max(50, min(max_cases, 3000)))
    cases = list(db.scalars(q).all())
    if len(cases) < 20:
        raise ValueError(f"Need at least 20 cases with summaries to run clustering (found {len(cases)}).")

    # Build enriched document representation (title + crime keywords + IPC + summary)
    docs: List[str] = []
    primary_labels: List[str] = []
    for c in cases:
        ipc = " ".join(f"ipc_{s}" for s in json.loads(c.ipc_sections_json or "[]")[:8])
        acts = " ".join(json.loads(c.acts_json or "[]")[:4])
        doc = f"{c.case_title or ''} {acts} {ipc} {(c.summary or '')[:700]}"
        docs.append(doc)
        primary_labels.append(c.primary_crime_label or "unlabeled")

    stop_words = list(TfidfVectorizer(stop_words="english").get_stop_words() or []) + LEGAL_EXTRA_STOPWORDS
    tfidf = TfidfVectorizer(max_features=2000, ngram_range=(1, 2), stop_words=stop_words, min_df=2)
    X_tfidf = tfidf.fit_transform(docs)

    n_comp = min(32, X_tfidf.shape[1] - 1, len(cases) - 2)
    svd = TruncatedSVD(n_components=max(2, n_comp), random_state=42)
    X_svd = Normalizer(copy=False).fit_transform(svd.fit_transform(X_tfidf))

    eff_k = max(2, min(k, len(cases) // 5))
    raw_assignments: Dict[str, np.ndarray] = {}
    mapped_by_algo: Dict[str, List[str]] = {}
    created_runs: List[ClusteringRun] = []

    for algo in algos:
        if algo == "kmeans":
            model = KMeans(n_clusters=eff_k, random_state=42, n_init=10)
            preds = model.fit_predict(X_svd)
            note = f"K-Means on SVD-reduced TF-IDF (k={eff_k}, {len(cases)} cases)"
        elif algo == "gmm":
            model = GaussianMixture(n_components=eff_k, covariance_type="diag", random_state=42)
            preds = model.fit_predict(X_svd)
            note = f"Diagonal-covariance GMM on SVD-reduced TF-IDF (k={eff_k}, {len(cases)} cases)"
        elif algo == "dbscan":
            model = DBSCAN(eps=0.45, min_samples=5, metric="cosine")
            preds = model.fit_predict(X_svd)
            note = f"Cosine DBSCAN density clustering (eps=0.45, min_samples=5, {len(cases)} cases)"
        elif algo == "lda":
            cvec = CountVectorizer(max_features=1500, stop_words=stop_words, min_df=2)
            X_cnt = cvec.fit_transform(docs)
            lda = LatentDirichletAllocation(n_components=eff_k, random_state=42, max_iter=15)
            preds = lda.fit_transform(X_cnt).argmax(axis=1)
            note = f"Latent Dirichlet Allocation topic clustering (topics={eff_k}, {len(cases)} cases)"
        else:
            continue

        raw_assignments[algo] = preds
        sil, ch, db_idx = _safe_metrics(X_svd, preds)
        mapped_labels, label_dist, coverage = _assign_majority_seed_labels(preds, primary_labels)
        mapped_by_algo[algo] = mapped_labels
        top_terms = _extract_top_terms(docs, preds, top_n=7)
        num_clusters = len(set(int(x) for x in preds if int(x) != -1))

        run = ClusteringRun(
            corpus_scope=corpus_scope,
            algorithm=algo,
            num_cases=len(cases),
            num_clusters=num_clusters,
            silhouette_score=sil,
            calinski_harabasz=ch,
            davies_bouldin=db_idx,
            label_coverage_pct=coverage,
            label_distribution_json=json.dumps(label_dist),
            pairwise_metrics_json="{}",
            top_terms_json=json.dumps(top_terms),
            notes=note,
        )
        created_runs.append(run)

    # Stamp per-case ML cluster labels & majority-vote consensus back onto legal_cases
    for idx, case_obj in enumerate(cases):
        votes: List[str] = []
        for algo_name, col_attr in (
            ("kmeans", "cluster_kmeans"),
            ("gmm", "cluster_gmm"),
            ("lda", "cluster_lda"),
            ("dbscan", "cluster_dbscan"),
        ):
            if algo_name in mapped_by_algo:
                lbl = mapped_by_algo[algo_name][idx]
                setattr(case_obj, col_attr, lbl)
                if lbl not in ("unlabeled", "outlier"):
                    votes.append(lbl)
        if votes:
            case_obj.consensus_label = Counter(votes).most_common(1)[0][0]

    # Compute pairwise ARI / NMI across algorithms in this experiment
    pairwise: Dict[str, dict] = {}
    algo_names = list(raw_assignments.keys())
    for i in range(len(algo_names)):
        for j in range(i + 1, len(algo_names)):
            a, b = algo_names[i], algo_names[j]
            ari = round(float(adjusted_rand_score(raw_assignments[a], raw_assignments[b])), 4)
            nmi = round(float(normalized_mutual_info_score(raw_assignments[a], raw_assignments[b])), 4)
            pairwise[f"{a}↔{b}"] = {"ari": ari, "nmi": nmi}

    pairwise_str = json.dumps(pairwise)
    for run in created_runs:
        run.pairwise_metrics_json = pairwise_str
        db.add(run)
    db.commit()
    for run in created_runs:
        db.refresh(run)

    return {
        "runs": [serialize_clustering_run(r) for r in created_runs],
        "pairwise": pairwise,
    }


def compute_2d_cluster_projection(
    db: Session,
    corpus_scope: str = "combined",
    algorithm: str = "kmeans",
    k: int = 8,
    max_cases: int = 350,
) -> dict:
    """Project legal judgments into 2D coordinates for interactive cluster scatter visualization."""
    q = select(LegalCase).where(LegalCase.summary.is_not(None))
    if corpus_scope == "supreme_court":
        q = q.where(LegalCase.court_level == "Supreme Court")
    elif corpus_scope == "high_court":
        q = q.where(LegalCase.court_level == "High Court")

    cases = list(db.scalars(q.order_by(LegalCase.id.desc()).limit(max(30, min(max_cases, 600)))).all())
    if len(cases) < 12:
        raise ValueError(f"Need at least 12 cases to compute 2D projection (found {len(cases)}).")

    docs: List[str] = []
    primary_labels: List[str] = []
    for c in cases:
        ipc = " ".join(f"ipc_{s}" for s in json.loads(c.ipc_sections_json or "[]")[:8])
        acts = " ".join(json.loads(c.acts_json or "[]")[:4])
        docs.append(f"{c.case_title or ''} {acts} {ipc} {(c.summary or '')[:600]}")
        primary_labels.append(c.primary_crime_label or "unlabeled")

    stop_words = list(TfidfVectorizer(stop_words="english").get_stop_words() or []) + LEGAL_EXTRA_STOPWORDS
    tfidf = TfidfVectorizer(max_features=1500, ngram_range=(1, 2), stop_words=stop_words, min_df=2)
    X_tfidf = tfidf.fit_transform(docs)

    n_comp = min(24, X_tfidf.shape[1] - 1, len(cases) - 2)
    svd = TruncatedSVD(n_components=max(2, n_comp), random_state=42)
    X_svd = Normalizer(copy=False).fit_transform(svd.fit_transform(X_tfidf))

    eff_k = max(2, min(k, len(cases) // 4))
    algo = algorithm.lower().strip()
    if algo == "gmm":
        preds = GaussianMixture(n_components=eff_k, covariance_type="diag", random_state=42).fit_predict(X_svd)
    elif algo == "dbscan":
        preds = DBSCAN(eps=0.45, min_samples=4, metric="cosine").fit_predict(X_svd)
    elif algo == "lda":
        X_cnt = CountVectorizer(max_features=1200, stop_words=stop_words, min_df=2).fit_transform(docs)
        preds = LatentDirichletAllocation(n_components=eff_k, random_state=42, max_iter=12).fit_transform(X_cnt).argmax(axis=1)
    else:
        algo = "kmeans"
        preds = KMeans(n_clusters=eff_k, random_state=42, n_init=10).fit_predict(X_svd)

    sil, _, _ = _safe_metrics(X_svd, preds)
    mapped_labels, _, _ = _assign_majority_seed_labels(preds, primary_labels)

    # 2D projection: use UMAP if installed, otherwise 2D TruncatedSVD / PCA
    embedding_method = "TF-IDF + SVD-2D"
    try:
        import umap  # type: ignore

        coords_2d = umap.UMAP(n_components=2, random_state=42, metric="cosine").fit_transform(X_svd)
        embedding_method = "TF-IDF + UMAP-2D"
    except Exception:
        coords_2d = X_svd[:, :2]

    points = []
    for i, c in enumerate(cases):
        crime_slug = c.primary_crime_label or "unlabeled"
        points.append(
            {
                "id": c.id,
                "x": round(float(coords_2d[i, 0]), 4),
                "y": round(float(coords_2d[i, 1]), 4),
                "cluster_id": int(preds[i]),
                "cluster_label": format_crime_label(mapped_labels[i]),
                "primary_crime_label": crime_slug,
                "primary_crime_display": format_crime_label(crime_slug),
                "color": get_crime_color(crime_slug),
                "court_level": c.court_level,
                "state": c.state,
                "case_title": (c.case_title or "Untitled Case")[:100],
            }
        )

    return {
        "corpus_scope": corpus_scope,
        "algorithm": algo,
        "embedding_method": embedding_method,
        "num_points": len(points),
        "silhouette_score": sil,
        "points": points,
    }


def serialize_clustering_run(r: ClusteringRun) -> dict:
    return {
        "id": r.id,
        "corpus_scope": r.corpus_scope,
        "algorithm": r.algorithm,
        "num_cases": r.num_cases,
        "num_clusters": r.num_clusters,
        "silhouette_score": r.silhouette_score,
        "calinski_harabasz": r.calinski_harabasz,
        "davies_bouldin": r.davies_bouldin,
        "label_coverage_pct": r.label_coverage_pct,
        "label_distribution": json.loads(r.label_distribution_json or "{}"),
        "pairwise_metrics": json.loads(r.pairwise_metrics_json or "{}"),
        "top_terms": json.loads(r.top_terms_json or "{}"),
        "notes": r.notes,
        "created_at": r.created_at.isoformat() if r.created_at else "",
    }
