# Feature 01 — Database, 36-State Geocoding, IPC ↔ BNS Crosswalk & Corpus Cleaning

Hey people! Welcome to our very first stop: `feature/database-and-ingestion` (and its super-important cleanup buddy `feature/data-reclean-and-bns-crosswalk`).

Now you might be thinking, *"Wait, we're starting with database models, JSON reference files, and cleaning scripts? That sounds like the dry plumbing part!"* Hold on — believe me, it's NOT boring at all! Every single cool thing you see on the live site ([https://legal-frontend-eta.vercel.app/](https://legal-frontend-eta.vercel.app/)) — all **32,910** judgments lighting up all **36 Indian States & Union Territories**, the **IPC ↔ BNS 2023** statutory badges, and the **Per 10M Population** choropleth — only works because we got this foundation rock-solid first.

Let's grab a coffee and trace how a messy pile of raw legal JSONs became a squeaky-clean geospatial database!

---

## Why This Feature Exists (The Mess We Started With)

When we gathered our Indian Supreme Court (`27,483` cases) and High Court (`5,427` cases) datasets from earlier research runs, four big real-world problems were hiding inside the data:

1. **Duplicate, messy court names everywhere:** One judgment said `"IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD"`, another said `"High Court of Allahabad"`, and another said `"Allahabad High Court, Lucknow Bench"`. That broke dropdown filters with **12,011 inconsistent court string variants**.
2. **2,621 High Court cases sitting in the wrong Indian states:** A sneaky bug in an older research script had mapped court-to-state hints as plain strings instead of Python lists, causing character-by-character state matching!
3. **India's historic criminal-law transition (IPC → BNS 2023):** Every case from 1980–2023 cites the **Indian Penal Code (IPC, 1860)**, while courts from July 2024 onward cite the **Bharatiya Nyaya Sanhita (BNS, 2023)**. Without a bidirectional crosswalk, researchers can't compare old and new judgments cleanly.
4. **Raw counts lie without population math:** Uttar Pradesh has ~238 million residents; Sikkim has ~0.7 million. Showing only raw judgment counts makes giant states always look "worse" while hiding genuine per-capita hotspots in smaller states and UTs.

---

## How Everything Fits Together (The Mental Model)

Think of this feature as **four clean layers stacked like LEGO bricks**:

```text
  Layer 1: Static Indian Legal & Geo Reference Data (`data/`)
     • india_places.json (36 states/UTs + districts + cities + lat/lon)
     • india_states.geojson (36 canonical boundary polygons)
     • court_to_state.json, seed_map.json, seed_blacklist.json
           │
           ▼
  Layer 2: Domain Knowledge & Config (`app/core/`)
     • config.py (Pydantic Settings + Neon Postgres URL normalizer)
     • crime_taxonomy.py (50+ canonical crime slugs + colors)
     • bns_crosswalk.py (Bidirectional IPC 1860 ↔ BNS 2023 mappings)
     • state_populations.py (All 36 state populations for per-10M math)
           │
           ▼
  Layer 3: Cleaning & Hierarchical Geocoding (`app/services/`)
     • cleaners.py (canonical court names, IPC regex cleanup, year parsing)
     • geocoder.py (5-step state-scoped geocoder + deterministic jitter)
           │
           ▼
  Layer 4: Indexed Relational Storage (`app/db/` + `app/cli/`)
     • SQLite locally (`data/legal_cases.db`) OR Neon PostgreSQL in the cloud
     • 4 tables: legal_cases, ingestion_batches, system_state, clustering_runs
```

---

## Deep File-by-File Walkthrough

### 1. `app/core/config.py` — One Settings Class to Rule Local & Cloud
Instead of scattering `os.getenv(...)` calls across 20 files, `Settings(BaseSettings)` loads everything cleanly from environment variables or `.env`:
- `database_url`: Defaults to local SQLite (`sqlite:///.../data/legal_cases.db`), or accepts a cloud Neon PostgreSQL URL.
- **`normalized_database_url` property:** Neon and Render hand you URLs starting with `postgres://` or `postgresql://`. SQLAlchemy 2.0 defaults `postgresql://` to `psycopg2`, which isn't installed — we use the modern **`psycopg` v3** driver! So `normalized_database_url` automatically rewrites `postgres://` and `postgresql://` → `postgresql+psycopg://` behind the scenes.
- `cors_origin_list`: Splits comma-separated `CORS_ORIGINS` cleanly so both Vercel and `localhost:5173` work.
- Operational knobs: `recluster_threshold` (default `50`), `max_batch_upload_files` (`20`), `max_pdf_size_mb` (`10`), `admin_api_key`, `ollama_enabled`, and `auto_seed_sample`.

