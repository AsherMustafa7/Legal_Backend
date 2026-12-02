# Feature 03 — Indian Legal Gatekeeper, 3-Layer Deduplication & Batch Ingestion

Hey people! Now we're onto the bouncer + quality-control team of NyayaGeo: `feature/dedup-batch-ingestion-and-semantic-zoom` (the dedup & CLI batch side) + the **Indian Legal Authenticity Gatekeeper** and **Public Multi-PDF Batch Upload** from `feature/cloud-deploy-gatekeeper-and-threshold-clustering`!

Now picture this: you put a shiny public **"Upload PDFs & Save to Live Map"** button on the internet. What happens within 5 minutes of sharing your link?
1. Someone tests it by uploading their resume, a paneer butter masala recipe, or a grocery bill just to see if your AI breaks.
2. Someone else uploads the exact same High Court PDF twice — or uploads a freshly downloaded copy of a 2019 case that's *already* sitting in our 32,910-case legacy database!
3. Or a researcher batch-imports 1,000 PDFs locally and realizes they pointed at the wrong folder and wants an instant undo button!

Sounds like a lot of edge cases, right? Nope — let's walk through how we solved ALL three cleanly in under 5 milliseconds per document!

---

## Part 1: How the `<5ms` Indian Legal Authenticity Gatekeeper Works

Before a single uploaded PDF ever touches our geocoder or Neon PostgreSQL, `app/services/legal_validator.py` inspects **Page 1** (the first `6,000` characters) and scores **3 independent legal signal groups**:

| Signal Group | What It Looks For (Regex) | Points |
|---|---|---|
| **1. Indian Judicial Authority (`COURT_HEADER_RE`)** | `Supreme Court of India`, `High Court of/at ...`, `District Court`, `Sessions Judge`, `Hon'ble Justice`, `Coram:`, `Criminal Appeal`, `Writ Petition`, `Special Leave Petition`, `Bail Application` | **+3** (`indian_court_header`) |
| **2. Adversarial Case Structure (`CASE_STRUCTURE_RE` + `VS_PARTY_RE`)** | `Petitioner`, `Respondent`, `Appellant`, `Accused`, `State of ...`, `Union of India`, `Judgment`, `Learned Counsel`, `FIR No.`, `Police Station`, `Conviction`, `Acquittal` + `vs.` / `versus` in the first 2,500 chars | **+2** (`>=2` hits) or **+1** (`1` hit), plus **+1** for `vs.` |
| **3. Indian Statutory Codes (`INDIAN_STATUTE_RE`)** | `Indian Penal Code` / `IPC`, `Bharatiya Nyaya Sanhita` / `BNS`, `CrPC`, `BNSS`, `CPC`, `Constitution of India`, `POCSO`, `NDPS Act`, `PMLA`, `Arms Act`, `NI Act`, `Section <N>`, `Article <N>` | **+2** (`>=2` hits) or **+1** (`1` hit) |

**Pass Rule:** A document must have at least `80` characters, reach **`score >= 4`**, AND contain either an `indian_court_header` OR both `legal_case_structure` + an Indian statute reference.
- **Resume / Recipe / Invoice / Workout Plan:** Scores `0` or `1` → **Rejected immediately with HTTP `422`** and a friendly explanation!
- **Real Indian Court Judgment:** Easily scores `6–8` in `<5ms` → **Green light!**

---

## Part 2: How 3-Layer Deduplication + Smart Enrichment Works

Once a valid judgment passes extraction, `app/services/dedup.py` checks **3 increasingly intelligent layers** before inserting a new row:

```text
  Incoming Extracted Case
         │
         ▼
  [Layer 1] Exact `file_hash` = SHA-256(raw PDF bytes)
     └── Match? Exact byte-for-byte same file uploaded again!
         │ (no match)
         ▼
  [Layer 2] `content_fingerprint` = SHA-256(NFKD-normalized first 4,000 chars)
     └── Match? Same judgment saved with a different filename or re-printed PDF!
         │ (no match)
         ▼
  [Layer 3] `legal_key` = "{court_name[:60]}|{case_title[:140]}|{date_or_year[:32]}"
     └── Match? Same historical case already imported from our 32,910-case legacy JSONL!
         │
         ├──► IF MATCHED ON ANY LAYER:
         │      1. Backfill missing `file_hash` / `content_fingerprint` / `legal_key` on the old row
         │         (so any future re-upload hits Layer 1 instantly!)
         │      2. Check if the new upload IMPROVES the old row:
         │           • old row had no coordinates (`latitude is None`), OR
         │           • old row missed `district` and new upload found one, OR
         │           • `new_confidence > old_confidence + 0.08`, OR
         │           • old row was `unlabeled` and new upload found a crime label!
         │         ──► YES: Update existing row in place → return action = "enriched"!
         │         ──► NO:  Keep existing row untouched   → return action = "duplicate_skipped"!
         │
         └──► NO MATCH ON LAYERS 1–3:
                Insert brand-new `LegalCase` row → return action = "inserted"!
                (ONLY "inserted" cases increment the 50-case auto-recluster counter!)
```

Think about how cool that **Smart Enrichment** logic is: if someone uploads a clean 2025 PDF of a case whose legacy JSONL record was missing a district or had low confidence, NyayaGeo **doesn't create a duplicate AND doesn't throw away the better info** — it upgrades the existing row right in place!

---

## Deep File-by-File Walkthrough

