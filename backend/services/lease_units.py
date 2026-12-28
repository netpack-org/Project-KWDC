"""
What a client can lease (step 3 of the racked-warehouse plan, 2026-12-28).

    AREA      floor area by the sq ft   every warehouse type, as always
    PLACE     pallet places             Racked Warehouse only
    BAY       whole bays of racks       Racked Warehouse only
    BUILDING  the whole building        Racked Warehouse only

PLACE / BAY / BUILDING are offered once the admin has set their monthly price. The client chooses how many; the
system picks the places and writes the booking on each one (WarehousePlace.booking_id). A place is taken while that
booking is alive (on its 2-hour hold, or leased), so a cancelled, expired or closed lease gives its places back by itself.

Places and bays take no sq ft (allocated_billed_sqft = 0). `rack_area_sqft` is the floor the racks stand on, which
is never leased by the sq ft. A whole-building lease takes all sq ft and all places.

A warehouse that is not shared (Warehouse.shared) goes to one client as a whole: all its sq ft at the sq ft price, or
the BUILDING way for a racked one. The client never chooses a size there.
"""
from collections import Counter, defaultdict
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session, object_session

from backend.models import BookingStatus, InventoryUnit, StockItem, Warehouse, WarehousePlace, WarehouseRequest, WarehouseZone
from backend.services import layout
from backend.services.space_types import AREA, BAY, BUILDING, LEASE_UNITS, PLACE, unit_price_text
from backend.services.stock_rules import IN_STORE

MIN_AREA_SQFT = 100

ON_HOLD = and_(WarehouseRequest.status == BookingStatus.PENDING_REVIEW, WarehouseRequest.sla_status == "HOLD_ACTIVE")
ALIVE = or_(WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]), ON_HOLD)


def clean_unit(wh: Warehouse, unit: Optional[str]) -> str:
    u = (unit or AREA).strip().upper()
    if u not in LEASE_UNITS:
        raise HTTPException(status_code=400, detail="Choose floor area, pallet places, bays or the whole building.")
    if u != AREA and not wh.uses_bays:
        raise HTTPException(status_code=400, detail="This warehouse is leased by floor area only.")
    return u


def price(wh: Warehouse, unit: str) -> float:
    """What the client pays per unit per month, VAT included. 0 = not offered."""
    if unit == AREA:
        rate = wh.client_rate_per_sqft
        return float(rate if rate is not None and float(rate) > 0 else wh.monthly_rate_per_sqft or 0)
    return float({PLACE: wh.price_per_place, BAY: wh.price_per_bay, BUILDING: wh.price_whole_building}[unit] or 0)


def all_free(wh: Warehouse) -> bool:
    return float(wh.available_sqft or 0) >= float(wh.total_sqft or 0) - 1


def area_free(wh: Warehouse) -> float:
    """Sq ft that can still be leased by the sq ft (without the floor under the racks). Not shared: all of it or nothing."""
    free = float(wh.available_sqft or 0)
    if not wh.shared and (wh.uses_bays or not all_free(wh)):
        return 0.0
    return max(0.0, free - float(wh.rack_area_sqft or 0)) if wh.uses_bays else free


def taken_places(db: Session, warehouse_id: int) -> dict:
    """{place id: (booking id, client id)} of the places that are leased or on hold now."""
    rows = (db.query(WarehousePlace.id, WarehouseRequest.id, WarehouseRequest.client_id)
            .join(WarehouseRequest, WarehouseRequest.id == WarehousePlace.booking_id)
            .filter(WarehousePlace.warehouse_id == warehouse_id, WarehouseRequest.warehouse_id == warehouse_id, ALIVE).all())
    return {pid: (bid, cid) for pid, bid, cid in rows}


def building_lease(db: Session, warehouse_id: int) -> Optional[WarehouseRequest]:
    return (db.query(WarehouseRequest)
            .filter(WarehouseRequest.warehouse_id == warehouse_id, WarehouseRequest.lease_unit == BUILDING, ALIVE).first())


