"""
Projected population (in millions) for all 36 Indian States & Union Territories
(based on NCP / Ministry of Health & Family Welfare population projections)
used to compute per-capita judicial filing rates (cases per 10M residents).
"""
from typing import Dict, Optional

STATE_POPULATION_MILLIONS: Dict[str, float] = {
    "Uttar Pradesh": 238.0,
    "Maharashtra": 127.5,
    "Bihar": 129.0,
    "West Bengal": 99.6,
    "Madhya Pradesh": 87.7,
    "Tamil Nadu": 77.2,
    "Rajasthan": 82.0,
    "Karnataka": 68.1,
    "Gujarat": 72.5,
    "Andhra Pradesh": 53.4,
    "Odisha": 46.7,
    "Telangana": 38.3,
    "Kerala": 35.9,
    "Jharkhand": 40.1,
    "Assam": 36.2,
    "Punjab": 31.0,
    "Chhattisgarh": 30.6,
    "Haryana": 30.6,
    "Delhi": 21.7,
    "Jammu and Kashmir": 13.7,
    "Uttarakhand": 11.8,
    "Himachal Pradesh": 7.5,
    "Tripura": 4.2,
    "Meghalaya": 3.4,
    "Manipur": 3.2,
    "Nagaland": 2.2,
    "Goa": 1.6,
    "Arunachal Pradesh": 1.6,
    "Puducherry": 1.7,
    "Mizoram": 1.3,
    "Chandigarh": 1.25,
    "Sikkim": 0.70,
    "Dadra and Nagar Haveli and Daman and Diu": 1.3,
    "Andaman and Nicobar Islands": 0.41,
    "Ladakh": 0.30,
    "Lakshadweep": 0.07,
}


def compute_rate_per_10m(case_count: int, state: Optional[str]) -> Optional[float]:
    if not state:
        return None
    pop_m = STATE_POPULATION_MILLIONS.get(state)
    if not pop_m or pop_m <= 0:
        return None
    return round((case_count / pop_m) * 10.0, 2)
