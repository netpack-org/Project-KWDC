"""
One list of warehouse types, used by the owner form, the client filter, admin and the rate guidance.

Only a RACKED_WAREHOUSE has bays, racks and a floor plan. In every other type the client leases space by sq ft
and their goods are simply in their "whole leased space".
"""
RACKED = "RACKED_WAREHOUSE"
WHOLE_SPACE_TEXT = "Whole leased space"
NOT_PLACED = "Not placed yet"

# value, English name, Nepali name, rate guidance key
SPACE_TYPES = [
    (RACKED, "Racked Warehouse (bays & racks)", "र्‍याक भएको गोदाम", RACKED),
    ("COVERED_GODOWN", "Covered Godown", "ढाकिएको गोदाम", "COVERED_GODOWN"),
    ("COLD_STORAGE", "Cold Storage", "शीत भण्डार", "COLD_STORAGE"),
    ("BONDED_WAREHOUSE", "Bonded Warehouse", "भन्सार बन्डेड गोदाम", "OTHER"),
    ("COMMERCIAL_SHUTTER", "Commercial Shutter", "व्यापारिक सटर", "COMMERCIAL_FLOOR"),
    ("RESIDENTIAL_BASEMENT", "Residential Basement", "घरको बेसमेन्ट", "RESIDENTIAL_BASEMENT"),
    ("WALLED_LAND_PLOT", "Open / Walled Plot", "खुला / पर्खाल लगाएको जग्गा", "WALLED_LAND_PLOT"),
]
GUIDANCE_KEY = {v: g for v, _, _, g in SPACE_TYPES}


def type_value(space_type) -> str:
    return str(getattr(space_type, "value", space_type) or "").upper()


def uses_bays(space_type) -> bool:
    return type_value(space_type) == RACKED


def as_json() -> list:
    return [{"value": v, "label": en, "label_ne": ne, "uses_bays": v == RACKED} for v, en, ne, _ in SPACE_TYPES]
