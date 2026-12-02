"""
Unified 3-Tier Indian Legal Judgment Extraction Pipeline:
  Tier 1: Clean Legal Regexes + Court-Aware Jurisdiction Location Disambiguation
          (High Court -> strict jurisdiction states first; Supreme Court -> appealed HC/state first -> global scored)
  Tier 2: Optional spaCy NER (en_core_web_sm) for PERSON/GPE enrichment & location scoring boost
  Tier 3: Optional Local Ollama LLM fallback when location confidence < 0.65 or crime labels empty
"""
from __future__ import annotations

import difflib
import json
import re
import tempfile
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import httpx

from app.core.bns_crosswalk import enrich_ipc_with_bns, lookup_bns_to_ipc
from app.core.config import settings
from app.core.crime_taxonomy import format_crime_label, get_crime_color
from app.services.cleaners import (
    CANONICAL_ACT_PATTERNS,
    clean_court_name,
    clean_ipc_sections,
    clean_party_or_title,
    parse_year,
    pick_primary_crime_label,
)
from app.services.geocoder import get_geocoder

# Optional spaCy loader (graceful degradation if model not downloaded)
_SPACY_NLP = None
_SPACY_CHECKED = False


def get_spacy_nlp():
    global _SPACY_NLP, _SPACY_CHECKED
    if not _SPACY_CHECKED:
        _SPACY_CHECKED = True
        try:
            import spacy  # type: ignore

            _SPACY_NLP = spacy.load("en_core_web_sm")
        except Exception:
            _SPACY_NLP = None
    return _SPACY_NLP


def is_spacy_available() -> bool:
    return get_spacy_nlp() is not None


_OLLAMA_CACHE: Tuple[float, bool] = (0.0, False)


def is_ollama_available() -> bool:
    global _OLLAMA_CACHE
    if not settings.ollama_enabled:
        return False
    import time

    now = time.monotonic()
    if now - _OLLAMA_CACHE[0] < 30.0:
        return _OLLAMA_CACHE[1]
    ok = False
    try:
        r = httpx.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags", timeout=0.3)
        ok = r.status_code == 200
    except Exception:
        ok = False
    _OLLAMA_CACHE = (now, ok)
    return ok


# ------------------------------------------------------------------
# Clean Compiled Legal Regexes
# ------------------------------------------------------------------
CASE_TITLE_RE = re.compile(
    r"(?P<p1>[A-Z][A-Za-z0-9 \t\.\&\-\(\)]{1,90}?)[ \t]+v(?:s\.?|ersus)[ \t]+(?P<p2>[A-Z][A-Za-z0-9 \t\.\&\-\(\)]{1,90}?)(?:[ \t]+on[ \t]+\d|\r?\n|$)",
    re.I,
)

COURT_RE = re.compile(
    r"(SUPREME COURT OF INDIA|HIGH COURT OF JUDICATURE AT [A-Z\s,&]+|HIGH COURT OF [A-Z\s,&]+|HIGH COURT AT [A-Z\s,&]+|HIGH COURT FOR THE STATE OF [A-Z\s,&]+|DISTRICT COURT OF [A-Z\s]+|COURT OF THE SESSIONS JUDGE[, ]+[A-Z\s]+)",
    re.I,
)

SECTION_RE = re.compile(
    r"(?:(?:IPC\s*)?(?:S\.|Sec(?:tion)?s?\.?)\s*([1-5]\d{2}[A-Z]?(?:\s*(?:,|/|and)\s*[1-5]\d{2}[A-Z]?)*))",
    re.I,
)

BNS_SECTION_RE = re.compile(
    r"(?:(?:BNS|Bharatiya\s+Nyaya\s+Sanhita)\s*(?:,?\s*2023)?\s*(?:S\.|Sec(?:tion)?s?\.?)\s*(\d{2,3})|(?:S\.|Sec(?:tion)?s?\.?)\s*(\d{2,3})(?:\(\d+\))?\s*(?:of\s+the\s+)?(?:BNS|Bharatiya\s+Nyaya\s+Sanhita))",
    re.I,
)

DATE_REGEXES = [
    re.compile(
        r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December),?\s*\d{4})\b",
        re.I,
    ),
    re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b"),
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{1,2}\.\d{1,2}\.\d{2,4})\b"),
]

CONTEXT_RE = re.compile(
    r"\b(district|dist\.?|tehsil|taluk|taluka|city|village|police station|p\.?s\.?|court|bench|sitting at|sessions? judge)\b",
    re.I,
)

