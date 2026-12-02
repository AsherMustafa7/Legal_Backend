# Feature 05 — Geospatial Semantic Zoom, Choropleth & Lawmaker Policy Analytics

Hey people! Now we're onto the part that turns 32,910 rows in PostgreSQL into a butter-smooth interactive map of India and an executive dashboard for lawmakers: `feature/analytics-and-geo-api` + the **Semantic Zoom** backend from `feature/dedup-batch-ingestion-and-semantic-zoom`!

Stop and think for a second: we have **32,910** court judgments (**31,996** with exact lat/lon coordinates!). If your backend naively returned all 31,996 JSON rows the second someone opened the webpage:
- Every page load would download **~20 MB of JSON** across the internet from Hugging Face Spaces!
- Leaflet would choke trying to draw 31,996 DOM/SVG markers simultaneously!

Let's see how we made 32,910 cases feel **instant** — transferring just **~5 KB** on initial load!

---

## How Semantic Zoom + Viewport Clipping Works

Instead of dumping the whole database at once, the backend serves **three levels of geospatial detail** depending on how close the user has zoomed in:

```text
  User's Map Zoom        Endpoint Called                                  Payload Size
  ─────────────────────────────────────────────────────────────────────────────────────
  Zoom <= 5 (All India)  GET /api/map/clusters?level=state                36 rows (~5 KB!)
                         SQL groups all matching cases by `state` ->
                         centroid + count + dominant crime + hex color!

  Zoom 6..8 (Regional)   GET /api/map/clusters?level=district             ~150-600 rows (~40 KB)
                         SQL groups matching cases by `(state, district)` ->
                         district bubbles colored by dominant crime!

  Zoom >= 9 (Local)      GET /api/map/cases?min_lat=...&max_lat=...       Only pins on screen!
                         Uses composite index `ix_cases_lat_lon` to return
                         ONLY individual clickable cases inside your viewport!
```

And every single one of those endpoints shares the **exact same filter helper** (`_apply_case_filters()`), so whether you filter by `court_level=Supreme Court`, `crime_label=murder`, `ipc_section=302`, `year_from=2010`, or `search=Lucknow`, the state bubbles, district bubbles, individual pins, AND choropleth shading all stay 100% in sync!

---

## Deep File-by-File Walkthrough

### 1. `app/routers/geospatial.py` (~463 lines)
- **`_load_canonical_geojson()` (`@lru_cache(maxsize=1)`):**
  - Reads `data/india_states.geojson` once into memory, attaches `props["canonical_state"]` using `GEOJSON_STATE_ALIASES`, and serves it via `GET /api/map/geojson`.
- **`_apply_case_filters(stmt, ...)`:**
  - The shared SQLAlchemy query filter builder! Handles:
    - `court_level` (`Supreme Court` | `High Court`), `court_name`, `state`,
    - Multi-select `crime_labels` (matches EITHER `primary_crime_label` OR presence inside `crime_labels_json`!),
    - `ipc_section` (strips `"IPC"` / `"Section"` cleanly so typing `"302"`, `"IPC 302"`, or `"Section 302"` all work!),
    - `year_from` / `year_to`,
    - Full-text `search` (`ILIKE` across `case_title`, `district`, `city`, `court_name`, and `summary`).
- **`GET /api/map/clusters?level=state|district`:**
  - Runs SQL aggregation grouped by `state` (or `state, district`), calculates average lat/lon (falling back cleanly to `IndiaGeocoder.state_centroids` for crisp state bubble placement!), computes dominant crime category + color, and returns `{level, total_cases, num_clusters, clusters}`.
- **`GET /api/map/cases`:**
  - Applies `_apply_case_filters()` + optional bounding box (`min_lat`, `max_lat`, `min_lon`, `max_lon`) + `limit` (default `2500`, max `8000`) and selects only the lightweight map columns (`id`, `case_title`, `court_level`, `latitude`, `longitude`, `primary_crime_label`, `ipc_sections`, etc.) — intentionally skipping heavy `summary` and `entities_json` blobs until a user actually clicks a pin!