### 1. `app/services/legal_validator.py`
- Implements `validate_indian_legal_document(text) -> {is_valid, score, matched_signals, reason}`.
- Zero ML models, zero network calls — pure compiled Python regexes on the first 6,000 characters (`<5ms`).

### 2. `app/services/dedup.py`
- `compute_file_hash(raw_bytes)`: SHA-256 hex digest of raw PDF bytes (Layer 1).
- `compute_content_fingerprint(text)`: NFKD Unicode-normalized, lowercased, punctuation-stripped SHA-256 of the first 4,000 characters (Layer 2).
- `compute_legal_key(court_name, case_title, judgment_date, judgment_year)`: Canonical composite key (Layer 3).
- `find_existing_duplicate(db, file_hash, content_fingerprint, legal_key)`: Indexed SQL lookups checking Layers 1 → 2 → 3 in order.
- `upsert_extracted_case(db, result, ...)`: Runs dedup, smart enrichment, deterministic jitter, and inserts/updates cleanly, returning `{action, case_id, match_layer}`.

### 3. `app/routers/extraction.py` (`POST /api/extract/batch`)
- Accepts `files: List[UploadFile]` (up to `MAX_BATCH_UPLOAD_FILES = 20`, each `<= 10 MB`), `save_to_db`, `use_ollama`, and `validate_legal`.
- Processes every PDF **completely in memory** (zero temp files left on Hugging Face Space disk!).
- Creates an `IngestionBatch` audit row when `save_to_db=True`, tracks per-file outcomes (`inserted`, `enriched`, `duplicate_skipped`, `rejected_non_legal`, `preview_only`, `error`), increments the auto-recluster counter by **only** the newly `inserted` count, and returns both `summary` counters and the full per-file `items` array!

### 4. `app/routers/ingestion.py`
- `GET /api/ingestion/batches`: Lists the 50 most recent `IngestionBatch` audit logs.
- `DELETE /api/ingestion/batches/{batch_id}`: Protected by `_require_admin_if_configured` (`X-Admin-Key` header) — calls `rollback_ingestion_batch(db, batch_id)` to delete every case inserted by that batch and flip its status to `"rolled_back"`.

### 5. `app/cli/ingest_pdfs.py`
- High-speed local CLI batch ingestor for folders of hundreds or thousands of raw PDFs!
- Supports:
  - `--dir "D:\path\to\pdfs"` + `--workers 4` (parallel `ThreadPoolExecutor` PDF parsing),
  - `--rollback <batch_id>` (instant undo!),
  - `--backfill-keys` (computes and saves `legal_key` on all existing rows in `legal_cases` — we ran this across all **32,910** legacy rows so future uploads deduplicate against historical JSONL imports!).

### 6. `tests/test_dedup_and_zoom.py` & `tests/test_gatekeeper_and_threshold.py`
- Proves all 3 dedup layers + enrichment, verifies batch idempotency + rollback, and proves resumes, recipes, grocery invoices, and fitness schedules get rejected with `422` while authentic Indian court orders pass!

---

## Real Issues We Hit (and How We Tackled Them!)

### Bug 1: Windows `ProcessPoolExecutor` `<stdin>` Crash During Parallel Batch Ingestion
- **What went wrong:** Our first `app/cli/ingest_pdfs.py` used `ProcessPoolExecutor` to parse PDFs across CPU cores. On Windows, Python uses `spawn` instead of `fork`, which crashed when invoked from certain module/shell contexts trying to pickle worker functions or re-import `<stdin>`.
- **How we fixed it:** Because `PyMuPDF` runs in compiled C/C++ (MuPDF) and releases Python's GIL while parsing PDFs, switching to **`ThreadPoolExecutor`** gave us smooth multi-core speed on Windows with zero pickling bugs!
- **Real-world proof:** We tested it on **25 real Allahabad High Court PDFs**:
  - **Run 1:** `4 inserted, 10 enriched (upgraded legacy rows!), 11 duplicate_skipped`
  - **Run 2 (re-running exact same 25 PDFs):** `0 inserted, 0 enriched, 25/25 duplicate_skipped` — 100% idempotent! Then `--rollback` cleanly removed the 4 test inserts!

### Bug 2: Historical 32,910 JSONL Cases Had No Raw PDF Bytes for Layer 1
- **What went wrong:** Because our 32,910 historical cases came from `cases.jsonl` rather than raw `.pdf` files, `file_hash` and `content_fingerprint` were `NULL` on those rows — meaning uploading a real PDF of an old case could bypass Layers 1 & 2!
- **How we fixed it:** Built **Layer 3 (`legal_key`)** + `--backfill-keys`, backfilling `legal_key` on all 32,910 rows. Even better: the first time a real PDF matches a legacy row on Layer 3, `upsert_extracted_case()` also **backfills** its `file_hash` and `content_fingerprint` onto that row so any future upload hits Layer 1 in <1ms!

---

## Try It Yourself!

```bash
# Run Gatekeeper, 3-layer dedup, batch idempotency & rollback tests
pytest tests/test_dedup_and_zoom.py tests/test_gatekeeper_and_threshold.py -v

# Watch the live Gatekeeper reject a non-legal grocery invoice with HTTP 422!
curl -i -X POST "https://ashermustafa7-legal-backend.hf.space/api/extract/text" \
  -H "Content-Type: application/json" \
  -d '{"text":"Monthly Grocery Invoice #4421: Apples $5, Bread $3, Milk $4, Olive Oil $12. Total payable $24.00. Thank you for shopping!","save_to_db":false}'
```
