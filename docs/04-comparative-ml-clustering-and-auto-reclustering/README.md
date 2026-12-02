# Feature 04 — Comparative ML Clustering Lab & Threshold Auto-Reclustering

Hey people! Welcome to the machine-learning engine room: `feature/clustering-engine`, `feature/clustering-2d-projection-and-tests`, and the threshold-triggered auto-reclustering loop from `feature/cloud-deploy-gatekeeper-and-threshold-clustering`!

Now you might hear *"Unsupervised clustering with K-Means, GMM, LDA, DBSCAN, SVD embeddings, Silhouette, Calinski-Harabasz, Davies-Bouldin, Pairwise ARI/NMI matrices, 2D projections, AND single-lock background re-clustering"* and think *"Whoa, slow down, this sounds like a PhD defense!"*

Relax — believe me, it's way simpler and way cooler than the buzzwords make it sound! Let's walk through what each algorithm is actually doing and how the whole auto-reclustering loop runs hands-free on Hugging Face Spaces.

---

## Why Compare 4 Different Clustering Algorithms?

Not all Indian legal judgments group neatly into clean circles! Every clustering algorithm brings a different "lens" to the corpus:

| Algorithm | Input Representation | How It Thinks About Judgments | Strength on Legal Text |
|---|---|---|---|
| **K-Means** | `TfidfVectorizer` → `TruncatedSVD` → L2 `Normalizer` | Finds `k` tight spherical centroids in cosine space | Fast, crisp partitions across large Supreme Court & High Court corpora |
| **GMM (Gaussian Mixture Model)** | Same SVD-reduced TF-IDF space (`covariance_type="diag"`) | Fits overlapping probability bells (soft boundaries!) | Handles multi-offence cases (e.g., Murder + Arms Act) better than hard walls |
| **LDA (Latent Dirichlet Allocation)** | `CountVectorizer` bag-of-words counts | Discovers latent legal *topics* directly from word co-occurrence | Human-interpretable legal themes without needing geometry |
| **DBSCAN** | Cosine distance (`eps=0.45`, `min_samples=5`) | Groups dense neighborhoods & labels isolated anomalies as `-1` (`outlier`) | Naturally spots unusual/rare legal petitions without forcing them into a crime cluster! |

Instead of trusting just ONE algorithm, we run **all four**, measure **internal cluster quality** (Silhouette, Calinski-Harabasz, Davies-Bouldin), measure **how much they agree with each other** (Pairwise ARI & NMI), and stamp a **multi-algorithm majority-vote `consensus_label`** right back onto each judgment row in `legal_cases`!

---

## How Each Document Gets Turned Into Numbers (Step by Step)

Inside `run_comparative_clustering()` in `app/services/clustering.py`:

1. **Custom Legal Stopwords (`LEGAL_EXTRA_STOPWORDS`):**
   Every Indian court order repeats `"hon'ble"`, `"learned"`, `"counsel"`, `"petitioner"`, `"respondent"`, `"dated"`, `"justice"`, `"order"`, `"writ"`, `"appeal"`. If you leave those in, TF-IDF clusters judgments by *court boilerplate* instead of *crime*! Stripping `LEGAL_EXTRA_STOPWORDS` lets real crime terms (`murder`, `dowry`, `cheating`, `narcotic`, `cheque`, `land`) shine!
2. **Enriched Document Representation:**
   For every case, we build a rich feature string combining:
   ```python
   ipc = " ".join(f"ipc_{s}" for s in ipc_sections[:8])
   doc = f"{case_title} {acts} {ipc} {summary[:700]}"
   ```
   Notice that `ipc_302` trick! Prefixing IPC numbers as tokens (`ipc_302`, `ipc_420`, `ipc_376`) gives TF-IDF and LDA an ultra-clean statutory signal alongside natural language!
3. **Majority Seed-Label Mapping (`_assign_majority_seed_labels`):**
   Raw unsupervised algorithms only output integers (`Cluster 0`, `Cluster 1`, `Cluster 2`... or `-1` for DBSCAN outliers). We inspect the labeled cases inside each cluster and assign the cluster's majority known crime theme — computing **Label Coverage %** (what % of cases landed in a non-outlier named crime cluster!).
4. **Fast Safe Evaluation (`_safe_metrics`):**
   Computes **Cosine Silhouette Score** (capped at `sample_size=1200` so API responses stay fast!), **Calinski-Harabasz** (higher = tighter & better separated), and **Davies-Bouldin** (lower = less cluster overlap), safely ignoring DBSCAN `-1` noise points and avoiding crashes if an algorithm collapses into 1 cluster.
5. **Pairwise Agreement (ARI & NMI):**
   For every algorithm pair (e.g., `kmeans_vs_gmm`, `kmeans_vs_lda`), computes **Adjusted Rand Index (ARI)** and **Normalized Mutual Information (NMI)** so researchers can quantify whether two completely different algorithms discovered the same underlying crime groups!
6. **Per-Case Stamping:**
   Stamps `cluster_kmeans`, `cluster_gmm`, `cluster_lda`, `cluster_dbscan`, and majority-vote `consensus_label` straight onto each `LegalCase` row so the frontend **Case Detail Drawer** shows live ML consensus badges!

---

## How the Hands-Free Auto-Reclustering Counter Works in Production

Now think about our live site on Hugging Face Spaces + Neon PostgreSQL:
- If someone uploads 1 PDF, we do **NOT** want to lock the server re-running 4 ML models immediately!
- Instead, `app/services/auto_cluster.py` keeps a persistent counter in PostgreSQL (`system_state` table, key `new_cases_since_last_cluster`):

