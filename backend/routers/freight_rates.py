"""
Owner-set freight fares (agreed with the client 2026-12-08).

- Fleet owners and independent drivers set their own prices per vehicle size (one shared card per size,
  with an optional card for a single vehicle). KTM-WDC sets no fares.
- After a save the card is locked for 24 hours (once a vehicle it covers is approved). Unchanged cards stay forever.
  New prices apply only to new bookings. Every save is kept in the history.
- The client sees the vehicles that fit (same size or bigger, enough capacity, EV range), priced from each card,
  sorts them (cheapest / rating / nearest) and picks one. That owner or driver accepts or declines within 10 minutes;
  if not, the booking moves to the next vehicle at the same price or cheaper. No bargaining, no counter offers.
- KTM-WDC's fee (platform margin, 10% by default) comes out of the owner's price.
- Admin "Rate watch" shows lowest / usual / highest per size and fuel, EV vs fuel, card vs paid, outliers
  (flagged, never blocked), the monthly trend and recent changes.
"""
import json
import math
import statistics
from datetime import datetime, timedelta
from typing import List, Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from jwt.exceptions import PyJWTError
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.auth_utils import get_current_user, require_roles
from backend.config import settings
from backend.services.delivery_code import give_code
from backend.database import get_db
from backend.models import (DispatchOrder, Driver, FreightRateCard, FreightRateChange, FreightStatus, KycStatus, User,
                            UserRole, Vehicle, VehicleCategory)

router = APIRouter(tags=["Owner-set freight fares"])

SIZES = ["TWO_WHEELER", "THREE_WHEELER", "MINI_TRUCK", "MEDIUM_PICKUP", "SIX_WHEELER", "TEN_WHEELER", "CONTAINER_TRAILER"]
# What a size usually carries in kg (same numbers as mobile/src/load.js)
USUAL_KG = {"TWO_WHEELER": 25, "THREE_WHEELER": 500, "MINI_TRUCK": 1500, "MEDIUM_PICKUP": 3500, "SIX_WHEELER": 10000,
            "TEN_WHEELER": 20000, "CONTAINER_TRAILER": 30000}
SIZE_LABEL = {"TWO_WHEELER": "Bike", "THREE_WHEELER": "Tempo / 3-wheeler", "MINI_TRUCK": "Mini truck",
              "MEDIUM_PICKUP": "Pickup", "SIX_WHEELER": "6-wheeler", "TEN_WHEELER": "10-wheeler+",
              "CONTAINER_TRAILER": "Trailer / container"}
FUELS = ["PETROL", "DIESEL", "EV", "CNG"]
LOCK_HOURS = 24
OFFER_MINUTES = 10
SORTS = ("cheapest", "rating", "nearest")


def _cat(v) -> str:
    return v.value if hasattr(v, "value") else str(v or "")


def _size(cat) -> int:
    c = _cat(cat)
    return SIZES.index(c) if c in SIZES else -1


# --------------------------------------------------------------------------- who is asking
class Owner:
    """The person whose rates these are: a fleet-owner user, or an independent driver (via their own user)."""
    def __init__(self, user: User, driver: Optional[Driver] = None):
        self.user = user
        self.driver = driver


def _token(request: Request) -> Optional[str]:
    h = request.headers.get("Authorization") or request.headers.get("authorization") or ""
    return h[7:].strip() if h.startswith("Bearer ") else None


