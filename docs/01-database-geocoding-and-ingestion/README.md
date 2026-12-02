# Feature 01 — Database, 36-State Geocoding, IPC ↔ BNS Crosswalk & Corpus Cleaning

Hey people! Welcome to `feature/database-and-ingestion` (plus its clean-up sibling `feature/data-reclean-and-bns-crosswalk`).

Now, you might be thinking *"Ugh, database schemas, reference JSONs, and data cleaning — that sounds like the boring plumbing part,"* right? Believe me, it's NOT boring at all — in fact, **this feature is the reason our map doesn't accidentally drop Uttar Pradesh murder cases into Himachal Pradesh or leave entire northeastern states blank!**

Let's unpack what we had to deal with and how every file pulls its weight.

---

## What Problem Does This Feature Solve?

When we consolidated this project, our Indian judicial data was scattered across Supreme Court JSONLs (`27,483` cases), High Court JSONLs (`5,427` cases), raw PDFs, and geospatial JSON files. On top of that:
1. The raw legacy data had **dirty court names** (like `"IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD"` vs `"Allahabad High Court"` — `12,011` inconsistent variants!).
2. A subtle bug in the original research scripts had **mislocated 2,621 High Court cases** into the wrong states.
3. India recently transitioned criminal statutes from the **Indian Penal Code (IPC, 1860)** to the **Bharatiya Nyaya Sanhita (BNS, 2023)**, so lawmakers and researchers need bidirectional IPC ↔ BNS mapping.
4. Comparing raw case counts between Uttar Pradesh (~238M people) and Sikkim (~0.7M people) without population normalization can mislead policy analysis.

This feature builds a rock-solid relational foundation (working identically on local **SQLite** and cloud **Neon PostgreSQL**) with clean 36-state Indian geography, statutory mapping, and population math.

---

## File-by-File Breakdown

### Core Reference & Configuration (`app/core/`)
- **`app/core/config.py`**
  - Uses `pydantic-settings` to load all runtime configuration from environment variables or `.env` (`DATABASE_URL`, `CORS_ORIGINS`, `RECLUSTER_THRESHOLD`, `ADMIN_API_KEY`, `OLLAMA_ENABLED`, upload limits, and data file paths).
  - Contains `normalized_database_url`, which automatically rewrites `postgres://` or `postgresql://` connection strings from Neon/Render into `postgresql+psycopg://` so SQLAlchemy 2.0 always uses our installed `psycopg` v3 driver cleanly.
- **`app/core/crime_taxonomy.py`**
  - Defines the canonical crime taxonomy (50+ structured categories like `murder`, `cheating_and_fraud`, `dacoity`, `environmental_offences`, `corruption_and_bribery`, etc.), human-readable display labels, chart colors, and IPC section/keyword hints so the whole app speaks one consistent crime vocabulary.
- **`app/core/bns_crosswalk.py`**
  - Our bidirectional **IPC ↔ BNS (Bharatiya Nyaya Sanhita, 2023)** statutory lookup table (e.g., IPC `302` ↔ BNS `103` Murder, IPC `420` ↔ BNS `318(4)` Cheating, IPC `376` ↔ BNS `64` Rape, IPC `304B` ↔ BNS `80` Dowry Death).
  - Provides helper functions to enrich any list of extracted IPC or BNS sections with structured crosswalk objects (`ipc_section`, `bns_section`, `offence_title`, `crime_category`).
- **`app/core/state_populations.py`**
  - Stores projected population estimates for all **36 Indian States & Union Territories** so the choropleth and Policy Insights endpoints can compute `cases_per_10m` (cases per 10 million residents) alongside raw counts.

### Database Engine & Schema (`app/db/`)
- **`app/db/database.py`**
  - Sets up the SQLAlchemy 2.0 `engine`, `SessionLocal`, `Base`, FastAPI `get_db()` dependency, and `init_db()`.
  - Enables `pool_pre_ping=True` (vital for serverless Neon PostgreSQL connections that sleep after inactivity) and SQLite `check_same_thread=False` only when the URL starts with `sqlite`.
- **`app/db/models.py`**
  - Defines all 4 database tables:
    1. **`LegalCase` (`legal_cases`)**: The heart of the system — stores court metadata, parties, judgment date/year, location hierarchy (`state`, `district`, `city`, `location_confidence`, `location_method`, `location_context`), coordinates (`latitude`, `longitude`, `geo_precision`), crime labels, IPC/Acts/keywords/entities JSON, ML cluster columns (`cluster_kmeans`, `cluster_gmm`, `cluster_lda`, `cluster_dbscan`, `consensus_label`), 3-layer dedup columns (`file_hash`, `content_fingerprint`, `legal_key`, `batch_id`), and composite indexes (`ix_cases_court_crime_state`, `ix_cases_year_crime`, `ix_cases_lat_lon`).
    2. **`IngestionBatch` (`ingestion_batches`)**: Tracks batch upload / CLI ingestion audit stats (`inserted_count`, `enriched_count`, `duplicates_skipped`, `failed_count`, `status`) so any bad batch can be rolled back cleanly.
    3. **`SystemState` (`system_state`)**: Key-value persistence for operational counters like `new_cases_since_last_cluster` and `last_auto_cluster_at`.
    4. **`ClusteringRun` (`clustering_runs`)**: Stores comparative ML benchmark runs (Silhouette, Calinski-Harabasz, Davies-Bouldin, label coverage, pairwise ARI/NMI matrices, and top cluster terms).

