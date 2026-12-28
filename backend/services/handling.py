"""
Loading and unloading charges (step 6 of the racked-warehouse plan, rules agreed 2026-12-27).

    prices   each warehouse owner sets their own (the admin for KTM-WDC's own buildings). No price = free.
    counted  per box and per pallet, from what was really checked in or loaded. Boxes on a full pallet cost the pallet
             price, but never more than the same boxes one by one.
    who      the client chooses "warehouse workers" or "my own workers" for each truck; the in-charge confirms who did it.
             Nobody chose (old app, walk-in) = free, unless the in-charge says the warehouse workers did it.
    paid     at the warehouse before the truck leaves; the in-charge confirms it on the spot. KTM-WDC keeps no share.

The prices are copied onto the gate pass when the client chooses, so a later price change never touches that truck.
"""
import json
from collections import Counter
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import GatePass, GatePassStockLink, HandlingCharge, HandlingRate, InventoryUnit, User, UserRole, Warehouse

KINDS = ("box", "pallet", "container")
WORKERS = ("WAREHOUSE", "OWN")
METHODS = ("CASH", "ESEWA", "KHALTI", "BANK")
MAX_PRICE = 100000
_UNIT = {"CARTOON": "box", "PALLET": "pallet", "CONTAINER": "container"}


def _time(d: Optional[datetime]) -> Optional[str]:
    return (d + timedelta(hours=5, minutes=45)).strftime("%Y-%m-%d %H:%M") if d else None   # Nepal time


def token(gp_id: int) -> str:
    return f"GP-2083-{gp_id:04d}"


def _side(gp: GatePass) -> str:
    return "in" if (gp.pass_type or "").upper() == "INWARD" else "out"


def rates(db: Session, warehouse_id: int) -> dict:
    r = db.query(HandlingRate).filter(HandlingRate.warehouse_id == warehouse_id).first()
    return {f"{s}_{k}": (getattr(r, f"{s}_{k}") if r else None) for s in ("in", "out") for k in KINDS}


def has_prices(rt: dict, side: Optional[str] = None) -> bool:
    return any(v for k, v in rt.items() if not side or k.startswith(side + "_"))


def set_rates(db: Session, wh: Warehouse, values: dict, actor: User) -> dict:
    r = db.query(HandlingRate).filter(HandlingRate.warehouse_id == wh.id).first()
    if not r:
        r = HandlingRate(warehouse_id=wh.id)
        db.add(r)
    for s in ("in", "out"):
        for k in KINDS:
            v = values.get(f"{s}_{k}")
            setattr(r, f"{s}_{k}", round(float(v), 2) if v else None)
    r.updated_by_id, r.updated_at = actor.id, datetime.utcnow()
    db.flush()
    return rates(db, wh.id)


def clean_choice(v: Optional[str]) -> Optional[str]:
    v = (v or "").strip().upper()
    if not v:
        return None
    if v not in WORKERS:
        raise HTTPException(status_code=400, detail="Choose who does the loading: warehouse workers or your own workers.")
    return v


def choose(db: Session, gp: GatePass, choice: Optional[str]) -> None:
    """The client's choice for this truck, with today's prices kept on the pass."""
    choice = clean_choice(choice)
    if choice:
        gp.handling_by = choice
        gp.handling_rates_json = json.dumps(rates(db, gp.warehouse_id))


def _rates_for(db: Session, gp: GatePass) -> dict:
    if gp.handling_rates_json:
        return json.loads(gp.handling_rates_json)
    return rates(db, gp.warehouse_id)


