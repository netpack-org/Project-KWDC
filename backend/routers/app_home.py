"""
Data for the phone apps' "game-changer" screens. Each call gathers what one screen needs in one go.

Client (KTM-WDC app):
  GET /api/app/today                       Today feed: live moves, rent due, warnings, space usage
  GET /api/app/track?kind=&id=             One live move (freight order, in-charge inbound request, gate pass)
  GET /api/app/space-map?warehouse_id=     The warehouse seen from above: the client's bays coloured by age
Owner (KTM-WDC app):
  GET /api/app/owner-today                 First page: money this month, how full each space is, leases ending, repairs
Driver (Ops app):
  GET /api/app/driver/scores               Delivery streak, trips, earnings today / this month, badges
In-charge (Ops app):
  GET /api/app/scan-lookup?code=           What a scanned code is (gate pass, stock sticker, truck plate)
Both apps:
  POST /api/app/push-token                 This phone wants push notifications (signed-in user)
  POST /api/app/driver/push-token          The same for a driver (phone + PIN sign-in)
Client:
  POST /api/app/freight/{id}/rate          Stars (1-5) for a delivered trip; the driver sees the average
"""
import json
import re
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, require_user
from backend.database import get_db
from backend.models import (
    BookingStatus, DispatchOrder, Driver, GatePass, InboundAssistRequest, InventoryUnit, LeaseBill, OwnerPayout, RepairRequest, StockItem,
    User, UserRole, Warehouse, WarehouseBay, WarehouseRequest, EquipmentOperator, GuardPersonnel,
)
from backend.routers.equipment import require_equipment_operator
from backend.routers.fleet import require_driver
from backend.routers.guard import require_guard
from backend.routers.incharge import incharge_site_ids

router = APIRouter(prefix="/api/app", tags=["Phone app screens"])

CLIENT = [UserRole.COMMERCIAL_CLIENT]
INCHARGE = [UserRole.WAREHOUSE_INCHARGE]
NPT = timedelta(hours=5, minutes=45)          # Nepal time, for "today"
LIVE_LEASE = (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED)
IN_STORE = ("IN_STORAGE", "VERIFIED_IN_STORAGE")


def _v(x):
    return x.value if hasattr(x, "value") else (str(x) if x is not None else "")


def _d(dt) -> str:
    return dt.strftime("%Y-%m-%d") if dt else ""


def _t(dt) -> str:
    """Nepal clock time, e.g. 2:30 PM."""
    if not dt:
        return ""
    return (dt + NPT).strftime("%I:%M %p").lstrip("0")


def _today_npt():
    return (datetime.utcnow() + NPT).date()


def _days_left(dt) -> Optional[int]:
    if not dt:
        return None
    return ((dt + NPT).date() - _today_npt()).days


def _bay_key(v) -> str:
    return " ".join((v or "").upper().split())


# ---------------------------------------------------------------------------------------------
# Live moves: one shape for freight orders, in-charge inbound requests and gate passes
# ---------------------------------------------------------------------------------------------
FREIGHT_STEPS = ["Booked", "Truck assigned", "Going to pickup", "On the road", "Delivered"]
FREIGHT_STEP_NO = {"REQUESTED": 1, "ASSIGNED": 2, "PICKUP_IN_PROGRESS": 3, "IN_TRANSIT": 4, "DELIVERED": 6}
PASS_STEPS = ["Gate pass made", "Truck on the way", "At the gate", "Checked by in-charge", "Done"]
ASSIST_STEPS = ["You asked the in-charge", "In-charge accepted", "Gate pass issued", "Checked at the gate", "Stored"]


