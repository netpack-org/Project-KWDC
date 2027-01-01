"""
Lease prices by length (client's rule, 2027-01-01).

The owner gives a price per sq ft per month for a lease of 1, 3, 6 and 12 months or longer. The system suggests the
longer ones from the 1-month price, a little cheaper each (percentages set by the admin). The admin then sets what clients pay: the same four,
and for a shared warehouse also a price per day and per week.

    D   per sq ft per day      shared warehouse only, stays of 3 or 7 days
    W   per sq ft per week     shared warehouse only, stays of 2 or 3 weeks
    M1  M3  M6  Y1             per sq ft per month, for a lease of that length or longer

M1 is the old column (monthly_rate_per_sqft / client_rate_per_sqft), the others are in owner_rates_json / client_rates_json.
A price nobody has set falls back to the 1-month price. Pallet places, bays and a whole building follow the same
percentages as the floor price. One year is kept as 12 monthly payments of 30 days plus 5 days that are not billed.
"""
import json
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import Warehouse

LONG = ("M3", "M6", "Y1")
SHORT = ("D", "W")
NAMES = {"D": "1 day", "W": "1 week", "M1": "1 month", "M3": "3 months", "M6": "6 months", "Y1": "1 year or longer"}
DEFAULT_DISCOUNT = {"M3": 3.0, "M6": 5.0, "Y1": 8.0}      # percent off the 1-month price: longer is cheaper
CHOICES = {"DAILY": (3, 7), "WEEKLY": (2, 3), "MONTHLY": (1, 3, 6, 12), "YEARLY": (1, 2)}
WORDS = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}
NOT_SHARED = "This warehouse is not shared, so it is leased by the month or year."


def _load(text: Optional[str], keys) -> dict:
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return {}
    return {k: float(d[k]) for k in keys if isinstance(d, dict) and d.get(k)}


def clean(rates: Optional[dict], keys) -> dict:
    """Prices from a form. Empty or 0 = not set."""
    out = {}
    for k in keys:
        v = (rates or {}).get(k)
        if v in (None, "", 0):
            continue
        try:
            v = round(float(v), 2)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"The price for {NAMES[k]} is not a number.")
        if not 0 < v <= 100000:
            raise HTTPException(status_code=400, detail=f"The price for {NAMES[k]} is not correct.")
        out[k] = v
    return out


def discount(db: Session) -> dict:
    from backend.services.fare_service import get_platform_config
    cfg = get_platform_config(db)
    try:
        d = json.loads(getattr(cfg, "lease_discount_json", None) or "{}")
    except ValueError:
        d = {}
    return {k: float(d.get(k, DEFAULT_DISCOUNT[k])) for k in LONG}


def suggest(db: Session, month_rate: float) -> dict:
    return {k: round(float(month_rate or 0) * (1 - p / 100.0), 2) for k, p in discount(db).items()}


def owner_plan(wh: Warehouse) -> dict:
    m1 = float(wh.monthly_rate_per_sqft or 0)
    have = _load(wh.owner_rates_json, LONG)
    return {"M1": m1, **{k: have.get(k, m1) for k in LONG}}


def client_plan(wh: Warehouse) -> dict:
    """All prices the client pays for one sq ft, VAT included."""
    have = _load(wh.client_rates_json, SHORT + LONG)
    own = owner_plan(wh)
    set_by_admin = wh.client_rate_per_sqft is not None and float(wh.client_rate_per_sqft) > 0
    m1 = float(wh.client_rate_per_sqft) if set_by_admin else own["M1"]
    out = {"D": have.get("D", round(m1 / 30.0 * 1.25, 2)), "W": have.get("W", round(m1 / 4.0 * 1.10, 2)), "M1": m1}
    for k in LONG:
        out[k] = have.get(k, m1 if set_by_admin else own[k])
    return out


def tier(months: int) -> str:
    return "Y1" if months >= 12 else "M6" if months >= 6 else "M3" if months >= 3 else "M1"