# ------------------------------------------------------------------ how much
def work_out(db: Session, gp: GatePass) -> tuple:
    """(lines, total) for the goods really checked in / loaded on this pass."""
    side, rt = _side(gp), _rates_for(db, gp)
    price = {k: float(rt.get(f"{side}_{k}") or 0) for k in KINDS}
    n = Counter()
    for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all():
        st = lk.stock_item
        if not st:
            continue
        # Outbound: finishing the loading already brought linked_quantity down to what is on the truck.
        qty = lk.actual_verified_quantity if (side == "in" and lk.actual_verified_quantity is not None) else lk.linked_quantity
        qty = int(qty or 0)
        kind = _UNIT.get(getattr(st.unit_type, "value", st.unit_type), "box")
        if kind == "box" and price["pallet"]:
            for boxes in _full_pallets(db, st.id, gp.id, side):
                if boxes <= qty and (not price["box"] or price["pallet"] < boxes * price["box"]):
                    n["pallet"] += 1
                    qty -= boxes
        n[kind] += qty
    lines = [{"kind": k, "count": n[k], "price": price[k], "amount": round(n[k] * price[k], 2)} for k in KINDS if n[k] and price[k]]
    return lines, round(sum(x["amount"] for x in lines), 2)


def _full_pallets(db: Session, item_id: int, pass_id: int, side: str) -> list:
    """Box counts of the pallets that moved whole on this pass."""
    col = InventoryUnit.inbound_gate_pass_id if side == "in" else InventoryUnit.outbound_gate_pass_id
    rows = (db.query(InventoryUnit.parent_unit_id, col)
            .filter(InventoryUnit.stock_item_id == item_id, InventoryUnit.parent_unit_id.isnot(None), InventoryUnit.status != "VOID").all())
    total, moved = Counter(p for p, _ in rows), Counter(p for p, g in rows if g == pass_id)
    return [c for p, c in moved.items() if c == total[p]]


# ------------------------------------------------------------------ the charge
def charge_of(db: Session, gp: GatePass) -> Optional[HandlingCharge]:
    return db.query(HandlingCharge).filter(HandlingCharge.gate_pass_id == gp.id).first()


def ensure_charge(db: Session, gp: GatePass, worker: Optional[str] = None, actor: Optional[User] = None) -> Optional[HandlingCharge]:
    """Make or refresh the charge once the goods are counted. `worker` = the in-charge says who really did the work."""
    from backend.services.notification_sla_service import create_client_notification
    db.flush()
    worker = clean_choice(worker)
    ch = charge_of(db, gp)
    if ch and ch.status in ("PAID", "RETURN_DUE", "RETURNED"):
        if worker and worker != gp.handling_by:
            raise HTTPException(status_code=400, detail=f"The charge for {token(gp.id)} is already paid.")
        return ch
    before = gp.handling_by
    if worker and worker != before:
        gp.handling_by = worker
        if not gp.handling_rates_json:
            gp.handling_rates_json = json.dumps(rates(db, gp.warehouse_id))
        gp.remarks = f"{gp.remarks or ''} | {'Warehouse' if worker == 'WAREHOUSE' else 'Client'} workers did the work, says {actor.full_name if actor else 'in-charge'}".strip(" |")[:1000]
    wh = gp.warehouse
    lines, total = ([], 0.0)
    if gp.handling_by == "WAREHOUSE" and gp.client_id != wh.owner_id:   # an owner's own goods are never charged
        lines, total = work_out(db, gp)
    work = "unloading" if _side(gp) == "in" else "loading"
    if not total:
        if ch and ch.status == "DUE":
            ch.status = "CANCELLED"
        if before == "WAREHOUSE" and gp.handling_by == "OWN":   # so a client who did pay notices
            create_client_notification(db, gp.client_id, "HANDLING_CHARGE", f"{token(gp.id)}: nothing to pay for {work}",
                                       f"The in-charge marked that your own workers did the {work}. If you paid something, please tell KTM-WDC.",
                                       "GATE_PASS", gp.id)
        db.flush()
        return None
    new = ch is None or ch.status == "CANCELLED" or round(float(ch.amount_npr or 0), 2) != total
    if ch is None:
        ch = HandlingCharge(gate_pass_id=gp.id, warehouse_id=gp.warehouse_id, client_id=gp.client_id, direction=_side(gp).upper())
        db.add(ch)
    ch.lines_json, ch.amount_npr, ch.status = json.dumps(lines), total, "DUE"
    db.flush()
    if new:
        create_client_notification(db, gp.client_id, "HANDLING_CHARGE", f"Pay Rs. {total:,.0f} for {work}: {token(gp.id)}",
                                   f"{wh.title}: {text(lines)}. Pay the in-charge at the warehouse before truck {gp.vehicle_plate} leaves.",
                                   "GATE_PASS", gp.id)
    return ch