def _freight_item(o: DispatchOrder) -> dict:
    st = _v(o.status)
    stops = sorted(o.stops or [], key=lambda s: s.stop_sequence or 0)
    dest = stops[-1].destination_address if stops else ""
    drv = o.driver
    step = FREIGHT_STEP_NO.get(st, 1)
    times = {1: _t(o.created_at), 6: _t(o.delivered_at)}
    steps = [{"label": lab, "time": times.get(i + 1, ""), "detail": ""} for i, lab in enumerate(FREIGHT_STEPS)]
    steps[0]["detail"] = f"From {o.pickup_address}"
    if drv:
        steps[1]["detail"] = f"{drv.full_name}" + (f" · {o.vehicle.license_plate}" if o.vehicle else "")
    steps[4]["detail"] = f"To {dest}" if dest else ""
    if o.delivered_at:
        steps[4]["time"] = _t(o.delivered_at)
    headline = {
        "REQUESTED": "Looking for a truck", "ASSIGNED": "Truck assigned", "PICKUP_IN_PROGRESS": "Truck going to pickup",
        "IN_TRANSIT": "Your goods are on the road", "DELIVERED": "Delivered", "CANCELLED": "Cancelled",
    }.get(st, st.replace("_", " ").title())
    return {
        "kind": "freight", "id": o.id, "ref": f"FRT-2083-{o.id:04d}", "status": st,
        "headline": headline, "title": o.cargo_description or "Freight",
        "sub": f"{o.pickup_address} → {dest}" if dest else o.pickup_address,
        "step": step, "steps_total": len(FREIGHT_STEPS), "steps": steps,
        "driver_name": drv.full_name if drv else None, "driver_phone": drv.phone_number if drv else None,
        "vehicle_plate": o.vehicle.license_plate if o.vehicle else None,
        "live": {"lat": o.live_lat, "lng": o.live_lng, "seen": _t(o.last_telemetry_at)} if o.live_lat else None,
        "pickup": {"lat": o.pickup_lat, "lng": o.pickup_lng, "address": o.pickup_address},
        "drop": {"lat": stops[-1].dest_lat, "lng": stops[-1].dest_lng, "address": dest} if stops else None,
        "done": st in ("DELIVERED", "CANCELLED"),
        "rating": o.client_rating, "rating_note": o.client_rating_note,
        "can_rate": st == "DELIVERED" and not o.client_rating and bool(o.driver_id),
    }


def _pass_item(gp: GatePass, wh_title: str) -> dict:
    st = (gp.status or "PENDING").upper()
    step = 6 if st == "COMPLETED" else 2
    steps = [{"label": lab, "time": "", "detail": ""} for lab in PASS_STEPS]
    steps[0]["time"] = _t(gp.created_at)
    steps[1]["detail"] = f"{gp.vehicle_plate} · {gp.driver_name}"
    if gp.verified_at:
        steps[3]["time"] = _t(gp.verified_at)
    coming = (gp.pass_type or "").upper() == "INWARD"
    return {
        "kind": "pass", "id": gp.id, "ref": f"GP-2083-{gp.id:04d}", "status": st,
        "headline": ("Done" if st == "COMPLETED" else ("Goods coming in" if coming else "Goods going out")),
        "title": f"{gp.scanned_units_count or ''} {(_v(gp.unit_type) or 'units').lower()}s · {wh_title}".strip(" ·"),
        "sub": f"Truck {gp.vehicle_plate} · {gp.driver_name}",
        "step": step, "steps_total": len(PASS_STEPS), "steps": steps,
        "driver_name": gp.driver_name, "driver_phone": gp.driver_phone, "vehicle_plate": gp.vehicle_plate,
        "live": None, "done": st in ("COMPLETED", "REJECTED", "CANCELLED", "EXPIRED"),
    }


def _assist_item(db: Session, r: InboundAssistRequest, wh_title: str) -> dict:
    gp = db.query(GatePass).filter(GatePass.id == r.gate_pass_id).first() if r.gate_pass_id else None
    step = {"REQUESTED": 1, "ACCEPTED": 2, "PASS_ISSUED": 3}.get(r.status, 1)
    if gp and (gp.status or "").upper() == "COMPLETED":
        step = 6
    steps = [{"label": lab, "time": "", "detail": ""} for lab in ASSIST_STEPS]
    steps[0]["time"] = _t(r.created_at)
    steps[0]["detail"] = f"{r.quantity} {(r.unit_type or '').lower()}s · expected {r.expected_date or 'soon'}"
    if gp:
        steps[2]["detail"] = f"GP-2083-{gp.id:04d} · {gp.vehicle_plate}"
        if gp.verified_at:
            steps[3]["time"] = _t(gp.verified_at)
    return {
        "kind": "assist", "id": r.id, "ref": f"INB-{r.id:04d}", "status": r.status,
        "headline": {"REQUESTED": "Waiting for the in-charge", "ACCEPTED": "In-charge is arranging it",
                     "PASS_ISSUED": "Gate pass ready", "REJECTED": "Returned to you", "CANCELLED": "Cancelled"}.get(r.status, r.status),
        "title": r.goods_description, "sub": wh_title,
        "step": step, "steps_total": len(ASSIST_STEPS), "steps": steps,
        "driver_name": r.driver_name, "driver_phone": r.driver_phone or r.supplier_phone, "vehicle_plate": r.vehicle_plate,
        "live": None, "done": step == 6 or r.status in ("REJECTED", "CANCELLED"),
        "note": r.incharge_note,
    }


