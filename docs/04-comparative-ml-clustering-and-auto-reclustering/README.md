# Feature 04 — Comparative ML Clustering Lab & Threshold Auto-Reclustering

Hey people! Now we're onto the machine-learning brain of NyayaGeo: `feature/clustering-engine`, `feature/clustering-2d-projection-and-tests`, and the threshold-triggered auto-reclustering loop from `feature/cloud-deploy-gatekeeper-and-threshold-clustering`!

Now you might hear *"Comparative unsupervised clustering with K-Means, GMM, LDA, DBSCAN, SVD projections, pairwise ARI/NMI agreement matrices, AND single-lock background auto-reclustering"* and think *"Whoa, hold on, that sounds intimidating."* Trust me — once you see how cleanly it breaks down, it's actually super satisfying!

---

## What Problem Does This Feature Solve?

Legal judgments don't always announce their crime category cleanly, and different unsupervised ML algorithms see different structure in legal text:
- **K-Means** creates crisp spherical clusters on SVD-reduced TF-IDF features.
- **GMM (Gaussian Mixture Model)** allows soft probabilistic cluster boundaries.
- **LDA (Latent Dirichlet Allocation)** discovers thematic legal *topics* directly from term counts.
- **DBSCAN** finds dense natural pockets and explicitly flags outlier/noise judgments.

We wanted two things:
1. A rigorous **research lab** that evaluates all four algorithms head-to-head on Supreme Court, High Court, and Combined corpora using Silhouette, Calinski-Harabasz, Davies-Bouldin, Label Coverage, and Pairwise ARI/NMI agreement — plus a 2D scatter plot so humans can literally *see* the clusters!
2. A **hands-off production loop** so when users upload new PDFs on the live site, the backend doesn't freeze re-clustering on every single PDF — instead it counts unique new cases in PostgreSQL and automatically triggers ONE locked background ML re-cluster once **`RECLUSTER_THRESHOLD` (50)** new unique cases accumulate!

---

## How the Auto-Reclustering Loop Works

```text
  User uploads 1 PDF (or batch of 20 PDFs) with save_to_db=true
        │
        ▼
  Only newly INSERTED unique cases (not duplicates or non-legal rejects!)
  increment `system_state["new_cases_since_last_cluster"]` in Neon PostgreSQL
        │
        ├──► Counter < 50? ──► Done! Returns live progress (e.g. 14 / 50 = 28%)
        │
        └──► Counter >= 50 (and lock is free)?
                 │
                 ▼
             FastAPI BackgroundTasks acquires `_CLUSTER_LOCK` (non-blocking)
                 │
                 ├──► Runs K-Means, GMM, LDA, DBSCAN on corpus (TF-IDF + SVD)
                 ├──► Stamps `cluster_kmeans`, `cluster_gmm`, `cluster_lda`,
                 │    `cluster_dbscan`, and majority-vote `consensus_label`
                 │    straight onto rows in `legal_cases`
                 ├──► Saves fresh benchmark metrics into `clustering_runs`
                 ├──► Resets `new_cases_since_last_cluster` back to 0
                 └──► Updates `last_auto_cluster_at` timestamp & releases lock!
```

---

## File-by-File Breakdown

- **`app/services/clustering.py`**
  - Builds feature matrices from each case's structured legal text (title, crime labels, IPC sections, acts, keywords, summary) using `TfidfVectorizer` + `TruncatedSVD` (for K-Means, GMM, DBSCAN) and `CountVectorizer` (for LDA).
  - Runs any requested subset of `["kmeans", "gmm", "lda", "dbscan"]`, maps each discovered cluster to its dominant crime theme + top TF-IDF terms, computes **Silhouette Score**, **Calinski-Harabasz**, **Davies-Bouldin**, **Label Coverage %**, and **Pairwise ARI / NMI** between every pair of algorithms.
  - **Per-Case Stamping:** Writes each algorithm's cluster label AND a cross-algorithm `consensus_label` back onto the `LegalCase` rows so the Case Detail Drawer can show ML consensus badges on every judgment!
  - **2D Projection (`compute_cluster_projection`):** Computes a 2D SVD embedding of sampled cases with coordinates `(x, y)`, crime label, court level, and cluster assignment for the frontend interactive scatter plot.
- **`app/services/auto_cluster.py`**
  - Manages `SystemState` keys `new_cases_since_last_cluster` and `last_auto_cluster_at`.
  - Uses a process-wide `threading.Lock()` (`_CLUSTER_LOCK`) with `acquire(blocking=False)` so even if two big batches hit the 50-case mark at the exact same millisecond, **only one** ML job runs (zero CPU thrashing or race conditions!).
  - Exposes `get_auto_cluster_status(db)` and `record_new_unique_cases(db, count, background_tasks)`.
- **`app/routers/clustering.py`**
  - `GET /api/clustering/runs`: Returns saved comparative clustering benchmarks (including the 8 precomputed SC 27,483-case & HC 5,427-case research benchmarks + latest combined runs).
  - `GET /api/clustering/status`: Public read endpoint returning live `{pending_new_cases, threshold, progress_pct, is_clustering_running, last_clustered_at, admin_key_required}`.
  - `GET /api/clustering/projection`: Returns 2D SVD coordinates for the interactive cluster scatter plot.
  - `POST /api/clustering/run`: Manual clustering trigger — **protected by `ADMIN_API_KEY`** (`X-Admin-Key` header) in production so random visitors can't spam heavy ML training jobs!
- **`tests/test_api.py` & `tests/test_gatekeeper_and_threshold.py`**
  - Tests benchmark retrieval, 2D projection payload shape, `403 Forbidden` when `ADMIN_API_KEY` is missing, `200 OK` when valid, and exact counter increment → threshold trigger → counter reset to `0`.

---

## Real Issues We Hit (and How We Tackled Them!)

### 1. Stale SQLAlchemy Identity Cache Returning `pending_new_cases = 2` After Reset!
- **What went wrong:** In our threshold test (`RECLUSTER_THRESHOLD=2`), when the 2nd unique case triggered synchronous re-clustering, `_execute_locked_recluster()` opened its own `SessionLocal()`, reset `new_cases_since_last_cluster` to `0`, and committed. Yet the outer session in `record_new_unique_cases()` STILL returned `pending_new_cases = 2`!
- **Why it happened:** SQLAlchemy's session identity map had cached the `SystemState` ORM object from before `_execute_locked_recluster()` ran in the second session!
- **How we tackled it:** Added `db.expire_all()` right after synchronous `_execute_locked_recluster()` completes in `app/services/auto_cluster.py`, forcing SQLAlchemy to re-read the freshly committed `0` from the database!

### 2. Preventing Public Abuse Without Blocking Research Uploads
- **What went wrong:** We wanted anyone on the internet to upload Indian legal PDFs and watch the map grow, *without* letting someone click "Run Clustering" 50 times and crash our free Hugging Face server.
- **How we tackled it:** Split responsibilities cleanly:
  - Public uploads **only** increment the `system_state` counter and trigger the single-locked background job once every `50` *unique* valid cases.
  - Manual `POST /api/clustering/run` requires `X-Admin-Key` whenever `ADMIN_API_KEY` is set in Hugging Face Secrets.