def chosen(dtype: Optional[str], value: Optional[int]) -> tuple:
    """(type, number) as it is charged. Days are charged as 3 or 7, a year is 12 monthly payments."""
    t = (dtype or "MONTHLY").strip().upper()
    n = int(value or 1)
    if t not in CHOICES or n < 1:
        raise HTTPException(status_code=400, detail="Choose days, weeks, months or years.")
    if t == "WEEKLY" and n == 1:
        t, n = "DAILY", 7
    if t == "DAILY":
        if n > 7:
            raise HTTPException(status_code=400, detail="For more than 7 days please choose weeks.")
        return t, 3 if n <= 3 else 7
    if t == "WEEKLY":
        if n > 3:
            raise HTTPException(status_code=400, detail="For more than 3 weeks please choose months.")
        return t, n
    if t == "YEARLY":
        t, n = "MONTHLY", n * 12
    if n > 120:
        raise HTTPException(status_code=400, detail="Please contact KTM-WDC for a lease this long.")
    return t, n


def length_text(dtype: Optional[str], value: Optional[int]) -> str:
    t, n = (dtype or "MONTHLY").upper(), int(value or 1)
    if t == "MONTHLY" and n >= 12 and n % 12 == 0:
        t, n = "YEARLY", n // 12
    return f"{n} {WORDS.get(t, 'month')}{'' if n == 1 else 's'}"


def rates_for(wh: Warehouse, unit_price: float, unit: str, dtype: str, value: int) -> tuple:
    """(price of one unit per month, price of one unit per day/week or None) for a lease of this length."""
    plan = client_plan(wh)
    own = _load(wh.client_rates_json, SHORT + LONG)

    def share(k):
        if unit == "AREA":
            return plan[k]
        if k in SHORT and k not in own:         # the same formula, from this unit's own price
            return round(unit_price / 30.0 * 1.25 if k == "D" else unit_price / 4.0 * 1.10, 2)
        return round(unit_price * plan[k] / plan["M1"], 2) if plan["M1"] else unit_price
    if dtype == "MONTHLY":
        return share(tier(value)), None
    return (plan["M1"] if unit == "AREA" else unit_price), share("D" if dtype == "DAILY" else "W")


def cost(wh: Warehouse, space: dict, dtype: Optional[str], value: Optional[int]) -> dict:
    """What a new lease costs. `space` comes from lease_units.quote(). `monthly_rate` is the agreed price of one unit."""
    from backend.services.overdue_monitor import calculate_flexible_storage_cost
    t, n = chosen(dtype, value)
    if t != "MONTHLY" and not wh.shared:
        raise HTTPException(status_code=400, detail=NOT_SHARED)
    month, short = rates_for(wh, space["rate"], space["unit"], t, n)
    calc = calculate_flexible_storage_cost(space["quantity"], month, t, n, unit_rate=short)
    return {**calc, "monthly_rate": month}


def options(wh: Warehouse) -> list:
    """The lengths a client can choose, with the price of one sq ft. Every screen shows this same list."""
    plan = client_plan(wh)
    out = []
    for t in (("DAILY", "WEEKLY") if wh.shared else ()) + ("MONTHLY", "YEARLY"):
        rows = []
        for n in CHOICES[t]:
            k = {"DAILY": "D", "WEEKLY": "W"}.get(t) or tier(n * (12 if t == "YEARLY" else 1))
            rows.append({"value": n, "label": f"{n} {WORDS[t]}{'' if n == 1 else 's'}", "rate": plan[k],
                         "share": round(plan[k] / plan["M1"], 6) if plan["M1"] else 1,
                         "per": {"DAILY": "day", "WEEKLY": "week"}.get(t, "month")})
        out.append({"type": t, "label": {"DAILY": "Days", "WEEKLY": "Weeks", "MONTHLY": "Months", "YEARLY": "Years"}[t], "choices": rows})
    return out
