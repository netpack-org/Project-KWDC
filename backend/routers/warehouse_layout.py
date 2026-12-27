"""
Layout builder and map of a Racked Warehouse (for the in-charge of the warehouse, the admin and the operations official).

GET    /api/incharge/warehouses/{id}/layout               zones, bays, real utilization, goods without a place
GET    /api/incharge/warehouses/{id}/layout/bay?code=     one bay: every place with its goods and weight
POST   /api/incharge/warehouses/{id}/layout/zones         add a zone, or more places to it
DELETE /api/incharge/warehouses/{id}/layout/zones/{zid}   remove an empty zone
POST   /api/incharge/warehouses/{id}/layout/places        change max weight / block / unblock / remove places
POST   /api/incharge/warehouses/{id}/layout/put           put goods in a place (or move them to another place)
GET    /api/incharge/warehouses/{id}/layout/waiting       checked-in goods without a place, each with a suggestion
POST   /api/incharge/warehouses/{id}/layout/scan          what was scanned, and the best places for it
POST   /api/incharge/warehouses/{id}/layout/scan-put      scanned pallet / boxes / place -> into the scanned place
GET    /api/incharge/warehouses/{id}/layout/count-plan    bays by the date they were last counted
Stickers for the racks: /api/labels/places/{id}.pdf (stock_labels.py)
"""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles
from backend.database import get_db
from backend.models import StockItem, User, UserRole, Warehouse, WarehousePlace, WarehouseZone
from backend.routers.incharge_tools import INCHARGE, _site
from backend.services import layout, lease_units, partner, put_away

router = APIRouter(prefix="/api/incharge/warehouses/{warehouse_id}/layout", tags=["Warehouse layout"])


class ZoneIn(BaseModel):
    code: str = Field(..., pattern=r"^\s*[A-Za-z][A-Za-z0-9]{0,2}\s*$")
    name: Optional[str] = Field(None, max_length=80)
    kind: Literal["RACK", "FLOOR"] = "RACK"
    aisle_from: int = Field(1, ge=1, le=99)
    aisles: int = Field(1, ge=1, le=99)
    bays: int = Field(1, ge=1, le=99)
    levels: int = Field(1, ge=1, le=9)
    positions: int = Field(1, ge=1, le=9)
    spots: int = Field(0, ge=0, le=999)
    max_weight_kg: Optional[float] = Field(None, gt=0, le=50000)
    shared: bool = False                      # partner warehouse: a new zone of the partner stays private until shared


class PlacesIn(BaseModel):
    codes: List[str] = Field(default_factory=list, max_length=2000)   # exact places
    bay: Optional[str] = None                                         # or a whole bay
    zone_id: Optional[int] = None                                     # or a whole zone (with level: one level of it)
    level: Optional[int] = None
    action: Literal["WEIGHT", "BLOCK", "UNBLOCK", "REMOVE"]
    max_weight_kg: Optional[float] = Field(None, gt=0, le=50000)
    note: Optional[str] = Field(None, max_length=200)


BUILDER = INCHARGE + [UserRole.PROPERTY_OWNER]      # a partner builds the layout of their own warehouse; goods are moved by staff


def _racked(db: Session, user: User, warehouse_id: int) -> Warehouse:
    if user.role == UserRole.PROPERTY_OWNER:
        wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
        if not wh or not partner.is_partner_of(user, wh):
            raise HTTPException(status_code=403, detail="This is not one of the warehouses you run.")
    else:
        wh = _site(db, user, warehouse_id)
    if not wh.uses_bays:
        raise HTTPException(status_code=400, detail="Only a Racked Warehouse has a layout. Ask the admin to change the type if this one has racks.")
    return wh


def _refuse_if_used(db: Session, wh_id: int, codes: set, what: str):
    used = sorted(codes & set(layout.goods_by_location(db, wh_id)))
    if used:
        raise HTTPException(status_code=409, detail=f"Move the goods out first. {what}: {', '.join(used[:5])}{' ...' if len(used) > 5 else ''}")


