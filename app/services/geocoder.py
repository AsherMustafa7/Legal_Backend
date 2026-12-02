"""Hierarchical Indian geocoder backed by the 36-state/UT india_places.json gazetteer."""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.crime_taxonomy import GEOJSON_STATE_ALIASES


def norm_place_key(value: Optional[str]) -> str:
    if not value:
        return ""
    s = unicodedata.normalize("NFKD", str(value)).lower().strip()
    s = re.sub(r"\b(state|the|of|dist|district|province|ut|union territory|city|town)\b", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


class IndiaGeocoder:
    """Resolves (state, district, city, raw) -> (canonical_state, lat, lon, precision)."""

    def __init__(self, places_path: Path):
        with open(places_path, "r", encoding="utf-8") as f:
            self.places: Dict[str, dict] = json.load(f)

        self.state_canon_by_norm: Dict[str, str] = {}
        self.state_centroids: Dict[str, Tuple[float, float]] = {}
        # Scoped indexes (preferring exact state -> district/city match to avoid Indian place collisions!)
        self.scoped_district_coords: Dict[Tuple[str, str], Tuple[float, float, str]] = {}
        self.scoped_city_coords: Dict[Tuple[str, str], Tuple[float, float, str, Optional[str]]] = {}
        # Global fallback indexes
        self.global_district_coords: Dict[str, Tuple[float, float, str, str]] = {}
        self.global_city_coords: Dict[str, Tuple[float, float, str, Optional[str], str]] = {}

        self._build_indices()

    def _build_indices(self) -> None:
        for state_name, info in self.places.items():
            st_norm = norm_place_key(state_name)
            self.state_canon_by_norm[st_norm] = state_name

            centroid = info.get("centroid")
            if isinstance(centroid, list) and len(centroid) == 2:
                self.state_centroids[state_name] = (float(centroid[0]), float(centroid[1]))

            districts = info.get("districts") or {}
            if isinstance(districts, dict):
                for dname, dinfo in districts.items():
                    dn = norm_place_key(dname)
                    if not dn:
                        continue
                    dcoords = dinfo.get("coordinates") if isinstance(dinfo, dict) else None
                    if isinstance(dcoords, list) and len(dcoords) == 2:
                        lat, lon = float(dcoords[0]), float(dcoords[1])
                        self.scoped_district_coords[(state_name, dn)] = (lat, lon, dname)
                        self.global_district_coords.setdefault(dn, (lat, lon, state_name, dname))

                    mcs = (dinfo.get("major_cities") or dinfo.get("cities") or {}) if isinstance(dinfo, dict) else {}
                    if isinstance(mcs, dict):
                        for cname, ccoords in mcs.items():
                            cn = norm_place_key(cname)
                            if not cn:
                                continue
                            if isinstance(ccoords, list) and len(ccoords) == 2:
                                clat, clon = float(ccoords[0]), float(ccoords[1])
                                self.scoped_city_coords[(state_name, cn)] = (clat, clon, cname, dname)
                                self.global_city_coords.setdefault(cn, (clat, clon, state_name, dname, cname))

            state_cities = info.get("major_cities") or info.get("cities") or {}
            if isinstance(state_cities, dict):
                for cname, ccoords in state_cities.items():
                    cn = norm_place_key(cname)
                    if not cn:
                        continue
                    if isinstance(ccoords, list) and len(ccoords) == 2:
                        clat, clon = float(ccoords[0]), float(ccoords[1])
                        self.scoped_city_coords.setdefault((state_name, cn), (clat, clon, cname, None))
                        self.global_city_coords.setdefault(cn, (clat, clon, state_name, None, cname))

        # Register aliases
        for alias, canon in GEOJSON_STATE_ALIASES.items():
            if canon in self.places:
                self.state_canon_by_norm[norm_place_key(alias)] = canon

    def canonicalize_state(self, state: Optional[str]) -> Optional[str]:
        if not state:
            return None
        if state in self.places:
            return state
        if state in GEOJSON_STATE_ALIASES:
            return GEOJSON_STATE_ALIASES[state]
        sn = norm_place_key(state)
        return self.state_canon_by_norm.get(sn)

    def resolve(
        self,
        state: Optional[str] = None,
        district: Optional[str] = None,
        city: Optional[str] = None,
        raw: Optional[str] = None,
    ) -> dict:
        """
        Resolve coordinates with strict state-scoped priority first:
          1) City inside canonical state
          2) District inside canonical state
          3) Global city match
          4) Global district match
          5) State centroid
        """
        canon_state = self.canonicalize_state(state)
        cn = norm_place_key(city)
        dn = norm_place_key(district)
        rn = norm_place_key(raw)

        # 1. Scoped city match inside resolved state
        if canon_state:
            for key in (cn, rn):
                if key and (canon_state, key) in self.scoped_city_coords:
                    lat, lon, cname, dname = self.scoped_city_coords[(canon_state, key)]
                    return {
                        "state": canon_state,
                        "district": district or dname,
                        "city": cname,
                        "latitude": lat,
                        "longitude": lon,
                        "geo_precision": "city",
                    }
            # 2. Scoped district match inside resolved state
            for key in (dn, rn):
                if key and (canon_state, key) in self.scoped_district_coords:
                    lat, lon, dname = self.scoped_district_coords[(canon_state, key)]
                    return {
                        "state": canon_state,
                        "district": dname,
                        "city": city,
                        "latitude": lat,
                        "longitude": lon,
                        "geo_precision": "district",
                    }

        # 3. Global city match (when state wasn't known)
        for key in (cn, rn):
            if key and key in self.global_city_coords:
                lat, lon, st_name, dname, cname = self.global_city_coords[key]
                return {
                    "state": canon_state or st_name,
                    "district": district or dname,
                    "city": cname,
                    "latitude": lat,
                    "longitude": lon,
                    "geo_precision": "city",
                }

        # 4. Global district match
        for key in (dn, rn):
            if key and key in self.global_district_coords:
                lat, lon, st_name, dname = self.global_district_coords[key]
                return {
                    "state": canon_state or st_name,
                    "district": dname,
                    "city": city,
                    "latitude": lat,
                    "longitude": lon,
                    "geo_precision": "district",
                }

        # 5. State centroid fallback
        if canon_state and canon_state in self.state_centroids:
            lat, lon = self.state_centroids[canon_state]
            return {
                "state": canon_state,
                "district": district,
                "city": city,
                "latitude": lat,
                "longitude": lon,
                "geo_precision": "state_centroid",
            }

        return {
            "state": canon_state,
            "district": district,
            "city": city,
            "latitude": None,
            "longitude": None,
            "geo_precision": "none",
        }

    @staticmethod
    def deterministic_jitter(lat: float, lon: float, seed_key: str, max_deg: float = 0.045) -> Tuple[float, float]:
        """Apply tiny deterministic jitter so stacked cases at the same court/district fan out cleanly."""
        digest = hashlib.md5(seed_key.encode("utf-8")).digest()
        angle = (int.from_bytes(digest[:4], "big") / 2**32) * 2.0 * math.pi
        radius = math.sqrt(int.from_bytes(digest[4:8], "big") / 2**32) * max_deg
        return round(lat + radius * math.sin(angle), 5), round(lon + radius * math.cos(angle), 5)

    def list_states(self) -> List[str]:
        return sorted(self.places.keys())


@lru_cache(maxsize=1)
def get_geocoder() -> IndiaGeocoder:
    return IndiaGeocoder(settings.places_path)