def require_rate_owner(request: Request, db: Session = Depends(get_db),
                       user: Optional[User] = Depends(get_current_user)) -> Owner:
    tok = _token(request)
    if tok:
        try:
            p = jwt.decode(tok, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        except PyJWTError:
            p = {}
        did = p.get("driver_id")
        if did:
            d = db.query(Driver).filter(Driver.id == int(did)).first()
            from backend.auth_utils import still_signed_in
            if not d or not d.is_active or not still_signed_in(d, p):
                raise HTTPException(status_code=401, detail="Please sign in again.")
            owner = d.fleet_partner
            if not owner or getattr(owner, "fleet_operator_type", None) != "INDEPENDENT_OWNER":
                raise HTTPException(status_code=403, detail="Your fleet company sets the prices for its vehicles.")
            return Owner(owner, d)
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in.")
    if user.role != UserRole.FLEET_PARTNER:
        raise HTTPException(status_code=403, detail="Only fleet owners and independent drivers set freight prices.")
    return Owner(user)


# --------------------------------------------------------------------------- rate cards
class RateCardIn(BaseModel):
    vehicle_category: str
    vehicle_id: Optional[int] = None          # set = a price card for this one vehicle only
    min_fare_npr: float = Field(..., gt=0)
    min_km: float = Field(5.0, ge=0, le=500)
    per_km_npr: float = Field(..., ge=0)
    waiting_per_hour_npr: float = Field(0.0, ge=0)
    full_day_npr: Optional[float] = Field(None, ge=0)
    loading_help_npr: Optional[float] = Field(None, ge=0)
    night_extra_pct: Optional[float] = Field(None, ge=0, le=200)


class VehicleFuelIn(BaseModel):
    fuel_type: str
    ev_range_km: Optional[float] = Field(None, gt=0, le=1500)


FIELDS = ("min_fare_npr", "min_km", "per_km_npr", "waiting_per_hour_npr", "full_day_npr", "loading_help_npr", "night_extra_pct")


def _card_json(c: FreightRateCard) -> dict:
    now = datetime.utcnow()
    locked = bool(c.locked_until and c.locked_until > now)
    return {
        "id": c.id, "vehicle_category": c.vehicle_category, "label": SIZE_LABEL.get(c.vehicle_category, c.vehicle_category),
        "vehicle_id": c.vehicle_id, **{f: getattr(c, f) for f in FIELDS},
        "locked": locked, "locked_until": c.locked_until.isoformat() + "Z" if locked else None,
        "hours_left": round((c.locked_until - now).total_seconds() / 3600, 1) if locked else 0,
        "updated_at": c.updated_at.isoformat() + "Z" if c.updated_at else None,
    }


def _vehicles_of(db: Session, owner: Owner) -> List[Vehicle]:
    return db.query(Vehicle).filter(Vehicle.fleet_partner_id == owner.user.id, Vehicle.removed_at.is_(None)).all()


@router.get("/api/freight/rates/mine")
def my_rates(owner: Owner = Depends(require_rate_owner), db: Session = Depends(get_db)):
    vs = _vehicles_of(db, owner)
    cards = db.query(FreightRateCard).filter(FreightRateCard.owner_id == owner.user.id).all()
    shared = {c.vehicle_category: c for c in cards if not c.vehicle_id}
    sizes = sorted({_cat(v.category) for v in vs} | set(shared), key=_size)
    hist = (db.query(FreightRateChange).filter(FreightRateChange.owner_id == owner.user.id)
            .order_by(FreightRateChange.id.desc()).limit(30).all())
    return {
        "owner_name": owner.user.company_name or owner.user.full_name,
        "is_independent": getattr(owner.user, "fleet_operator_type", None) == "INDEPENDENT_OWNER",
        "lock_hours": LOCK_HOURS,
        "sizes": [{"vehicle_category": s, "label": SIZE_LABEL.get(s, s),
                   "vehicles": sum(1 for v in vs if _cat(v.category) == s),
                   "card": _card_json(shared[s]) if s in shared else None} for s in sizes],
        "vehicles": [{"id": v.id, "license_plate": v.license_plate, "model_name": v.model_name,
                      "vehicle_category": _cat(v.category), "label": SIZE_LABEL.get(_cat(v.category), _cat(v.category)),
                      "fuel_type": v.fuel_type or "DIESEL", "ev_range_km": v.ev_range_km, "is_verified": bool(v.is_verified),
                      "own_card": next((_card_json(c) for c in cards if c.vehicle_id == v.id), None),
                      "has_price": bool(any(c.vehicle_id == v.id for c in cards) or _cat(v.category) in shared)}
                     for v in vs],
        "history": [{"vehicle_category": h.vehicle_category, "label": SIZE_LABEL.get(h.vehicle_category, h.vehicle_category),
                     "vehicle_id": h.vehicle_id, "old": json.loads(h.old_json) if h.old_json else None,
                     "new": json.loads(h.new_json), "changed_at": h.changed_at.isoformat() + "Z"} for h in hist],
    }


@router.put("/api/freight/rates/mine")
def save_rate(payload: RateCardIn, owner: Owner = Depends(require_rate_owner), db: Session = Depends(get_db)):
    cat = payload.vehicle_category.strip().upper()
    if cat not in SIZES:
        raise HTTPException(status_code=400, detail="Unknown vehicle size.")
    vs = _vehicles_of(db, owner)
    if payload.vehicle_id:
        v = next((x for x in vs if x.id == payload.vehicle_id), None)
        if not v:
            raise HTTPException(status_code=404, detail="That vehicle is not yours.")
        if _cat(v.category) != cat:
            raise HTTPException(status_code=400, detail="The size does not match this vehicle.")
        covered = [v]
    else:
        covered = [x for x in vs if _cat(x.category) == cat]
    if payload.full_day_npr is not None and payload.full_day_npr and payload.full_day_npr < payload.min_fare_npr:
        raise HTTPException(status_code=400, detail="Full-day hire cannot be cheaper than the minimum fare.")

    c = (db.query(FreightRateCard).filter(FreightRateCard.owner_id == owner.user.id, FreightRateCard.vehicle_category == cat,
                                          FreightRateCard.vehicle_id == payload.vehicle_id if payload.vehicle_id
                                          else FreightRateCard.vehicle_id.is_(None)).first())
    now = datetime.utcnow()
    new = {f: getattr(payload, f) for f in FIELDS}
    if c:
        old = {f: getattr(c, f) for f in FIELDS}
        if old == new:
            return {"message": "Nothing changed.", "card": _card_json(c)}
        if c.locked_until and c.locked_until > now:
            hrs = max(1, math.ceil((c.locked_until - now).total_seconds() / 3600))
            raise HTTPException(status_code=423, detail=f"Prices can be changed once every {LOCK_HOURS} hours. Try again in about {hrs} hour(s).")
    else:
        old = None
        c = FreightRateCard(owner_id=owner.user.id, vehicle_category=cat, vehicle_id=payload.vehicle_id, created_at=now)
        db.add(c)
    for f, val in new.items():
        setattr(c, f, val)
    c.updated_at = now
    # Before admin approves any vehicle this card covers, the owner may keep adjusting it freely.
    c.locked_until = now + timedelta(hours=LOCK_HOURS) if any(x.is_verified for x in covered) else None
    db.flush()
    db.add(FreightRateChange(card_id=c.id, owner_id=owner.user.id, vehicle_category=cat, vehicle_id=payload.vehicle_id,
                             old_json=json.dumps(old) if old else None, new_json=json.dumps(new), changed_at=now))
    db.commit()
    msg = "Prices saved. They apply to new bookings only."
    if c.locked_until:
        msg += f" You can change them again after {LOCK_HOURS} hours."
    return {"message": msg, "card": _card_json(c)}


@router.put("/api/freight/vehicles/{vehicle_id}/fuel")
def set_vehicle_fuel(vehicle_id: int, payload: VehicleFuelIn, owner: Owner = Depends(require_rate_owner),
                     db: Session = Depends(get_db)):
    v = next((x for x in _vehicles_of(db, owner) if x.id == vehicle_id), None)
    if not v:
        raise HTTPException(status_code=404, detail="That vehicle is not yours.")
    fuel = payload.fuel_type.strip().upper()
    if fuel not in FUELS:
        raise HTTPException(status_code=400, detail="Fuel must be petrol, diesel, EV or CNG.")
    if fuel == "EV" and not payload.ev_range_km:
        raise HTTPException(status_code=400, detail="For an EV, enter how many km it goes on one full charge.")
    v.fuel_type = fuel
    v.ev_range_km = payload.ev_range_km if fuel == "EV" else None
    db.commit()
    return {"message": "Saved.", "fuel_type": v.fuel_type, "ev_range_km": v.ev_range_km}


# --------------------------------------------------------------------------- pricing a trip
def card_for(db: Session, v: Vehicle, cache: Optional[dict] = None) -> Optional[FreightRateCard]:
    key = v.fleet_partner_id
    if cache is not None and key in cache:
        cards = cache[key]
    else:
        cards = db.query(FreightRateCard).filter(FreightRateCard.owner_id == key).all()
        if cache is not None:
            cache[key] = cards
    own = next((c for c in cards if c.vehicle_id == v.id), None)
    return own or next((c for c in cards if not c.vehicle_id and c.vehicle_category == _cat(v.category)), None)


def price_trip(c: FreightRateCard, km: float, loading_help: bool = False, night: bool = False, full_day: bool = False) -> Optional[float]:
    if full_day:
        if not c.full_day_npr:
            return None
        base = float(c.full_day_npr)
    else:
        base = float(c.min_fare_npr) + max(0.0, float(km) - float(c.min_km or 0)) * float(c.per_km_npr)
    if loading_help and c.loading_help_npr:
        base += float(c.loading_help_npr)
    if night and c.night_extra_pct:
        base *= 1 + float(c.night_extra_pct) / 100.0
    return round(base / 10.0) * 10.0  # whole tens of rupees


def _hav(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _busy_vehicle_ids(db: Session) -> set:
    live = [FreightStatus.ASSIGNED, FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT]
    rows = db.query(DispatchOrder.vehicle_id).filter(DispatchOrder.status.in_(live), DispatchOrder.vehicle_id.isnot(None)).all()
    return {r[0] for r in rows}


def vehicle_options(db: Session, need_cat: str, weight_kg: float, km: float, loading_help=False, night=False,
                    full_day=False, pickup=None, sort="cheapest", exclude=()) -> List[dict]:
    need = _size(need_cat)
    if need < 0:
        raise HTTPException(status_code=400, detail="Pick a vehicle size.")
    busy = _busy_vehicle_ids(db)
    from backend.services.commission_limit import blocked_ids
    unpaid = blocked_ids(db, "FLEET")
    cache: dict = {}
    ratings = {}
    for vid, avg, n in (db.query(DispatchOrder.vehicle_id, DispatchOrder.client_rating, DispatchOrder.id)
                        .filter(DispatchOrder.client_rating.isnot(None), DispatchOrder.vehicle_id.isnot(None)).all()):
        ratings.setdefault(vid, []).append(avg)
    out = []
    for v in db.query(Vehicle).filter(Vehicle.is_verified == True, Vehicle.is_available == True, Vehicle.removed_at.is_(None)).all():  # noqa: E712
        if v.id in busy or v.id in exclude:
            continue
        have = _size(v.category)
        if have < need or have > need + 2:          # same size or up to two sizes bigger
            continue
        if v.payload_capacity_kg and weight_kg and weight_kg > float(v.payload_capacity_kg):
            continue
        if (v.fuel_type or "").upper() == "EV" and v.ev_range_km and km > float(v.ev_range_km):
            continue                                 # beyond one charge: not offered
        owner = v.fleet_partner
        if not owner or not owner.is_active or owner.kyc_status != KycStatus.VERIFIED or owner.id in unpaid:
            continue                                 # not approved, or stopped until the commission is paid
        c = card_for(db, v, cache)
        if not c:
            continue                                 # no price card yet: cannot be booked
        price = price_trip(c, km, loading_help, night, full_day)
        if price is None:
            continue
        rs = ratings.get(v.id, [])
        near = None
        if pickup and v.current_lat and v.current_lng:
            near = round(_hav(pickup[0], pickup[1], v.current_lat, v.current_lng), 1)
        indep = getattr(owner, "fleet_operator_type", None) == "INDEPENDENT_OWNER"
        out.append({
            "vehicle_id": v.id, "vehicle_category": _cat(v.category), "label": SIZE_LABEL.get(_cat(v.category), _cat(v.category)),
            "model_name": v.model_name, "plate_hint": (v.license_plate or "")[-4:], "fuel_type": v.fuel_type or "DIESEL",
            "capacity_kg": v.payload_capacity_kg, "owner_name": owner.full_name if indep else (owner.company_name or owner.full_name),
            "is_independent": indep, "price_npr": price,
            "rate": {"min_fare_npr": c.min_fare_npr, "min_km": c.min_km, "per_km_npr": c.per_km_npr,
                     "waiting_per_hour_npr": c.waiting_per_hour_npr},
            "rating": round(sum(rs) / len(rs), 1) if rs else None, "ratings_count": len(rs),
            "distance_to_pickup_km": near, "exact_size": have == need,
        })
    if sort == "rating":
        out.sort(key=lambda o: (-(o["rating"] or 0), o["price_npr"]))
    elif sort == "nearest":
        out.sort(key=lambda o: (o["distance_to_pickup_km"] is None, o["distance_to_pickup_km"] or 0, o["price_npr"]))
    else:
        out.sort(key=lambda o: (o["price_npr"], not o["exact_size"]))
    return out


@router.get("/api/freight/vehicle-sizes")
def vehicle_sizes(db: Session = Depends(get_db)):
    """How much each size carries, for suggesting a vehicle from the weight. When a free, checked vehicle carries more
    than usual for its size, that counts too (up to one and a half times), so a cheaper one that fits is not missed."""
    best: dict = {}
    for cat, cap in (db.query(Vehicle.category, func.max(Vehicle.payload_capacity_kg))
                     .filter(Vehicle.is_verified == True, Vehicle.is_available == True, Vehicle.removed_at.is_(None))  # noqa: E712
                     .group_by(Vehicle.category).all()):
        best[_cat(cat)] = float(cap or 0)
    return [{"size": s, "carries_kg": max(kg, min(best.get(s, 0), kg * 1.5))} for s, kg in USUAL_KG.items()]


class QuoteIn(BaseModel):
    required_vehicle_category: str
    cargo_weight_kg: Optional[float] = 0
    distance_km: Optional[float] = None
    pickup_address: Optional[str] = None
    destination_address: Optional[str] = None
    pickup_lat: Optional[float] = None
    pickup_lng: Optional[float] = None
    dest_lat: Optional[float] = None
    dest_lng: Optional[float] = None
    loading_help: bool = False
    night: bool = False
    full_day: bool = False
    sort: str = "cheapest"


def _trip_km(p) -> float:
    if p.distance_km and float(p.distance_km) > 0:
        return max(float(p.distance_km), 1.0)
    from backend.services.maps_service import calculate_road_distance
    r = calculate_road_distance(
        p.pickup_address or "", p.destination_address or "",
        (p.pickup_lat, p.pickup_lng) if (p.pickup_lat and p.pickup_lng) else None,
        (p.dest_lat, p.dest_lng) if (p.dest_lat and p.dest_lng) else None)
    return max(float(r.get("distance_km") or 1.0), 1.0)


@router.post("/api/freight/quote")
def quote(payload: QuoteIn, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
          db: Session = Depends(get_db)):
    advance_expired_offers(db)
    km = _trip_km(payload)
    pickup = (payload.pickup_lat, payload.pickup_lng) if (payload.pickup_lat and payload.pickup_lng) else None
    opts = vehicle_options(db, payload.required_vehicle_category.upper(), float(payload.cargo_weight_kg or 0), km,
                           payload.loading_help, payload.night, payload.full_day, pickup,
                           payload.sort if payload.sort in SORTS else "cheapest")
    return {"distance_km": round(km, 1), "options": opts[:30], "count": len(opts),
            "note": "Prices are set by each vehicle owner. Waiting time is charged by the hour as shown."}


class BookIn(BaseModel):
    vehicle_id: int
    sort: str = "cheapest"
    loading_help: bool = False
    night: bool = False
    full_day: bool = False
    order: dict   # the usual freight order details (goods, pickup, delivery, contacts)
    gate_pass_id: Optional[int] = None   # "Send goods in/out" with a KTM-WDC truck: the truck is put on this pass


def _set_offer(o: DispatchOrder, vehicle_id: int, price: float, margin_pct: float):
    o.offered_vehicle_id = vehicle_id
    o.offer_expires_at = datetime.utcnow() + timedelta(minutes=OFFER_MINUTES)
    o.offer_state = "WAITING"
    o.client_offered_fare_npr = price
    o.base_freight_tariff = price
    o.total_fare_npr = price
    o.kwdc_margin_amount = round(price * margin_pct / 100.0, 2)
    o.vat_13_percent = 0.0


def _margin_pct(db: Session) -> float:
    from backend.services.fare_service import get_platform_config
    try:
        return float(get_platform_config(db).platform_margin_percent or 10.0)
    except Exception:
        return 10.0


@router.post("/api/freight/book")
def book(payload: BookIn, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])), db: Session = Depends(get_db)):
    from backend.routers.fleet import create_client_dispatch_order
    from backend.schemas import ClientDispatchOrderCreate
    body = ClientDispatchOrderCreate(**payload.order)
    gp = None
    if payload.gate_pass_id:  # check first, so no booking is made for a pass that cannot take it
        from backend.models import GatePass
        gp = db.query(GatePass).filter(GatePass.id == payload.gate_pass_id, GatePass.client_id == user.id).first()
        if not gp or (gp.status or "").upper() != "PENDING":
            raise HTTPException(status_code=404, detail="Open gate pass not found for this booking.")
    # Same weight and distance the price list used: an empty field must not become the order form's defaults
    # (1000 kg / 8.5 km), or a vehicle shown to the client could not be booked, or at a different price.
    q = QuoteIn(required_vehicle_category=body.required_vehicle_category.upper(),
                cargo_weight_kg=float(payload.order.get("cargo_weight_kg") or 0),
                distance_km=payload.order.get("estimated_distance_km") or None, pickup_address=body.pickup_address,
                destination_address=body.destination_address, pickup_lat=body.pickup_lat, pickup_lng=body.pickup_lng,
                dest_lat=body.dest_lat, dest_lng=body.dest_lng, loading_help=payload.loading_help, night=payload.night,
                full_day=payload.full_day, sort=payload.sort)
    km = _trip_km(q)
    pickup = (q.pickup_lat, q.pickup_lng) if (q.pickup_lat and q.pickup_lng) else None
    opts = vehicle_options(db, q.required_vehicle_category, float(q.cargo_weight_kg or 0), km, q.loading_help, q.night,
                           q.full_day, pickup, q.sort if q.sort in SORTS else "cheapest")
    pick = next((o for o in opts if o["vehicle_id"] == payload.vehicle_id), None)
    if not pick:
        raise HTTPException(status_code=409, detail="This vehicle is no longer free. Please pick another one.")
    body.estimated_distance_km = km
    body.client_offered_fare_npr = pick["price_npr"]
    res = create_client_dispatch_order(body, user, db)
    o = db.query(DispatchOrder).filter(DispatchOrder.id == res["order_id"]).first()
    o.pricing_mode = "RATE_CARD"
    o.rate_options_json = json.dumps({"loading_help": q.loading_help, "night": q.night, "full_day": q.full_day})
    # If this one says no, ask the next vehicles in the client's order that cost the same or less.
    queue = [{"vehicle_id": x["vehicle_id"], "price_npr": x["price_npr"]} for x in opts
             if x["vehicle_id"] != pick["vehicle_id"] and x["price_npr"] <= pick["price_npr"]][:5]
    o.offer_queue_json = json.dumps(queue)
    _set_offer(o, pick["vehicle_id"], pick["price_npr"], _margin_pct(db))
    if gp is not None:
        gp.dispatch_order_id = o.id
    give_code(db, o)
    db.commit()
    _notify_offer(db, o)
    return {**res, "delivery_code": o.delivery_otp, "message": f"Booking sent to {pick['owner_name']} ({pick['label']}) for Rs. {pick['price_npr']:,.0f}. "
                              f"They have {OFFER_MINUTES} minutes to accept.",
            "total_fare_npr": pick["price_npr"], "offer_state": "WAITING", "offered_vehicle_id": pick["vehicle_id"]}


