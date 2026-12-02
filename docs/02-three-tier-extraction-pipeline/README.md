# Feature 02 — 3-Tier Legal PDF & Text Extraction Pipeline

Hey people! Ready for the NLP heart of NyayaGeo? Let's dive into `feature/extraction-pipeline`!

Now you might look at a 30-page Indian High Court judgment PDF — full of `"IN THE HIGH COURT OF JUDICATURE AT..."` headers, `"Criminal Appeal No. 412 of 2024"`, `"u/s 302/307/34 IPC"`, `"P.S. Kotwali, Distt. Hamirpur"`, Latin phrases, and weird scan formatting — and think *"Whoa, extracting structured metadata and exact crime locations from that without burning OpenAI credits on every single page sounds impossible!"*

Believe me, it's actually super approachable once you split it into **3 smart, cascading tiers** — where Tier 1 does 90%+ of the work deterministically in ~10 milliseconds, and Tiers 2 & 3 only step in when you want extra firepower!

---

## Why Naive Legal Extraction Fails (Two Classic Indian Court Traps!)

Before we look at the files, let's see why generic NER or off-the-shelf regex falls flat on Indian judgments:

1. **Trap #1 — The High Court Bench-Seat Trap:**
   Every single judgment from Himachal Pradesh starts with:
   > `"IN THE HIGH COURT OF HIMACHAL PRADESH AT SHIMLA"`
   Even if the actual crime happened in **District Hamirpur** or **District Kangra**! A naive extractor sees `"Shimla"` right at the top and maps the entire state's crime to Shimla.
2. **Trap #2 — Same District Name, Different State:**
   Suppose a judgment says `"Sessions Judge, District Hamirpur"`. Which Hamirpur is it?!
   - **Hamirpur, Uttar Pradesh** (under Allahabad High Court), OR
   - **Hamirpur, Himachal Pradesh** (under Himachal Pradesh High Court)?!
   If you don't check **which court issued the judgment** (or for Supreme Court appeals, **which High Court the appeal came from**), you'll drop UP cases in Himachal and vice versa!

Our pipeline solves **both** traps cleanly!

---

## Step-by-Step Cascade Walkthrough

Let's trace a real PDF from raw bytes to structured JSON:

```text
  Step 0: PDF Bytes ──► extract_text_from_pdf_bytes()
     1) PyMuPDF (`fitz`) — C-speed digital PDF text extraction (~5ms)
     2) pdfplumber       — fallback if PyMuPDF returns < 40 chars
     3) Tesseract OCR    — optional `pdf2image` + `pytesseract` for image-only scans

  Step 1: [Tier 1] Deterministic Legal Regex + Court-Aware Location Disambiguator
     • Detects court_name (`COURT_RE`) & court_level (`Supreme Court` vs `High Court`)
     • Extracts case_title, petitioner, respondent (`CASE_TITLE_RE`)
     • Extracts judgment_date (`DATE_REGEXES`) & judgment_year
     • Extracts legacy IPC sections (`SECTION_RE`) AND new BNS 2023 sections (`BNS_SECTION_RE`)
     • Maps BNS ↔ IPC via `bns_crosswalk.py` & classifies crime labels via `seed_map.json`
     • Calls `resolve_court_jurisdiction()` to narrow target Indian state(s):
         - High Court    ──► territorial state list from `COURT_KEYWORD_TO_STATES` / `court_to_state.json`
         - Supreme Court ──► inspects first 4,500 chars for appealed High Court or `"State of <X>"`
     • Calls `detect_court_aware_location()` to score candidate cities/districts:
         - Boosts (+3.0) places anchored by `"District"`, `"Distt."`, `"Police Station"`, `"P.S."`, `"Sessions Judge"`
         - Penalizes (-2.0) bench-seat headers (`"HIGH COURT ... AT <CITY>"`, `"BENCH AT <CITY>"`)
     • Geocodes winner via `IndiaGeocoder.resolve()` with strict state-scoped priority!

  Step 2: [Tier 2 — Optional] spaCy NER (`en_core_web_sm`)
     • Loaded lazily once (`get_spacy_nlp()`). If not installed (like our lean cloud server), skips silently!
     • When installed, extracts `PERSON`, `GPE`, `ORG` entities and gives GPE-confirmed places a scoring boost.

  Step 3: [Tier 3 — Optional] Local Ollama LLM Fallback
     • Checked via 30-second cached ping (`is_ollama_available()` -> `GET http://127.0.0.1:11434/api/tags`, 0.3s timeout).
     • Only triggers if `use_ollama=True` AND `location_confidence < 0.65` (or crime labels are empty).
     • Asks local Llama (`llama3.2`) for JSON `{state, district, city, crime_category}` — if Ollama isn't running, skips with zero error!