@router.get("")
def get_layout(warehouse_id: int, current_user: User = Depends(require_roles(BUILDER)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    return {**layout.overview(db, wh, partner.sees_private(current_user, wh)), "run_by_partner": bool(wh.run_by_partner),
            "owner_view": current_user.role == UserRole.PROPERTY_OWNER}


@router.get("/bay")
def get_bay(warehouse_id: int, code: str, current_user: User = Depends(require_roles(BUILDER)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    return layout.bay_detail(db, wh, code, partner.sees_private(current_user, wh), current_user.role != UserRole.PROPERTY_OWNER)


@router.post("/zones")
def add_zone(warehouse_id: int, payload: ZoneIn, current_user: User = Depends(require_roles(BUILDER)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    code = payload.code.strip().upper()
    if payload.kind == "FLOOR" and payload.spots < 1:
        raise HTTPException(status_code=400, detail="Enter how many floor spots there are.")
    if payload.kind == "RACK" and payload.aisle_from + payload.aisles - 1 > 99:
        raise HTTPException(status_code=400, detail="Aisle numbers go up to 99.")
    zone = db.query(WarehouseZone).filter(WarehouseZone.warehouse_id == wh.id, WarehouseZone.code == code).first()
    sees = partner.sees_private(current_user, wh)
    if zone and zone.is_private and not sees:
        raise HTTPException(status_code=409, detail=f"Zone {code} is used by the partner. Use another letter.")
    if zone and zone.kind != payload.kind:
        raise HTTPException(status_code=400, detail=f"Zone {code} is a {'rack' if zone.kind == 'RACK' else 'floor'} zone. Use another letter.")
    if not zone:
        private = sees and not payload.shared
        if private and lease_units.building_lease(db, wh.id):
            raise HTTPException(status_code=409, detail="A client has the whole building now, so a new zone cannot be private.")
        zone = WarehouseZone(warehouse_id=wh.id, code=code, kind=payload.kind, is_private=private)
        db.add(zone)
        db.flush()
    if (payload.name or "").strip():
        zone.name = payload.name.strip()
    added, there = layout.make_places(db, zone, aisle_from=payload.aisle_from, aisles=payload.aisles, bays=payload.bays,
                                      levels=payload.levels, positions=payload.positions, spots=payload.spots,
                                      max_weight_kg=payload.max_weight_kg)
    db.commit()
    return {"message": f"Zone {code}: {added} places added." + (f" {there} were already there and were not changed." if there else ""),
            "zone_id": zone.id, "is_private": bool(zone.is_private), "added": added, "already_there": there}


@router.delete("/zones/{zone_id}")
def delete_zone(warehouse_id: int, zone_id: int, current_user: User = Depends(require_roles(BUILDER)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    zone = db.query(WarehouseZone).filter(WarehouseZone.id == zone_id, WarehouseZone.warehouse_id == wh.id).first()
    if not zone or (zone.is_private and not partner.sees_private(current_user, wh)):
        raise HTTPException(status_code=404, detail="Zone not found.")
    q = db.query(WarehousePlace).filter(WarehousePlace.zone_id == zone.id)
    places = q.all()
    _refuse_if_used(db, wh.id, {c for p in places for c in (p.code, p.bay_code)}, "Still used")
    lease_units.refuse_if_leased(db, wh.id, [p.id for p in places])
    n = q.delete(synchronize_session=False)
    db.delete(zone)
    db.commit()
    return {"message": f"Zone {zone.code} removed ({n} places)."}


@router.post("/places")
def change_places(warehouse_id: int, payload: PlacesIn, current_user: User = Depends(require_roles(BUILDER)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    q = db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == wh.id)
    if not partner.sees_private(current_user, wh):
        q = q.filter(WarehousePlace.zone_id.notin_(layout.private_zones(db, wh.id)))
    if payload.codes:
        q = q.filter(WarehousePlace.code.in_([layout.key(c) for c in payload.codes]))
    elif payload.bay:
        q = q.filter(WarehousePlace.bay_code == layout.key(payload.bay))
    elif payload.zone_id:
        q = q.filter(WarehousePlace.zone_id == payload.zone_id)
    else:
        raise HTTPException(status_code=400, detail="Choose the places first.")
    if payload.level:
        q = q.filter(WarehousePlace.level == payload.level)
    places = q.all()
    if not places:
        raise HTTPException(status_code=404, detail="No such places in this warehouse.")
    if payload.action in ("BLOCK", "REMOVE"):
        codes = {p.code for p in places}
        if payload.action == "REMOVE":
            codes |= {p.bay_code for p in places}
        _refuse_if_used(db, wh.id, codes, "Still used")
        lease_units.refuse_if_leased(db, wh.id, [p.id for p in places])
    for p in places:
        if payload.action == "WEIGHT":
            p.max_weight_kg = payload.max_weight_kg
        elif payload.action == "REMOVE":
            db.delete(p)
        else:
            p.is_blocked = payload.action == "BLOCK"
            p.note = (payload.note or "").strip() or None if p.is_blocked else None
    db.commit()
    done = {"WEIGHT": "changed", "BLOCK": "blocked", "UNBLOCK": "open again", "REMOVE": "removed"}[payload.action]
    return {"message": f"{len(places)} place{'s' if len(places) != 1 else ''} {done}.", "changed": len(places)}


class PutIn(BaseModel):
    stock_item_id: int
    to: str = Field(..., min_length=1, max_length=60)      # place code, or the text of its QR sticker
    from_place: Optional[str] = None                       # where they are now (empty = goods without a place)
    quantity: Optional[int] = Field(None, ge=1)            # empty = all of them
    weight_kg: Optional[float] = Field(None, gt=0, le=100000)   # the real weight of all of it, when the recorded one is wrong


@router.post("/put")
def put_goods(warehouse_id: int, payload: PutIn, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    """Only goods that are checked in can be put away. The count of the goods does not change."""
    wh = _racked(db, current_user, warehouse_id)
    _needs_layout(db, wh)
    item = db.query(StockItem).filter(StockItem.id == payload.stock_item_id, StockItem.warehouse_id == wh.id).first()
    if not item or not item.in_bays:
        raise HTTPException(status_code=404, detail="These goods are not in the bays of this warehouse.")
    load = put_away.item_load(db, item, payload.from_place, payload.quantity)
    load.weigh(payload.weight_kg)
    res = put_away.put(db, wh, load, payload.to, current_user.id)
    db.commit()
    return res


class ScanIn(BaseModel):
    codes: List[str] = Field(..., min_length=1, max_length=500)      # pallet / box / lot stickers, or one place = all in it


class ScanPutIn(ScanIn):
    to: str = Field(..., min_length=1, max_length=60)
    weight_kg: Optional[float] = Field(None, gt=0, le=100000)


def _needs_layout(db: Session, wh: Warehouse):
    if not layout.has_layout(db, wh.id):
        raise HTTPException(status_code=400, detail="Build the layout first (add a zone).")


@router.get("/waiting")
def goods_waiting(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    _needs_layout(db, wh)
    return put_away.waiting(db, wh)


@router.post("/scan")
def scan_goods(warehouse_id: int, payload: ScanIn, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    _needs_layout(db, wh)
    load = put_away.read_scans(db, wh, payload.codes)
    return {**put_away.describe(db, load), "suggestions": put_away.Site(db, wh, load).suggest(load)}


@router.post("/scan-put")
def scan_and_put(warehouse_id: int, payload: ScanPutIn, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    _needs_layout(db, wh)
    load = put_away.read_scans(db, wh, payload.codes)
    load.weigh(payload.weight_kg)
    res = put_away.put(db, wh, load, payload.to, current_user.id)
    db.commit()
    return res


@router.get("/count-plan")
def count_plan(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _racked(db, current_user, warehouse_id)
    _needs_layout(db, wh)
    return put_away.count_plan(db, wh)