class ChooseIn(BaseModel):
    vehicle_id: int
    sort: str = "cheapest"


@router.post("/api/freight/orders/{order_id}/choose-vehicle")
def choose_again(order_id: int, payload: ChooseIn, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])),
                 db: Session = Depends(get_db)):
    """Nobody accepted: the client picks another vehicle (price from that vehicle's card)."""
    advance_expired_offers(db)
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id, DispatchOrder.client_id == user.id).first()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found.")
    if o.status != FreightStatus.REQUESTED or o.offer_state == "WAITING":
        raise HTTPException(status_code=409, detail="This booking is not waiting for a new vehicle.")
    opt = json.loads(o.rate_options_json or "{}")
    opts = vehicle_options(db, _cat(o.required_vehicle_category), float(o.cargo_weight_kg or 0), float(o.total_distance_km or 1),
                           opt.get("loading_help"), opt.get("night"), opt.get("full_day"), (o.pickup_lat, o.pickup_lng),
                           payload.sort if payload.sort in SORTS else "cheapest")
    pick = next((x for x in opts if x["vehicle_id"] == payload.vehicle_id), None)
    if not pick:
        raise HTTPException(status_code=409, detail="This vehicle is no longer free. Please pick another one.")
    o.pricing_mode = "RATE_CARD"
    o.offer_queue_json = json.dumps([{"vehicle_id": x["vehicle_id"], "price_npr": x["price_npr"]} for x in opts
                                     if x["vehicle_id"] != pick["vehicle_id"] and x["price_npr"] <= pick["price_npr"]][:5])
    _set_offer(o, pick["vehicle_id"], pick["price_npr"], _margin_pct(db))
    db.commit()
    _notify_offer(db, o)
    return {"message": f"Sent to {pick['owner_name']} for Rs. {pick['price_npr']:,.0f}.", "offer_state": "WAITING"}