- **`GET /api/map/choropleth`:**
  - Computes per-state statistics across all **36 Indian States & UTs**: `total_cases`, `population_millions`, **`cases_per_10m`** (via `compute_rate_per_10m`), `dominant_crime`, `supreme_court_count`, `high_court_count`, and `top_crimes`!
- **`GET /api/cases/{case_id}`:**
  - The rich inspection endpoint powering `CaseDetailDrawer.tsx`! Parses all JSON columns, attaches live **IPC ↔ BNS 2023 crosswalk cards** via `enrich_ipc_with_bns()`, includes full **location provenance** (`location_method`, `location_confidence`, `location_context`), and returns stamped **ML cluster & consensus labels**!

### 2. `app/routers/analytics.py`
- **`GET /api/analytics/filters`:**
  - Queries live database facets: total & geocoded counts, court-level totals, top canonical courts, all 36 states with counts, all 50+ crime categories sorted by count (with display names & colors), min/max judgment years, and runtime `ollama_available` / `spacy_available` flags.
- **`GET /api/analytics/insights`:**
  - Aggregates the entire **Lawmaker Regional Policy Insights** report in one fast SQL-backed response:
    - Executive KPI summary,
    - Top states ranked by **both** raw count and `cases_per_10m` population rate,
    - Top crime categories and top IPC sections (enriched with BNS 2023 equivalents!),
    - Multi-decade filing timeline (`1980–2025`),
    - Auto-generated regional legislative briefs pointing out dominant crime clusters per Indian region.

### 3. `app/main.py`
- Wires `CORSMiddleware` from `settings.cors_origin_list`, registers all 5 routers (`geospatial`, `analytics`, `extraction`, `clustering`, `ingestion`), runs `init_db()` + sample auto-seed during lifespan startup, and serves `GET /api/health`.

---

## Real Issues We Hit (and How We Tackled Them!)

### Bug 1: Sending 32,910 Full Case Rows Over Slow Cloud Links
- **What went wrong:** Before Semantic Zoom, fetching raw pins on zoom-out meant transferring megabytes of JSON and rendering thousands of overlapping dots across India.
- **How we fixed it:** Introduced `GET /api/map/clusters?level=state|district` + viewport bounding-box params (`min_lat/max_lat/min_lon/max_lon`) indexed by `ix_cases_lat_lon`. Initial load dropped from megabytes to **~5 KB** (36 state bubbles)!

### Bug 2: Multi-Label Crimes Getting Missed When Filtering Only `primary_crime_label`
- **What went wrong:** A case involving both **Murder (`302`)** and **Arms Act** had `primary_crime_label = "murder"`, so filtering by `arms_and_weapon_offences` missed it!
- **How we fixed it:** In `_apply_case_filters()` (lines 55–59 of `app/routers/geospatial.py`), every crime filter checks `OR(primary_crime_label IN (...), crime_labels_json CONTAINS '"<slug>"')`, catching both primary AND secondary offences accurately!

### Bug 3: Keeping Historical 1980–2023 Cases Useful Under BNS 2023
- **What went wrong:** 99% of historical judgments cite legacy IPC sections, yet modern Indian lawmakers and lawyers work with BNS 2023.
- **How we fixed it:** Enriched `GET /api/cases/{id}` and `GET /api/analytics/insights` dynamically via `enrich_ipc_with_bns()`, giving instant side-by-side IPC ↔ BNS 2023 mappings without duplicating static text across 32,910 rows!

---

## Try It Yourself!

```bash
# Fetch the 36 live state Semantic Zoom bubbles (tiny ~5KB response!)
curl "https://ashermustafa7-legal-backend.hf.space/api/map/clusters?level=state"

# Fetch Raw + Per-10M-Population choropleth stats for Murder cases
curl "https://ashermustafa7-legal-backend.hf.space/api/map/choropleth?crime_label=murder"

# Fetch full Lawmaker Policy Insights
curl "https://ashermustafa7-legal-backend.hf.space/api/analytics/insights"
```
