"""Normalization & cleaning utilities for legal metadata, courts, acts, IPC sections, and dates."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple


# Canonical Act name mapping (cleans legacy raw regex pattern strings like "Indian Penal Code|IPC")
CANONICAL_ACT_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("Indian Penal Code (IPC)", re.compile(r"\b(Indian Penal Code|I\.?P\.?C\.?)\b", re.I)),
    ("Code of Criminal Procedure (CrPC)", re.compile(r"\b(Code of Criminal Procedure|Cr\.?P\.?C\.?)\b", re.I)),
    ("Code of Civil Procedure (CPC)", re.compile(r"\b(Code of Civil Procedure|C\.?P\.?C\.?)\b", re.I)),
    ("Indian Evidence Act", re.compile(r"\b(Indian Evidence Act|Evidence Act)\b", re.I)),
    ("Constitution of India", re.compile(r"\bConstitution of India\b", re.I)),
    ("NDPS Act", re.compile(r"\b(Narcotic Drugs and Psychotropic Substances Act|NDPS Act)\b", re.I)),
    ("POCSO Act", re.compile(r"\b(Protection of Children from Sexual Offences Act|POCSO)\b", re.I)),
    ("Prevention of Corruption Act", re.compile(r"\b(Prevention of Corruption Act|P\.?C\.? Act)\b", re.I)),
    ("UAPA", re.compile(r"\b(Unlawful Activities \(Prevention\) Act|UAPA)\b", re.I)),
    ("PMLA", re.compile(r"\b(Prevention of Money Laundering Act|PMLA)\b", re.I)),
    ("Dowry Prohibition Act", re.compile(r"\bDowry Prohibition Act\b", re.I)),
    ("Domestic Violence Act (PWDVA)", re.compile(r"\b(Protection of Women from Domestic Violence Act|PWDVA|DV Act)\b", re.I)),
    ("Hindu Marriage Act", re.compile(r"\bHindu Marriage Act\b", re.I)),
    ("Hindu Succession Act", re.compile(r"\bHindu Succession Act\b", re.I)),
    ("Juvenile Justice Act", re.compile(r"\b(Juvenile Justice|JJ Act)\b", re.I)),
    ("Indian Contract Act", re.compile(r"\bIndian Contract Act\b", re.I)),
    ("Transfer of Property Act", re.compile(r"\bTransfer of Property Act\b", re.I)),
    ("Specific Relief Act", re.compile(r"\bSpecific Relief Act\b", re.I)),
    ("Limitation Act", re.compile(r"\bLimitation Act\b", re.I)),
    ("Companies Act", re.compile(r"\bCompanies Act\b", re.I)),
    ("Negotiable Instruments Act", re.compile(r"\b(Negotiable Instruments Act|NI Act)\b", re.I)),
    ("Arbitration and Conciliation Act", re.compile(r"\bArbitration and Conciliation Act\b", re.I)),
    ("Insolvency and Bankruptcy Code (IBC)", re.compile(r"\b(Insolvency and Bankruptcy Code|IBC)\b", re.I)),
    ("Information Technology Act", re.compile(r"\b(Information Technology Act|IT Act)\b", re.I)),
    ("Motor Vehicles Act", re.compile(r"\b(Motor Vehicles Act|MV Act)\b", re.I)),
    ("Arms Act", re.compile(r"\bArms Act\b", re.I)),
    ("SC/ST (Prevention of Atrocities) Act", re.compile(r"\bSC/?ST\b.*\bAtrocities\b|\bSC/ST Act\b", re.I)),
    ("Income Tax Act", re.compile(r"\bIncome Tax Act\b", re.I)),
    ("GST Act", re.compile(r"\b(Central Goods and Services Tax Act|CGST Act|IGST Act|GST Act)\b", re.I)),
    ("Environment (Protection) Act", re.compile(r"\bEnvironment \(Protection\) Act\b", re.I)),
    ("Wildlife Protection Act", re.compile(r"\bWildlife Protection Act\b", re.I)),
    ("Consumer Protection Act", re.compile(r"\bConsumer Protection Act\b", re.I)),
    ("Customs Act", re.compile(r"\bCustoms Act\b", re.I)),
    ("Representation of the People Act", re.compile(r"\bRepresentation of the People Act\b", re.I)),
    ("U.P. Gangsters Act", re.compile(r"\b(U\.P\. Gangsters|Gangsters Act)\b", re.I)),
    ("U.P. Revenue Code", re.compile(r"\bU\.P\. Revenue Code\b", re.I)),
    ("U.P. Excise Act", re.compile(r"\bU\.P\. Excise Act\b", re.I)),
]

# Legacy raw regex pattern string -> clean display name
LEGACY_ACT_REMAP = {
    r"Indian Penal Code|IPC": "Indian Penal Code (IPC)",
    r"Code of Criminal Procedure|CrPC": "Code of Criminal Procedure (CrPC)",
    r"Code of Civil Procedure|CPC": "Code of Civil Procedure (CPC)",
    r"Indian Evidence Act|Evidence Act": "Indian Evidence Act",
    r"Narcotic Drugs and Psychotropic Substances Act|NDPS Act": "NDPS Act",
    r"Protection of Children from Sexual Offences Act|POCSO Act": "POCSO Act",
    r"Prevention of Corruption Act|PC Act": "Prevention of Corruption Act",
    r"Unlawful Activities \(Prevention\) Act|UAPA": "UAPA",
    r"Prevention of Money Laundering Act|PMLA": "PMLA",
    r"Protection of Women from Domestic Violence Act|PWDVA|DV Act": "Domestic Violence Act (PWDVA)",
    r"Juvenile Justice \(Care and Protection of Children\) Act|JJ Act": "Juvenile Justice Act",
    r"Negotiable Instruments Act|NI Act": "Negotiable Instruments Act",
    r"Insolvency and Bankruptcy Code|IBC": "Insolvency and Bankruptcy Code (IBC)",
    r"Securities and Exchange Board of India Act|SEBI Act": "SEBI Act",
    r"Information Technology Act|IT Act": "Information Technology Act",
    r"Right to Information Act|RTI Act": "RTI Act",
    r"Environment \(Protection\) Act": "Environment (Protection) Act",
    r"Motor Vehicles Act|MV Act": "Motor Vehicles Act",
    r"SC/ST \(Prevention of Atrocities\) Act|SC/ST Act": "SC/ST (Prevention of Atrocities) Act",
    r"Central Goods and Services Tax Act|CGST Act": "CGST Act",
    r"Integrated Goods and Services Tax Act|IGST Act": "IGST Act",
    r"U\.P\. Gangsters and Anti-Social Activities \(Prevention\) Act|Gangsters Act": "U.P. Gangsters Act",
    r"U\.P\. Urban Buildings \(Regulation of Letting, Rent and Eviction\) Act|U\.P\. Rent Control Act": "U.P. Rent Control Act",
    r"Constitution of India|Constitution": "Constitution of India",
}

# Meaningful IPC section range (Indian Penal Code has sections 1 to 511; criminal offences mostly >= 100)
VALID_IPC_RE = re.compile(r"^([1-9]\d{1,2})([A-Z])?$")

# High-priority crime label ranking when a case triggers multiple seed labels
CRIME_PRIORITY_ORDER = [
    "murder",
    "dowry_death",
    "culpable_homicide_not_amounting_to_murder",
    "attempt_to_murder",
    "pocso_child_sexual_offence",
    "rape_adult",
    "terrorism_and_uapa",
    "human_trafficking",
    "kidnapping_abduction",
    "ndps_drug_offences",
    "money_laundering_pmla",
    "dacoity",
    "robbery",
    "cybercrime",
    "dowry_harassment_498A",
    "domestic_violence",
    "sexual_harassment_outraging_modesty",
    "corruption_and_bribery",
    "bank_and_corporate_fraud",
    "cheating_and_fraud",
    "forgery",
    "cheque_bounce_ni_act",
    "criminal_breach_of_trust",
    "extortion_blackmail",
    "theft",
    "burglary_house_trespass",
    "arms_and_weapon_offences",
    "grievous_hurt",
    "hurt_and_assault",
    "riots_public_order",
    "arson",
    "poisoning",
    "smuggling_and_customs_offences",
    "tax_evasion_and_gst_fraud",
    "counterfeit_currency_and_forgery_of_notes",
    "wildlife_and_forest_offences",
    "environmental_offences",
    "road_and_motor_vehicle_offences",
    "medical_negligence_and_death_by_negligence",
    "electoral_offences",
    "organized_crime_and_racket",
    "illegal_land_grab_and_encroachment",
    "criminal_conspiracy_abetment",
    "perjury_false_evidence",
    "contempt_of_court",
    "juvenile_offences",
    "consumer_protection_violations",
    "property_disputes_and_title_suits",
    "civil_contract_and_commercial_disputes",
    "public_servant_offences",
    "market_and_trade_regulations",
    "sexual_exploitation_and_prostitution",
    "sexual_offences_secondary",
    "miscellaneous",
]
_PRIORITY_RANK = {lbl: idx for idx, lbl in enumerate(CRIME_PRIORITY_ORDER)}


CANONICAL_HIGH_COURTS: List[Tuple[str, str]] = [
    ("ALLAHABAD", "Allahabad High Court"),
    ("LUCKNOW", "Allahabad High Court"),
    ("BOMBAY", "Bombay High Court"),
    ("MUMBAI", "Bombay High Court"),
    ("NAGPUR", "Bombay High Court"),
    ("AURANGABAD", "Bombay High Court"),
    ("CALCUTTA", "Calcutta High Court"),
    ("KOLKATA", "Calcutta High Court"),
    ("MADRAS", "Madras High Court"),
    ("CHENNAI", "Madras High Court"),
    ("MADURAI", "Madras High Court"),
    ("DELHI", "Delhi High Court"),
    ("KERALA", "Kerala High Court"),
    ("ERNAKULAM", "Kerala High Court"),
    ("KARNATAKA", "Karnataka High Court"),
    ("BENGALURU", "Karnataka High Court"),
    ("BANGALORE", "Karnataka High Court"),
    ("GUJARAT", "Gujarat High Court"),
    ("AHMEDABAD", "Gujarat High Court"),
    ("PATNA", "Patna High Court"),
    ("PUNJAB", "Punjab and Haryana High Court"),
    ("HARYANA", "Punjab and Haryana High Court"),
    ("CHANDIGARH", "Punjab and Haryana High Court"),
    ("RAJASTHAN", "Rajasthan High Court"),
    ("JODHPUR", "Rajasthan High Court"),
    ("JAIPUR", "Rajasthan High Court"),
    ("JHARKHAND", "Jharkhand High Court"),
    ("RANCHI", "Jharkhand High Court"),
    ("MADHYA PRADESH", "Madhya Pradesh High Court"),
    ("JABALPUR", "Madhya Pradesh High Court"),
    ("INDORE", "Madhya Pradesh High Court"),
    ("GWALIOR", "Madhya Pradesh High Court"),
    ("CHHATTISGARH", "Chhattisgarh High Court"),
    ("BILASPUR", "Chhattisgarh High Court"),
    ("ORISSA", "Orissa High Court"),
    ("ODISHA", "Orissa High Court"),
    ("CUTTACK", "Orissa High Court"),
    ("GAUHATI", "Gauhati High Court"),
    ("GUWAHATI", "Gauhati High Court"),
    ("SIKKIM", "Sikkim High Court"),
    ("MANIPUR", "Manipur High Court"),
    ("MEGHALAYA", "Meghalaya High Court"),
    ("TRIPURA", "Tripura High Court"),
    ("JAMMU", "Jammu & Kashmir and Ladakh High Court"),
    ("KASHMIR", "Jammu & Kashmir and Ladakh High Court"),
    ("SRINAGAR", "Jammu & Kashmir and Ladakh High Court"),
    ("ANDHRA PRADESH", "Andhra Pradesh High Court"),
    ("TELANGANA", "Telangana High Court"),
    ("HYDERABAD", "Telangana High Court"),
    ("UTTARAKHAND", "Uttarakhand High Court"),
    ("NAINITAL", "Uttarakhand High Court"),
    ("HIMACHAL", "Himachal Pradesh High Court"),
    ("SHIMLA", "Himachal Pradesh High Court"),
]


def clean_court_name(raw_court: Optional[str], source_corpus: str = "") -> Tuple[str, str]:
    """Return (court_level, canonical_court_name)."""
    if raw_court:
        first_line = str(raw_court).split("\n")[0].strip()
        first_line = re.sub(r"\s+", " ", first_line)
        first_line = re.sub(r"\b(PRESENT|DATED|CIVIL|CRIMINAL|WRIT|LETTERS|APPEAL|WP|CR)\b.*$", "", first_line, flags=re.I).strip(" ,-.:;")
        upper = first_line.upper()
        if "SUPREME COURT" in upper:
            return "Supreme Court", "Supreme Court of India"
        if "HIGH COURT" in upper:
            for kw, canonical in CANONICAL_HIGH_COURTS:
                if kw in upper:
                    return "High Court", canonical
            cleaned = re.sub(r"\s+", " ", first_line).title()
            cleaned = cleaned.replace(" Of ", " of ").replace(" At ", " at ").replace(" And ", " and ").replace(" For ", " for ")
            return "High Court", cleaned[:140]
        if "DISTRICT COURT" in upper or "SESSIONS JUDGE" in upper:
            return "District/Other", first_line.title()[:140]

    if source_corpus == "supreme_court":
        return "Supreme Court", "Supreme Court of India"
    if source_corpus == "high_court":
        return "High Court", "High Court (Unspecified)"
    return "District/Other", "Unknown Court"


def clean_party_or_title(text: Optional[str], max_len: int = 240) -> Optional[str]:
    if not text:
        return None
    s = re.sub(r"\s+", " ", str(text)).strip()
    # Remove trailing "on 30 April, 2019" artifacts from IndianKanoon titles
    s = re.sub(r"\s+on\s+\d{1,2}\s+[A-Za-z]+(?:,?\s+\d{4})?.*$", "", s, flags=re.I).strip(" ,.-")
    return s[:max_len] if s else None


def clean_acts(raw_acts: List[str]) -> List[str]:
    cleaned = []
    seen = set()
    for a in raw_acts or []:
        if not a:
            continue
        mapped = LEGACY_ACT_REMAP.get(a)
        if not mapped:
            # Clean up any regex pipe or escaped punctuation
            mapped = a.split("|")[0].replace(r"\.", ".").replace(r"\(", "(").replace(r"\)", ")").strip()
        if mapped and mapped not in seen:
            seen.add(mapped)
            cleaned.append(mapped)
    return cleaned


def clean_ipc_sections(raw_sections: List[str]) -> List[str]:
    """Filter out obvious non-IPC tiny numbers (e.g. '1', '2', '3') and keep valid IPC sections (<= 511)."""
    out = []
    seen = set()
    for sec in raw_sections or []:
        s = str(sec).strip().upper().lstrip("0")
        m = VALID_IPC_RE.match(s)
        if not m:
            continue
        num = int(m.group(1))
        # Valid IPC substantive sections run up to 511 (skip tiny procedural/subsection numbers < 100)
        if 100 <= num <= 511:
            if s not in seen:
                seen.add(s)
                out.append(s)
    return sorted(out, key=lambda x: (int(re.match(r"\d+", x).group()), x))[:25]


def parse_year(date_str: Optional[str], fallback_text: Optional[str] = None) -> Optional[int]:
    for candidate in (date_str, fallback_text):
        if not candidate:
            continue
        years = re.findall(r"\b(19[5-9]\d|20[0-2]\d)\b", str(candidate))
        if years:
            # Prefer last 4-digit year in date string or filename
            y = int(years[-1])
            if 1950 <= y <= 2026:
                return y
    return None


def pick_primary_crime_label(crime_labels: List[str]) -> str:
    if not crime_labels:
        return "unlabeled"
    unique = [c for c in crime_labels if c]
    if not unique:
        return "unlabeled"
    unique.sort(key=lambda lbl: _PRIORITY_RANK.get(lbl, 999))
    return unique[0]