@router.get("/api/freight/orders/{order_id}/options")
def options_for_order(order_id: int, sort: str = "cheapest",
                      user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])), db: Session = Depends(get_db)):
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id, DispatchOrder.client_id == user.id).first()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found.")
    opt = json.loads(o.rate_options_json or "{}")
    opts = vehicle_options(db, _cat(o.required_vehicle_category), float(o.cargo_weight_kg or 0), float(o.total_distance_km or 1),
                           opt.get("loading_help"), opt.get("night"), opt.get("full_day"), (o.pickup_lat, o.pickup_lng),
                           sort if sort in SORTS else "cheapest")
    return {"distance_km": o.total_distance_km, "options": opts[:30]}


# --------------------------------------------------------------------------- open requests (since 2026-12-29)
# The client only says what they need and sees an estimated fare. Every matching vehicle's owner and driver sees the
# request; the first to accept gets it at that fare. No bargaining.
OPEN = "OPEN_FARE"
TAKEN = "Another vehicle just took this job."


def takes(v: Vehicle, o: DispatchOrder) -> bool:
    """The vehicle has the size the client needs, or one size bigger, and carries the weight."""
    need, have = _size(_cat(o.required_vehicle_category)), _size(v.category)
    if need < 0 or have < 0 or not need <= have <= need + 1:
        return False
    if v.payload_capacity_kg and float(o.cargo_weight_kg or 0) > float(v.payload_capacity_kg):
        return False
    return not ((v.fuel_type or "").upper() == "EV" and v.ev_range_km and float(o.total_distance_km or 0) > float(v.ev_range_km))