EXPLICIT_PLACE_PATTERNS = [
    re.compile(r"(?:district|dist\.?)\s*[:\-\–]\s*([A-Z][A-Za-z\s\-]{2,35})"),
    re.compile(r"(?:police station|p\.s\.)\s*[:\-\–]?\s*([A-Z][A-Za-z\s\-]{2,35})"),
    re.compile(r"(?:tehsil|taluk|taluka|city|town)\s*[:\-\–]\s*([A-Z][A-Za-z\s\-]{2,35})"),
]

# Court keyword -> ordered LIST of territorial jurisdiction states (FIXED: always lists!)
COURT_KEYWORD_TO_STATES: Dict[str, List[str]] = {
    "ALLAHABAD": ["Uttar Pradesh"],
    "LUCKNOW": ["Uttar Pradesh"],
    "BOMBAY": ["Maharashtra", "Goa", "Dadra and Nagar Haveli and Daman and Diu"],
    "MUMBAI": ["Maharashtra", "Goa", "Dadra and Nagar Haveli and Daman and Diu"],
    "NAGPUR": ["Maharashtra"],
    "AURANGABAD": ["Maharashtra"],
    "KARNATAKA": ["Karnataka"],
    "BENGALURU": ["Karnataka"],
    "BANGALORE": ["Karnataka"],
    "MADRAS": ["Tamil Nadu", "Puducherry"],
    "CHENNAI": ["Tamil Nadu", "Puducherry"],
    "MADURAI": ["Tamil Nadu"],
    "CALCUTTA": ["West Bengal", "Andaman and Nicobar Islands"],
    "KOLKATA": ["West Bengal", "Andaman and Nicobar Islands"],
    "KERALA": ["Kerala", "Lakshadweep"],
    "ERNAKULAM": ["Kerala", "Lakshadweep"],
    "PUNJAB": ["Punjab", "Haryana", "Chandigarh"],
    "HARYANA": ["Haryana", "Punjab", "Chandigarh"],
    "CHANDIGARH": ["Chandigarh", "Punjab", "Haryana"],
    "DELHI": ["Delhi"],
    "GUJARAT": ["Gujarat"],
    "AHMEDABAD": ["Gujarat"],
    "RAJASTHAN": ["Rajasthan"],
    "JODHPUR": ["Rajasthan"],
    "JAIPUR": ["Rajasthan"],
    "MADHYA PRADESH": ["Madhya Pradesh"],
    "JABALPUR": ["Madhya Pradesh"],
    "INDORE": ["Madhya Pradesh"],
    "GWALIOR": ["Madhya Pradesh"],
    "UTTAR PRADESH": ["Uttar Pradesh"],
    "TELANGANA": ["Telangana"],
    "HYDERABAD": ["Telangana", "Andhra Pradesh"],
    "ANDHRA PRADESH": ["Andhra Pradesh"],
    "HIMACHAL": ["Himachal Pradesh"],
    "SHIMLA": ["Himachal Pradesh"],
    "JAMMU": ["Jammu and Kashmir", "Ladakh"],
    "SRINAGAR": ["Jammu and Kashmir", "Ladakh"],
    "KASHMIR": ["Jammu and Kashmir", "Ladakh"],
    "LADAKH": ["Ladakh", "Jammu and Kashmir"],
    "GAUHATI": ["Assam", "Arunachal Pradesh", "Nagaland", "Mizoram"],
    "GUWAHATI": ["Assam", "Arunachal Pradesh", "Nagaland", "Mizoram"],
    "ASSAM": ["Assam"],
    "ARUNACHAL": ["Arunachal Pradesh"],
    "MIZORAM": ["Mizoram"],
    "NAGALAND": ["Nagaland"],
    "MEGHALAYA": ["Meghalaya"],
    "SHILLONG": ["Meghalaya"],
    "MANIPUR": ["Manipur"],
    "IMPHAL": ["Manipur"],
    "TRIPURA": ["Tripura"],
    "AGARTALA": ["Tripura"],
    "GOA": ["Goa"],
    "ORISSA": ["Odisha"],
    "ODISHA": ["Odisha"],
    "CUTTACK": ["Odisha"],
    "JHARKHAND": ["Jharkhand"],
    "RANCHI": ["Jharkhand"],
    "CHHATTISGARH": ["Chhattisgarh"],
    "BILASPUR": ["Chhattisgarh"],
    "SIKKIM": ["Sikkim"],
    "GANGTOK": ["Sikkim"],
    "PATNA": ["Bihar"],
    "BIHAR": ["Bihar"],
    "UTTARAKHAND": ["Uttarakhand"],
    "NAINITAL": ["Uttarakhand"],
}

