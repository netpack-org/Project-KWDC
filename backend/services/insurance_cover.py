"""
Stock insurance cover rule (decided by the business owner, 2026-12-06):

- The FIRST inbound of a client into a warehouse needs a stock-insurance request first.
  A submitted request is enough (payment can come later).
- Later inbounds are allowed without new insurance, but when the goods stored would go above
  the insured quantity OR the insured value, the client gets a caution that the extra stock
  is not covered.
- Outbound never needs insurance and shows no warning.
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import StockInsurancePolicy, StockItem, GatePass, Warehouse

DEAD_STATUSES = ("REJECTED", "CANCELLED", "EXPIRED", "AGENCY_DECLINED")


def _live_policies(db: Session, client_id: int, warehouse_id: int):
    return [p for p in db.query(StockInsurancePolicy).filter(
        StockInsurancePolicy.client_id == client_id,
        StockInsurancePolicy.warehouse_id == warehouse_id,
    ).all() if (p.status or "").upper() not in DEAD_STATUSES]


def _had_inbound_before(db: Session, client_id: int, warehouse_id: int) -> bool:
    """True if goods already came in before (older data, or the client's earlier inbounds)."""
    if db.query(GatePass).filter(
        GatePass.client_id == client_id, GatePass.warehouse_id == warehouse_id,
        GatePass.pass_type == "INWARD", GatePass.status == "COMPLETED",
    ).first():
        return True
    return db.query(StockItem).filter(
        StockItem.client_id == client_id, StockItem.warehouse_id == warehouse_id,
        StockItem.verification_status == "VERIFIED_IN_STORAGE",
    ).first() is not None


def cover_status(db: Session, client_id: int, warehouse_id: int, extra_qty: int = 0, extra_value: float = 0.0) -> dict:
    policies = _live_policies(db, client_id, warehouse_id)
    cover_value = round(sum(float(p.declared_valuation_npr or 0) for p in policies), 2)
    qty_known = bool(policies) and all(p.covered_quantity for p in policies)
    cover_qty = sum(int(p.covered_quantity or 0) for p in policies) if qty_known else None

    stored_qty, stored_value = 0, 0.0
    for s in db.query(StockItem).filter(StockItem.client_id == client_id, StockItem.warehouse_id == warehouse_id).all():
        q = int(s.total_quantity or 0) + int(s.reserved_quantity or 0)
        stored_qty += q
        stored_value += q * float(getattr(s, "unit_value_npr", 0) or 0)
    total_qty = stored_qty + max(0, int(extra_qty or 0))
    total_value = round(stored_value + max(0.0, float(extra_value or 0)), 2)

    over_qty = cover_qty is not None and total_qty > cover_qty
    over_value = cover_value > 0 and total_value > cover_value
    needs_first = not policies and not _had_inbound_before(db, client_id, warehouse_id)

    warning = None
    if policies and (over_qty or over_value):
        parts = []
        if over_qty:
            parts.append(f"{total_qty} units (insured: {cover_qty})")
        if over_value:
            parts.append(f"Rs. {total_value:,.0f} worth (insured: Rs. {cover_value:,.0f})")
        warning = ("Caution: your goods in this warehouse will be " + " and ".join(parts) +
                   ". Insurance will NOT cover the extra stock. Increase your insurance cover to protect it.")
    elif not policies and not needs_first:
        warning = "Caution: you have no active stock insurance for this warehouse. Goods brought in are NOT insured."

    return {
        "warehouse_id": warehouse_id,
        "has_insurance_request": bool(policies),
        "needs_first_insurance_request": needs_first,
        "policies": [{"id": p.id, "policy_number": p.policy_number, "status": p.status,
                      "payment_status": p.payment_status, "declared_valuation_npr": p.declared_valuation_npr,
                      "covered_quantity": p.covered_quantity} for p in policies],
        "covered_value_npr": cover_value,
        "covered_quantity": cover_qty,
        "stored_quantity": total_qty,
        "stored_value_npr": total_value,
        "over_quantity": bool(over_qty),
        "over_value": bool(over_value),
        "warning": warning,
    }


def check_inbound(db: Session, client_id: int, warehouse_id: int, extra_qty: int = 0, extra_value: float = 0.0):
    """Call before creating an INWARD gate pass. Blocks the first inbound without an insurance request;
    otherwise returns a caution message (or None)."""
    st = cover_status(db, client_id, warehouse_id, extra_qty, extra_value)
    if st["needs_first_insurance_request"]:
        wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
        raise HTTPException(status_code=409, detail=(
            f"Stock insurance is required before the first goods come into {wh.title if wh else 'this warehouse'}. "
            "Please submit an insurance request first (you can pay for it later)."))
    return st["warning"]


# ---------------------------------------------------------------------------------------------
# Cover per stock entry (stock rework, 2026-12-12)
# One policy per client per warehouse. The cover is shared out over the goods IN STORAGE, oldest first,
# so each entry can say Insured / Partly insured / Not insured. Expected goods count once checked in.
# ---------------------------------------------------------------------------------------------
def _policy_live(p, now) -> bool:
    if (p.status or "").upper() in DEAD_STATUSES:
        return False
    end = getattr(p, "coverage_end_date", None)
    return not (end and end < now)


def item_cover(db: Session, client_id: int, warehouse_id: int) -> dict:
    from datetime import datetime
    now = datetime.utcnow()
    all_pol = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.client_id == client_id,
                                                    StockInsurancePolicy.warehouse_id == warehouse_id).all()
    live = [p for p in all_pol if _policy_live(p, now)]
    lapsed = [p for p in all_pol if (p.status or "").upper() not in DEAD_STATUSES and not _policy_live(p, now)]
    cover = round(sum(float(p.declared_valuation_npr or 0) for p in live), 2)
    left = cover
    items, stored_value = {}, 0.0
    rows = (db.query(StockItem).filter(StockItem.client_id == client_id, StockItem.warehouse_id == warehouse_id)
            .order_by(StockItem.inward_date.asc(), StockItem.id.asc()).all())
    for s in rows:
        on_hand = int(s.total_quantity or 0) + int(s.reserved_quantity or 0)
        unit_val = float(getattr(s, "unit_value_npr", 0) or 0)
        value = round(on_hand * unit_val, 2)
        if on_hand <= 0:
            state = "AFTER_CHECKIN" if int(s.expected_quantity or 0) > 0 else "NOTHING_STORED"
            covered = 0.0
        elif unit_val <= 0:
            state, covered = "NO_VALUE", 0.0
        else:
            covered = round(min(value, max(0.0, left)), 2)
            left = round(left - covered, 2)
            state = "INSURED" if covered >= value else ("PARTLY" if covered > 0 else "NOT_INSURED")
            stored_value += value
        items[s.id] = {"state": state, "value_npr": value, "covered_npr": covered,
                       "label": {"INSURED": "Insured", "PARTLY": "Partly insured", "NOT_INSURED": "Not insured",
                                 "AFTER_CHECKIN": "After check-in", "NO_VALUE": "Add value", "NOTHING_STORED": "-"}[state]}
    stored_value = round(stored_value, 2)
    if not live:
        summary = "LAPSED" if lapsed else "NOT_INSURED"
    elif stored_value <= cover:
        summary = "INSURED"
    else:
        summary = "PARTLY"
    ends = [p.coverage_end_date for p in live if getattr(p, "coverage_end_date", None)]
    return {
        "items": items,
        "summary": {"state": summary, "cover_npr": cover, "stored_value_npr": stored_value,
                    "policy_numbers": [p.policy_number for p in live if p.policy_number],
                    "ends_on": min(ends).strftime("%Y-%m-%d") if ends else None,
                    "label": {"INSURED": "Insured", "PARTLY": "Partly insured", "NOT_INSURED": "Not insured",
                              "LAPSED": "Insurance ended"}[summary]},
    }


def unit_cover(db: Session, item: StockItem) -> dict:
    c = item_cover(db, item.client_id, item.warehouse_id)
    one = c["items"].get(item.id, {"state": "NOTHING_STORED", "label": "-"})
    return {**one, "policy_numbers": c["summary"]["policy_numbers"], "ends_on": c["summary"]["ends_on"]}