def ready_vehicles(db: Session, vehicle_ids=None) -> list:
    """Checked vehicles of approved owners that are not on a trip now."""
    q = db.query(Vehicle).filter(Vehicle.is_verified == True, Vehicle.is_available == True, Vehicle.removed_at.is_(None))  # noqa: E712
    if vehicle_ids is not None:
        q = q.filter(Vehicle.id.in_(list(vehicle_ids)))
    busy = _busy_vehicle_ids(db)
    return [v for v in q.order_by(Vehicle.id).all() if v.id not in busy and v.fleet_partner
            and v.fleet_partner.is_active and v.fleet_partner.kyc_status == KycStatus.VERIFIED]


def claim(db: Session, o: DispatchOrder, owner_id: int, vehicle_id: Optional[int], driver_id: Optional[int]):
    """Two people can press Accept in the same second: only the first one gets the job."""
    # This update holds the row: a second Accept waits here, and then finds the job is no longer open.
    n = (db.query(DispatchOrder).filter(DispatchOrder.id == o.id, DispatchOrder.status == FreightStatus.REQUESTED)
         .update({"fleet_partner_id": owner_id}, synchronize_session=False))
    if not n:
        db.rollback()
        raise HTTPException(status_code=409, detail=TAKEN)
    db.refresh(o)
    # Set on the object, not in the update above: the gate pass and the client's phone message follow these changes.
    o.vehicle_id, o.driver_id = vehicle_id or o.vehicle_id, driver_id or o.driver_id
    o.status = FreightStatus.ASSIGNED


def estimate_fare(db: Session, cat: str, km: float, loading_help=False, night=False, full_day=False) -> float:
    """The middle price of the owners who have this size. When nobody has set a price for it yet: the backup formula."""
    prices, cache = {}, {}
    for v in (db.query(Vehicle).filter(Vehicle.is_verified == True, Vehicle.removed_at.is_(None)).all()):  # noqa: E712
        if _cat(v.category) != cat:
            continue
        c = card_for(db, v, cache)
        p = price_trip(c, km, loading_help, night, full_day) if c else None
        if p:
            prices.setdefault(v.fleet_partner_id, []).append(p)
    if prices:
        return round(statistics.median(min(p) for p in prices.values()) / 10.0) * 10.0
    from backend.routers.fleet import VEHICLE_BASE_RATES
    base, per_km = VEHICLE_BASE_RATES[VehicleCategory(cat)]
    fare = (base + per_km * max(km, 100.0 if full_day else 0.0)) * (1.2 if night else 1) + (500 if loading_help else 0)
    return round(fare / 10.0) * 10.0