### 2. `app/core/crime_taxonomy.py` — Speaking One Consistent Crime Vocabulary
Legal text might say `"homicide"`, `"u/s 302 IPC"`, `"culpable homicide"`, or `"murder"`. This module defines:
- Canonical crime slugs (`murder`, `cheating_and_fraud`, `dacoity`, `kidnapping_abduction`, `ndps_drugs`, `corruption_and_bribery`, `environmental_offences`, `cheque_bounce_ni_act`, etc.),
- Human-friendly labels (`format_crime_label("cheque_bounce_ni_act")` → `"Cheque Bounce (NI Act)"`),
- Consistent hex colors (`get_crime_color(...)`) so Murder is always crimson red across the map, cluster bubbles, and charts,
- `GEOJSON_STATE_ALIASES` mapping messy legacy state names (`"Orissa"` → `"Odisha"`, `"Uttaranchal"` → `"Uttarakhand"`, `"NCT of Delhi"` → `"Delhi"`, `"Andaman & Nicobar Island"` → `"Andaman and Nicobar Islands"`).

### 3. `app/core/bns_crosswalk.py` — Bidirectional IPC ↔ BNS 2023 Translator
Contains a curated statutory mapping dictionary between legacy IPC sections and their Bharatiya Nyaya Sanhita (2023) equivalents — for example:

| Legacy IPC Section | New BNS 2023 Section | Offence |
|---|---|---|
| `302` | `103` | Murder |
| `307` | `109` | Attempt to Murder |
| `304B` | `80` | Dowry Death |
| `376` | `64` | Rape |
| `420` | `318(4)` | Cheating & Dishonestly Inducing Delivery of Property |
| `498A` | `85` | Cruelty by Husband or Relatives |

- `enrich_ipc_with_bns(ipc_list)` turns `["302", "307"]` into structured `{ipc, bns, offence}` cards served straight to the frontend drawer and Policy Insights!
- `lookup_bns_to_ipc(bns_sec)` works in reverse so when a **2024/2025 PDF** cites `"Section 103 BNS"`, our extractor automatically recognizes it as equivalent to IPC `302` (Murder)!

### 4. `app/core/state_populations.py` — Fair Per-Capita Math
Holds `STATE_POPULATION_MILLIONS` for all 36 Indian States & UTs and `compute_rate_per_10m(count, state)`:

```python
# Example: 189 cases in Uttarakhand (~11.8M people)
rate_per_10m = round((count / population_millions) * 10.0, 2)
# -> 160.17 cases per 10 million residents!
```

### 5. `app/db/database.py` & `app/db/models.py` — Fast Indexed SQLAlchemy 2.0 Schema
- **`database.py`** builds the SQLAlchemy engine with `pool_pre_ping=True` (crucial for serverless Neon PostgreSQL, because idle cloud connections drop and `pool_pre_ping` seamlessly reconnects instead of throwing a 500 error!).
- **`models.py`** defines 4 tables:
  1. **`legal_cases` (`LegalCase`)**: Stores 38 columns covering court metadata, parties, judgment date/year, full location provenance (`state`, `district`, `city`, `location_raw`, `location_confidence`, `location_method`, `location_context`), coordinates (`latitude`, `longitude`, `geo_precision`), crime/IPC/Acts/entities JSON, all 5 ML cluster columns (`cluster_kmeans`, `cluster_gmm`, `cluster_lda`, `cluster_dbscan`, `consensus_label`), and 4 dedup/audit columns (`file_hash`, `content_fingerprint`, `legal_key`, `batch_id`).
     - Includes **3 composite indexes** designed specifically for our map & filter queries:
       - `ix_cases_court_crime_state (court_level, primary_crime_label, state)`
       - `ix_cases_year_crime (judgment_year, primary_crime_label)`
       - `ix_cases_lat_lon (latitude, longitude)` — makes viewport bounding-box queries (`min_lat <= lat <= max_lat`) super fast!
  2. **`ingestion_batches` (`IngestionBatch`)**: Audit trail for batch PDF uploads & CLI runs (enables safe rollback!).
  3. **`system_state` (`SystemState`)**: Persistent key-value state storing `new_cases_since_last_cluster` and `last_auto_cluster_at` so counters survive server restarts.
  4. **`clustering_runs` (`ClusteringRun`)**: Stores comparative clustering metrics (Silhouette, CH, DB, Coverage %, Pairwise ARI/NMI, Top Terms).

### 6. `app/services/cleaners.py` — Keeping Text & Court Names Tidy
- `clean_court_name(raw)` collapses noisy headers (like `"HIGH COURT OF JUDICATURE AT ALLAHABAD, LUCKNOW BENCH"` or `"allahabad high court"`) into canonical court names (`"Allahabad High Court"`).
- `clean_ipc_sections()`, `clean_party_or_title()`, `parse_year()`, and `pick_primary_crime_label()` guarantee every case gets normalized metadata before saving.

