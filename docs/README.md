# NyayaGeo Backend — Feature-by-Feature Deep Dive Docs

Hey everyone! Welcome to the `Legal_Backend` documentation hub.

If you just opened this repo and thought, *"Whoa, 32,910 Indian court judgments, geospatial clustering, IPC-to-BNS crosswalks, deduplication, and Hugging Face ZeroGPU — where do I even start?"* — relax, you're in the right place!

Instead of dumping one giant scary wall of dry spec text on you, we split the entire backend into **6 self-contained feature folders**. Each folder has its own `README.md` that walks you through:
- **What problem the feature actually solves** (in plain English),
- **What every single file in that feature does** and how the pieces talk to each other,
- **The exact bugs, weird edge cases, and cloud headaches we ran into** while building it — and how we fixed them!

---

## Feature Map

| # | Feature Folder | What's Inside |
|---|---|---|
| 01 | [`01-database-geocoding-and-ingestion/`](./01-database-geocoding-and-ingestion/README.md) | SQLAlchemy models, 36-state Indian geocoder, IPC ↔ BNS 2023 crosswalk, population stats, legacy 32.9k corpus import & data re-cleaning |
| 02 | [`02-three-tier-extraction-pipeline/`](./02-three-tier-extraction-pipeline/README.md) | 3-tier PDF/text parser (`PyMuPDF` → `pdfplumber` → OCR), court-aware HC/SC location disambiguation, optional `spaCy` & `Ollama` |
| 03 | [`03-legal-gatekeeper-dedup-and-batch-ingestion/`](./03-legal-gatekeeper-dedup-and-batch-ingestion/README.md) | Page-1 Indian Legal Authenticity Gatekeeper, 3-layer deduplication + enrichment, public multi-PDF batch upload & CLI rollback |
| 04 | [`04-comparative-ml-clustering-and-auto-reclustering/`](./04-comparative-ml-clustering-and-auto-reclustering/README.md) | K-Means, GMM, LDA & DBSCAN benchmarking, 2D projection, per-case consensus stamping & threshold-triggered locked auto-reclustering |
| 05 | [`05-geospatial-semantic-zoom-and-policy-analytics/`](./05-geospatial-semantic-zoom-and-policy-analytics/README.md) | Semantic Zoom (State → District → Viewport pins), Raw vs Per-10M-Population choropleth & Lawmaker Regional Policy Insights |
| 06 | [`06-cloud-deployment-hf-spaces-neon-and-https-sync/`](./06-cloud-deployment-hf-spaces-neon-and-https-sync/README.md) | Hosting FastAPI for free on Hugging Face Spaces (Gradio 6 + ZeroGPU + `_HybridASGI`), Neon PostgreSQL, CI/CD & multi-row HTTPS bulk sync |

---

## How Everything Connects at a Glance

```text
  PDF / Raw Text Upload
         │
         ▼
  [03] Legal Authenticity Gatekeeper (<5ms Page-1 check → rejects non-legal junk with 422)
         │
         ▼
  [02] 3-Tier Extraction Pipeline (PyMuPDF → Legal Regex + Court-Aware Geo → spaCy → Ollama)
         │
         ▼
  [01] 36-State Hierarchical Geocoder + IPC ↔ BNS 2023 Crosswalk + Metadata Cleaners
         │
         ▼
  [03] 3-Layer Deduplication (file_hash → content_fingerprint → legal_key) + Enrichment
         │
         ▼
  [01] SQLite (Local) / Neon PostgreSQL (Cloud)  ──▶  [04] Auto-Recluster Counter (50 new cases)
         │                                                      │
         ▼                                                      ▼
  [05] Semantic Zoom, Choropleth & Policy APIs        [04] Single-Lock K-Means/GMM/LDA/DBSCAN
```

Dive into **Feature 01** to start from the ground up, or jump straight to whichever part you're curious about!