def _estimate(db: Session, p: "QuoteIn") -> dict:
    cat = p.required_vehicle_category.upper()
    if cat not in SIZES:
        raise HTTPException(status_code=400, detail="Pick a vehicle size.")
    kg = float(p.cargo_weight_kg or 0)
    if kg <= 0:
        raise HTTPException(status_code=400, detail="Type the weight of the goods, so the right vehicles see your request.")
    km = _trip_km(p)
    probe = DispatchOrder(required_vehicle_category=VehicleCategory(cat), cargo_weight_kg=kg, total_distance_km=km)
    busy = _busy_vehicle_ids(db)
    on_trip = [v for v in (db.query(Vehicle).filter(Vehicle.id.in_(busy)).all() if busy else []) if takes(v, probe)]
    return {"distance_km": round(km, 1), "km": km, "vehicle_label": SIZE_LABEL[cat], "cargo_weight_kg": kg,
            "estimated_fare_npr": estimate_fare(db, cat, km, p.loading_help, p.night, p.full_day),
            "free_now": sum(1 for v in ready_vehicles(db) if takes(v, probe)), "on_trip": len(on_trip)}


@router.post("/api/freight/estimate")
def estimate(payload: QuoteIn, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
             db: Session = Depends(get_db)):
    out = _estimate(db, payload)
    out.pop("km")
    return out


class RequestIn(BaseModel):
    order: dict                          # the usual freight order details (goods, pickup, delivery, contacts)
    loading_help: bool = False
    night: bool = False
    full_day: bool = False
    shown_fare_npr: Optional[float] = None   # what the client saw: it must still be right
    gate_pass_id: Optional[int] = None       # "Send goods in/out" with a KTM-WDC truck: the truck is put on this pass


def tell_matching(db: Session, o: DispatchOrder):
    """The bell and phone of every owner with a matching free vehicle, and of the drivers on those vehicles."""
    try:
        from backend.routers.fleet import _may_accept_booking
        from backend.services.commission_limit import blocked_ids
        from backend.services.notification_sla_service import create_client_notification
        from backend.services.push_service import queue_push
        unpaid = blocked_ids(db, "FLEET")
        fit = [v for v in ready_vehicles(db) if takes(v, o) and v.fleet_partner_id not in unpaid]
        text = f"FRT-2083-{o.id:04d}: {o.pickup_address}, about {float(o.total_distance_km or 0):.0f} km, Rs. {float(o.total_fare_npr or 0):,.0f}. The first to accept gets it."
        owners = list(dict.fromkeys(v.fleet_partner_id for v in fit))[:100]
        for uid in owners:
            create_client_notification(db, user_id=uid, event_type="FREIGHT_NEW_JOB", title="New job for your vehicle",
                                       message=text, related_type="FREIGHT", related_id=o.id)
        fit_ids = {v.id for v in fit}
        drivers = [d.id for d in db.query(Driver).filter(Driver.fleet_partner_id.in_(owners or [-1]), Driver.is_active == True).all()  # noqa: E712
                   if fit_ids & {d.assigned_vehicle_id, *d.more_vehicle_ids} and _may_accept_booking(d)]
        if drivers:
            queue_push(db, "New job for your vehicle", text, driver_ids=drivers, data={"kind": "job", "id": o.id})
        db.commit()
    except Exception:
        db.rollback()


def _open_up(db: Session, o: DispatchOrder, fare: float):
    o.pricing_mode, o.offer_state, o.offered_vehicle_id = OPEN, None, None
    o.offer_expires_at, o.offer_queue_json = None, "[]"
    o.client_offered_fare_npr = o.base_freight_tariff = o.total_fare_npr = o.benchmark_fare_npr = fare
    o.kwdc_margin_amount = round(fare * _margin_pct(db) / 100.0, 2)
    o.vat_13_percent = 0.0


@router.post("/api/freight/request")
def post_request(payload: RequestIn, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])), db: Session = Depends(get_db)):
    from backend.models import GatePass
    from backend.routers.fleet import create_client_dispatch_order
    from backend.schemas import ClientDispatchOrderCreate
    body = ClientDispatchOrderCreate(**payload.order)
    gp = None
    if payload.gate_pass_id:
        gp = db.query(GatePass).filter(GatePass.id == payload.gate_pass_id, GatePass.client_id == user.id).first()
        if not gp or (gp.status or "").upper() != "PENDING":
            raise HTTPException(status_code=404, detail="Open gate pass not found for this booking.")
    e = _estimate(db, QuoteIn(required_vehicle_category=body.required_vehicle_category, cargo_weight_kg=payload.order.get("cargo_weight_kg") or 0,
                              distance_km=payload.order.get("estimated_distance_km") or None, pickup_address=body.pickup_address,
                              destination_address=body.destination_address, pickup_lat=body.pickup_lat, pickup_lng=body.pickup_lng,
                              dest_lat=body.dest_lat, dest_lng=body.dest_lng, loading_help=payload.loading_help, night=payload.night,
                              full_day=payload.full_day))
    fare = e["estimated_fare_npr"]
    if payload.shown_fare_npr and abs(float(payload.shown_fare_npr) - fare) >= 1:
        raise HTTPException(status_code=409, detail=f"The estimated fare is now Rs. {fare:,.0f}. Please check it and send again.")
    body.estimated_distance_km = e["km"]
    body.client_offered_fare_npr = fare
    res = create_client_dispatch_order(body, user, db)
    o = db.query(DispatchOrder).filter(DispatchOrder.id == res["order_id"]).first()
    _open_up(db, o, fare)
    o.rate_options_json = json.dumps({"loading_help": payload.loading_help, "night": payload.night, "full_day": payload.full_day})
    if gp is not None:
        gp.dispatch_order_id = o.id
    give_code(db, o)
    db.commit()
    tell_matching(db, o)
    return {**res, "delivery_code": o.delivery_otp, "total_fare_npr": fare, "pricing_mode": OPEN, "free_now": e["free_now"],
            "message": f"Your request is out for about Rs. {fare:,.0f}. " + (
                f"{e['free_now']} matching vehicle(s) can see it now. " if e["free_now"] else "No matching vehicle is free this minute; it stays open until one is. ")
            + "We tell you when one accepts."}


