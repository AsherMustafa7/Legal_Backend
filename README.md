# Legal_Backend — NyayaGeo API & ML Pipeline

**Indian Judicial Crime Analytics & Geospatial Intelligence Platform — Backend API & ML Pipeline**

### Live Deployment (Try It Right Now!)
- **Live Web App (Frontend on Vercel):** https://legal-frontend-eta.vercel.app/
- **Live Backend API & Swagger Docs (Hugging Face Spaces):** https://ashermustafa7-legal-backend.hf.space/docs
- **Live Health Check (`32,910` Cases on Neon PostgreSQL):** https://ashermustafa7-legal-backend.hf.space/api/health
- **Feature-by-Feature Deep-Dive Docs:** [`docs/README.md`](./docs/README.md)

> **Branch Policy:** The `main` branch intentionally contains only this `README.md`. All application code, ML pipelines, feature documentation, and API modules live on the `develop` branch (integrated via `feature/*` branches). After cloning, switch to `develop`:
> ```bash
> git checkout develop
> ```

---

## Overview

`Legal_Backend` is a unified Python **FastAPI** backend and NLP/ML research engine for analyzing Indian **Supreme Court** and **High Court** legal judgments. It consolidates PDF text extraction, court-aware Indian location disambiguation, multi-tier NER/LLM fallback extraction, comparative unsupervised clustering, and geospatial crime analytics behind a fast REST API.

### Key Capabilities

1. **Unified 3-Tier Extraction Pipeline (`PDF / Raw Text -> Structured Case`)**
   - **Tier 1 (Fast Deterministic):** Clean legal regexes (IPC sections, central/state Acts, dates, parties, court names) + **Court-Aware Location Disambiguation**:
     - *High Court judgments* strictly prioritize that court's territorial jurisdiction state(s) first (e.g., Allahabad HC -> Uttar Pradesh; Bombay HC -> Maharashtra / Goa / DNHDD; Gauhati HC -> NE states) before falling back globally.
     - *Supreme Court judgments* first detect the appealed High Court or `"State of <X>"` to narrow disambiguation before global scored lookup.
   - **Tier 2 (NER):** `spaCy` (`en_core_web_sm`) entity extraction (`PERSON`, `GPE`, `ORG`) to enrich scoring and metadata.
   - **Tier 3 (Optional LLM Fallback):** Automatically calls a local **Ollama** model when location or crime-label confidence is low; skips cleanly with zero errors if Ollama is not running.
   - **OCR Fallback:** Uses `PyMuPDF` / `pdfplumber` for digital PDFs with optional `pytesseract` OCR fallback for scanned PDFs.

2. **All-India Geospatial Resolution (36 States & UTs)**
   - Hierarchical geocoding (`City -> District -> State Centroid`) backed by a complete 36-state/UT `india_places.json` gazetteer and `india_states.geojson` boundaries, with smart jittering for overlapping court coordinates.

3. **Comparative Clustering & Topic Modeling Engine**
   - Evaluates **K-Means (TF-IDF & Semantic)**, **Gaussian Mixture Models (GMM)**, **DBSCAN**, **LDA**, and optional **BERTopic**.
   - Computes **Silhouette Score**, **Calinski-Harabasz**, **Davies-Bouldin**, **Label Coverage**, **Pairwise ARI / NMI**, and **Multi-Algorithm Consensus Labels**.
   - Pre-seeded with comparative benchmark results for both Supreme Court and High Court corpora, plus on-demand re-clustering via API.

4. **Fast Indexed Storage (SQLite)**
   - Ships with a lightweight balanced sample dataset (`data/sample_cases.jsonl`) that auto-seeds on first startup so anyone cloning the repo can run it immediately.
   - Includes a CLI importer (`python -m app.cli.import_legacy`) to ingest and re-clean large local `cases.jsonl` corpora (32,910+ Supreme Court & High Court cases).

---

## Tech Stack