### 7. `app/services/geocoder.py` — The 5-Step State-Scoped Indian Geocoder
This file is deceptively clever! Look at `IndiaGeocoder.resolve(state, district, city, raw)`:
1. **Normalize place keys (`norm_place_key`):** Strips Unicode accents and boilerplate words (`district`, `dist`, `state`, `city`, `town`, `union territory`) so `"Distt. Meerut"` and `"Meerut"` produce the exact same key `"meerut"`.
2. **5-Step Strict Priority Resolution:**
   - **Priority 1:** `(canon_state, city)` in `scoped_city_coords` → `geo_precision = "city"`
   - **Priority 2:** `(canon_state, district)` in `scoped_district_coords` → `geo_precision = "district"`
   - **Priority 3:** Global city match (only if state wasn't known!) → `geo_precision = "city"`
   - **Priority 4:** Global district match → `geo_precision = "district"`
   - **Priority 5:** `state_centroids[canon_state]` → `geo_precision = "state"`
   Why does **state-scoped priority** matter so much? Because India has famous duplicate district/city names (like **Hamirpur** in both Uttar Pradesh and Himachal Pradesh, or **Aurangabad** in both Maharashtra and Bihar)! Looking inside `canon_state` *first* stops cross-state jumps completely!
3. **Deterministic Coordinate Jitter (`deterministic_jitter`):**
   - If 400 Lucknow judgments all share exact coordinates `(26.8467, 80.9462)`, Leaflet stacks all 400 pins on top of each other so you can only ever click the top one!
   - Instead, we hash the case's unique key (`MD5`/`SHA-256`) into a tiny repeatable polar offset (~0.01°–0.04° radius). Every pin fans out visibly around Lucknow — AND lands on the exact same pixel on every reload!

### 8. `app/cli/import_legacy.py` & `app/cli/reclean_db.py` + `data/`
- **`import_legacy.py`**: Bulk-imports our Supreme Court (`27,483`) and High Court (`5,427`) `cases.jsonl` corpora + Excel/JSON clustering evaluation summaries, and can export a balanced `data/sample_cases.jsonl` (300 cases spanning all 36 states/UTs for instant zero-setup boot).
- **`reclean_db.py`**: Loops over every row in `legal_cases`, normalizes court names, re-disambiguates High Court locations strictly inside their territorial jurisdiction, and re-geocodes coordinates.

---

## Real Issues We Hit (and How We Tackled Them!)

### Bug 1: Missing Tripura! (35 States Instead of 36)
- **What went wrong:** Our original consolidated coordinate file had 35 Indian states/UTs — **Tripura** was completely missing, leaving an awkward uncolored hole in Northeast India!
- **How we fixed it:** Added Tripura's centroid and districts (West Tripura / Agartala, Gomati, North Tripura, South Tripura, Unakoti, Khowai, Sepahijala, Dhalai) into `data/india_places.json`, and locked it in with `test_all_36_states_including_tripura_present` in `tests/test_extraction.py`.

### Bug 2: GeoJSON Polygon Join Mismatches (`Jammu & Kashmir`, `Andaman & Nicobar`)
- **What went wrong:** On our first choropleth render, J&K and Andaman & Nicobar showed 0 cases even though hundreds of cases existed in SQLite, because the GeoJSON `ST_NM` strings didn't match our database state strings.
- **How we fixed it:** Canonicalized every polygon in `data/india_states.geojson` and wired `GEOJSON_STATE_ALIASES` inside both `IndiaGeocoder` and `_load_canonical_geojson()`. Now all **36 / 36** polygons join cleanly!

### Bug 3: The Classic String-vs-List Bug That Mislocated 2,621 High Court Cases!
- **What went wrong:** An older legacy script defined `COURT_TO_STATE_HINTS["Allahabad High Court"] = "Uttar Pradesh"` (a bare string instead of `["Uttar Pradesh"]`). When a loop did `for state in COURT_TO_STATE_HINTS[court]:`, Python iterated over individual characters `'U'`, `'t'`, `'t'`, `'a'`, `'r'`... completely breaking jurisdiction filtering and misplacing **2,621 High Court cases**!
- **How we fixed it:** Enforced `Dict[str, List[str]]` everywhere in `data/court_to_state.json` and `app/services/extractor.py`, then ran `python -m app.cli.reclean_db`, which cleaned **12,011 duplicate court names** and re-homed all **2,621 mislocated HC cases** into their true territorial states (**31,996 / 32,910** cases accurately geocoded across all 36 states/UTs!).

---

## Try It Yourself!

```bash
# Run the unit tests covering 36 states, Tripura, BNS crosswalk & court deduplication
pytest tests/test_extraction.py -v

# Inspect the live normalized database stats from the deployed cloud API
curl https://ashermustafa7-legal-backend.hf.space/api/health
```