def _wh_titles(db: Session, ids) -> dict:
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    return {w.id: w.title for w in db.query(Warehouse).filter(Warehouse.id.in_(ids)).all()}


@router.get("/today")
def client_today(current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    uid = current_user.id

    # Live moves: open freight, open in-charge requests, gate passes from the last 3 days.
    orders = (db.query(DispatchOrder).filter(DispatchOrder.client_id == uid)
              .order_by(DispatchOrder.id.desc()).limit(40).all())
    assists = (db.query(InboundAssistRequest).filter(InboundAssistRequest.client_id == uid)
               .order_by(InboundAssistRequest.id.desc()).limit(20).all())
    passes = (db.query(GatePass).filter(GatePass.client_id == uid, GatePass.created_at >= now - timedelta(days=3))
              .order_by(GatePass.id.desc()).limit(20).all())
    titles = _wh_titles(db, [a.warehouse_id for a in assists] + [p.warehouse_id for p in passes])
    assist_pass_ids = {a.gate_pass_id for a in assists if a.gate_pass_id}

    live = []
    for o in orders:
        if _v(o.status) not in ("DELIVERED", "CANCELLED") or (o.delivered_at and o.delivered_at >= now - timedelta(hours=6)):
            live.append(_freight_item(o))
    for a in assists:
        item = _assist_item(db, a, titles.get(a.warehouse_id, ""))
        if not item["done"] or (a.updated_at and a.updated_at >= now - timedelta(hours=6)):
            live.append(item)
    for p in passes:
        if p.id in assist_pass_ids:
            continue
        item = _pass_item(p, titles.get(p.warehouse_id, ""))
        if not item["done"] or (p.verified_at and p.verified_at >= now - timedelta(hours=6)):
            live.append(item)
    live.sort(key=lambda x: (x["done"], -x["step"] if x["step"] < 6 else 0))

    # Rent: the earliest unpaid bill.
    bill = (db.query(LeaseBill).filter(LeaseBill.client_id == uid, LeaseBill.status == "DUE")
            .order_by(LeaseBill.due_date.asc()).first())
    rent = None
    if bill:
        bk = db.query(WarehouseRequest).filter(WarehouseRequest.id == bill.booking_id).first()
        wh = db.query(Warehouse).filter(Warehouse.id == bk.warehouse_id).first() if bk else None
        left = _days_left(bill.due_date)
        period_days = max(1, ((bill.period_end or bill.due_date) - (bill.period_start or bill.due_date)).days or 30)
        rent = {
            "bill_id": bill.id, "bill_number": bill.bill_number, "amount_npr": bill.amount_npr,
            "due_date": _d(bill.due_date), "days_left": left, "overdue": left is not None and left < 0,
            "warehouse_title": wh.title if wh else "", "period_days": period_days,
            "pay_online": f"/api/payments/bill/{bill.id}/initiate",
        }

    # Leases: space use, lease end, insurance.
    from backend.services.insurance_cover import cover_status
    leases = (db.query(WarehouseRequest).filter(WarehouseRequest.client_id == uid, WarehouseRequest.status.in_(LIVE_LEASE))
              .order_by(WarehouseRequest.id.desc()).all())
    spaces, warnings, seen_wh = [], [], set()
    for bk in leases:
        wh = db.query(Warehouse).filter(Warehouse.id == bk.warehouse_id).first()
        if not wh:
            continue
        items = db.query(StockItem).filter(StockItem.client_id == uid, StockItem.warehouse_id == wh.id).all()
        units = sum(int(s.total_quantity or 0) + int(s.reserved_quantity or 0) for s in items)
        left = _days_left(bk.lease_end_date)
        spaces.append({
            "booking_id": bk.id, "warehouse_id": wh.id, "title": wh.title, "sqft": bk.allocated_billed_sqft, "space_text": bk.space_text,
            "units_stored": units, "lines": len(items), "lease_end_date": _d(bk.lease_end_date), "days_left": left,
            "status": _v(bk.status), "gate_frozen": bool(bk.is_gate_frozen),
            "incharge_name": None,
        })
        if bk.is_gate_frozen:
            warnings.append({"kind": "GATE_FROZEN", "tone": "warn", "booking_id": bk.id, "warehouse_id": wh.id,
                             "title": "Gate frozen: rent overdue",
                             "text": f"Goods cannot leave {wh.title} until the overdue rent is paid."})
        if left is not None and 0 <= left <= 30 and _v(bk.status) == "ACTIVE_LEASED":
            warnings.append({"kind": "LEASE_ENDING", "tone": "info", "booking_id": bk.id, "warehouse_id": wh.id,
                             "title": f"Lease ends in {left} day{'s' if left != 1 else ''}",
                             "text": f"{wh.title} · {bk.space_text} · until {_d(bk.lease_end_date)}"})
        if wh.id not in seen_wh:
            seen_wh.add(wh.id)
            cs = cover_status(db, uid, wh.id)
            if cs.get("needs_first_insurance_request"):
                warnings.append({"kind": "INSURANCE", "tone": "warn", "booking_id": bk.id, "warehouse_id": wh.id,
                                 "title": "Insurance needed first",
                                 "text": f"Send a stock insurance request before your first goods come into {wh.title}. You can pay later."})
            elif cs.get("warning") and units > 0:
                warnings.append({"kind": "INSURANCE", "tone": "warn", "booking_id": bk.id, "warehouse_id": wh.id,
                                 "title": "Insurance heads-up", "text": cs["warning"],
                                 "stored_value_npr": cs.get("stored_value_npr"), "covered_value_npr": cs.get("covered_value_npr")})

    if current_user.kyc_status and _v(current_user.kyc_status) != "VERIFIED":
        warnings.append({"kind": "KYC", "tone": "info", "title": "Finish your KYC",
                         "text": "KTM-WDC can approve your bookings once your papers are checked."})

    return {
        "name": current_user.company_name or current_user.full_name,
        "date": _today_npt().strftime("%a, %d %b %Y"),
        "live": live[:10], "rent": rent, "warnings": warnings, "spaces": spaces,
        "needs_count": len(warnings) + (1 if rent else 0),
    }


@router.get("/track")
def client_track(kind: str, id: int, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    k = (kind or "").lower()
    if k == "freight":
        o = db.query(DispatchOrder).filter(DispatchOrder.id == id, DispatchOrder.client_id == current_user.id).first()
        if not o:
            raise HTTPException(status_code=404, detail="Freight order not found.")
        return _freight_item(o)
    if k == "assist":
        r = db.query(InboundAssistRequest).filter(InboundAssistRequest.id == id, InboundAssistRequest.client_id == current_user.id).first()
        if not r:
            raise HTTPException(status_code=404, detail="Request not found.")
        return _assist_item(db, r, _wh_titles(db, [r.warehouse_id]).get(r.warehouse_id, ""))
    if k == "pass":
        gp = db.query(GatePass).filter(GatePass.id == id, GatePass.client_id == current_user.id).first()
        if not gp:
            raise HTTPException(status_code=404, detail="Gate pass not found.")
        return _pass_item(gp, _wh_titles(db, [gp.warehouse_id]).get(gp.warehouse_id, ""))
    raise HTTPException(status_code=400, detail="kind must be freight, assist or pass.")


# ---------------------------------------------------------------------------------------------
# Space map (client)
# ---------------------------------------------------------------------------------------------
def _age_band(days: int) -> str:
    if days < 30:
        return "NEW"
    if days <= 90:
        return "MID"
    return "OLD"


@router.get("/space-map")
def client_space_map(warehouse_id: int, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    lease = (db.query(WarehouseRequest).filter(WarehouseRequest.client_id == current_user.id,
                                               WarehouseRequest.warehouse_id == warehouse_id,
                                               WarehouseRequest.status.in_(LIVE_LEASE)).first())
    if not lease:
        raise HTTPException(status_code=403, detail="You can only see the map of a warehouse you lease.")
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    now = datetime.utcnow()
    bays = {}
    for b in (db.query(WarehouseBay).filter(WarehouseBay.warehouse_id == warehouse_id).all() if wh and wh.uses_bays else []):
        bays[_bay_key(b.code)] = {"code": b.code, "label": b.label, "capacity_units": b.capacity_units,
                                  "mine": [], "other_units": 0}
    whole_space = []
    from backend.services import layout
    laid_out = bool(wh and wh.uses_bays) and layout.has_layout(db, warehouse_id)
    if laid_out:    # numbered places: a client sees the bays that hold their own goods
        bays, place_bay = {}, layout.bay_of(db, warehouse_id)
        items = {s.id: s for s in db.query(StockItem).filter(StockItem.warehouse_id == warehouse_id, StockItem.client_id == current_user.id).all()}
        for loc, lines in layout.goods_by_location(db, warehouse_id).items():
            code = place_bay.get(loc, loc)
            for g in lines:
                s = items.get(g["item_id"])
                if not s:
                    continue
                b = bays.setdefault(code, {"code": code if code != layout.key(layout.NOT_PLACED) else layout.NOT_PLACED, "label": None,
                                           "capacity_units": None, "mine": [], "other_units": 0})
                b["mine"].append({"item_name": s.item_name, "sku_code": s.sku_code, "quantity": g["units"], "unit_type": _v(s.unit_type),
                                  "age_days": max(0, (now - (s.inward_date or now)).days), "inward_date": _d(s.inward_date)})
    for s in ([] if laid_out else db.query(StockItem).filter(StockItem.warehouse_id == warehouse_id).all()):
        qty = int(s.total_quantity or 0) + int(s.reserved_quantity or 0)
        if qty <= 0:
            continue
        age = max(0, (now - (s.inward_date or now)).days)
        line = {"item_name": s.item_name, "sku_code": s.sku_code, "quantity": qty,
                "unit_type": _v(s.unit_type), "age_days": age, "inward_date": _d(s.inward_date)}
        if not s.in_bays:
            if s.client_id == current_user.id:
                whole_space.append(line)
            continue
        key = _bay_key(s.bay_code or s.bay_rack_location)
        if not key:
            continue
        b = bays.setdefault(key, {"code": s.bay_code or s.bay_rack_location, "label": None, "capacity_units": None,
                                  "mine": [], "other_units": 0})
        if s.client_id == current_user.id:
            b["mine"].append(line)
        else:
            b["other_units"] += qty
    out = []
    for b in bays.values():
        mine = b["mine"]
        if mine:
            oldest = max(x["age_days"] for x in mine)
            state, band = "MINE", _age_band(oldest)
        elif b["other_units"]:
            oldest, state, band = None, "OTHER", None
        else:
            oldest, state, band = None, "FREE", None
        out.append({"code": b["code"], "label": b["label"], "state": state, "age_band": band, "oldest_days": oldest,
                    "units": sum(x["quantity"] for x in mine), "items": sorted(mine, key=lambda x: -x["age_days"])})
    out.sort(key=lambda b: _bay_key(b["code"]))
    mine_units = sum(b["units"] for b in out) + sum(x["quantity"] for x in whole_space)
    return {
        "warehouse_id": warehouse_id, "title": wh.title if wh else "", "sqft": lease.allocated_billed_sqft, "space_text": lease.space_text,
        "bays": out, "whole_space": whole_space, "units": mine_units,
        "summary": {"mine": sum(1 for b in out if b["state"] == "MINE"), "free": sum(1 for b in out if b["state"] == "FREE"),
                    "old": sum(1 for b in out if b["age_band"] == "OLD")},
        "has_bays": bool(out), "uses_bays": bool(wh and wh.uses_bays),
    }


# ---------------------------------------------------------------------------------------------
# Driver scores (Ops app)
# ---------------------------------------------------------------------------------------------
BADGES = [(1, "First delivery"), (10, "10 deliveries"), (50, "50 deliveries"), (100, "100 deliveries"), (250, "Road legend · 250")]


@router.get("/driver/scores")
def driver_scores(current_driver: Driver = Depends(require_driver), db: Session = Depends(get_db)):
    orders = (db.query(DispatchOrder).filter(DispatchOrder.driver_id == current_driver.id)
              .order_by(DispatchOrder.id.desc()).limit(1000).all())
    delivered = [o for o in orders if _v(o.status) == "DELIVERED" and o.delivered_at]
    today = _today_npt()
    days = {((o.delivered_at + NPT).date()) for o in delivered}

    # Streak: days in a row with at least one delivery, counting back from today (or yesterday if none yet today).
    streak, d = 0, today if today in days else today - timedelta(days=1)
    while d in days:
        streak += 1
        d -= timedelta(days=1)

    def fare(o):
        return float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0)

    month = [o for o in delivered if (o.delivered_at + NPT).date().replace(day=1) == today.replace(day=1)]
    today_list = [o for o in delivered if (o.delivered_at + NPT).date() == today]
    total = len(delivered)
    badges = [{"at": n, "label": lab, "earned": total >= n} for n, lab in BADGES]
    nxt = next((b for b in badges if not b["earned"]), None)
    cancelled = sum(1 for o in orders if _v(o.status) == "CANCELLED")
    rated = [o for o in delivered if o.client_rating]
    notes = [{"stars": o.client_rating, "note": o.client_rating_note, "date": _d(o.rated_at)}
             for o in sorted(rated, key=lambda o: o.rated_at or o.delivered_at, reverse=True) if o.client_rating_note][:5]
    return {
        "rating_avg": round(sum(o.client_rating for o in rated) / len(rated), 1) if rated else None,
        "ratings_count": len(rated), "recent_comments": notes,
        "streak_days": streak, "delivered_today": len(today_list), "earned_today_npr": round(sum(fare(o) for o in today_list), 2),
        "trips_month": len(month), "earned_month_npr": round(sum(fare(o) for o in month), 2),
        "trips_total": total, "completion_percent": round(100.0 * total / max(1, total + cancelled)),
        "badges": badges, "next_badge": nxt, "to_next_badge": (nxt["at"] - total) if nxt else 0,
    }


# ---------------------------------------------------------------------------------------------
# Universal scan (in-charge)
# ---------------------------------------------------------------------------------------------
def _clean_code(raw: str) -> str:
    s = (raw or "").strip()
    if "/scan/stock/" in s:
        s = s.split("/scan/stock/")[-1].split("?")[0].strip()
    return s


def _plate_key(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


@router.get("/scan-lookup")
def scan_lookup(code: str, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    """Tells the in-charge what a scanned or typed code is, before anything is changed."""
    return lookup_code(db, incharge_site_ids(db, current_user), code)


def _unit_cover_safe(db: Session, item) -> Optional[dict]:
    try:
        from backend.services.insurance_cover import unit_cover
        return unit_cover(db, item)
    except Exception:
        return None


def lookup_code(db: Session, sites: list, code: str) -> dict:
    """What a scanned code is at these warehouses: GATE_PASS, STOCK_UNIT or TRUCK (404 when unknown)."""
    raw = (code or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Nothing scanned.")

    m = re.search(r"GP-2083-(\d+)", raw, re.I)
    if m:
        gp = db.query(GatePass).filter(GatePass.id == int(m.group(1))).first()
        if not gp or gp.warehouse_id not in sites:
            raise HTTPException(status_code=404, detail=f"{m.group(0).upper()} is not a gate pass for your warehouses.")
        return {"kind": "GATE_PASS", **_pass_brief(db, gp)}

    c = _clean_code(raw)
    unit = db.query(InventoryUnit).filter(
        (InventoryUnit.qr_code_hash == c) | (InventoryUnit.qr_code_hash == c.upper())
        | (InventoryUnit.serial_or_container_no == c) | (InventoryUnit.serial_or_container_no == c.upper())).first()
    if unit and unit.stock_item:
        s = unit.stock_item
        if s.warehouse_id not in sites:
            raise HTTPException(status_code=404, detail="This sticker belongs to another warehouse.")
        owner = db.query(User).filter(User.id == s.client_id).first()
        return {
            "kind": "STOCK_UNIT", "code": unit.qr_code_hash, "serial": unit.serial_or_container_no,
            "item_name": s.item_name, "sku_code": s.sku_code, "client_name": (owner.company_name or owner.full_name) if owner else "",
            "bay": unit.place, "uses_bays": s.in_bays, "status": unit.status, "warehouse_id": s.warehouse_id,
            "is_pallet": bool(unit.is_group), "box_index": unit.box_index, "stock_item_id": s.id,
            "is_lot": (getattr(s, "qr_mode", None) or "BOX") == "LOT", "lot_quantity": int(unit.quantity or 1),
            "insurance": _unit_cover_safe(db, s),
            "already_checked": unit.status in ("IN_STORAGE", "VERIFIED_IN_STORAGE"),
            "action": ({"label": "Slide: check this box in", "kind": "verify_unit"} if unit.status == "EXPECTED"
                       else {"label": "Slide: sticker checked", "kind": "verify_unit"} if unit.status == "IN_STORAGE" else None),
        }

    pk = _plate_key(raw)
    if len(pk) >= 4:
        open_passes = (db.query(GatePass).filter(GatePass.warehouse_id.in_(sites or [-1]), GatePass.status == "PENDING")
                       .order_by(GatePass.id.desc()).limit(300).all())
        hit = next((g for g in open_passes if _plate_key(g.vehicle_plate) == pk), None)
        if hit:
            return {"kind": "GATE_PASS", "matched_by": "plate", **_pass_brief(db, hit)}
        return {"kind": "TRUCK", "vehicle_plate": raw.upper(), "message": "No open gate pass for this truck. Make a walk-in pass if it should enter.",
                "action": {"label": "Make a walk-in pass", "kind": "walk_in"}}
    raise HTTPException(status_code=404, detail="Unknown code. It is not a KTM-WDC gate pass, sticker or truck number.")


def _pass_brief(db: Session, gp: GatePass) -> dict:
    owner = db.query(User).filter(User.id == gp.client_id).first()
    wh = db.query(Warehouse).filter(Warehouse.id == gp.warehouse_id).first()
    item = db.query(StockItem).filter(StockItem.id == gp.stock_item_id).first() if gp.stock_item_id else None
    st = (gp.status or "PENDING").upper()
    inward = (gp.pass_type or "").upper() == "INWARD"
    return {
        "id": gp.id, "pass_token": f"GP-2083-{gp.id:04d}", "pass_type": gp.pass_type, "status": st,
        "vehicle_plate": gp.vehicle_plate, "driver_name": gp.driver_name, "driver_phone": gp.driver_phone,
        "client_name": (owner.company_name or owner.full_name) if owner else "", "client_phone": owner.phone_number if owner else None,
        "warehouse_title": wh.title if wh else "", "warehouse_id": gp.warehouse_id,
        "goods": (item.item_name if item else (gp.remarks or "")), "quantity": gp.scanned_units_count,
        "unit_type": _v(gp.unit_type),
        "arrived_at": gp.arrived_at.strftime("%Y-%m-%d %H:%M") if getattr(gp, "arrived_at", None) else None,
        "action": (None if st != "PENDING" else {"label": "Check the goods in", "kind": "check_in"} if (inward and gp.arrived_at)
                   else {"label": "Slide to let truck in" if inward else "Slide to let truck out", "kind": "approve_pass"}),
    }


# ---------------------------------------------------------------------------------------------
# Push tokens and delivery ratings
# ---------------------------------------------------------------------------------------------
class PushTokenIn(BaseModel):
    token: str = Field(..., min_length=10, max_length=255)
    app: Optional[str] = Field(None, max_length=20)
    platform: Optional[str] = Field(None, max_length=20)


def _save_phone(db: Session, payload: PushTokenIn, **who) -> dict:
    from backend.services.push_service import save_token
    try:
        save_token(db, payload.token, app=payload.app, platform=payload.platform, **who)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": "This phone will get notifications."}


@router.post("/push-token")
def save_push_token(payload: PushTokenIn, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    return _save_phone(db, payload, user_id=current_user.id)


@router.post("/driver/push-token")
def save_driver_push_token(payload: PushTokenIn, current_driver: Driver = Depends(require_driver), db: Session = Depends(get_db)):
    return _save_phone(db, payload, driver_id=current_driver.id)


@router.post("/guard/push-token")
def save_guard_push_token(payload: PushTokenIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    return _save_phone(db, payload, guard_id=g.id)


@router.post("/operator/push-token")
def save_operator_push_token(payload: PushTokenIn, op: EquipmentOperator = Depends(require_equipment_operator), db: Session = Depends(get_db)):
    return _save_phone(db, payload, operator_id=op.id)


@router.post("/push-token/forget")
def forget_push_token(payload: PushTokenIn, db: Session = Depends(get_db)):
    """Signing out on a phone. No sign-in is needed (it may have just ended): only that phone knows its own token."""
    from backend.services.push_service import forget_token
    forget_token(db, payload.token)
    return {"message": "This phone gets no more notifications."}


class RateIn(BaseModel):
    stars: int = Field(..., ge=1, le=5)
    note: Optional[str] = Field(None, max_length=300)


@router.post("/freight/{order_id}/rate")
def rate_delivery(order_id: int, payload: RateIn, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id, DispatchOrder.client_id == current_user.id).first()
    if not o:
        raise HTTPException(status_code=404, detail="Freight order not found.")
    if _v(o.status) != "DELIVERED":
        raise HTTPException(status_code=400, detail="You can rate a trip after it is delivered.")
    if o.client_rating:
        raise HTTPException(status_code=400, detail="You already rated this trip.")
    o.client_rating = payload.stars
    o.client_rating_note = (payload.note or "").strip() or None
    o.rated_at = datetime.utcnow()
    if o.driver_id:
        from backend.services.push_service import queue_push
        queue_push(db, f"You got {payload.stars} star{'s' if payload.stars != 1 else ''}",
                   (o.client_rating_note or f"For trip FRT-2083-{o.id:04d}. Keep it up!"), driver_ids=[o.driver_id],
                   data={"kind": "rating", "id": o.id})
    db.commit()
    return {"message": "Thank you! Your rating was sent to the driver.", "rating": o.client_rating}


# ---------------------------------------------------------------------------------------------
# Warehouse owner: first page
# ---------------------------------------------------------------------------------------------
@router.get("/owner-today")
def owner_today(current_user: User = Depends(require_roles([UserRole.PROPERTY_OWNER])), db: Session = Depends(get_db)):
    """What a warehouse owner wants to know first. Client names are never shown to owners."""
    from backend.routers.warehouses import get_my_listings
    spaces = get_my_listings(current_user=current_user, db=db)
    ids = [w["id"] for w in spaces] or [-1]
    titles = {w["id"]: w["title"] for w in spaces}

    today = _today_npt()
    month_start = datetime(today.year, today.month, 1) - NPT
    pays = db.query(OwnerPayout).filter(OwnerPayout.owner_id == current_user.id).all()
    paid = [p for p in pays if p.status == "PAID"]

    def total(rows, field="amount_npr"):
        return round(sum(float(getattr(r, field) or 0) for r in rows), 2)

    ending = []
    for b in (db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id.in_(ids), WarehouseRequest.status == BookingStatus.ACTIVE_LEASED,
                                                WarehouseRequest.lease_end_date.isnot(None)).order_by(WarehouseRequest.lease_end_date).all()):
        left = _days_left(b.lease_end_date)
        if left <= 30:
            ending.append({"lease_ref": f"KWDC-LEASE-{b.id:04d}", "warehouse_title": titles[b.warehouse_id], "space_text": b.space_text,
                           "ends": _d(b.lease_end_date + NPT), "days_left": left})
    repairs = (db.query(RepairRequest).filter(RepairRequest.warehouse_id.in_(ids), RepairRequest.status.in_(["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"]))
               .order_by(RepairRequest.id.desc()).all())
    return {
        "kyc_status": _v(current_user.kyc_status),
        "month": today.strftime("%B %Y"),
        "money": {"paid_this_month_npr": total([p for p in paid if p.paid_at and p.paid_at >= month_start]),
                  "waiting_npr": total([p for p in pays if p.status == "DUE"]),
                  "rent_total_npr": total(pays, "gross_base_rent"), "fee_total_npr": total(pays, "platform_fee"),
                  "rent_tax_npr": round(total(pays, "gross_base_rent") * 0.10, 2), "paid_total_npr": total(paid)},
        "spaces": [{k: w[k] for k in ("id", "title", "municipality", "district", "is_approved", "is_on_maintenance_hold", "occupancy_percent", "occupied_sqft",
                                      "total_sqft", "places", "cover_photo_url", "assigned_incharge_name", "assigned_incharge_phone")} for w in spaces],
        "leases_ending": ending,
        "repairs": [{"id": r.id, "title": r.title, "warehouse_title": titles[r.warehouse_id], "urgent": r.urgency == "URGENT", "status": r.status}
                    for r in sorted(repairs, key=lambda r: r.urgency != "URGENT")],
    }