def counts(db: Session, warehouse_ids) -> dict:
    """{warehouse id: {places, places_free, places_leased, bays, bays_free}}, worked out by the database in one go."""
    out = {i: {"places": 0, "places_free": 0, "places_leased": 0, "bays": 0, "bays_free": 0, "private": 0} for i in warehouse_ids}
    if not out:
        return out
    ids = list(out)
    goods = (db.query(StockItem.warehouse_id.label("wid"), InventoryUnit.bay_rack_location.label("loc"))
             .join(InventoryUnit, InventoryUnit.stock_item_id == StockItem.id)
             .filter(StockItem.warehouse_id.in_(ids), InventoryUnit.status.in_(IN_STORE), InventoryUnit.is_group.isnot(True))
             .distinct().subquery())
    alive = db.query(WarehouseRequest.id.label("id"), WarehouseRequest.warehouse_id.label("wid")).filter(
        WarehouseRequest.warehouse_id.in_(ids), ALIVE).subquery()
    leased = case((alive.c.id.isnot(None), 1), else_=0)
    free = case((and_(alive.c.id.is_(None), goods.c.loc.is_(None), WarehousePlace.is_blocked.isnot(True)), 1), else_=0)
    for wid, n in db.query(WarehouseZone.warehouse_id, func.count(WarehouseZone.id)).filter(
            WarehouseZone.warehouse_id.in_(ids), WarehouseZone.is_private.is_(True)).group_by(WarehouseZone.warehouse_id):
        out[wid]["private"] = int(n)         # a partner's private zones: never offered, and then not the whole building either
    rows = (db.query(WarehousePlace.warehouse_id, WarehouseZone.kind, WarehousePlace.bay_code, func.count(WarehousePlace.id),
                     func.sum(free), func.sum(leased))
            .join(WarehouseZone, WarehouseZone.id == WarehousePlace.zone_id)
            .outerjoin(alive, and_(alive.c.id == WarehousePlace.booking_id, alive.c.wid == WarehousePlace.warehouse_id))
            .outerjoin(goods, and_(goods.c.wid == WarehousePlace.warehouse_id, goods.c.loc == WarehousePlace.code))
            .filter(WarehousePlace.warehouse_id.in_(ids), WarehouseZone.is_private.isnot(True))
            .group_by(WarehousePlace.warehouse_id, WarehouseZone.kind, WarehousePlace.bay_code).all())
    for wid, kind, _bay, n, n_free, n_leased in rows:
        c = out[wid]
        c["places"] += int(n)
        c["places_free"] += int(n_free or 0)
        c["places_leased"] += int(n_leased or 0)
        if kind == "RACK":
            c["bays"] += 1
            c["bays_free"] += 1 if int(n_free or 0) == int(n) else 0
    return out


def offers(wh: Warehouse, c: Optional[dict], busy: bool = False) -> List[dict]:
    """The ways to lease this racked warehouse now. `busy`: some lease or hold is alive in it (no whole building)."""
    c = c or {"places": 0, "places_free": 0, "places_leased": 0, "bays": 0, "bays_free": 0}
    free = {AREA: area_free(wh), PLACE: c["places_free"], BAY: c["bays_free"],
            BUILDING: 0 if busy or c.get("private") or not all_free(wh) else 1}
    total = {AREA: float(wh.total_sqft or 0), PLACE: c["places"], BAY: c["bays"], BUILDING: 1}
    out = []
    for u in ((AREA,) if not wh.uses_bays else LEASE_UNITS if wh.shared else (BUILDING,)):
        p = price(wh, u)
        if p > 0 and free[u] >= (MIN_AREA_SQFT if u == AREA else 1):
            out.append({"unit": u, "price": p, "price_text": unit_price_text(u, p), "free": free[u], "total": total[u]})
    return out


def busy_warehouses(db: Session, warehouse_ids) -> set:
    return {w for (w,) in db.query(WarehouseRequest.warehouse_id).filter(
        WarehouseRequest.warehouse_id.in_(list(warehouse_ids) or [-1]), ALIVE).distinct()}


def offers_for(db: Session, warehouses) -> dict:
    """{warehouse id: offers} for the racked ones among these warehouses."""
    racked = [w for w in warehouses if w.uses_bays]
    if not racked:
        return {}
    ids = [w.id for w in racked]
    c, busy = counts(db, ids), busy_warehouses(db, ids)
    return {w.id: offers(w, c[w.id], w.id in busy) for w in racked}


def blocking_hold(db: Session, wh: Warehouse, unit: str) -> Optional[WarehouseRequest]:
    """The 2-hour hold that stops a new booking. Places are held one by one, so they only wait for a whole-building hold."""
    q = db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id == wh.id, ON_HOLD)
    if unit in (PLACE, BAY):
        q = q.filter(WarehouseRequest.lease_unit == BUILDING)
    elif unit == AREA and wh.uses_bays:
        q = q.filter(or_(WarehouseRequest.lease_unit.is_(None), WarehouseRequest.lease_unit.in_([AREA, BUILDING])))
    return q.first()


