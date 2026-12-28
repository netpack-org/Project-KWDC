"""
Ranks warehouses for a client's space request (admin "Match & Book").

Order:
  1. Space: free space within +/-10% of the request first ("Best match"),
     then 10-20% more ("Good match"), then much bigger ("Bigger space"), then too small.
  2. Inside each group: nearer and with more of the requested features first.

The client types the place as free text ("near kalimati"). It is matched to a built-in list of
place names (Kathmandu Valley areas and main cities), or to a warehouse's own place name;
if nothing is recognised, warehouses in the same district / municipality named in the text come first.
"""
import difflib
import json
import math
import re
from typing import Dict, List, Optional, Tuple

# Approximate centre points (lat, lng).
PLACES: Dict[str, Tuple[float, float]] = {
    # Kathmandu
    "kalimati": (27.6990, 85.2990), "teku": (27.6960, 85.3060), "balkhu": (27.6840, 85.2970), "kalanki": (27.6935, 85.2810),
    "kuleshwor": (27.6920, 85.2950), "bafal": (27.7020, 85.2850), "sitapaila": (27.7090, 85.2770), "naikap": (27.6950, 85.2660),
    "thankot": (27.6890, 85.2220), "swayambhu": (27.7149, 85.2904), "tripureshwor": (27.6950, 85.3110), "thapathali": (27.6900, 85.3170),
    "maitighar": (27.6940, 85.3220), "new road": (27.7030, 85.3100), "newroad": (27.7030, 85.3100), "asan": (27.7080, 85.3110),
    "ratnapark": (27.7060, 85.3150), "putalisadak": (27.7040, 85.3210), "kamalpokhari": (27.7090, 85.3250), "dillibazar": (27.7050, 85.3270),
    "naxal": (27.7140, 85.3290), "lazimpat": (27.7230, 85.3220), "thamel": (27.7150, 85.3123), "balaju": (27.7340, 85.3020),
    "gongabu": (27.7350, 85.3140), "samakhusi": (27.7300, 85.3170), "machhapokhari": (27.7360, 85.3060), "manamaiju": (27.7460, 85.3000),
    "tokha": (27.7600, 85.3280), "dhapasi": (27.7480, 85.3290), "basundhara": (27.7420, 85.3330), "maharajgunj": (27.7370, 85.3300),
    "golfutar": (27.7500, 85.3400), "budhanilkantha": (27.7650, 85.3650), "bansbari": (27.7450, 85.3420), "dhumbarahi": (27.7320, 85.3440),
    "chabahil": (27.7170, 85.3470), "gaushala": (27.7070, 85.3430), "battisputali": (27.7040, 85.3420), "old baneshwor": (27.7020, 85.3380),
    "baneshwor": (27.6915, 85.3420), "new baneshwor": (27.6915, 85.3420), "bijulibazar": (27.6900, 85.3300), "sinamangal": (27.6960, 85.3540),
    "tinkune": (27.6860, 85.3470), "koteshwor": (27.6780, 85.3490), "pepsicola": (27.6880, 85.3640), "boudha": (27.7215, 85.3620),
    "bouddha": (27.7215, 85.3620), "jorpati": (27.7260, 85.3780), "kapan": (27.7380, 85.3600), "gokarna": (27.7380, 85.3900),
    "mulpani": (27.7180, 85.4000), "sundarijal": (27.7680, 85.4260), "kirtipur": (27.6780, 85.2780), "chobhar": (27.6620, 85.2920),
    "dhobighat": (27.6730, 85.3020), "teku dovan": (27.6960, 85.3060),
    # Lalitpur
    "patan": (27.6730, 85.3250), "lalitpur": (27.6670, 85.3200), "pulchowk": (27.6780, 85.3170), "jawalakhel": (27.6730, 85.3130),
    "kupondole": (27.6880, 85.3170), "sanepa": (27.6850, 85.3060), "jhamsikhel": (27.6800, 85.3090), "ekantakuna": (27.6670, 85.3080),
    "nakhu": (27.6670, 85.3020), "bhaisepati": (27.6500, 85.3030), "hattiban": (27.6550, 85.3150), "lagankhel": (27.6680, 85.3230),
    "satdobato": (27.6590, 85.3240), "gwarko": (27.6670, 85.3330), "imadol": (27.6630, 85.3420), "sankhamul": (27.6830, 85.3310),
    "tikathali": (27.6550, 85.3600), "lubhu": (27.6430, 85.3800), "harisiddhi": (27.6400, 85.3400), "dhapakhel": (27.6400, 85.3300),
    "thecho": (27.6200, 85.3200), "chapagaun": (27.6000, 85.3300), "godawari": (27.5920, 85.3800), "lokanthali": (27.6750, 85.3600),
    # Bhaktapur
    "bhaktapur": (27.6710, 85.4298), "thimi": (27.6800, 85.3880), "kausaltar": (27.6790, 85.3670), "gatthaghar": (27.6800, 85.3750),
    "sallaghari": (27.6730, 85.4100), "suryabinayak": (27.6620, 85.4380), "jagati": (27.6640, 85.4400), "changunarayan": (27.7160, 85.4280),
    "nagarkot": (27.7150, 85.5200),
    # Outside the valley
    "banepa": (27.6320, 85.5210), "dhulikhel": (27.6200, 85.5560), "hetauda": (27.4280, 85.0320), "birgunj": (27.0104, 84.8770),
    "simara": (27.1650, 84.9800), "pathlaiya": (27.1700, 85.0000), "bharatpur": (27.6830, 84.4350), "chitwan": (27.6830, 84.4350),
    "narayangarh": (27.6990, 84.4300), "pokhara": (28.2096, 83.9856), "butwal": (27.7006, 83.4483), "bhairahawa": (27.5050, 83.4500),
    "nepalgunj": (28.0500, 81.6170), "dhangadhi": (28.6850, 80.6000), "biratnagar": (26.4525, 87.2718), "itahari": (26.6650, 87.2800),
    "dharan": (26.8120, 87.2830), "janakpur": (26.7288, 85.9266), "birtamod": (26.6430, 87.9900), "kathmandu": (27.7090, 85.3150),
}

