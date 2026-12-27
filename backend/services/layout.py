"""
The layout of a Racked Warehouse (step 2 of the racked-warehouse plan, 2026-12-28).

A zone is a set of racks (RACK) or an open floor area (FLOOR). Every place that can hold one pallet has a code:
    rack   A-03-12-2-1   zone A, aisle 03, bay 12, level 2 (1 = ground), position 1
    floor  F-07          zone F, floor spot 07

Where goods are is written once, on each box (InventoryUnit.bay_rack_location = the place code), so "filled" is
always worked out from the boxes and can never disagree with them.
A warehouse without zones keeps working with simple bays (WarehouseBay).
"""
import re
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import InventoryUnit, StockItem, User, Warehouse, WarehousePlace, WarehouseZone
from backend.services.space_types import NOT_PLACED
from backend.services.stock_rules import IN_STORE

WARN_PERCENT = 85
MAX_PLACES = 20000
MAX_PLACES_AT_ONCE = 5000
SCAN_PREFIX = "KWP"          # what a place sticker's QR says: KWP:<warehouse id>:<place code>


def key(v: Optional[str]) -> str:
    return " ".join((v or "").upper().split())


def scan_text(warehouse_id: int, code: str) -> str:
    return f"{SCAN_PREFIX}:{warehouse_id}:{code}"


def has_layout(db: Session, warehouse_id: int) -> bool:
    return db.query(WarehouseZone.id).filter(WarehouseZone.warehouse_id == warehouse_id).first() is not None


def _rack_codes(zone: str, aisle: int, bay: int, level: int, pos: int):
    bay_code = f"{zone}-{aisle:02d}-{bay:02d}"
    return bay_code, f"{bay_code}-{level}-{pos}"


def make_places(db: Session, zone: WarehouseZone, *, aisle_from=1, aisles=1, bays=1, levels=1, positions=1, spots=0,
                max_weight_kg=None) -> tuple:
    """Adds places to a zone; codes that exist already are left as they are. Returns (added, already there)."""
    rows = []
    if zone.kind == "FLOOR":
        for n in range(1, spots + 1):
            code = f"{zone.code}-{n:02d}"
            rows.append(dict(code=code, bay_code=code, aisle=None, bay=n, level=1, position=1))
    else:
        for a in range(aisle_from, aisle_from + aisles):
            for b in range(1, bays + 1):
                for lv in range(1, levels + 1):
                    for p in range(1, positions + 1):
                        bay_code, code = _rack_codes(zone.code, a, b, lv, p)
                        rows.append(dict(code=code, bay_code=bay_code, aisle=a, bay=b, level=lv, position=p))
    have = {c for (c,) in db.query(WarehousePlace.code).filter(WarehousePlace.warehouse_id == zone.warehouse_id)}
    new = [dict(r, warehouse_id=zone.warehouse_id, zone_id=zone.id, max_weight_kg=max_weight_kg, is_blocked=False)
           for r in rows if r["code"] not in have]
    if len(new) > MAX_PLACES_AT_ONCE:
        raise HTTPException(status_code=400, detail=f"That is {len(new)} places. Add at most {MAX_PLACES_AT_ONCE} at a time (for example, fewer aisles).")
    if len(have) + len(new) > MAX_PLACES:
        raise HTTPException(status_code=400, detail=f"A warehouse can have at most {MAX_PLACES} places.")
    if new:
        from backend.services.lease_units import building_lease   # new places belong to the client who has the whole building
        whole = building_lease(db, zone.warehouse_id)
        new = [dict(r, booking_id=whole.id if whole else None) for r in new]
        db.execute(WarehousePlace.__table__.insert(), new)
    return len(new), len(rows) - len(new)


def goods_by_location(db: Session, warehouse_id: int) -> dict:
    """{location key: [{item_id, client_id, item_name, sku_code, units, weight_kg}]} for goods in the warehouse now."""
    items = {s.id: s for s in db.query(StockItem).filter(StockItem.warehouse_id == warehouse_id).all() if s.in_bays}
    out, counted = {}, {}

    def add(loc, s, units, kg):
        lines = out.setdefault(key(loc or NOT_PLACED), [])
        for g in lines:
            if g["item_id"] == s.id:
                g["units"] += int(units)
                g["weight_kg"] = round(g["weight_kg"] + float(kg or 0), 1)
                return
        lines.append({
            "item_id": s.id, "client_id": s.client_id, "item_name": s.item_name, "sku_code": s.sku_code,
            "units": int(units), "weight_kg": round(float(kg or 0), 1)})

    if not items:
        return out
    rows = (db.query(InventoryUnit.stock_item_id, InventoryUnit.bay_rack_location,
                     func.sum(func.coalesce(InventoryUnit.quantity, 1)), func.sum(InventoryUnit.gross_weight_kg))
            .join(StockItem, InventoryUnit.stock_item_id == StockItem.id)
            .filter(StockItem.warehouse_id == warehouse_id, InventoryUnit.status.in_(IN_STORE), InventoryUnit.is_group.isnot(True))
            .group_by(InventoryUnit.stock_item_id, InventoryUnit.bay_rack_location).all())
    for item_id, loc, units, kg in rows:
        s = items.get(item_id)
        if s and units:
            counted[item_id] = counted.get(item_id, 0) + int(units)
            add(s.place if loc in (None, "", "WHOLE_SPACE") else loc, s, units, kg)
    for s in items.values():     # old stock without a sticker on every box
        qty = int(s.total_quantity or 0) + int(s.reserved_quantity or 0)
        rest = qty - counted.get(s.id, 0)
        if rest > 0 and (int(s.units_version or 0) < 1 or s.id not in counted):
            add(s.place, s, rest, 0)
    return out