def lock(db: Session, wh: Warehouse) -> None:
    """Two clients booking at the same moment go one after the other, so they never get the same place."""
    db.query(Warehouse.id).filter(Warehouse.id == wh.id).with_for_update().first()
    db.refresh(wh, ["available_sqft"])


def _free_places(db: Session, wh: Warehouse, client_id: int):
    """(places this client may take, all places per bay, codes that hold the client's own goods)."""
    goods = layout.goods_by_location(db, wh.id)
    others = {loc for loc, lines in goods.items() if any(g["client_id"] != client_id for g in lines)}
    taken = taken_places(db, wh.id)
    rows = (db.query(WarehousePlace.id, WarehousePlace.code, WarehousePlace.bay_code, WarehousePlace.is_blocked, WarehouseZone.kind)
            .join(WarehouseZone, WarehouseZone.id == WarehousePlace.zone_id)
            .filter(WarehousePlace.warehouse_id == wh.id, WarehouseZone.is_private.isnot(True))
            .order_by(WarehouseZone.code, WarehousePlace.aisle, WarehousePlace.bay, WarehousePlace.level, WarehousePlace.position).all())
    per_bay = Counter(r.bay_code for r in rows)
    free = [r for r in rows if not r.is_blocked and r.id not in taken and r.code not in others and r.bay_code not in others]
    return free, per_bay, set(goods)


def pick_places(db: Session, wh: Warehouse, unit: str, count: int, client_id: int) -> List[int]:
    """Ids of the places for a new lease: first where the client's goods already are, then bays that are open already."""
    free, per_bay, has_goods = _free_places(db, wh, client_id)
    bays = defaultdict(list)
    for r in free:
        bays[r.bay_code].append(r)
    if unit == BAY:
        whole = [rows for code, rows in bays.items() if rows[0].kind == "RACK" and len(rows) == per_bay[code]]
        whole.sort(key=lambda rows: not any(r.code in has_goods or r.bay_code in has_goods for r in rows))
        if len(whole) < count:
            raise HTTPException(status_code=400, detail=f"Only {len(whole)} whole bays are free here.")
        return [r.id for rows in whole[:count] for r in rows]
    free.sort(key=lambda r: (r.code not in has_goods, len(bays[r.bay_code]) == per_bay[r.bay_code]))
    if len(free) < count:
        raise HTTPException(status_code=400, detail=f"Only {len(free)} pallet places are free here.")
    return [r.id for r in free[:count]]


def quote(db: Session, wh: Warehouse, unit: Optional[str], count: Optional[int], sqft: Optional[float], client_id: int) -> dict:
    """Checks that the space is free and priced. Returns {unit, count, sqft, quantity, rate, place_ids}; rent = quantity x rate."""
    unit = clean_unit(wh, unit)
    rate = price(wh, unit)
    if unit != AREA and rate <= 0:
        raise HTTPException(status_code=400, detail="This way of leasing has no price yet at this warehouse. Ask KTM-WDC or choose another way.")
    if not wh.shared and wh.uses_bays and unit != BUILDING:
        raise HTTPException(status_code=400, detail="This warehouse is not shared. It is leased as a whole building only.")
    if unit == AREA and not wh.shared:
        size = float(wh.available_sqft or 0)
        if not all_free(wh) or busy_warehouses(db, [wh.id]):
            raise HTTPException(status_code=400, detail="This warehouse is not shared and it is leased already.")
        if sqft and abs(float(sqft) - size) > 1:     # never bill a client for more than they asked: they must see the whole size first
            raise HTTPException(status_code=400, detail=f"This warehouse is not shared. It is leased as a whole: {size:,.0f} sq ft "
                                                        f"for Rs. {size * rate:,.0f} a month. Update your app or refresh the page to book it.")
        return {"unit": unit, "count": None, "sqft": size, "quantity": size, "rate": rate, "place_ids": []}
    if unit == AREA:
        sqft, free = float(sqft or 0), area_free(wh)
        if sqft <= 0:
            raise HTTPException(status_code=400, detail="Enter how many sq ft you need.")
        if sqft > free:
            raise HTTPException(status_code=400, detail=f"Requested space exceeds available capacity of {free:,.2f} sq ft.")
        return {"unit": unit, "count": None, "sqft": sqft, "quantity": sqft, "rate": rate, "place_ids": []}
    if unit == BUILDING:
        if layout.private_zones(db, wh.id):
            raise HTTPException(status_code=400, detail="The owner uses part of this building, so the whole building cannot be leased.")
        if busy_warehouses(db, [wh.id]) or not all_free(wh):
            raise HTTPException(status_code=400, detail="Part of this building is leased already, so the whole building is not free.")
        if any(g["client_id"] != client_id for lines in layout.goods_by_location(db, wh.id).values() for g in lines):
            raise HTTPException(status_code=400, detail="Another client's goods are still in this building.")
        ids = [i for (i,) in db.query(WarehousePlace.id).filter(WarehousePlace.warehouse_id == wh.id)]
        return {"unit": unit, "count": 1, "sqft": float(wh.available_sqft or 0), "quantity": 1, "rate": rate, "place_ids": ids}
    n = int(count or 0)
    if n < 1:
        raise HTTPException(status_code=400, detail="Enter how many you need.")
    return {"unit": unit, "count": n, "sqft": 0.0, "quantity": n, "rate": rate, "place_ids": pick_places(db, wh, unit, n, client_id)}


