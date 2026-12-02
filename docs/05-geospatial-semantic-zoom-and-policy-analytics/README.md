# Feature 05 — Geospatial Semantic Zoom, Choropleth & Lawmaker Policy Analytics

Hey people! Now we're onto `feature/analytics-and-geo-api` + the **Semantic Zoom** backend from `feature/dedup-batch-ingestion-and-semantic-zoom`!

Picture this: you've got **32,910** Indian legal judgments (31,996 geocoded!) sitting in your database, and a researcher opens the India Crime Map on their browser. If your API naively runs `SELECT * FROM legal_cases` and blasts 32,910 JSON objects over the wire on page load... goodbye browser tab!

That's where **Semantic Zoom** and **server-side geospatial aggregation** come in — and honestly, it's one of the cleanest architectural wins in the whole stack.

---

## What Problem Does This Feature Solve?

1. **Instant map rendering at national scale:** Instead of downloading 32,910 raw markers on zoom-out, the backend dynamically aggregates cases into **36 State/UT bubbles** at national zoom, **District bubbles** at regional zoom, and **viewport-clipped pins** (`min_lat/max_lat/min_lon/max_lon`) only when you zoom right into a city or district!
2. **Fair state-to-state comparison (Raw vs Per-10M Population):** Raw crime counts always highlight huge states like Uttar Pradesh and Maharashtra; our choropleth endpoint computes both `count` and `cases_per_10m` using `app/core/state_populations.py` so lawmakers can spot high per-capita hotspots in smaller states and UTs too!
3. **Actionable legislative intelligence:** Summarizes dominant crimes by region, IPC + BNS 2023 statutory frequency, court hierarchy split (Supreme Court vs High Courts), and 1980–2025 multi-decade trends.

---

## File-by-File Breakdown

- **`app/routers/geospatial.py`**
  - `GET /api/map/geojson`: Serves the canonical 36-feature `data/india_states.geojson` state polygons directly to Leaflet.
  - `GET /api/map/clusters?level=state|district`: Powers **Semantic Zoom**! Aggregates filtered cases in SQL by `state` (36 clusters) or `(state, district)`, returning cluster centroid (`latitude`, `longitude`), `case_count`, dominant crime category (`top_crime`), and crime breakdown — all in a tiny JSON response (~5 KB instead of 25 MB!).
  - `GET /api/map/cases`: Supports every filter (`court_level`, `court_name`, `crime_label`, `state`, `ipc_section`, `year_from`, `year_to`, `search`) **plus** viewport bounding-box params (`min_lat`, `max_lat`, `min_lon`, `max_lon`) and `limit` so zoomed-in map views only fetch cases visible inside the user's current screen!
  - `GET /api/map/choropleth`: Computes per-state counts, dominant crime, state population, and `cases_per_10m` across all 36 Indian States & UTs.
  - `GET /api/cases/{case_id}`: Full Case Detail endpoint — returns parsed JSON fields (`crime_labels`, `ipc_sections`, `acts`, `keywords`, `entities`, `extraction_tiers`), location provenance (`location_method`, `location_confidence`, `location_context`), live **IPC ↔ BNS 2023 crosswalk mappings**, and stamped **ML cluster & consensus labels**.
- **`app/routers/analytics.py`**
  - `GET /api/analytics/filters`: Returns dynamic filter facets (states, canonical courts, crime counts, year min/max) so dropdowns and crime pills always reflect the exact live database.
  - `GET /api/analytics/insights`: Generates the **Lawmaker Regional Policy Insights** payload — KPI totals, top states (both raw and per-10M pop), top crimes, top IPC sections enriched with BNS 2023 equivalents, multi-decade timeline, and structured regional policy briefs!
- **`app/main.py`**
  - FastAPI app entrypoint: configures `CORSMiddleware` from `settings.cors_origin_list`, runs `init_db()` + optional 300-case sample auto-seed on lifespan startup, mounts all 5 API routers (`geospatial`, `analytics`, `extraction`, `clustering`, `ingestion`), and serves `GET /api/health` (reporting live `total_cases`, `ollama_available`, and `spacy_available`).
- **`tests/test_api.py` & `tests/test_dedup_and_zoom.py`**
  - End-to-end `TestClient` tests verifying GeoJSON loading, choropleth `cases_per_10m`, state/district Semantic Zoom clusters, viewport bounding-box filtering, case details, filter facets, and policy insights.

---

## Real Issues We Hit (and How We Tackled Them!)

### 1. Slow Page Loads Before Semantic Zoom
- **What went wrong:** Early prototypes fetched thousands of raw markers on initial load — fine for 300 sample cases, sluggish for 32,910 cases (especially across the internet from Hugging Face Spaces + Neon!).
- **How we tackled it:** Built `GET /api/map/clusters?level=state|district` + bounding-box query parameters (`min_lat`, `max_lat`, `min_lon`, `max_lon`) on `GET /api/map/cases`, backed by our composite SQL index `ix_cases_lat_lon`. Now initial map load transfers just **36 state cluster objects** and renders almost instantaneously!

### 2. Case Detail IPC Strings Needed Live BNS 2023 Enrichment
- **What went wrong:** Historical Supreme Court and High Court cases from 1980–2023 naturally only cite IPC sections (since the Bharatiya Nyaya Sanhita took effect in 2024).
- **How we tackled it:** Rather than hardcoding duplicate BNS text into 32,910 rows, `GET /api/cases/{id}` and `GET /api/analytics/insights` dynamically enrich extracted IPC/BNS lists on the fly through `app/core/bns_crosswalk.py` — keeping the DB lean while showing crisp IPC ↔ BNS mappings everywhere in the UI!
