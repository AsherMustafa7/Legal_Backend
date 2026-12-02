"""Unit tests for 3-tier court-aware extraction, BNS 2023 crosswalk, and 36-state geocoding."""
from app.core.bns_crosswalk import enrich_ipc_with_bns, lookup_bns_to_ipc
from app.services.cleaners import clean_court_name
from app.services.extractor import extract_case_from_text
from app.services.geocoder import get_geocoder


def test_all_36_states_including_tripura_present():
    geocoder = get_geocoder()
    states = geocoder.list_states()
    assert len(states) == 36
    assert "Tripura" in states
    res = geocoder.resolve(state="Tripura", city="Agartala")
    assert res["state"] == "Tripura"
    assert res["geo_precision"] == "city"
    assert res["latitude"] is not None


def test_hc_disambiguation_hamirpur_allahabad_vs_himachal():
    up_text = """
    IN THE HIGH COURT OF JUDICATURE AT ALLAHABAD
    Ramesh Kumar vs State of U.P.
    Dated: 14 March 2023
    JUDGMENT: Convicted under Section 302 IPC for murder at Police Station Kotwali, District Hamirpur.
    """
    res_up = extract_case_from_text(up_text, use_ollama=False)
    assert res_up["court_level"] == "High Court"
    assert res_up["court_name"] == "Allahabad High Court"
    assert res_up["location"]["state"] == "Uttar Pradesh"
    assert res_up["location"]["district"] == "Hamirpur"
    assert res_up["primary_crime_label"] == "murder"

    hp_text = """
    IN THE HIGH COURT OF HIMACHAL PRADESH AT SHIMLA
    Suresh Thakur vs State of Himachal Pradesh
    Dated: 02 May 2023
    JUDGMENT: Convicted under Section 379 IPC for theft committed in District Hamirpur.
    """
    res_hp = extract_case_from_text(hp_text, use_ollama=False)
    assert res_hp["court_level"] == "High Court"
    assert res_hp["location"]["state"] == "Himachal Pradesh"
    assert res_hp["location"]["district"] == "Hamirpur"
    assert res_hp["primary_crime_label"] == "theft"


def test_supreme_court_appealed_high_court_disambiguation():
    sc_text = """
    IN THE SUPREME COURT OF INDIA
    Criminal Appeal No. 982 of 2022
    Arjun Deshmukh vs State of Maharashtra
    Date: 19 August 2022
    JUDGMENT: This appeal arises from the judgment passed by the High Court of Bombay affirming conviction
    under Section 420 IPC and Section 120B IPC for cheating and fraud in Pune.
    """
    res = extract_case_from_text(sc_text, use_ollama=False)
    assert res["court_level"] == "Supreme Court"
    assert "Maharashtra" in res["court_jurisdiction_states"]
    assert res["location"]["state"] == "Maharashtra"
    assert res["location"]["district"] == "Pune"
    assert res["primary_crime_label"] == "cheating_and_fraud"


def test_bns_2023_crosswalk_and_detection():
    bns_text = """
    IN THE HIGH COURT OF JUDICATURE AT PATNA
    State of Bihar vs Mohan Das
    Dated: 12 November 2024
    JUDGMENT: Charges framed under Section 103 of the Bharatiya Nyaya Sanhita (BNS) in District Gaya.
    """
    res = extract_case_from_text(bns_text, use_ollama=False)
    assert "302" in res["ipc_sections"]
    assert res["primary_crime_label"] == "murder"
    assert any(m["ipc"] == "302" and m["bns"] == "103" for m in res["ipc_bns_mappings"])
    assert "Bharatiya Nyaya Sanhita (BNS, 2023)" in res["acts"]

    assert lookup_bns_to_ipc("318")["ipc"] in {"415", "420"}
    enriched = enrich_ipc_with_bns(["302", "498A"])
    assert len(enriched) == 2


def test_canonical_court_deduplication():
    assert clean_court_name("HIGH COURT OF JUDICATURE AT ALLAHABAD") == ("High Court", "Allahabad High Court")
    assert clean_court_name("High Court of Allahabad") == ("High Court", "Allahabad High Court")
    assert clean_court_name("HIGH COURT OF KERALA AT ERNAKULAM\nPRESENT") == ("High Court", "Kerala High Court")
    assert clean_court_name("SUPREME COURT OF INDIA") == ("Supreme Court", "Supreme Court of India")
