"""
Partner warehouses (step 5 of the racked-warehouse plan, 2026-12-27).

A partner is a property owner whose own staff run the building (Warehouse.run_by_partner, switched on by the admin).
KTM-WDC keeps the clients, the billing and the checks; commission and owner payouts work as for every owner.

    zones   the partner chooses which zones are shared. A private zone is never leased, suggested, counted or shown to
            anyone but the partner and the partner's staff.
    staff   in-charge accounts made by the partner (User.employer_id = the partner). They work only at the partner's own
            buildings and can never do the KTM-WDC inspection of them.
    names   the partner's own page never shows who the clients are (same rule as for every property owner).
"""
import re
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import (BookingStatus, GatePass, GatePassStockLink, OwnerPayout, StockCountSession, StockProblem, User, UserRole, Warehouse,
                            WarehouseInchargeAssignment, WarehouseRequest, WarehouseZone)
from backend.services import layout, lease_units

NEPAL = timedelta(hours=5, minutes=45)


def is_partner_of(user: User, wh: Warehouse) -> bool:
    return bool(user.role == UserRole.PROPERTY_OWNER and wh.owner_id == user.id and wh.run_by_partner)


def sees_private(user: User, wh: Warehouse) -> bool:
    """The partner and the partner's own staff; never KTM-WDC, not even the admin."""
    return is_partner_of(user, wh) or bool(user.employer_id and user.employer_id == wh.owner_id)


def refuse_other_sites(incharge: User, warehouses) -> None:
    """A partner's staff may not be given somebody else's warehouse."""
    if incharge.employer_id and any(w.owner_id != incharge.employer_id or not w.run_by_partner for w in warehouses):
        raise HTTPException(status_code=400, detail=f"{incharge.full_name} is a partner's own staff and works only in that partner's warehouses.")


def staff_of(db: Session, owner_id: int):
    return db.query(User).filter(User.employer_id == owner_id, User.role == UserRole.WAREHOUSE_INCHARGE)


def take_staff_off(db: Session, wh: Warehouse) -> int:
    ids = [i for (i,) in staff_of(db, wh.owner_id).with_entities(User.id)]
    return db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.warehouse_id == wh.id, WarehouseInchargeAssignment.incharge_id.in_(ids or [-1]),
        WarehouseInchargeAssignment.is_active.is_(True)).update({WarehouseInchargeAssignment.is_active: False}, synchronize_session=False)


def switch(db: Session, wh: Warehouse, on: bool) -> str:
    if on:
        wh.run_by_partner = True
        return f"The owner's own staff now run '{wh.title}'. The owner can add staff and choose which zones to share."
    if db.query(WarehouseZone.id).filter(WarehouseZone.warehouse_id == wh.id, WarehouseZone.is_private.is_(True)).first():
        raise HTTPException(status_code=409, detail="The partner still has private zones here. Ask the partner to share or remove them first.")
    wh.run_by_partner = False
    n = take_staff_off(db, wh)
    return f"KTM-WDC now runs '{wh.title}'." + (f" {n} partner staff no longer have access. Assign an in-charge." if n else " Assign an in-charge.")


def share_zone(db: Session, wh: Warehouse, zone: WarehouseZone, shared: bool) -> None:
    if shared or zone.is_private:
        zone.is_private = not shared
        return
    lease_units.lock(db, wh)        # nobody leases a place in it at the same moment
    from backend.models import WarehousePlace
    places = db.query(WarehousePlace).filter(WarehousePlace.zone_id == zone.id).all()
    goods = set(layout.goods_by_location(db, wh.id))
    if any(p.code in goods or p.bay_code in goods for p in places):
        raise HTTPException(status_code=409, detail=f"KTM-WDC clients' goods are in zone {zone.code}. Move them out first.")
    taken = lease_units.taken_places(db, wh.id)
    if any(p.id in taken for p in places):
        raise HTTPException(status_code=409, detail=f"Places in zone {zone.code} are leased to a client. You can stop sharing when the lease ends.")
    zone.is_private = True


# ------------------------------------------------------------------ monthly report
def _month(text: Optional[str]):
    """('2026-12', start, end) of a calendar month in Nepal time, as UTC."""
    t = (text or "").strip() or (datetime.utcnow() + NEPAL).strftime("%Y-%m")
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", t):
        raise HTTPException(status_code=400, detail="Choose a month, for example 2026-12.")
    first = datetime(int(t[:4]), int(t[5:]), 1)
    after = (first + timedelta(days=32)).replace(day=1)
    return t, first - NEPAL, after - NEPAL


def report(db: Session, wh: Warehouse, month: Optional[str]) -> dict:
    """What happened in one month, without any client's name."""
    name, start, end = _month(month)

    def within(col):
        return (col >= start) & (col < end)
    moves = {}
    for kind in ("INWARD", "OUTWARD"):
        done = [i for (i,) in db.query(GatePass.id).filter(GatePass.warehouse_id == wh.id, GatePass.status == "COMPLETED", GatePass.pass_type == kind,
                                                           within(func.coalesce(GatePass.verified_at, GatePass.created_at)))]
        units = db.query(func.sum(func.coalesce(GatePassStockLink.actual_verified_quantity, GatePassStockLink.linked_quantity))).filter(
            GatePassStockLink.gate_pass_id.in_(done)).scalar() if done else 0
        moves[kind] = {"trucks": len(done), "units": int(units or 0)}
    counts = db.query(StockCountSession).filter(StockCountSession.warehouse_id == wh.id, within(StockCountSession.created_at)).all()
    wrong = sum(1 for c in counts if (c.missing_json or "[]") != "[]" or (c.extra_json or "[]") != "[]")
    problems = dict(db.query(StockProblem.status, func.count(StockProblem.id)).filter(
        StockProblem.warehouse_id == wh.id, within(StockProblem.created_at)).group_by(StockProblem.status).all())
    pays = (db.query(OwnerPayout).join(WarehouseRequest, WarehouseRequest.id == OwnerPayout.booking_id)
            .filter(WarehouseRequest.warehouse_id == wh.id, within(OwnerPayout.created_at)).order_by(OwnerPayout.id).all())
    leases = (db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id == wh.id,
                                                WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED])).order_by(WarehouseRequest.id).all())
    out = {
        "warehouse_id": wh.id, "title": wh.title, "month": name, "goods_in": moves["INWARD"], "goods_out": moves["OUTWARD"],
        "counts": {"done": len(counts), "not_equal": wrong}, "problems": {"reported": sum(problems.values()), "open": int(problems.get("OPEN", 0))},
        "money": {"rent": round(sum(float(p.gross_base_rent or 0) for p in pays), 2), "commission": round(sum(float(p.platform_fee or 0) for p in pays), 2),
                  "yours": round(sum(float(p.amount_npr or 0) for p in pays), 2),
                  "paid": round(sum(float(p.amount_npr or 0) for p in pays if p.status == "PAID"), 2)},
        "leases_now": [{"lease": f"KWDC-LEASE-{b.id:04d}", "space": b.space_text, "monthly_rent": float(b.monthly_base_rent or 0),
                        "until": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None} for b in leases],
        "space_now": None,
    }
    if wh.uses_bays:
        u = layout.overview(db, wh)["utilization"]
        out["space_now"] = {k: u[k] for k in ("places", "filled", "leased", "free", "percent")}
    out["money"]["to_come"] = round(out["money"]["yours"] - out["money"]["paid"], 2)
    return out