def give_places(db: Session, booking_id: Optional[int], place_ids: List[int]) -> None:
    for i in range(0, len(place_ids), 500):
        db.query(WarehousePlace).filter(WarehousePlace.id.in_(place_ids[i:i + 500])).update(
            {WarehousePlace.booking_id: booking_id}, synchronize_session=False)


def change_count(db: Session, booking: WarehouseRequest, add: int) -> None:
    """More (add > 0) or fewer (add < 0) places / bays on an active lease. Only empty ones can be given back."""
    wh, unit = booking.warehouse, booking.lease_unit
    if booking.status != BookingStatus.ACTIVE_LEASED:
        raise HTTPException(status_code=400, detail="You can change the number once the lease is active.")
    if price(wh, unit) <= 0:
        raise HTTPException(status_code=400, detail="This way of leasing has no price at this warehouse now. Ask KTM-WDC.")
    lock(db, wh)
    now = int(booking.unit_count or 0)
    if add > 0:
        if blocking_hold(db, wh, unit):
            raise HTTPException(status_code=409, detail="Someone is booking the whole building right now. Try again later.")
        give_places(db, booking.id, pick_places(db, wh, unit, add, booking.client_id))
    else:
        if now + add < 1:
            raise HTTPException(status_code=400, detail="Keep at least 1. To give back everything, ask KTM-WDC to close the lease.")
        used = set(layout.goods_by_location(db, wh.id))
        groups = defaultdict(list)
        for p in db.query(WarehousePlace).filter(WarehousePlace.booking_id == booking.id).order_by(WarehousePlace.code).all():
            groups[p.bay_code if unit == BAY else p.code].append(p)
        empty = [ps for ps in groups.values() if not any(p.code in used or (unit == BAY and p.bay_code in used) for p in ps)]
        if len(empty) < -add:
            raise HTTPException(status_code=400, detail=f"Only {len(empty)} of yours are empty. Goods must be moved out first.")
        give_places(db, None, [p.id for ps in empty[add:] for p in ps])
    booking.unit_count = now + add


def place_codes(db: Session, bookings) -> dict:
    """{booking id: codes} of leased places (bay codes for a lease by bay; nothing for a whole building)."""
    units = {b.id: b.lease_unit for b in bookings if b.lease_unit in (PLACE, BAY)}
    out = {}
    if not units:
        return out
    rows = (db.query(WarehousePlace.booking_id, WarehousePlace.code, WarehousePlace.bay_code)
            .join(WarehouseRequest, WarehouseRequest.id == WarehousePlace.booking_id)
            .filter(WarehousePlace.booking_id.in_(units), ALIVE).order_by(WarehousePlace.code).all())
    for bid, code, bay in rows:
        have = out.setdefault(bid, [])
        c = bay if units[bid] == BAY else code
        if c not in have[-1:]:
            have.append(c)
    return out


def places_line(booking: WarehouseRequest, most: int = 40) -> str:
    """'A-01-01-1-1, A-01-01-1-2 and 6 more' for the contract; '' for sq ft and whole-building leases."""
    db = object_session(booking)
    codes = place_codes(db, [booking]).get(booking.id, []) if db is not None else []
    return ", ".join(codes[:most]) + (f" and {len(codes) - most} more" if len(codes) > most else "")


def refuse_if_leased(db: Session, warehouse_id: int, place_ids) -> None:
    taken = taken_places(db, warehouse_id)
    n = sum(1 for i in place_ids if i in taken)
    if n:
        raise HTTPException(status_code=409, detail=f"{n} of these places are leased to a client. They can be changed when the lease ends.")