def _my_waiting_order(db: Session, order_id: int, user: User) -> DispatchOrder:
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id, DispatchOrder.client_id == user.id).with_for_update().first()
    if not o:
        raise HTTPException(status_code=404, detail="Order not found.")
    if o.status != FreightStatus.REQUESTED:
        raise HTTPException(status_code=409, detail="A vehicle has already taken this job.")
    return o


@router.post("/api/freight/orders/{order_id}/open")
def open_to_all(order_id: int, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])), db: Session = Depends(get_db)):
    """A booking from before, that the picked vehicles did not take: show it to every matching vehicle."""
    o = _my_waiting_order(db, order_id, user)
    if o.offer_state == "WAITING":
        raise HTTPException(status_code=409, detail="This booking still waits for the vehicle you picked.")
    x = json.loads(o.rate_options_json or "{}")
    fare = estimate_fare(db, _cat(o.required_vehicle_category), float(o.total_distance_km or 1),
                         x.get("loading_help"), x.get("night"), x.get("full_day"))
    _open_up(db, o, fare)
    db.commit()
    tell_matching(db, o)
    return {"message": f"All matching vehicles can see it now, for about Rs. {fare:,.0f}.", "total_fare_npr": fare}


@router.post("/api/freight/orders/{order_id}/cancel-request")
def cancel_request(order_id: int, user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])), db: Session = Depends(get_db)):
    """Only while nobody has accepted."""
    from backend.models import GatePass
    o = _my_waiting_order(db, order_id, user)
    o.status = FreightStatus.CANCELLED
    o.offer_state, o.offered_vehicle_id, o.offer_expires_at, o.offer_queue_json = None, None, None, "[]"
    db.query(GatePass).filter(GatePass.dispatch_order_id == o.id, GatePass.status == "PENDING").update({"dispatch_order_id": None}, synchronize_session=False)
    db.commit()
    return {"message": "Request cancelled."}


# --------------------------------------------------------------------------- the 10-minute offer
def _owner_of_vehicle(db: Session, vid: Optional[int]) -> Optional[User]:
    v = db.query(Vehicle).filter(Vehicle.id == vid).first() if vid else None
    return v.fleet_partner if v else None


def _notify_offer(db: Session, o: DispatchOrder):
    try:
        from backend.services.notification_sla_service import create_client_notification
        owner = _owner_of_vehicle(db, o.offered_vehicle_id)
        if owner:
            create_client_notification(db, user_id=owner.id, event_type="FREIGHT_BOOKING_OFFER",
                                       title="New booking for your vehicle",
                                       message=f"FRT-2083-{o.id:04d}: Rs. {float(o.total_fare_npr or 0):,.0f}. Accept within {OFFER_MINUTES} minutes.")
            _push_to_drivers(db, o, owner)
            db.commit()
    except Exception:
        db.rollback()


def _push_to_drivers(db: Session, o: DispatchOrder, owner: User):
    """The driver of the picked vehicle is told too, not only the owner."""
    from backend.routers.fleet import _driver_vehicle_ids, _may_accept_booking
    from backend.services.push_service import queue_push
    for d in db.query(Driver).filter(Driver.fleet_partner_id == owner.id, Driver.is_active == True).all():  # noqa: E712
        if o.offered_vehicle_id in _driver_vehicle_ids(db, d):
            todo = f"Accept within {OFFER_MINUTES} minutes." if _may_accept_booking(d) else f"Your manager must accept within {OFFER_MINUTES} minutes."
            queue_push(db, "New booking for your vehicle", f"FRT-2083-{o.id:04d}: pick up at {o.pickup_address}. {todo}",
                       driver_ids=[d.id], data={"kind": "job", "id": o.id})


def move_to_next(db: Session, o: DispatchOrder, reason: str = "declined"):
    """The vehicle we asked said no (or did not answer): ask the next one, or let the client pick again."""
    queue = json.loads(o.offer_queue_json or "[]")
    busy = _busy_vehicle_ids(db)
    from backend.services.commission_limit import blocked_ids
    unpaid = blocked_ids(db, "FLEET") if queue else set()
    while queue:
        nxt = queue.pop(0)
        v = db.query(Vehicle).filter(Vehicle.id == nxt["vehicle_id"]).first()
        if v and v.is_verified and v.is_available and v.id not in busy and v.fleet_partner_id not in unpaid:
            o.offer_queue_json = json.dumps(queue)
            _set_offer(o, v.id, float(nxt["price_npr"]), _margin_pct(db))
            db.commit()
            _notify_offer(db, o)
            return
    o.offer_queue_json = "[]"
    o.offered_vehicle_id = None
    o.offer_expires_at = None
    o.offer_state = "NONE_ACCEPTED"
    db.commit()
    try:
        from backend.services.notification_sla_service import create_client_notification
        create_client_notification(db, user_id=o.client_id, event_type="FREIGHT_NO_TAKER",
                                   title="Please pick another vehicle",
                                   message=f"FRT-2083-{o.id:04d}: the vehicles you chose could not take it. Open the order to pick another.")
        db.commit()
    except Exception:
        db.rollback()


def advance_expired_offers(db: Session):
    now = datetime.utcnow()
    for o in (db.query(DispatchOrder).filter(DispatchOrder.pricing_mode == "RATE_CARD", DispatchOrder.offer_state == "WAITING",
                                             DispatchOrder.status == FreightStatus.REQUESTED,
                                             DispatchOrder.offer_expires_at < now).limit(50).all()):
        move_to_next(db, o, "no answer")