def text(lines: list) -> str:
    plural = {"box": "boxes", "pallet": "pallets", "container": "containers"}
    return ", ".join(f"{x['count']} {x['kind'] if x['count'] == 1 else plural[x['kind']]} x Rs. {x['price']:,.10g}" for x in lines)


def pay(db: Session, gp: GatePass, method: str, reference: Optional[str], actor: User) -> HandlingCharge:
    from backend.services.notification_sla_service import create_client_notification
    from backend.services.stock_rules import ready_to_leave
    method, reference = (method or "").upper(), (reference or "").strip()
    if method not in METHODS:
        raise HTTPException(status_code=400, detail="Choose how it was paid: cash, eSewa, Khalti or bank.")
    if method != "CASH" and len(reference) < 3:
        raise HTTPException(status_code=400, detail="Enter the payment reference shown on the client's phone.")
    ch = charge_of(db, gp)
    if _side(gp) == "out" and (gp.status or "").upper() == "PENDING":
        why = ready_to_leave(db, gp)
        if why:
            raise HTTPException(status_code=400, detail=why + " Finish loading first, then take the payment.")
        ch = ensure_charge(db, gp)
    if not ch or ch.status == "CANCELLED":
        raise HTTPException(status_code=400, detail=f"There is nothing to pay for {token(gp.id)}.")
    # One winner when two people tap Paid together
    hit = (db.query(HandlingCharge).filter(HandlingCharge.id == ch.id, HandlingCharge.status == "DUE")
           .update({"status": "PAID", "method": method, "reference": reference[:120] or None, "paid_at": datetime.utcnow(),
                    "collected_by_id": actor.id}, synchronize_session=False))
    if not hit:
        raise HTTPException(status_code=409, detail=f"The charge for {token(gp.id)} is already paid.")
    db.refresh(ch)
    wh = gp.warehouse
    if not wh.owner or wh.owner.role == UserRole.SUPERADMIN:   # only KTM-WDC's own buildings: the money is KTM-WDC's
        from backend.services.finance_service import record_entry
        record_entry(db, "IN", "HANDLING_CHARGE", ch.amount_npr, method=method, reference=reference, party_user_id=gp.client_id,
                     related_type="HANDLING", related_id=ch.id, recorded_by_id=actor.id)
    create_client_notification(db, gp.client_id, "HANDLING_CHARGE", f"Paid: Rs. {ch.amount_npr:,.0f} for {token(gp.id)}",
                               f"{actor.full_name} at {wh.title} received your payment ({method.title()}). Receipt {receipt(ch)}.", "GATE_PASS", gp.id)
    if wh.owner_id and wh.owner_id != actor.id:
        create_client_notification(db, wh.owner_id, "HANDLING_CHARGE", f"Rs. {ch.amount_npr:,.0f} received at {wh.title}",
                                   f"{actor.full_name} took it ({method.title()}) for {'unloading' if ch.direction == 'IN' else 'loading'} {token(gp.id)}.",
                                   "GATE_PASS", gp.id)
    db.flush()
    return ch


def pass_closed(db: Session, gp: GatePass) -> None:
    """The pass was refused, cancelled or ran out: nothing to pay, and money already taken goes back to the client."""
    ch = charge_of(db, gp)
    if ch and ch.status == "DUE":
        ch.status = "CANCELLED"
    elif ch and ch.status == "PAID":
        ch.status = "RETURN_DUE"


