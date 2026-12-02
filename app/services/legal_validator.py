"""
Fast Indian Legal Document Authenticity Gatekeeper (<5ms).

Inspects the opening excerpt (Page 1 / first 6,000 chars) of an uploaded PDF or text
before running heavy NLP/geocoding or touching the database, rejecting resumes,
invoices, recipes, textbooks, and non-Indian/non-legal PDFs cleanly.
"""
from __future__ import annotations

import re
from typing import List

# Signal Group 1: Indian Judicial Authority / Court Headers (weight 3)
COURT_HEADER_RE = re.compile(
    r"\b("
    r"supreme\s+court\s+of\s+india|"
    r"high\s+court\s+of\b|"
    r"high\s+court\s+at\b|"
    r"high\s+court\s+for\s+the\s+state|"
    r"district\s+court|sessions\s+judge|chief\s+judicial\s+magistrate|"
    r"hon['’]?ble\s+(?:mr\.?\s+|mrs\.?\s+|ms\.?\s+)?justice|"
    r"coram\s*:|division\s+bench|single\s+bench|"
    r"special\s+leave\s+petition|criminal\s+appeal|civil\s+appeal|writ\s+petition|"
    r"bail\s+application|letters\s+patent\s+appeal"
    r")\b",
    re.I,
)

# Signal Group 2: Adversarial Case / Judgment Structure (weight 2)
CASE_STRUCTURE_RE = re.compile(
    r"\b("
    r"petitioner|respondent|appellant|accused|complainant|prosecution|"
    r"state\s+of\s+[a-z\.]+|union\s+of\s+india|"
    r"judg(?:e)?ment|learned\s+counsel|impugned\s+order|f\.?i\.?r\.?\s+no|"
    r"police\s+station|charge[\s-]?sheet|acquittal|conviction|bail\s+is\s+granted"
    r")\b",
    re.I,
)

VS_PARTY_RE = re.compile(r"\b(?:vs\.?|versus|v\.)\b", re.I)

# Signal Group 3: Indian Statutory / Penal Codes (weight 2)
INDIAN_STATUTE_RE = re.compile(
    r"\b("
    r"indian\s+penal\s+code|i\.?p\.?c\.?|"
    r"bharatiya\s+nyaya\s+sanhita|b\.?n\.?s\.?|"
    r"code\s+of\s+criminal\s+procedure|cr\.?p\.?c\.?|b\.?n\.?s\.?s\.?|"
    r"code\s+of\s+civil\s+procedure|c\.?p\.?c\.?|"
    r"constitution\s+of\s+india|indian\s+evidence\s+act|"
    r"pocso|ndps\s+act|pmla|uapa|arms\s+act|dowry\s+prohibition|"
    r"negotiable\s+instruments\s+act|income\s+tax\s+act|motor\s+vehicles\s+act|"
    r"section\s+\d{1,3}[a-z]?|article\s+\d{1,3}"
    r")\b",
    re.I,
)


def validate_indian_legal_document(text: str) -> dict:
    """
    Validate whether extracted text looks like an authentic Indian court judgment/order.
    Returns: {is_valid: bool, score: int, matched_signals: list[str], reason: str | None}
    """
    cleaned = (text or "").strip()
    if len(cleaned) < 80:
        return {
            "is_valid": False,
            "score": 0,
            "matched_signals": [],
            "reason": "Document text is too short (< 80 characters) to be a valid court judgment.",
        }

    head = cleaned[:6000]
    score = 0
    signals: List[str] = []

    court_hits = set(m.group(0).lower() for m in COURT_HEADER_RE.finditer(head))
    if court_hits:
        score += 3
        signals.append("indian_court_header")

    struct_hits = set(m.group(0).lower() for m in CASE_STRUCTURE_RE.finditer(head))
    if len(struct_hits) >= 2:
        score += 2
        signals.append("legal_case_structure")
    elif len(struct_hits) == 1:
        score += 1
        signals.append("partial_case_structure")

    if VS_PARTY_RE.search(head[:2500]):
        score += 1
        signals.append("adversarial_parties")

    statute_hits = set(m.group(0).lower() for m in INDIAN_STATUTE_RE.finditer(head))
    if len(statute_hits) >= 2:
        score += 2
        signals.append("indian_statutes")
    elif len(statute_hits) == 1:
        score += 1
        signals.append("single_statute_ref")

    # Require score >= 4 AND at least one judicial/statutory signal
    is_valid = score >= 4 and (
        "indian_court_header" in signals
        or ("legal_case_structure" in signals and ("indian_statutes" in signals or "single_statute_ref" in signals))
    )

    reason = None
    if not is_valid:
        reason = (
            "Rejected by Legal Document Gatekeeper: PDF does not contain sufficient Indian "
            "court headers, case party structure, or Indian statutory citations (IPC/BNS/CrPC/Acts)."
        )

    return {
        "is_valid": is_valid,
        "score": score,
        "matched_signals": signals,
        "reason": reason,
    }
