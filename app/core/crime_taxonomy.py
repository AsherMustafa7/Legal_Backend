"""Canonical display names, colors, and severity grouping for crime categories."""
from typing import Dict

# High-contrast semantic palette (e.g. Red for Murder, Crimson for Violent Crimes,
# Amber for Financial/Fraud, Violet for NDPS, Cyan for Cybercrime, etc.)
CRIME_COLOR_MAP: Dict[str, str] = {
    "murder": "#dc2626",
    "culpable_homicide_not_amounting_to_murder": "#b91c1c",
    "dowry_death": "#e11d48",
    "attempt_to_murder": "#ef4444",
    "grievous_hurt": "#f97316",
    "hurt_and_assault": "#fb923c",
    "rape_adult": "#be123c",
    "pocso_child_sexual_offence": "#9f1239",
    "sexual_harassment_outraging_modesty": "#f43f5e",
    "sexual_exploitation_and_prostitution": "#db2777",
    "sexual_offences_secondary": "#ec4899",
    "kidnapping_abduction": "#c026d3",
    "human_trafficking": "#a21caf",
    "robbery": "#ea580c",
    "dacoity": "#c2410c",
    "theft": "#d97706",
    "burglary_house_trespass": "#b45309",
    "criminal_breach_of_trust": "#ca8a04",
    "cheating_and_fraud": "#eab308",
    "forgery": "#a16207",
    "extortion_blackmail": "#9a3412",
    "criminal_conspiracy_abetment": "#7c2d12",
    "cheque_bounce_ni_act": "#f59e0b",
    "money_laundering_pmla": "#854d0e",
    "bank_and_corporate_fraud": "#d97706",
    "cybercrime": "#06b6d4",
    "ndps_drug_offences": "#7c3aed",
    "arms_and_weapon_offences": "#4c1d95",
    "terrorism_and_uapa": "#1e1b4b",
    "corruption_and_bribery": "#6366f1",
    "public_servant_offences": "#4f46e5",
    "counterfeit_currency_and_forgery_of_notes": "#4338ca",
    "smuggling_and_customs_offences": "#3730a3",
    "tax_evasion_and_gst_fraud": "#2563eb",
    "wildlife_and_forest_offences": "#15803d",
    "environmental_offences": "#16a34a",
    "road_and_motor_vehicle_offences": "#0284c7",
    "medical_negligence_and_death_by_negligence": "#0369a1",
    "poisoning": "#6b21a8",
    "perjury_false_evidence": "#64748b",
    "contempt_of_court": "#475569",
    "riots_public_order": "#dc2626",
    "arson": "#f97316",
    "property_disputes_and_title_suits": "#0d9488",
    "civil_contract_and_commercial_disputes": "#0f766e",
    "consumer_protection_violations": "#14b8a6",
    "electoral_offences": "#0891b2",
    "juvenile_offences": "#9333ea",
    "domestic_violence": "#e11d48",
    "dowry_harassment_498A": "#f43f5e",
    "organized_crime_and_racket": "#581c87",
    "illegal_land_grab_and_encroachment": "#059669",
    "market_and_trade_regulations": "#10b981",
    "miscellaneous": "#6b7280",
    "unlabeled": "#94a3b8",
    "outlier": "#cbd5e1",
}

GEOJSON_STATE_ALIASES: Dict[str, str] = {
    "Andaman & Nicobar": "Andaman and Nicobar Islands",
    "Jammu & Kashmir": "Jammu and Kashmir",
    "NCT of Delhi": "Delhi",
    "Orissa": "Odisha",
    "Pondicherry": "Puducherry",
    "Uttaranchal": "Uttarakhand",
}


def format_crime_label(slug: str) -> str:
    if not slug:
        return "Unlabeled"
    special = {
        "ndps_drug_offences": "NDPS & Drug Offences",
        "pocso_child_sexual_offence": "POCSO (Child Sexual Offences)",
        "cheque_bounce_ni_act": "Cheque Bounce (NI Act §138)",
        "money_laundering_pmla": "Money Laundering (PMLA)",
        "terrorism_and_uapa": "Terrorism & UAPA",
        "tax_evasion_and_gst_fraud": "Tax Evasion & GST Fraud",
        "dowry_harassment_498A": "Dowry Harassment (IPC §498A)",
    }
    if slug in special:
        return special[slug]
    return slug.replace("_", " ").title()


def get_crime_color(slug: str) -> str:
    return CRIME_COLOR_MAP.get(slug, "#6366f1")