def offer_fields(o: DispatchOrder) -> dict:
    left = None
    if o.offer_state == "WAITING" and o.offer_expires_at:
        left = max(0, int((o.offer_expires_at - datetime.utcnow()).total_seconds()))
    return {"pricing_mode": o.pricing_mode, "offer_state": o.offer_state, "offered_vehicle_id": o.offered_vehicle_id,
            "offer_seconds_left": left, "can_counter_offer": False}


def is_offered_to(o: DispatchOrder, vehicle_ids) -> bool:
    return o.pricing_mode == "RATE_CARD" and o.offer_state == "WAITING" and o.offered_vehicle_id in set(vehicle_ids or [])


def mark_accepted(o: DispatchOrder):
    o.offer_state = "ACCEPTED"
    o.offer_expires_at = None
    o.offer_queue_json = "[]"
    o.vehicle_id = o.offered_vehicle_id or o.vehicle_id


class DeclineIn(BaseModel):
    reason: Optional[str] = None


@router.post("/api/freight/offers/{order_id}/decline")
def decline_offer(order_id: int, payload: DeclineIn = DeclineIn(), owner: Owner = Depends(require_rate_owner),
                  db: Session = Depends(get_db)):
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    mine = [v.id for v in _vehicles_of(db, owner)]
    if not o or not is_offered_to(o, mine):
        raise HTTPException(status_code=404, detail="This booking is not waiting for you.")
    move_to_next(db, o, "declined")
    return {"message": "Declined. The booking goes to the next vehicle."}


# --------------------------------------------------------------------------- admin Rate watch
def _usual(vals):
    return round(statistics.median(vals), 1) if vals else None


@router.get("/api/admin/rate-watch")
def rate_watch(user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    cards = db.query(FreightRateCard).all()
    vehicles = {v.id: v for v in db.query(Vehicle).all()}
    owners = {u.id: u for u in db.query(User).filter(User.role == UserRole.FLEET_PARTNER).all()}
    # Which fuel does a card price? (a size card covers the owner's vehicles of that size)
    rows = []
    for c in cards:
        if c.vehicle_id:
            fuels = {(vehicles[c.vehicle_id].fuel_type or "DIESEL") if c.vehicle_id in vehicles else "DIESEL"}
        else:
            fuels = {(v.fuel_type or "DIESEL") for v in vehicles.values()
                     if v.fleet_partner_id == c.owner_id and _cat(v.category) == c.vehicle_category} or {"DIESEL"}
        for f in fuels:
            rows.append((c, f.upper()))
    groups = {}
    for c, f in rows:
        groups.setdefault((c.vehicle_category, f), []).append(c)
    since = datetime.utcnow() - timedelta(days=90)
    paid = {}
    for o in (db.query(DispatchOrder).filter(DispatchOrder.pricing_mode.in_(["RATE_CARD", OPEN]), DispatchOrder.created_at >= since,
                                             DispatchOrder.status != FreightStatus.REQUESTED).all()):
        if o.total_distance_km and o.total_fare_npr:
            paid.setdefault(_cat(o.required_vehicle_category), []).append(float(o.total_fare_npr) / max(float(o.total_distance_km), 1.0))
    table, outliers = [], []
    for (cat, fuel), cs in sorted(groups.items(), key=lambda kv: (_size(kv[0][0]), kv[0][1])):
        pk = [float(c.per_km_npr) for c in cs]
        mf = [float(c.min_fare_npr) for c in cs]
        med = _usual(pk)
        table.append({"vehicle_category": cat, "label": SIZE_LABEL.get(cat, cat), "fuel_type": fuel, "cards": len(cs),
                      "per_km": {"lowest": min(pk), "usual": med, "highest": max(pk)},
                      "min_fare": {"lowest": min(mf), "usual": _usual(mf), "highest": max(mf)},
                      "paid_per_km_usual": _usual(paid.get(cat, []))})
        for c in cs:
            if med and (c.per_km_npr > med * 1.8 or c.per_km_npr < med * 0.5) and len(cs) >= 3:
                o = owners.get(c.owner_id)
                outliers.append({"owner_name": (o.company_name or o.full_name) if o else "?", "label": SIZE_LABEL.get(cat, cat),
                                 "fuel_type": fuel, "per_km_npr": c.per_km_npr, "usual_per_km": med,
                                 "how": "much higher than usual" if c.per_km_npr > med else "much lower than usual"})
    ev_vs = []
    for cat in SIZES:
        ev = [float(c.per_km_npr) for (k, f), cs in groups.items() if k == cat and f == "EV" for c in cs]
        fuel = [float(c.per_km_npr) for (k, f), cs in groups.items() if k == cat and f != "EV" for c in cs]
        if ev and fuel:
            ev_vs.append({"label": SIZE_LABEL[cat], "ev_usual": _usual(ev), "fuel_usual": _usual(fuel)})
    trend = {}
    for h in db.query(FreightRateChange).order_by(FreightRateChange.changed_at).all():
        try:
            trend.setdefault(h.changed_at.strftime("%Y-%m"), []).append(float(json.loads(h.new_json)["per_km_npr"]))
        except Exception:
            pass
    recent = db.query(FreightRateChange).order_by(FreightRateChange.id.desc()).limit(25).all()
    return {
        "table": table, "outliers": outliers, "ev_vs_fuel": ev_vs,
        "trend": [{"month": m, "usual_per_km": _usual(v), "changes": len(v)} for m, v in sorted(trend.items())],
        "recent_changes": [{"owner_name": (owners[h.owner_id].company_name or owners[h.owner_id].full_name) if h.owner_id in owners else "?",
                            "label": SIZE_LABEL.get(h.vehicle_category, h.vehicle_category), "vehicle_id": h.vehicle_id,
                            "old": json.loads(h.old_json) if h.old_json else None, "new": json.loads(h.new_json),
                            "changed_at": h.changed_at.strftime("%Y-%m-%d %H:%M")} for h in recent],
        "vehicles_without_price": sum(1 for v in vehicles.values() if v.is_verified and not card_for(db, v)),
        "note": "KTM-WDC does not set or block prices. Outliers are shown only for a closer look.",
    }