# Feature names that mean the same thing.
_SAME = [
    {"electricity backup", "generator backup", "power backup", "three phase power"},
    {"washroom", "restroom facilities", "restroom", "toilet"},
    {"fire protection", "fire safety", "fire extinguisher"},
    {"24/7 security", "security guard", "security"},
    {"cctv surveillance", "cctv"},
    {"climate control", "cold storage", "temperature control"},
    {"loading dock", "loading ramp", "forklift ramp"},
    {"parking area", "parking"},
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ ]", " ", (s or "").lower())).strip()


def _feature_key(name: str) -> str:
    n = _norm(name)
    for group in _SAME:
        if n in group:
            return sorted(group)[0]
    return n


def km_between(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    lat1, lng1 = map(math.radians, a)
    lat2, lng2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def find_place(text: str, warehouses=()) -> Optional[dict]:
    """Returns {name, lat, lng} for the place named in the client's text, or None."""
    t = _norm(text)
    if not t:
        return None
    padded = f" {t} "
    # 1. Built-in names (longest first, so "new baneshwor" beats "baneshwor").
    for name in sorted(PLACES, key=len, reverse=True):
        if f" {name} " in padded:
            lat, lng = PLACES[name]
            return {"name": name.title(), "lat": lat, "lng": lng}
    # 2. A warehouse's own place name (landmark / municipality), e.g. a new area not in the list.
    for w in warehouses:
        for raw in (getattr(w, "neighborhood_landmark", "") or "", getattr(w, "municipality", "") or ""):
            for word in _norm(raw).split():
                if len(word) >= 5 and f" {word} " in padded and word not in ("metropolitan", "municipality", "road", "chowk", "marg", "near"):
                    return {"name": word.title(), "lat": float(w.latitude), "lng": float(w.longitude)}
    # 3. Small spelling mistakes ("kalimat", "koteshwar").
    words = [w for w in t.split() if len(w) >= 4]
    for w in words:
        close = difflib.get_close_matches(w, list(PLACES), n=1, cutoff=0.82)
        if close:
            lat, lng = PLACES[close[0]]
            return {"name": close[0].title(), "lat": lat, "lng": lng}
    return None


def space_group(free: float, wanted: float) -> Tuple[int, str]:
    if wanted <= 0:
        return 3, "Possible"
    r = free / wanted
    if 0.9 <= r <= 1.1:
        return 1, "Best match"
    if 1.1 < r <= 1.2:
        return 2, "Good match"
    if r > 1.2:
        return 3, "Bigger space"
    return 4, "Too small"


def rank_warehouses(req, warehouses, features_of, offers=None) -> dict:
    """req: ScheduledSpaceRequest. warehouses: approved Warehouse rows. features_of(w) -> list of feature names.
    offers: {warehouse id: lease_units.offers} of the racked ones; needed for a request by pallet place or bay."""
    from backend.services.lease_units import area_free, price
    from backend.services.space_types import AREA, BUILDING, space_text
    offers = offers or {}
    unit = getattr(req, "lease_unit", None) or AREA
    wanted = float(req.required_sqft or 0) if unit == AREA else float(req.unit_count or 0)
    try:
        needs = [n for n in json.loads(req.special_needs_json or "[]") if str(n).strip()]
    except Exception:
        needs = []
    need_keys = {_feature_key(n): n for n in needs}
    place = find_place(req.location_preference or "", warehouses)
    loc_text = _norm(req.location_preference or "")

    rows = []
    for w in warehouses:
        ways = offers.get(w.id, [])
        if unit == AREA:
            free, rate = float(area_free(w)), price(w, AREA)
            whole = next((o for o in ways if o["unit"] == BUILDING), None) if w.uses_bays and not w.shared else None
            if whole:       # racked and not shared: only the whole building, compared by its size
                free = float(w.total_sqft or 0)
                rate = round(whole["price"] / free, 2) if free else 0.0
            group, label = space_group(free, wanted)
        else:       # any number of places can be leased, so all that matters is whether there are enough
            way = next((o for o in ways if o["unit"] == unit), None)
            free, rate = (float(way["free"]), way["price"]) if way else (0.0, 0.0)
            group, label = (1, "Best match") if free >= wanted else (4, "Too small")
        if free <= 0:
            continue
        have_keys = {_feature_key(f) for f in (features_of(w) or [])}
        have = [orig for k, orig in need_keys.items() if k in have_keys]
        missing = [orig for k, orig in need_keys.items() if k not in have_keys]
        feat_pct = (len(have) / len(need_keys)) if need_keys else 1.0

        km = None
        if place and w.latitude is not None and w.longitude is not None:
            km = round(km_between((place["lat"], place["lng"]), (float(w.latitude), float(w.longitude))), 1)
            near = max(0.0, 1.0 - km / 15.0)  # 0 km -> 1.0, 15 km or more -> 0
        else:
            words = set(_norm(f"{w.municipality} {w.district} {w.neighborhood_landmark}").split())
            near = 0.6 if words & set(loc_text.split()) else 0.0
        score = round(55 * near + 45 * feat_pct, 1)
        rows.append({
            "warehouse_id": w.id,
            "title": w.title,
            "place": ", ".join(x for x in [w.neighborhood_landmark, w.municipality or w.district] if x),
            "district": w.district,
            "available_sqft": area_free(w),
            "can_allocate_sqft": min(area_free(w), wanted) if unit == AREA and wanted > 0 and w.shared else area_free(w),
            "is_shared": w.shared,
            "rate_per_sqft": price(w, AREA),
            "offers": ways,
            "free": free,
            "can_give": min(free, wanted) if wanted > 0 and w.shared else free,
            "free_text": space_text(unit, free, free),
            "price": rate,
            "distance_km": km,
            "features_have": have,
            "features_missing": missing,
            "feature_pct": round(feat_pct * 100),
            "group": group,
            "label": label,
            "score": score,
        })
    rows.sort(key=lambda r: (r["group"], -r["score"], r["distance_km"] if r["distance_km"] is not None else 999, r["price"]))
    return {
        "requested_sqft": wanted if unit == AREA else 0,
        "lease_unit": unit,
        "wanted": wanted,
        "wanted_text": space_text(unit, wanted, wanted),
        "requested_features": needs,
        "place": place,
        "place_text": req.location_preference,
        "best_range": [round(wanted * 0.9), round(wanted * 1.1)],
        "good_range": [round(wanted * 1.1), round(wanted * 1.2)],
        "matches": rows,
    }