```

---

## Deep File-by-File Walkthrough

### 1. `app/services/extractor.py` (~802 lines — The Extraction Engine)
Let's peek at the key building blocks inside `extractor.py`:
- **Compiled Legal Regexes (lines 81–120):**
  - `CASE_TITLE_RE`: Captures `(?P<p1>...) v(?:s\.?|ersus) (?P<p2>...)` using strict horizontal spaces `[ \t]` so party names never accidentally bleed across line breaks!
  - `COURT_RE`: Recognizes Supreme Court of India, all 25 Indian High Courts (`HIGH COURT OF JUDICATURE AT...`, `HIGH COURT FOR THE STATE OF...`), District Courts, and Sessions Judges.
  - `SECTION_RE` & `BNS_SECTION_RE`: Captures multi-section citations like `"u/s 302, 307 and 34 IPC"` AND new 2024+ `"Section 103(1) of the Bharatiya Nyaya Sanhita"` citations!
  - `EXPLICIT_PLACE_PATTERNS`: Directly hunts for `"District: <Name>"`, `"P.S. <Name>"`, `"Police Station <Name>"`, and `"Tehsil: <Name>"` because in Indian criminal judgments, the Police Station and District lines almost always name the exact crime location!
- **`COURT_KEYWORD_TO_STATES` (lines 123–189):**
  - Maps every Indian High Court and bench city to an **ordered list** of territorial jurisdiction states — including multi-state High Courts! For example:
    - `"BOMBAY"` → `["Maharashtra", "Goa", "Dadra and Nagar Haveli and Daman and Diu"]`
    - `"GAUHATI"` → `["Assam", "Arunachal Pradesh", "Nagaland", "Mizoram"]`
    - `"PUNJAB"` → `["Punjab", "Haryana", "Chandigarh"]`
    - `"CALCUTTA"` → `["West Bengal", "Andaman and Nicobar Islands"]`
- **`extract_text_from_pdf_bytes(pdf_bytes)`:** Runs `PyMuPDF` → `pdfplumber` → optional `pytesseract` OCR and returns `(text, backend_name)`.
- **`resolve_court_jurisdiction(text, court_level, court_name)`:** Returns the narrowed candidate state list for both High Court and Supreme Court judgments.
- **`detect_court_aware_location(text, court_level, court_name, gpe_set)`:** Scores every candidate district/city inside the prioritized jurisdiction states first (applying the incident boost & bench-seat penalty), falling back globally only if no jurisdiction match is found, and records full **provenance** (`method`, `confidence`, `context` snippet showing the exact surrounding words in the judgment!).
- **`extract_case_from_text(text, file_name, use_ollama)`:** Orchestrates Tiers 1 → 2 → 3, builds the IPC ↔ BNS crosswalk, geocodes coordinates, records `extraction_tiers` (e.g. `["tier1_regex_gazetteer"]`), and returns the complete structured response dict.

### 2. `app/routers/extraction.py` — HTTP API Layer
Exposes three endpoints backed by `extractor.py`:
- `POST /api/extract/text`: Accepts JSON `{text, file_name, use_ollama, save_to_db, validate_legal}`.
- `POST /api/extract/pdf`: Accepts `multipart/form-data` single `.pdf` upload (`<= 10 MB`), reads bytes completely in memory, extracts text, validates legality, extracts structured metadata, and optionally persists with 3-layer dedup.
- `POST /api/extract/batch`: Accepts up to 20 `.pdf` files in one upload (covered in depth in Feature 03!).

### 3. `tests/test_extraction.py` — Automated Disambiguation Proof
Contains focused regression tests so no future edit can break our disambiguation math:
- `test_hc_disambiguation_hamirpur_allahabad_vs_himachal`: Proves identical `"District Hamirpur"` text resolves to **Uttar Pradesh** under Allahabad HC and **Himachal Pradesh** (beating `"AT SHIMLA"`!) under Himachal Pradesh HC!
- `test_supreme_court_appealed_high_court_disambiguation`: Proves a Supreme Court appeal arising from the High Court of Judicature at Madras resolves to **Tamil Nadu**!
- `test_bns_2023_crosswalk_and_detection`: Proves `"Section 103 BNS"` maps back to IPC `302` (`murder`).

---

## Sample Output JSON (What a Single Extraction Looks Like)

```json
{
  "court_level": "High Court",
  "court_name": "High Court of Himachal Pradesh",
  "case_title": "Suresh Kumar vs State of Himachal Pradesh",
  "judgment_year": 2024,
  "primary_crime_label": "murder",
  "ipc_sections": ["302", "307"],
  "ipc_bns_mappings": [
    { "ipc": "302", "bns": "103", "offence": "Murder" },
    { "ipc": "307", "bns": "109", "offence": "Attempt to Murder" }
  ],
  "location": {
    "state": "Himachal Pradesh",
    "district": "Hamirpur",
    "latitude": 31.6862,
    "longitude": 76.5213,
    "geo_precision": "district",
    "confidence": 0.92,
    "method": "hc_jurisdiction_district_match",
    "context": "...arising out of Sessions Trial at District Hamirpur, P.S. Nadaun..."
  },
  "extraction_tiers": ["tier1_regex_gazetteer"]
}
```

---

## Real Issues We Hit (and How We Tackled Them!)

### Bug 1: `"AT SHIMLA"` Beating `"District Hamirpur"` in Himachal Pradesh Judgments!
- **What went wrong:** When we wrote our first Hamirpur test case, the judgment header read `"IN THE HIGH COURT OF HIMACHAL PRADESH AT SHIMLA"`, and the body read `"Sessions Judge, District Hamirpur"`. Both Shimla and Hamirpur appeared once inside Himachal Pradesh, so Shimla (appearing earlier in the document!) kept winning!
- **How we fixed it:** Added context-aware scoring weights in `detect_court_aware_location()`:
  - **Incident / Trial Boost (`+3.0`):** Triggered when a place sits right next to `"District"`, `"Distt."`, `"Police Station"`, `"P.S."`, or `"Sessions Judge"`.
  - **Bench-Seat Penalty (`-2.0`):** Triggered when a place sits inside `"HIGH COURT ... AT <CITY>"` or `"BENCH AT <CITY>"`.
  Result: `District Hamirpur` now beats `AT SHIMLA` every single time!

### Bug 2: `CASE_TITLE_RE` Swallowing Header Lines Across Newlines
- **What went wrong:** Originally our `Petitioner vs. Respondent` regex used `\s+`, which matches `\n` too! When a PDF had `"IN THE HIGH COURT OF ALLAHABAD\nRamesh Kumar vs State of U.P."`, `\s` jumped across the newline and polluted `petitioner` with court-header words!
- **How we fixed it:** Changed `\s` to strict horizontal whitespace `[ \t]` inside `CASE_TITLE_RE` (line 82 of `app/services/extractor.py`) so party names never cross line boundaries.

### Bug 3: Slow Health Checks When Ollama Wasn't Running
- **What went wrong:** Every call to `/api/health` or `/api/analytics/filters` probed `http://127.0.0.1:11434/api/tags` — if you didn't cache it or keep the timeout tiny, every request could stall waiting on a dead port!
- **How we fixed it:** Added a 30-second monotonic cache `_OLLAMA_CACHE` with a crisp `0.3s` timeout AND a master `OLLAMA_ENABLED=false` cloud toggle so Hugging Face Spaces skips the probe in 0 milliseconds!

---

## Try It Yourself!

```bash
# Test live extraction against your cloud API (preview only, save_to_db=false)
curl -X POST "https://ashermustafa7-legal-backend.hf.space/api/extract/text" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "IN THE HIGH COURT OF HIMACHAL PRADESH AT SHIMLA\nCriminal Appeal No. 412 of 2024\nSuresh Kumar vs State of Himachal Pradesh\nJUDGMENT: Convicted under Section 302 IPC for murder at District Hamirpur.",
    "use_ollama": false,
    "save_to_db": false
  }'
```