def _floor_area(wh: Warehouse) -> dict:
    total = float(wh.total_sqft or 0)
    leased = max(0.0, total - float(wh.available_sqft or 0))
    return {"total_sqft": total, "leased_sqft": leased, "percent": round(leased * 100 / total, 1) if total else 0.0}


def private_zones(db: Session, warehouse_id: int) -> set:
    """Zone ids that a partner keeps private (services/partner.py)."""
    return {i for (i,) in db.query(WarehouseZone.id).filter(WarehouseZone.warehouse_id == warehouse_id, WarehouseZone.is_private.is_(True))}


def overview(db: Session, wh: Warehouse, private: bool = False) -> dict:
    """Zones > bays with places / filled / blocked, and the real utilization of the warehouse.
    `private`: the viewer may see a partner's private zones. They never count in the utilization."""
    hidden = private_zones(db, wh.id)
    zones = db.query(WarehouseZone).filter(WarehouseZone.warehouse_id == wh.id).order_by(WarehouseZone.code).all()
    from backend.services.lease_units import taken_places
    goods = goods_by_location(db, wh.id)
    taken = taken_places(db, wh.id)
    zmap = {z.id: {"id": z.id, "code": z.code, "name": z.name, "kind": z.kind, "places": 0, "filled": 0, "blocked": 0,
                   "leased": 0, "is_private": z.id in hidden, "bays": {}} for z in zones if private or z.id not in hidden}
    known = set()
    rows = (db.query(WarehousePlace.id, WarehousePlace.zone_id, WarehousePlace.code, WarehousePlace.bay_code, WarehousePlace.aisle, WarehousePlace.bay,
                     WarehousePlace.max_weight_kg, WarehousePlace.is_blocked)
            .filter(WarehousePlace.warehouse_id == wh.id)
            .order_by(WarehousePlace.aisle, WarehousePlace.bay, WarehousePlace.level, WarehousePlace.position).all())
    too_heavy = []
    for pid, zid, code, bay_code, aisle, bay, max_kg, blocked in rows:
        if zid not in zmap:
            continue
        z = zmap[zid]
        b = z["bays"].setdefault(bay_code, {"code": bay_code, "aisle": aisle, "bay": bay, "places": 0, "filled": 0,
                                            "blocked": 0, "leased": 0, "units": 0, "loose_units": 0})
        here = goods.get(code)
        known.add(code)
        for box in (z, b):
            box["places"] += 1
            box["filled"] += 1 if here else 0
            box["leased"] += 1 if pid in taken else 0
            box["blocked"] += 1 if blocked and not here else 0
        if here:
            b["units"] += sum(g["units"] for g in here)
            if max_kg and sum(g["weight_kg"] for g in here) > max_kg:
                too_heavy.append(code)
    loose, unplaced = 0, []
    for loc, lines in goods.items():
        if loc in known:
            continue
        n = sum(g["units"] for g in lines)
        loose += n
        bay = next((z["bays"][loc] for z in zmap.values() if loc in z["bays"]), None)
        if bay:          # the bay is known but not the exact place
            bay["units"] += n
            bay["loose_units"] += n
        unplaced += [{"where": loc if loc != key(NOT_PLACED) else NOT_PLACED, **{k: g[k] for k in ("item_id", "item_name", "sku_code", "units")}}
                     for g in lines]
    out_zones = [{**z, "bays": list(z["bays"].values())} for z in zmap.values()]
    places, filled, blocked, leased = (sum(z[k] for z in out_zones if not z["is_private"]) for k in ("places", "filled", "blocked", "leased"))
    usable = places - blocked
    pct = round(filled * 100 / usable, 1) if usable else 0.0
    return {
        "warehouse_id": wh.id, "title": wh.title, "uses_bays": wh.uses_bays, "has_layout": bool(zones), "zones": out_zones,
        "utilization": {"places": places, "filled": filled, "blocked": blocked, "leased": leased, "free": max(0, usable - filled), "percent": pct,
                        "warn": bool(usable) and pct >= WARN_PERCENT, "warn_percent": WARN_PERCENT, "floor_area": _floor_area(wh)},
        "units_without_place": loose, "without_place": sorted(unplaced, key=lambda x: -x["units"])[:100], "too_heavy": too_heavy[:100],
    }