```text
  PDF(s) uploaded with save_to_db=True
         │
         ▼
  Only newly INSERTED unique cases (NOT duplicates, NOT non-legal rejects!)
  call `record_new_unique_cases(db, newly_inserted_count, background_tasks)`
         │
         ▼
  Increment `system_state["new_cases_since_last_cluster"]` in Neon PostgreSQL
         │
         ├──► pending < 50 (`RECLUSTER_THRESHOLD`)?
         │       └──► Done immediately! Returns live `{pending_new_cases, threshold, progress_pct}`
         │
         └──► pending >= 50 AND `_IS_RUNNING == False`?
                 └──► Schedules `_execute_locked_recluster()` via FastAPI `BackgroundTasks`:
                        1. Acquires non-blocking `_CLUSTER_LOCK` (`threading.Lock`)
                           (if another job somehow started 1ms earlier, exits cleanly!)
                        2. Opens a fresh `SessionLocal()` DB session
                        3. Runs K-Means, GMM, LDA, DBSCAN on latest `combined` slice
                        4. Stamps per-case cluster + `consensus_label` onto `legal_cases`
                        5. Saves new benchmark rows into `clustering_runs`
                        6. Resets `new_cases_since_last_cluster = 0` & updates `last_auto_cluster_at`
                        7. Releases `_CLUSTER_LOCK` in `finally:` (even if an error occurs!)
```

Because the counter lives in **Neon PostgreSQL** (`system_state`), even if Hugging Face Spaces sleeps after 48 hours of zero traffic and restarts tomorrow, it remembers `23 / 50` and picks up right where it left off!

---

## Deep File-by-File Walkthrough

### 1. `app/services/clustering.py` (~348 lines)
- `LEGAL_EXTRA_STOPWORDS`: Domain-specific Indian judicial boilerplate stopword list.
- `_safe_metrics(X_dense, labels)`: Safe Silhouette (cosine), Calinski-Harabasz, and Davies-Bouldin computation.
- `_assign_majority_seed_labels(cluster_ids, case_primary_labels)`: Maps integer clusters → dominant crime labels + coverage %.
- `_extract_top_terms(texts, cluster_ids, top_n=8)`: Extracts top unigram/bigram TF-IDF keywords per cluster for human inspection.
- `run_comparative_clustering(db, corpus_scope, algorithms, k, max_cases)`: Full multi-algorithm runner + DB persistence + per-case consensus stamping.
- `compute_cluster_projection(db, corpus_scope, max_cases)`: Computes a 2D `TruncatedSVD(n_components=2)` embedding returning `{points: [{id, x, y, title, court_level, state, crime_label, color, cluster_id}]}` for the interactive frontend scatter plot!

### 2. `app/services/auto_cluster.py` (~116 lines)
- `PENDING_COUNTER_KEY = "new_cases_since_last_cluster"` and `LAST_RUN_KEY = "last_auto_cluster_at"`.
- `_CLUSTER_LOCK = threading.Lock()` + `_IS_RUNNING` single-lock guard.
- `get_auto_cluster_status(db)`: Reads counter, threshold, progress %, lock status, last timestamp, and whether `ADMIN_API_KEY` is enforced.
- `record_new_unique_cases(db, newly_inserted_count, background_tasks, run_sync_if_no_bg)`: Increments counter and fires `_execute_locked_recluster()` once `counter.value_int >= threshold`.

### 3. `app/routers/clustering.py`
- `GET /api/clustering/runs`: Returns saved benchmarks (our 8 precomputed SC 27,483-case + HC 5,427-case research runs + latest combined runs).
- `GET /api/clustering/status`: Public live status powering the frontend's progress bar.
- `GET /api/clustering/projection`: Serves the 2D SVD cluster scatter coordinates.
- `POST /api/clustering/run`: Manual on-demand clustering trigger — **guarded by `X-Admin-Key`** when `ADMIN_API_KEY` is configured in production!

---

## Real Issues We Hit (and How We Tackled Them!)

### Bug 1: SQLAlchemy Session Identity Cache Returning Stale `pending_new_cases = 2`!
- **What went wrong:** In `test_threshold_auto_clustering_counter_and_reset()`, we set `RECLUSTER_THRESHOLD = 2`. After inserting the 2nd case, `_execute_locked_recluster()` opened a separate `SessionLocal()`, ran clustering, committed `value_int = 0`, and closed. Yet the outer `db` session inside `record_new_unique_cases()` STILL returned `pending_new_cases = 2`!
- **Why it happened:** SQLAlchemy caches loaded ORM objects in a session's identity map — it didn't realize another session had updated the same primary key row to `0`!
- **How we fixed it:** Added `db.expire_all()` right after `_execute_locked_recluster()` completes in `app/services/auto_cluster.py` (line 112), forcing a fresh SQL read of `0`!

### Bug 2: Protecting Manual ML Runs Without Blocking Public PDF Uploads
- **What went wrong:** Anyone on the internet could open `/docs` or click "Run Comparative Clustering" repeatedly and spike CPU on our free Hugging Face Space.
- **How we fixed it:** Kept public PDF uploads smoothly feeding the persistent 50-case counter (with the single non-blocking lock), while protecting manual `POST /api/clustering/run` with `ADMIN_API_KEY` (`403 Forbidden` without a matching `X-Admin-Key` header).

---

## Try It Yourself!

```bash
# Check live auto-recluster status on your deployed cloud backend
curl https://ashermustafa7-legal-backend.hf.space/api/clustering/status

# Fetch your precomputed SC (27,483) & HC (5,427) clustering benchmarks
curl https://ashermustafa7-legal-backend.hf.space/api/clustering/runs

# Run the clustering, 2D projection, admin-guard & threshold counter tests locally
pytest tests/test_api.py tests/test_gatekeeper_and_threshold.py -v
```
