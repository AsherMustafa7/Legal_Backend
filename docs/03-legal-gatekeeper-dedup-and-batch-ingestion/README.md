# Feature 03 — Indian Legal Gatekeeper, 3-Layer Deduplication & Batch Ingestion

Hey people! Now we're onto one of my favorite defensive engineering features in the whole repo: `feature/dedup-batch-ingestion-and-semantic-zoom` + the **Legal Authenticity Gatekeeper** from `feature/cloud-deploy-gatekeeper-and-threshold-clustering`.

Now think about what happens the moment you deploy a public PDF upload button on the internet:
1. Someone *will* try uploading their resume, a restaurant menu, or a grocery invoice just to see what happens.
2. Someone else *will* upload the exact same High Court PDF three times — or upload a cleaner scanned copy of a case that already exists in our 32,910-case legacy database!

If you don't guard against both, your live crime map turns into garbage fast. Sounds tricky? Not at all — let's see how we locked it down in under 5 milliseconds per file!

---

## What Problem Does This Feature Solve?

1. **Keeping non-legal junk out:** Reject non-Indian-legal PDFs/texts immediately with HTTP `422` and a clear human-readable reason, before they ever touch the database or geocoder.
2. **Preventing duplicate cases (even across different filenames or scans!):** Recognize duplicates across three increasingly smart layers — and when a *better* copy of an existing case arrives, **enrich** the existing row instead of duplicating or throwing it away!
3. **Safe bulk ingestion + rollback:** Let researchers ingest hundreds/thousands of PDFs via CLI (or up to 20 PDFs at a time via the public web UI) with full batch audit logs and one-click admin rollback.

---

## How the 3-Layer Deduplication Engine Works

When a valid legal judgment arrives with `save_to_db=True`, `app/services/dedup.py` checks three layers in order:

```text
  Layer 1: file_hash (SHA-256 of raw PDF bytes)
     └── Exact same file uploaded again? ──► Skip immediately (duplicate_skipped)

  Layer 2: content_fingerprint (SHA-256 of normalized whitespace/lowercased text)
     └── Same judgment saved under a different filename or re-exported PDF? ──► Match!

  Layer 3: legal_key (normalized court_name + case_title + judgment_year)
     └── Same legal case from a fresh scan or legacy JSONL import? ──► Match!
         • If new extraction has HIGHER location confidence or fills missing fields
           ──► ENRICH existing DB row in place (action = "enriched")!
         • Otherwise
           ──► Keep existing row untouched (action = "duplicate_skipped")!

  No match on Layers 1–3?
     └──► INSERT new unique case (action = "inserted") & increment auto-cluster counter!
```

---

## File-by-File Breakdown

- **`app/services/legal_validator.py`**
  - Our **Page-1 Indian Legal Document Authenticity Gatekeeper** (`validate_indian_legal_document`, runs in `<5ms`).
  - Scores strong Indian judicial signals: Indian court headers (`Supreme Court of India`, `High Court of Judicature`, `Sessions Judge`), judicial vocabulary (`Criminal Appeal`, `Writ Petition`, `Appellant`, `Respondent`, `Hon'ble Justice`, `JUDGMENT`, `FIR No.`), and Indian statutory citations (`IPC`, `CrPC`, `BNS`, `BNSS`, `NDPS`, `POCSO`, `NI Act`).
  - Returns `{is_valid, score, matched_signals, reason}`. Resumes, workout plans, recipes, and invoices fail fast with HTTP `422`.
- **`app/services/dedup.py`**
  - Implements `compute_file_hash()`, `compute_content_fingerprint()`, `build_legal_key()`, and `upsert_extracted_case()`.
  - Handles the **confidence-based enrichment logic**: if an uploaded PDF matches an existing legacy row on `legal_key` (Layer 3) and brings a better district/city, higher `location_confidence`, missing IPC sections, or a cleaner summary, it updates those fields in place without inflating case counts!
- **`app/routers/extraction.py`**
  - Enforces file extension (`.pdf`), per-file size limit (`MAX_PDF_SIZE_MB=10`), and max batch count (`MAX_BATCH_UPLOAD_FILES=20`) completely in-memory (no stray temporary PDF files left behind on cloud disks).
  - `POST /api/extract/batch` processes up to 20 PDFs in one request, records an `IngestionBatch` audit row when `save_to_db=true`, and returns per-file badges (`inserted`, `enriched`, `duplicate_skipped`, `rejected_non_legal`, `preview_only`, `error`) plus summary counters.
- **`app/routers/ingestion.py`**
  - `GET /api/ingestion/batches`: Lists recent batch ingestion runs and their insert/enrich/skip stats.
  - `DELETE /api/ingestion/batches/{batch_id}`: Protected by `ADMIN_API_KEY` (`X-Admin-Key` header) — cleanly rolls back every case inserted by a specific batch and marks the batch `rolled_back`.
- **`app/cli/ingest_pdfs.py`**
  - Command-line batch PDF ingestor for large local archives (tested on our Allahabad High Court PDF folders!).
  - Supports `--dir <folder>`, `--workers N` (multi-threaded), `--rollback <batch_id>`, and `--backfill-keys` (which backfilled `legal_key` across all 32,910 legacy rows so future PDF uploads match historical cases on Layer 3!).
- **`tests/test_dedup_and_zoom.py` & `tests/test_gatekeeper_and_threshold.py`**
  - Tests every layer of deduplication, enrichment, batch idempotency (Run 1 inserts/enriches → Run 2 skips 100%), batch rollback, and Gatekeeper rejection of resumes, recipes, invoices, and workout plans.

---

## Real Issues We Hit (and How We Tackled Them!)

### 1. Windows `ProcessPoolExecutor` `<stdin>` Crash on Batch Ingestion
- **What went wrong:** Originally, `app/cli/ingest_pdfs.py` used `ProcessPoolExecutor` to parse PDFs in parallel. On Windows, Python's `spawn` multiprocessing model crashed when invoked via `-m` or wrapped shells because worker processes tried to re-import `<stdin>`.
- **How we tackled it:** Since `PyMuPDF` (C/MuPDF engine) releases Python's GIL during PDF rendering/text extraction, switching to **`ThreadPoolExecutor`** gave us full multi-core speed on Windows with zero pickling or `<stdin>` crashes! Verified on a real 25-PDF Allahabad High Court batch (`Run 1: 4 inserted, 10 enriched, 11 skipped` → `Run 2: 25/25 skipped` — 100% idempotent!).

### 2. Legacy 32,910 Cases Didn't Have `file_hash` (Since They Came from JSONL!)
- **What went wrong:** Historical Supreme Court & High Court records came from `cases.jsonl` (text metadata), so they didn't have raw PDF `file_hash` bytes — meaning uploading a historical PDF could have slipped past Layer 1 and created a duplicate!
- **How we tackled it:** That's literally why we invented **Layer 3 (`legal_key`)** and added `python -m app.cli.ingest_pdfs --backfill-keys`! We backfilled `legal_key` across all **32,910** rows so newly uploaded PDFs still recognize and enrich their historical JSONL counterparts.