def bay_detail(db: Session, wh: Warehouse, bay_code: str, private: bool = False, names_ok: bool = True) -> dict:
    """`names_ok` False: the client's name is not shown (a property owner never learns who the clients are)."""
    rows = (db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == wh.id, WarehousePlace.bay_code == key(bay_code))
            .order_by(WarehousePlace.level.desc(), WarehousePlace.position).all())
    if not rows or (not private and rows[0].zone_id in private_zones(db, wh.id)):
        raise HTTPException(status_code=404, detail="This bay is not in the layout.")
    from backend.services.lease_units import taken_places
    goods, taken = goods_by_location(db, wh.id), taken_places(db, wh.id)
    ids = {taken[p.id][1] for p in rows if p.id in taken} | {g["client_id"] for p in rows for g in goods.get(p.code, [])} | {g["client_id"] for g in goods.get(key(bay_code), [])}
    names = {u.id: (u.company_name or u.full_name) if names_ok else "KTM-WDC client" for u in db.query(User).filter(User.id.in_(ids or [-1])).all()}

    def lines(code):
        return [{**g, "client_name": names.get(g["client_id"], "")} for g in goods.get(code, [])]
    places = []
    for p in rows:
        here = lines(p.code)
        kg = round(sum(g["weight_kg"] for g in here), 1)
        places.append({"id": p.id, "code": p.code, "level": p.level, "position": p.position, "max_weight_kg": p.max_weight_kg,
                       "is_blocked": bool(p.is_blocked), "note": p.note, "weight_kg": kg,
                       "lease_id": taken[p.id][0] if p.id in taken else None,
                       "leased_to": names.get(taken[p.id][1], "") if p.id in taken else None,
                       "too_heavy": bool(p.max_weight_kg and kg > p.max_weight_kg), "goods": here})
    loose = lines(key(bay_code)) if not any(p.code == key(bay_code) for p in rows) else []
    return {"bay": key(bay_code), "places": places, "loose": loose}


def check_location(db: Session, item: StockItem, text: Optional[str]) -> Optional[str]:
    """In a warehouse with a layout, goods may only be put in a place (or bay) that exists. Returns the clean code."""
    t = (text or "").strip()
    if not t or not item.warehouse or not item.warehouse.uses_bays or key(t) == key(item.place):
        return text
    code = check_code(db, item.warehouse_id, t, item.client_id)
    if has_layout(db, item.warehouse_id):
        from backend.services.put_away import check_typed_place
        check_typed_place(db, item, code)
    return code


def check_code(db: Session, warehouse_id: int, text: str, client_id: Optional[int] = None) -> str:
    """client_id: whose goods will go there; a place that another client leases is refused."""
    if key(text) == key(NOT_PLACED) or not has_layout(db, warehouse_id):
        return text
    code = clean_code(warehouse_id, text)
    q = db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == warehouse_id)
    p = q.filter(WarehousePlace.code == code).first()
    if p and p.is_blocked:
        raise HTTPException(status_code=400, detail=f"{code} is blocked{f' ({p.note})' if p.note else ''}. Choose another place.")
    rows = [p] if p else q.filter(WarehousePlace.bay_code == code).all()
    if not rows:
        raise HTTPException(status_code=400, detail=f"There is no place {code} in this warehouse. Check the sticker on the rack.")
    if rows[0].zone_id in private_zones(db, warehouse_id):
        raise HTTPException(status_code=400, detail=f"{code} is in a private zone that is not shared with KTM-WDC. Choose another place.")
    if client_id is not None:
        from backend.services.lease_units import taken_places
        taken = taken_places(db, warehouse_id)
        if all(r.id in taken and taken[r.id][1] != client_id for r in rows):
            raise HTTPException(status_code=400, detail=f"{code} is leased to another client. Choose another place.")
    return code


def clean_code(warehouse_id: int, text: str) -> str:
    """Accepts a typed code or the text of a place sticker's QR."""
    m = re.fullmatch(rf"{SCAN_PREFIX}:(\d+):(.+)", key(text))
    if m and int(m.group(1)) != warehouse_id:
        raise HTTPException(status_code=400, detail="This place sticker belongs to another warehouse.")
    return (m.group(2) if m else key(text)).replace(" ", "")


def bay_of(db: Session, warehouse_id: int) -> dict:
    """{place code: bay code} of a warehouse ({} without a layout)."""
    return dict(db.query(WarehousePlace.code, WarehousePlace.bay_code).filter(WarehousePlace.warehouse_id == warehouse_id).all())