- **API Framework:** FastAPI + Uvicorn + Pydantic v2
- **Database:** SQLite + SQLAlchemy 2.0 (zero external DB server needed)
- **PDF / OCR:** PyMuPDF (`fitz`), `pdfplumber`, optional `pytesseract` + `pdf2image`
- **NLP / ML:** `scikit-learn`, `numpy`, `pandas`, optional `spaCy`, `sentence-transformers`, `bertopic`
- **LLM Fallback (Optional):** Local Ollama HTTP API (`http://localhost:11434`)

---

## Prerequisites

- **Python 3.10+** (tested on Python 3.13)
- **Git**
- *(Optional)* **spaCy English model** for Tier-2 NER: `python -m spacy download en_core_web_sm`
- *(Optional)* **Ollama** running locally on `http://localhost:11434` for Tier-3 LLM fallback
- *(Optional)* **Tesseract OCR** & **Poppler** only if processing scanned image-only PDFs

---

## Installation & Setup

### 1. Clone the repository and switch to `develop`

```bash
git clone https://github.com/AsherMustafa7/Legal_Backend.git
cd Legal_Backend
git checkout develop
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

*(Optional — install spaCy NER model and semantic embeddings support):*
```bash
python -m spacy download en_core_web_sm
pip install -r requirements-ml-optional.txt
```

### 4. Configure environment (optional)

Copy `.env.example` to `.env` and adjust settings if needed (Ollama host/model, CORS origins, DB path):
```bash
cp .env.example .env
```

### 5. Run the Backend Server

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

On first boot, if `data/legal_cases.db` does not exist, the server automatically seeds it with the bundled balanced sample dataset (`data/sample_cases.jsonl`) and precomputed clustering evaluations.

- **API Base URL:** `http://localhost:8000`
- **Interactive Swagger Docs:** `http://localhost:8000/docs`
- **Health Check:** `http://localhost:8000/api/health`

### 6. (Optional) Import Your Full Local Supreme Court & High Court Corpora

```bash
python -m app.cli.import_legacy \
  --sc-jsonl "D:/legaldatadajonextract/outputs/cases.jsonl" \
  --hc-jsonl "D:/legaldatadajonextract2/outputs/cases.jsonl" \
  --sc-eval "D:/legaldatadajonextract/outputs/eval_summary.json" \
  --sc-summary "D:/legaldatadajonextract/outputs/cluster_comparison_summary.xlsx" \
  --hc-summary "D:/legaldatadajonextract2/outputs/cluster_comparison_summary.xlsx"
```

---

## Feature-by-Feature Deep Dive Documentation

Want a fun, file-by-file walkthrough of every feature (plus every bug and cloud deployment battle we fought and fixed)? Start at **[`docs/README.md`](./docs/README.md)**:

- [01 — Database, 36-State Geocoding, IPC ↔ BNS Crosswalk & Corpus Cleaning](./docs/01-database-geocoding-and-ingestion/README.md)
- [02 — 3-Tier Legal PDF & Text Extraction Pipeline](./docs/02-three-tier-extraction-pipeline/README.md)
- [03 — Indian Legal Gatekeeper, 3-Layer Deduplication & Batch Ingestion](./docs/03-legal-gatekeeper-dedup-and-batch-ingestion/README.md)
- [04 — Comparative ML Clustering Lab & Threshold Auto-Reclustering](./docs/04-comparative-ml-clustering-and-auto-reclustering/README.md)
- [05 — Geospatial Semantic Zoom, Choropleth & Lawmaker Policy Analytics](./docs/05-geospatial-semantic-zoom-and-policy-analytics/README.md)
- [06 — Cloud Deployment (Hugging Face Spaces + Neon) & Fast HTTPS Bulk Sync](./docs/06-cloud-deployment-hf-spaces-neon-and-https-sync/README.md)

---

## Companion Frontend

Run [Legal_Frontend](https://github.com/AsherMustafa7/Legal_Frontend) on `http://localhost:5173` to explore the interactive India Crime Map, Clustering Lab, Live PDF Extractor, and Lawmaker Policy Insights dashboard.
