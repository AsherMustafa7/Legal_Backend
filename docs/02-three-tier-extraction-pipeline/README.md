# Feature 02 — 3-Tier Legal PDF & Text Extraction Pipeline

Hey people! Now we're onto `feature/extraction-pipeline`!

You might look at a 25-page Indian court judgment PDF — packed with scanned stamps, Latin legal maxims, `"IN THE HIGH COURT OF JUDICATURE AT..."` headers, `"P.S. Kotwali, District Hamirpur"`, and five different IPC sections — and think *"Okay, parsing that accurately without paying a fortune in LLM API bills sounds gnarly."*

Believe it or not, it's way cleaner than it sounds once you layer it into **3 smart tiers**! Let's walk through how we turn raw messy PDFs into crisp, geocoded legal JSON in milliseconds.

---

## What Problem Does This Feature Solve?

Indian court judgments don't follow a single strict template. A Supreme Court judgment from 1994 looks completely different from a 2024 Allahabad High Court order. And if you blindly throw raw regex at the text, you hit two classic traps:
1. **The Bench-Seat Trap:** Every Himachal Pradesh High Court judgment says `"HIGH COURT OF HIMACHAL PRADESH AT SHIMLA"` at the top — even if the actual crime happened in **District Hamirpur**! Naive NER/regex maps every single case in the state to Shimla.
2. **The Duplicate District Name Trap:** India has districts with identical names in different states — for example, **Hamirpur** exists in *both* **Uttar Pradesh** and **Himachal Pradesh**! Without court-aware disambiguation, an Allahabad High Court case from Hamirpur can jump 600 km north to Himachal Pradesh.

---

## How the 3-Tier Pipeline Works

```text
  Raw PDF Bytes
       │
       ├──► PDF Text Layer: PyMuPDF (fast) ──► pdfplumber (fallback) ──► Tesseract OCR (optional)
       │
       ▼
  [Tier 1] Deterministic Legal Regex + Court-Aware Location Disambiguator   (Always runs, ~10ms)
       │    • Extracts court name & hierarchy (Supreme Court vs High Court)
       │    • Extracts case title, petitioner vs respondent, judgment date & year
       │    • Extracts IPC sections, BNS 2023 sections, Acts & crime categories
       │    • Scores candidate cities/districts with bench-seat penalty & incident boost
       ▼
  [Tier 2] Optional spaCy NER Enrichment                                    (Runs if spaCy installed)
       │    • Supplements GPE/LOC/ORG/PERSON entities when Tier 1 misses edge-case names
       ▼
  [Tier 3] Optional Local Ollama LLM Fallback                               (Runs only if enabled & low confidence)
       │    • Kicks in only when location confidence or crime signal is still weak
       ▼
  Structured Case JSON + Coordinates + IPC↔BNS Crosswalk + Extraction Provenance
```

---

## File-by-File Breakdown

- **`app/services/extractor.py`**
  - **PDF Reader (`extract_text_from_pdf_bytes`)**: Tries `pymupdf` (Fitz) first because it's blazing fast and handles multi-column Indian judgments cleanly; falls back to `pdfplumber` if needed; and supports optional `pytesseract` OCR when a scanned PDF has no embedded text layer.
  - **Tier 1 Legal Parsers**: Dedicated regexes for Indian court headers (`Supreme Court of India`, all 25 High Courts), `Petitioner vs. Respondent` case titles, judgment dates (`Dated: 12.03.2024`, `14th July, 2023`, etc.), IPC/BNS statutory sections (`Section 302 IPC`, `u/s 420/468/471 IPC`, `Section 103 BNS`), and crime taxonomy classification.
  - **Court-Aware Location Disambiguator**:
    - First detects the **court's territorial state(s)** from `data/court_to_state.json` (for High Courts) or detects the **appealed-from High Court** mentioned inside Supreme Court judgments (e.g., `"arising out of judgment of the High Court of Judicature at Madras"` → narrows search to Tamil Nadu!).
    - Scans the text for known Indian districts/cities from `data/india_places.json` while ignoring `data/seed_blacklist.json`.
    - Applies **context-aware scoring**:
      - **Incident boost (`+3.0`)** when a place appears next to `"District"`, `"Distt."`, `"Police Station"`, `"P.S."`, `"Sessions Judge"`, or `"Tehsil"`.
      - **Bench-seat penalty (`-2.0`)** when a city only appears inside `"HIGH COURT ... AT <CITY>"` or `"BENCH AT <CITY>"` so the court's mailing address doesn't beat the actual crime district!
  - **Tier 2 (`spaCy`) & Tier 3 (`Ollama`) Hooks**: Gracefully optional — checked dynamically at runtime so the cloud backend runs lean on zero-cost servers with `ollama_available: false` and `spacy_available: false`, while local researchers can flip them on anytime.
- **`app/routers/extraction.py`**
  - Exposes `POST /api/extract/text` (paste raw judgment text), `POST /api/extract/pdf` (single PDF upload), and `POST /api/extract/batch` (up to 20 PDFs at once).
  - Wires the extraction output straight into the Legal Gatekeeper (`Feature 03`), 3-layer deduplication, and auto-cluster counter (`Feature 04`).
- **`tests/test_extraction.py`**
  - Regression test suite proving:
    - All 36 states including Tripura exist.
    - `"District Hamirpur"` in an Allahabad HC judgment maps to **Uttar Pradesh**, while `"District Hamirpur"` in a Himachal Pradesh HC judgment maps to **Himachal Pradesh** (and beats `"AT SHIMLA"`!).
    - Supreme Court appeals from a state High Court disambiguate to the appealed High Court's state.
    - IPC ↔ BNS 2023 detection and canonical court deduplication work reliably.

---

## Real Issues We Hit (and How We Tackled Them!)

### 1. Shimla Kept Stealing Every Himachal Pradesh Case!
- **What went wrong:** In our Himachal Pradesh test judgment, the header said `"IN THE HIGH COURT OF HIMACHAL PRADESH AT SHIMLA"`, while the body said `"arising from District Hamirpur"`. Originally both cities had equal mention counts, so Shimla (appearing first in the header!) kept winning!
- **How we tackled it:** We added explicit context scoring in `app/services/extractor.py`: `+3.0` when a candidate is preceded/followed by incident/trial anchors (`District`, `P.S.`, `Police Station`, `Sessions Court`) and `-2.0` when it sits inside a `HIGH COURT ... AT <CITY>` header. Instantly, `District Hamirpur` beat `AT SHIMLA` cleanly!

### 2. `CASE_TITLE_RE` Bleeding Across Multiple Lines
- **What went wrong:** Our initial regex for `Petitioner vs. Respondent` used `\s`, which matches newlines too — so if a PDF had a weird line break before `vs.`, the extracted `case_title` accidentally swallowed the previous court header line!
- **How we tackled it:** Replaced `\s` with horizontal whitespace `[ \t]` inside `CASE_TITLE_RE` so party names strictly stay on their own line, producing crisp titles like `Rajesh Verma vs State of Uttar Pradesh`.