### Cleaning & Geocoding Services (`app/services/`)
- **`app/services/cleaners.py`**
  - Normalizes messy court names into canonical forms (e.g., mapping noisy header text into `"Allahabad High Court"`, `"Supreme Court of India"`, `"High Court of Delhi"`), cleans judgment dates/years, and standardizes state/district strings.
- **`app/services/geocoder.py`**
  - Loads `data/india_places.json` once into fast in-memory lookup indexes (`city → coords`, `district → coords`, `state → centroid`).
  - Performs **scoped hierarchical geocoding**: if we know the state is `Uttar Pradesh`, it looks up `"Hamirpur"` strictly inside Uttar Pradesh first before ever considering Himachal Pradesh!
  - Adds tiny **deterministic hash-based jitter** (~0.01–0.04°) to city/district centroids using the case's identifier so multiple judgments from the same district don't stack invisibly on a single pixel — while still landing in the exact same spot on every reload.

### CLI Scripts (`app/cli/`) & Reference Data (`data/`)
- **`app/cli/import_legacy.py`**: Imports the historical Supreme Court (`27,483`) and High Court (`5,427`) JSONL datasets + Excel/JSON clustering evaluation summaries into the database, and can export a balanced `data/sample_cases.jsonl` (300 cases across all 36 states/UTs for instant zero-config cloud seeding).
- **`app/cli/reclean_db.py`**: One-shot database hygiene utility that normalizes all court names, re-disambiguates mislocated High Court cases strictly within their territorial state, and re-geocodes coordinates cleanly.
- **`data/india_places.json`**: Complete **36-state/UT** coordinate gazetteer (states, districts, cities, and centroids).
- **`data/india_states.geojson`**: Canonical 36-feature India state boundary polygons matching our exact state names.
- **`data/court_to_state.json`**, **`data/seed_map.json`**, **`data/seed_blacklist.json`**: Court-to-territorial-state mappings, crime seed patterns, and non-location blacklist tokens (so words like `"Court"`, `"State"`, `"Order"`, or judge surnames aren't mistaken for Indian cities).
- **`data/sample_cases.jsonl`**: 300-case balanced sample across all 36 states & UTs so a fresh deployment works out of the box even before uploading the full 32,910-case archive.

---

## Real Issues We Hit (and How We Tackled Them!)

### 1. The Mystery of Missing Tripura (35 vs 36 States!)
- **What went wrong:** When we audited the original coordinate files, India had only 35 states/UTs — **Tripura was completely missing**, leaving a blank hole in the Northeast on the map!
- **How we tackled it:** We added Tripura's complete state centroid, districts (West Tripura / Agartala, Gomati, North Tripura, South Tripura, etc.), and coordinates into `data/india_places.json` and added an automated regression test (`test_all_36_states_including_tripura_present` in `tests/test_extraction.py`) so all 36 states/UTs are guaranteed forever.

### 2. GeoJSON State Name Mismatches (`Jammu & Kashmir` and `Andaman & Nicobar`)
- **What went wrong:** The choropleth map initially showed grey/0-case polygons for `Jammu & Kashmir` and `Andaman & Nicobar` because the GeoJSON used slightly different naming (`Andaman & Nicobar Island` / `Jammu and Kashmir`) than our database rows.
- **How we tackled it:** We canonicalized every feature name in `data/india_states.geojson` and `app/services/cleaners.py` so every single one of the 36 polygons joins 1-to-1 with database aggregations.

### 3. The Infamous Character-by-Character State Matching Bug (2,621 Mislocated HC Cases!)
- **What went wrong:** In an older legacy script (`extract_and_parse.py`), `COURT_TO_STATE_HINTS` mapped court names to a **string** instead of a **list of strings** (`"Uttar Pradesh"` instead of `["Uttar Pradesh"]`). When Python iterated over that string, it checked individual letters (`'U'`, `'t'`, `'t'`, `'a'`, `'r'`...) and accidentally assigned **2,621 High Court cases** to completely wrong states!
- **How we tackled it:** We fixed the mapping to proper lists in `data/court_to_state.json` and `app/services/extractor.py`, then built and ran `app/cli/reclean_db.py`, which normalized **12,011 duplicate court names** and cleanly re-disambiguated all **2,621 mislocated High Court cases** back into their true territorial states (leaving **31,996 / 32,910** cases accurately geocoded across all 36 states/UTs).