BLACKLIST_TOKENS = {
    "judicature", "judgment", "judgement", "the", "mon", "tue", "wednesday",
    "monday", "developers", "election", "india", "union", "state", "court",
}


def _norm(s: Optional[str]) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s)).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=1)
def load_seed_map() -> dict:
    with open(settings.seed_map_path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_court_map() -> Dict[str, List[str]]:
    with open(settings.court_map_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {_norm(k): v for k, v in raw.items()}


# ------------------------------------------------------------------
# PDF Text Extraction (PyMuPDF -> pdfplumber -> optional OCR)
# ------------------------------------------------------------------
def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> Tuple[str, str]:
    """Return (extracted_text, extractor_backend)."""
    text = ""
    backend = "pymupdf"

    # 1. Fast PyMuPDF
    try:
        import pymupdf  # type: ignore

        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            parts = [page.get_text("text") for page in doc]
            text = "\n".join(parts).strip()
    except Exception:
        text = ""

    # 2. Fallback to pdfplumber
    if len(text) < 40:
        try:
            import io
            import pdfplumber

            backend = "pdfplumber"
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                parts = [p.extract_text() or "" for p in pdf.pages]
                text = "\n".join(parts).strip()
        except Exception:
            pass

    # 3. Optional OCR fallback (pytesseract + pdf2image)
    if len(text) < 40:
        try:
            from pdf2image import convert_from_path  # type: ignore
            import pytesseract  # type: ignore

            backend = "tesseract_ocr"
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
                tmp.write(pdf_bytes)
                tmp.flush()
                images = convert_from_path(tmp.name, dpi=180)
                text = "\n".join(pytesseract.image_to_string(img) for img in images).strip()
        except Exception:
            pass

    return text, backend


# ------------------------------------------------------------------
# Court-Aware Location Disambiguation (HC vs SC)
# ------------------------------------------------------------------
def resolve_court_jurisdiction(text: str, court_level: str, court_name: str) -> List[str]:
    """
    Determine prioritized Indian state(s) based on court hierarchy:
      - High Court: directly map HC name/bench -> territorial jurisdiction state(s).
      - Supreme Court: inspect appealed High Court or "State of <X>" mentions in header.
    """
    geocoder = get_geocoder()
    places = geocoder.places
    court_map = load_court_map()

    if court_level == "High Court":
        cn_norm = _norm(court_name)
        if cn_norm in court_map:
            return court_map[cn_norm]
        upper = court_name.upper()
        for kw, states in COURT_KEYWORD_TO_STATES.items():
            if kw in upper:
                return states
        # Direct state name inside HC title
        for st in places.keys():
            if _norm(st) in cn_norm:
                return [st]
        return []

    if court_level == "Supreme Court":
        header = text[:4500]
        sc_patterns = [
            re.compile(r"(?:FROM\s+THE\s+JUDGMENT|ORDER\s+PASSED\s+BY\s+THE|APPEAL\s+FROM).*?HIGH\s+COURT\s+OF\s+([A-Z\s&,\.]{3,50})", re.I | re.S),
            re.compile(r"HIGH\s+COURT\s+OF\s+(?:JUDICATURE\s+AT\s+)?([A-Z\s&]{3,40})", re.I),
            re.compile(r"\bSTATE\s+OF\s+([A-Z][A-Za-z\s]{2,30})\b"),
        ]
        found_states: List[str] = []
        for pat in sc_patterns:
            for m in pat.finditer(header):
                cand = m.group(1).strip()
                cand_u = cand.upper()
                # Check keyword map first
                for kw, st_list in COURT_KEYWORD_TO_STATES.items():
                    if kw in cand_u:
                        for st in st_list:
                            if st not in found_states:
                                found_states.append(st)
                # Check canonical state match
                canon = geocoder.canonicalize_state(cand)
                if canon and canon not in found_states:
                    found_states.append(canon)
            if found_states:
                break
        return found_states

    return []


def detect_court_aware_location(
    text: str,
    court_level: str,
    court_name: str,
    gpe_set: set[str],
) -> Tuple[dict, List[str]]:
    """
    Court-aware hierarchical location disambiguator.
    Returns (location_dict, jurisdiction_states).
    """
    geocoder = get_geocoder()
    places = geocoder.places
    if not text or not text.strip():
        return (
            {
                "raw": None,
                "state": None,
                "district": None,
                "city": None,
                "confidence": 0.0,
                "method": "none",
                "context": None,
            },
            [],
        )

    text_flat = re.sub(r"[\r\n]+", " ", text)
    text_n = _norm(text)
    jurisdiction_states = resolve_court_jurisdiction(text, court_level, court_name)

    def _scan_single_state(state_key: str, method_prefix: str) -> Optional[dict]:
        st_info = places.get(state_key)
        if not isinstance(st_info, dict):
            return None

        best_local = None
        best_score = -1.0

        districts_obj = st_info.get("districts") or {}
        if isinstance(districts_obj, dict):
            for dname, dinfo in districts_obj.items():
                dn = _norm(dname)
                if not dn or dn in BLACKLIST_TOKENS:
                    continue
                m = re.search(r"\b" + re.escape(dn) + r"\b", text_n)
                if not m:
                    continue
                pos = m.start()
                score = 1.5
                if pos < 1200:
                    score += 1.5
                snippet = text_flat[max(0, pos - 70) : pos + 90]
                if CONTEXT_RE.search(snippet):
                    score += 1.6
                # Strongly prefer explicit incident-district markers ("District X", "P.S. X") over the HC bench seat ("HIGH COURT ... AT SHIMLA")
                if re.search(r"\b(?:district|dist\.?|police station|p\.?s\.?|tehsil)\s*[:\-\–]?\s*" + re.escape(dn) + r"\b", text_n):
                    score += 3.0
                if re.search(r"high\s+court.{0,45}\b(?:at|of)\s+" + re.escape(dn) + r"\b", text_n):
                    score -= 2.0
                if dn in gpe_set:
                    score += 1.2

                city_found = None
                mcs = (dinfo.get("major_cities") or dinfo.get("cities") or {}) if isinstance(dinfo, dict) else {}
                if isinstance(mcs, dict):
                    for cname in mcs.keys():
                        cn = _norm(cname)
                        if cn and re.search(r"\b" + re.escape(cn) + r"\b", text_n):
                            city_found = cname
                            score += 1.0
                            break

                if score > best_score:
                    best_score = score
                    best_local = {
                        "raw": city_found or dname,
                        "state": state_key,
                        "district": dname,
                        "city": city_found,
                        "confidence": round(min(0.99, 1.0 - (1.0 / (1.0 + score))), 3),
                        "method": f"{method_prefix}_district",
                        "context": snippet,
                    }

        if not best_local:
            state_cities = st_info.get("major_cities") or st_info.get("cities") or {}
            if isinstance(state_cities, dict):
                for cname in state_cities.keys():
                    cn = _norm(cname)
                    if not cn or cn in BLACKLIST_TOKENS:
                        continue
                    cm = re.search(r"\b" + re.escape(cn) + r"\b", text_n)
                    if cm:
                        pos = cm.start()
                        score = 1.4 + (1.0 if pos < 1200 else 0.0) + (1.0 if cn in gpe_set else 0.0)
                        snippet = text_flat[max(0, pos - 70) : pos + 90]
                        return {
                            "raw": cname,
                            "state": state_key,
                            "district": None,
                            "city": cname,
                            "confidence": round(min(0.97, 1.0 - (1.0 / (1.0 + score))), 3),
                            "method": f"{method_prefix}_city",
                            "context": snippet,
                        }

        return best_local

    # 1. Strict court-jurisdiction scan (HC -> territorial state(s); SC -> appealed HC/state)
    method_prefix = "hc_jurisdiction_strict" if court_level == "High Court" else "sc_appealed_state"
    for st in jurisdiction_states:
        hit = _scan_single_state(st, method_prefix)
        if hit:
            return hit, jurisdiction_states

    # If High Court jurisdiction is unambiguous (single state like Allahabad HC -> UP) and no
    # specific district/city appeared in the text, still anchor to that state with medium confidence!
    hc_state_fallback = None
    if court_level == "High Court" and len(jurisdiction_states) == 1:
        hc_state_fallback = {
            "raw": jurisdiction_states[0],
            "state": jurisdiction_states[0],
            "district": None,
            "city": None,
            "confidence": 0.72,
            "method": "hc_jurisdiction_state_only",
            "context": f"Inferred from {court_name}",
        }

    # 2. Explicit structured patterns ("District: Lucknow", "Police Station: ...")
    for pat in EXPLICIT_PLACE_PATTERNS:
        m = pat.search(text)
        if m:
            cand = m.group(1).strip()
            res = geocoder.resolve(
                state=jurisdiction_states[0] if jurisdiction_states else None,
                district=cand,
                city=cand,
                raw=cand,
            )
            if res["latitude"] is not None:
                return (
                    {
                        "raw": cand,
                        "state": res["state"],
                        "district": res["district"],
                        "city": res["city"],
                        "confidence": 0.94,
                        "method": "explicit_pattern_regex",
                        "context": text_flat[max(0, m.start() - 50) : m.end() + 70],
                    },
                    jurisdiction_states,
                )

    if hc_state_fallback:
        return hc_state_fallback, jurisdiction_states

    # 3. Global scored scan across all 36 states/UTs
    best_global = None
    best_score = -1e9
    for st_name, info in places.items():
        st_n = _norm(st_name)
        m_st = re.search(r"\b" + re.escape(st_n) + r"\b", text_n)
        if m_st:
            pos = m_st.start()
            sc = 1.0 + (1.8 if pos < 1000 else 0.0) + (1.0 if st_n in gpe_set else 0.0)
            if sc > best_score:
                best_score = sc
                best_global = {
                    "raw": st_name,
                    "state": st_name,
                    "district": None,
                    "city": None,
                    "pos": pos,
                    "score": sc,
                }

        districts_obj = info.get("districts") or {}
        if isinstance(districts_obj, dict):
            for dname in districts_obj.keys():
                dn = _norm(dname)
                if not dn or len(dn) < 4 or dn in BLACKLIST_TOKENS:
                    continue
                md = re.search(r"\b" + re.escape(dn) + r"\b", text_n)
                if not md:
                    continue
                pos = md.start()
                snippet = text_flat[max(0, pos - 60) : pos + 80]
                sc = 1.4 + (2.0 if pos < 1000 else 0.0) + (1.8 if CONTEXT_RE.search(snippet) else 0.0) + (1.4 if dn in gpe_set else 0.0)
                if st_name in jurisdiction_states:
                    sc += 2.0
                if sc > best_score:
                    best_score = sc
                    best_global = {
                        "raw": dname,
                        "state": st_name,
                        "district": dname,
                        "city": None,
                        "pos": pos,
                        "score": sc,
                    }

    if best_global:
        pos = best_global["pos"]
        return (
            {
                "raw": best_global["raw"],
                "state": best_global["state"],
                "district": best_global["district"],
                "city": best_global["city"],
                "confidence": round(min(0.95, 1.0 - (1.0 / (1.0 + max(0.1, best_global["score"])))), 3),
                "method": "global_scored_gazetteer",
                "context": text_flat[max(0, pos - 60) : pos + 80],
            },
            jurisdiction_states,
        )

    # 4. Fuzzy fallback on capitalized phrases if nothing exact matched
    all_districts = [
        (st, d)
        for st, info in places.items()
        for d in (info.get("districts") or {}).keys()
    ]
    cap_tokens = list(dict.fromkeys(re.findall(r"\b[A-Z][a-z]{3,}(?:\s+[A-Z][a-z]{3,})?\b", text[:12000])))[:120]
    for tok in cap_tokens:
        tn = _norm(tok)
        if tn in BLACKLIST_TOKENS:
            continue
        for st, d in all_districts:
            ratio = difflib.SequenceMatcher(None, tn, _norm(d)).ratio()
            if ratio >= 0.90:
                return (
                    {
                        "raw": d,
                        "state": st,
                        "district": d,
                        "city": None,
                        "confidence": round(ratio * 0.75, 3),
                        "method": "fuzzy_fallback",
                        "context": f"Fuzzy matched '{tok}' -> {d}, {st}",
                    },
                    jurisdiction_states,
                )

    return (
        {
            "raw": None,
            "state": None,
            "district": None,
            "city": None,
            "confidence": 0.0,
            "method": "unresolved",
            "context": None,
        },
        jurisdiction_states,
    )


# ------------------------------------------------------------------
# Tier 3: Optional Local Ollama Fallback
# ------------------------------------------------------------------
def ollama_fallback_extract(text: str, seed_labels: List[str]) -> Optional[dict]:
    """Ask local Ollama to extract location & crime category JSON when Tier 1+2 confidence is low."""
    if not settings.ollama_enabled:
        return None
    snippet = text[:3500]
    prompt = (
        "You are an Indian legal document parser. Extract ONLY a valid JSON object with keys:\n"
        '  "state": Indian state or union territory name (or null),\n'
        '  "district": Indian district name (or null),\n'
        '  "city": Indian city/town name (or null),\n'
        f'  "crime_labels": array of 1-3 labels chosen ONLY from: {", ".join(seed_labels[:30])}\n'
        "Return strict JSON only.\n\n"
        f"JUDGMENT EXCERPT:\n{snippet}"
    )
    try:
        resp = httpx.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/generate",
            json={
                "model": settings.ollama_model,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.1},
            },
            timeout=settings.ollama_timeout_seconds,
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        raw_out = payload.get("response", "").strip()
        if not raw_out:
            return None
        return json.loads(raw_out)
    except Exception:
        return None


# ------------------------------------------------------------------
# Full Unified Extraction Pipeline
# ------------------------------------------------------------------
def extract_case_from_text(
    text: str,
    file_name: str = "uploaded_judgment.txt",
    use_ollama: bool = True,
) -> dict:
    seed_map = load_seed_map()
    geocoder = get_geocoder()
    tiers_used: List[str] = ["tier1_regex_court_gazetteer"]

    # 1. Case Title / Parties
    petitioner = respondent = case_title = None
    tm = CASE_TITLE_RE.search(text[:3000])
    if tm:
        petitioner = clean_party_or_title(tm.group("p1"))
        respondent = clean_party_or_title(tm.group("p2"))
        if petitioner and respondent:
            case_title = f"{petitioner} vs {respondent}"
    if not case_title:
        case_title = clean_party_or_title(Path(file_name).stem.replace("_", " ")) or file_name

    # 2. Court Name & Level
    cm = COURT_RE.search(text[:5000])
    raw_court = cm.group(1).strip() if cm else None
    court_level, court_name = clean_court_name(raw_court)

    # 3. Dates & Year
    found_dates: List[str] = []
    for dr in DATE_REGEXES:
        for m in dr.finditer(text[:6000]):
            found_dates.append(m.group(1))
            if len(found_dates) >= 3:
                break
        if found_dates:
            break
    judgment_date = found_dates[0] if found_dates else None
    judgment_year = parse_year(judgment_date, fallback_text=file_name)

    # 4. IPC & BNS 2023 Sections + Canonical Acts
    raw_secs: List[str] = []
    for match_group in SECTION_RE.findall(text):
        raw_secs.extend(re.findall(r"[1-5]\d{2}[A-Z]?", match_group))

    bns_crime_hints: set[str] = set()
    for m_bns in BNS_SECTION_RE.finditer(text):
        bns_num = m_bns.group(1) or m_bns.group(2)
        if bns_num:
            mapped = lookup_bns_to_ipc(bns_num)
            if mapped:
                raw_secs.append(mapped["ipc"])
                if mapped.get("crime_slug"):
                    bns_crime_hints.add(mapped["crime_slug"])

    ipc_sections = clean_ipc_sections(raw_secs)
    ipc_bns_mappings = enrich_ipc_with_bns(ipc_sections)
    acts = [name for name, pat in CANONICAL_ACT_PATTERNS if pat.search(text)]
    if BNS_SECTION_RE.search(text) or re.search(r"\bBharatiya\s+Nyaya\s+Sanhita\b|\bBNS\b", text):
        if "Bharatiya Nyaya Sanhita (BNS, 2023)" not in acts:
            acts.append("Bharatiya Nyaya Sanhita (BNS, 2023)")

    # 5. Seed-Based Crime Labeling (Sections -> Acts -> Triggers)
    lower_text = text.lower()
    matched_labels: set[str] = set(bns_crime_hints)
    matched_keywords: set[str] = set()
    ipc_set = set(ipc_sections)

    for label, entry in seed_map.items():
        for sec in entry.get("ipc_sections", []):
            s_up = str(sec).upper()
            if s_up in ipc_set or re.search(rf"\b(?:section|sec\.?|s\.)\s*{re.escape(s_up)}\b", lower_text, re.I):
                matched_labels.add(label)
                matched_keywords.add(f"IPC §{s_up}")
                break
        for act in entry.get("acts", []):
            if act and act.lower() in lower_text:
                matched_labels.add(label)
                matched_keywords.add(act)
                break
        for trig in entry.get("triggers", []):
            if trig and len(trig) > 3 and re.search(rf"\b{re.escape(trig.lower())}\b", lower_text):
                matched_labels.add(label)
                matched_keywords.add(trig)
                break

    # 6. Tier 2: Optional spaCy NER
    persons: List[str] = []
    gpes: List[str] = []
    nlp = get_spacy_nlp()
    if nlp is not None:
        tiers_used.append("tier2_spacy_ner")
        try:
            doc = nlp(text[:15000])
            persons = list(dict.fromkeys(ent.text.strip() for ent in doc.ents if ent.label_ == "PERSON"))[:15]
            gpes = list(dict.fromkeys(ent.text.strip() for ent in doc.ents if ent.label_ == "GPE"))[:15]
        except Exception:
            pass
    gpe_norm_set = {_norm(g) for g in gpes if g}

    # 7. Court-Aware Location Disambiguation
    loc_info, jurisdiction_states = detect_court_aware_location(text, court_level, court_name, gpe_norm_set)

    # 8. Tier 3: Optional Ollama LLM Fallback (only when confidence low or no labels matched)
    ollama_used = False
    if use_ollama and (loc_info["confidence"] < 0.65 or not matched_labels):
        llm_out = ollama_fallback_extract(text, list(seed_map.keys()))
        if isinstance(llm_out, dict):
            ollama_used = True
            tiers_used.append("tier3_ollama_llm")
            if loc_info["confidence"] < 0.65 and (llm_out.get("state") or llm_out.get("district") or llm_out.get("city")):
                llm_geo = geocoder.resolve(
                    state=llm_out.get("state"),
                    district=llm_out.get("district"),
                    city=llm_out.get("city"),
                )
                if llm_geo["latitude"] is not None:
                    loc_info = {
                        "raw": llm_out.get("city") or llm_out.get("district") or llm_out.get("state"),
                        "state": llm_geo["state"],
                        "district": llm_geo["district"],
                        "city": llm_geo["city"],
                        "confidence": 0.78,
                        "method": "ollama_llm_fallback",
                        "context": f"Resolved via Ollama ({settings.ollama_model})",
                    }
            if not matched_labels and isinstance(llm_out.get("crime_labels"), list):
                for lbl in llm_out["crime_labels"]:
                    if lbl in seed_map:
                        matched_labels.add(lbl)

    # 9. Final Hierarchical Coordinate Resolution
    resolved_geo = geocoder.resolve(
        state=loc_info.get("state"),
        district=loc_info.get("district"),
        city=loc_info.get("city"),
        raw=loc_info.get("raw"),
    )

    crime_labels = sorted(matched_labels)
    primary_label = pick_primary_crime_label(crime_labels)

    # 10. Summary Excerpt
    judg = re.search(r"(?:JUDGMENT|JUDGEMENT|ORDER)\s*[:\n]+(.*)", text, re.I | re.S)
    summary = (judg.group(1).strip() if judg else text.strip())[:1000]

    return {
        "saved_case_id": None,
        "file_name": file_name,
        "court_level": court_level,
        "court_name": court_name,
        "court_jurisdiction_states": jurisdiction_states,
        "case_title": case_title,
        "petitioner": petitioner,
        "respondent": respondent,
        "judgment_date": judgment_date,
        "judgment_year": judgment_year,
        "location": {
            "raw": loc_info.get("raw"),
            "state": resolved_geo["state"],
            "district": resolved_geo["district"],
            "city": resolved_geo["city"],
            "latitude": resolved_geo["latitude"],
            "longitude": resolved_geo["longitude"],
            "geo_precision": resolved_geo["geo_precision"],
            "confidence": loc_info.get("confidence", 0.0),
            "method": loc_info.get("method", "none"),
            "context": loc_info.get("context"),
        },
        "primary_crime_label": primary_label,
        "primary_crime_display": format_crime_label(primary_label),
        "color": get_crime_color(primary_label),
        "crime_labels": crime_labels,
        "ipc_sections": ipc_sections,
        "ipc_bns_mappings": ipc_bns_mappings,
        "acts": acts,
        "keywords": sorted(matched_keywords)[:20],
        "entities": {"persons": persons, "gpes": gpes},
        "extraction_tiers": tiers_used,
        "ollama_used": ollama_used,
        "summary": summary,
    }
