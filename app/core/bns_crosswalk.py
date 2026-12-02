"""
Canonical IPC (Indian Penal Code, 1860) <-> BNS (Bharatiya Nyaya Sanhita, 2023) Crosswalk.

India replaced the IPC with the BNS effective July 1, 2024. This crosswalk allows
judgments citing either legacy IPC sections or modern BNS sections to be unified
for lawmaker analytics and statutory lookup.
"""
from __future__ import annotations

from typing import Dict, List, Optional

# IPC Section -> (BNS Section, Offence Description, Primary Crime Slug)
IPC_TO_BNS: Dict[str, dict] = {
    "120B": {"bns": "61", "offence": "Criminal Conspiracy", "crime_slug": "criminal_conspiracy_abetment"},
    "121": {"bns": "147", "offence": "Waging War Against India", "crime_slug": "terrorism_and_uapa"},
    "124A": {"bns": "152", "offence": "Acts Endangering Sovereignty (replaced Sedition)", "crime_slug": "terrorism_and_uapa"},
    "147": {"bns": "191(2)", "offence": "Rioting", "crime_slug": "riots_public_order"},
    "148": {"bns": "191(3)", "offence": "Rioting Armed with Deadly Weapon", "crime_slug": "riots_public_order"},
    "149": {"bns": "190", "offence": "Unlawful Assembly Common Object", "crime_slug": "riots_public_order"},
    "191": {"bns": "227", "offence": "Giving False Evidence", "crime_slug": "perjury_false_evidence"},
    "193": {"bns": "229", "offence": "Punishment for False Evidence (Perjury)", "crime_slug": "perjury_false_evidence"},
    "279": {"bns": "281", "offence": "Rash Driving on Public Way", "crime_slug": "road_and_motor_vehicle_offences"},
    "302": {"bns": "103", "offence": "Murder", "crime_slug": "murder"},
    "304": {"bns": "105", "offence": "Culpable Homicide Not Amounting to Murder", "crime_slug": "culpable_homicide_not_amounting_to_murder"},
    "304A": {"bns": "106", "offence": "Causing Death by Negligence", "crime_slug": "road_and_motor_vehicle_offences"},
    "304B": {"bns": "80", "offence": "Dowry Death", "crime_slug": "dowry_death"},
    "306": {"bns": "108", "offence": "Abetment of Suicide", "crime_slug": "culpable_homicide_not_amounting_to_murder"},
    "307": {"bns": "109", "offence": "Attempt to Murder", "crime_slug": "attempt_to_murder"},
    "320": {"bns": "116", "offence": "Grievous Hurt", "crime_slug": "grievous_hurt"},
    "323": {"bns": "115(2)", "offence": "Voluntarily Causing Hurt", "crime_slug": "hurt_and_assault"},
    "324": {"bns": "118(1)", "offence": "Voluntarily Causing Hurt by Dangerous Weapons", "crime_slug": "hurt_and_assault"},
    "325": {"bns": "117(2)", "offence": "Voluntarily Causing Grievous Hurt", "crime_slug": "grievous_hurt"},
    "326": {"bns": "118(2)", "offence": "Grievous Hurt by Dangerous Weapons", "crime_slug": "grievous_hurt"},
    "354": {"bns": "74", "offence": "Assault to Outrage Modesty of Woman", "crime_slug": "sexual_harassment_outraging_modesty"},
    "354A": {"bns": "75", "offence": "Sexual Harassment", "crime_slug": "sexual_harassment_outraging_modesty"},
    "363": {"bns": "137(2)", "offence": "Kidnapping", "crime_slug": "kidnapping_abduction"},
    "364": {"bns": "140(1)", "offence": "Kidnapping or Abducting in Order to Murder", "crime_slug": "kidnapping_abduction"},
    "366": {"bns": "87", "offence": "Kidnapping/Abducting Woman to Compel Marriage", "crime_slug": "kidnapping_abduction"},
    "370": {"bns": "143", "offence": "Trafficking of Person", "crime_slug": "human_trafficking"},
    "376": {"bns": "64", "offence": "Rape", "crime_slug": "rape_adult"},
    "379": {"bns": "303(2)", "offence": "Theft", "crime_slug": "theft"},
    "380": {"bns": "305", "offence": "Theft in Dwelling House", "crime_slug": "burglary_house_trespass"},
    "384": {"bns": "308(2)", "offence": "Extortion", "crime_slug": "extortion_blackmail"},
    "392": {"bns": "309(4)", "offence": "Robbery", "crime_slug": "robbery"},
    "395": {"bns": "310(2)", "offence": "Dacoity", "crime_slug": "dacoity"},
    "396": {"bns": "310(3)", "offence": "Dacoity with Murder", "crime_slug": "dacoity"},
    "406": {"bns": "316(2)", "offence": "Criminal Breach of Trust", "crime_slug": "criminal_breach_of_trust"},
    "409": {"bns": "316(5)", "offence": "Criminal Breach of Trust by Public Servant/Banker", "crime_slug": "criminal_breach_of_trust"},
    "415": {"bns": "318(1)", "offence": "Cheating", "crime_slug": "cheating_and_fraud"},
    "420": {"bns": "318(4)", "offence": "Cheating & Dishonestly Inducing Delivery of Property", "crime_slug": "cheating_and_fraud"},
    "435": {"bns": "326(f)", "offence": "Mischief by Fire or Explosive (Arson)", "crime_slug": "arson"},
    "457": {"bns": "331(4)", "offence": "Lurking House-Trespass or House-Breaking by Night", "crime_slug": "burglary_house_trespass"},
    "463": {"bns": "336(1)", "offence": "Forgery", "crime_slug": "forgery"},
    "465": {"bns": "336(2)", "offence": "Punishment for Forgery", "crime_slug": "forgery"},
    "467": {"bns": "338", "offence": "Forgery of Valuable Security / Will", "crime_slug": "forgery"},
    "468": {"bns": "336(3)", "offence": "Forgery for Purpose of Cheating", "crime_slug": "forgery"},
    "471": {"bns": "340(2)", "offence": "Using Forged Document as Genuine", "crime_slug": "forgery"},
    "489C": {"bns": "179", "offence": "Possession of Forged or Counterfeit Currency Notes", "crime_slug": "counterfeit_currency_and_forgery_of_notes"},
    "498A": {"bns": "85", "offence": "Cruelty by Husband or Relatives (Dowry Harassment)", "crime_slug": "dowry_harassment_498A"},
    "504": {"bns": "352", "offence": "Intentional Insult to Provoke Breach of Peace", "crime_slug": "hurt_and_assault"},
    "506": {"bns": "351(2)", "offence": "Criminal Intimidation", "crime_slug": "extortion_blackmail"},
}

# Reverse lookup: base BNS section number (e.g. "103", "318", "64") -> IPC info
BNS_BASE_TO_IPC: Dict[str, dict] = {}
for _ipc, _meta in IPC_TO_BNS.items():
    base_bns = _meta["bns"].split("(")[0].upper()
    BNS_BASE_TO_IPC.setdefault(base_bns, {"ipc": _ipc, **_meta})


def enrich_ipc_with_bns(ipc_sections: List[str]) -> List[dict]:
    """Return structured IPC <-> BNS crosswalk entries for the given IPC sections."""
    out: List[dict] = []
    seen = set()
    for sec in ipc_sections or []:
        key = str(sec).strip().upper()
        if not key or key in seen:
            continue
        seen.add(key)
        meta = IPC_TO_BNS.get(key)
        if meta:
            out.append(
                {
                    "ipc": key,
                    "bns": meta["bns"],
                    "offence": meta["offence"],
                }
            )
    return out


def lookup_bns_to_ipc(bns_sec: str) -> Optional[dict]:
    base = str(bns_sec).strip().upper().split("(")[0]
    return BNS_BASE_TO_IPC.get(base)