def give_back(db: Session, ch: HandlingCharge, actor: User) -> None:
    from backend.services.notification_sla_service import create_client_notification
    if ch.status != "RETURN_DUE":
        raise HTTPException(status_code=400, detail="There is no money to give back for this truck.")
    ch.status = "RETURNED"
    wh = ch.warehouse
    if not wh.owner or wh.owner.role == UserRole.SUPERADMIN:
        from backend.services.finance_service import record_entry
        record_entry(db, "OUT", "HANDLING_RETURN", ch.amount_npr, method=ch.method, party_user_id=ch.client_id,
                     related_type="HANDLING", related_id=ch.id, recorded_by_id=actor.id)
    create_client_notification(db, ch.client_id, "HANDLING_CHARGE", f"Rs. {ch.amount_npr:,.0f} given back for {token(ch.gate_pass_id)}",
                               f"{actor.full_name} at {wh.title} says the money was given back to you. If not, please tell KTM-WDC.",
                               "GATE_PASS", ch.gate_pass_id)


# ------------------------------------------------------------------ the gate
def unpaid_reason(db: Session, gp: GatePass) -> Optional[str]:
    """None when this going-out truck may leave; otherwise what must be paid first. Unpaid unloading of the same client
    at this warehouse counts too, so it cannot be forgotten."""
    if _side(gp) != "out":
        return None
    due = (db.query(HandlingCharge).filter(HandlingCharge.warehouse_id == gp.warehouse_id, HandlingCharge.client_id == gp.client_id,
                                           HandlingCharge.status == "DUE").all())
    due = [c for c in due if c.gate_pass_id == gp.id or c.direction == "IN"]
    if not due:
        return None
    return (f"Rs. {sum(c.amount_npr for c in due):,.0f} for loading/unloading is not paid yet "
            f"({', '.join(token(c.gate_pass_id) for c in due)}). The in-charge must take the payment first.")


def not_after_paid(db: Session, gp: GatePass) -> None:
    ch = charge_of(db, gp)
    if ch and ch.status == "PAID":
        raise HTTPException(status_code=400, detail=f"The loading charge for {token(gp.id)} is already paid, so the goods on it cannot change.")


def receipt(ch: HandlingCharge) -> str:
    return f"HC-{ch.id:05d}"


def row(db: Session, ch: HandlingCharge, show_client: bool = True) -> dict:
    gp, by = ch.gate_pass, ch.collected_by
    c = ch.client
    return {"id": ch.id, "receipt": receipt(ch), "gate_pass_id": ch.gate_pass_id, "pass_token": token(ch.gate_pass_id),
            "pass_status": gp.status, "warehouse_id": ch.warehouse_id, "warehouse_title": ch.warehouse.title,
            "vehicle_plate": gp.vehicle_plate if show_client else None, "direction": ch.direction, "lines": json.loads(ch.lines_json or "[]"),
            "text": text(json.loads(ch.lines_json or "[]")), "amount_npr": ch.amount_npr, "status": ch.status, "method": ch.method,
            "reference": ch.reference, "collected_by": by.full_name if by else None,
            "client_name": ((c.company_name or c.full_name) if c else None) if show_client else None,
            "created_at": _time(ch.created_at),
            "paid_at": _time(ch.paid_at)}


def charges_for(db: Session, passes: list) -> dict:
    """Charges of a list of passes in one query: {pass id: {...}}."""
    ids = [g.id for g in passes]
    rows = db.query(HandlingCharge).filter(HandlingCharge.gate_pass_id.in_(ids), HandlingCharge.status != "CANCELLED").all() if ids else []
    return {c.gate_pass_id: {"amount_npr": c.amount_npr, "status": c.status, "text": text(json.loads(c.lines_json or "[]")),
                             "receipt": receipt(c), "method": c.method} for c in rows}
