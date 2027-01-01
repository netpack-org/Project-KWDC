"""
Warehouse in-charge tools for the KTM-WDC Ops app (round 3).

1  Offline gate mode          POST /api/incharge/offline-sync
2  Short / damaged on arrival POST /api/incharge/gate-passes/{id}/discrepancy, GET /discrepancies, POST /discrepancies/{id}/acknowledge
3  Today's arrivals           GET  /api/incharge/arrivals-today
4  Call buttons               (driver_phone / client_phone on GET /api/incharge/gate-passes)
5  Stock count by scanning    POST /api/incharge/stock-count, GET /stock-count
6  Pick list                  GET  /api/incharge/gate-passes/{id}/pick-list
7  Bay map                    GET  /api/incharge/warehouses/{id}/bay-map, POST/DELETE bays
8  Temperature log            POST/GET /api/incharge/temperature
9  SOS                        POST /api/incharge/sos
10 Visitor log                POST/GET /api/incharge/visitors, POST /visitors/{id}/out
11 Daily checklist            GET /checklist/template, POST/GET /checklist
12 Shift check-in / out       POST /shift/check-in, /shift/check-out, GET /shift/current, GET /shifts
13 Handover notes             POST/GET /handovers, POST /handovers/{id}/read
14 Repair requests            POST/GET /repairs, PUT /repairs/{id}
   Owner / admin view         GET  /api/incharge/site-activity
"""
import json
import math
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, require_user
from backend.database import get_db
from backend.models import (
    ArrivalDiscrepancy, DailyChecklist, DispatchOrder, GatePass, IncidentReport, IncidentSeverity,
    InchargeOfflineAction, InchargeShift, InventoryUnit, RepairRequest, ShiftHandover, StockCountSession,
    StockItem, TemperatureLog, User, UserRole, Warehouse, WarehouseBay, WarehouseVisitor,
)
from backend.routers.incharge import incharge_site_ids
from backend.services.space_types import WHOLE_SPACE_TEXT
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(prefix="/api/incharge", tags=["Warehouse Incharge Tools"])

INCHARGE = [UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN]
ON_SITE_METRES = 300          # check-in further than this is flagged "away from site"
DEFAULT_COLD_RANGE = (2.0, 8.0)
NPT = timedelta(hours=5, minutes=45)
EMERGENCY_NUMBERS = [
    {"label": "Police", "number": "100"},
    {"label": "Fire brigade", "number": "101"},
    {"label": "Ambulance", "number": "102"},
]


# ---------------------------------------------------------------- helpers
def _fmt(dt) -> str:
    return (dt + NPT).strftime("%Y-%m-%d %H:%M") if dt else ""


def _today_npt() -> str:
    return (datetime.utcnow() + NPT).strftime("%Y-%m-%d")


def _site(db: Session, user: User, warehouse_id: int) -> Warehouse:
    """The warehouse, if this in-charge works there (admin may use any)."""
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if user.role != UserRole.SUPERADMIN and wh.id not in incharge_site_ids(db, user):
        raise HTTPException(status_code=403, detail="You are not the in-charge of this warehouse.")
    return wh


def _pass_for_incharge(db: Session, user: User, pass_id: int) -> GatePass:
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp:
        raise HTTPException(status_code=404, detail="Gate pass not found.")
    _site(db, user, gp.warehouse_id)
    return gp


def _metres(lat1, lng1, lat2, lng2) -> Optional[float]:
    if None in (lat1, lng1, lat2, lng2):
        return None
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 1)


def _alert(db: Session, wh: Warehouse, event: str, title: str, message: str, related_type: str, related_id: int,
           to_owner: bool = True, email_rows: Optional[list] = None, tone: str = "#0f172a"):
    """Bell notification to admins (+ owner), and an email when email is set up."""
    notify_superadmins(db, event, title, message, related_type, related_id)
    if to_owner and wh.owner_id:
        create_client_notification(db, wh.owner_id, event, title, message, related_type, related_id)
    if email_rows is not None:
        from backend.services import notification_emails as em
        em.site_alert(db, wh, f"[KTM-WDC] {title}", title, message, email_rows, to_owner=to_owner, tone=tone)


def _pass_token(gp_id: int) -> str:
    return f"GP-2083-{gp_id:04d}"


def _clean_code(raw: str) -> str:
    s = (raw or "").strip()
    if "/scan/stock/" in s:
        s = s.split("/scan/stock/")[-1].split("?")[0].strip()
    return s


def _find_unit(db: Session, code: str) -> Optional[InventoryUnit]:
    c = _clean_code(code)
    if not c:
        return None
    return db.query(InventoryUnit).filter(
        (InventoryUnit.qr_code_hash == c) | (InventoryUnit.qr_code_hash == c.upper())
        | (InventoryUnit.serial_or_container_no == c) | (InventoryUnit.serial_or_container_no == c.upper())
    ).first()


def _bay_key(v: Optional[str]) -> str:
    return " ".join((v or "").upper().split())


IN_STORE = ("IN_STORAGE", "VERIFIED_IN_STORAGE")


# =====================================================================
# 1. Offline gate mode
# =====================================================================
class OfflineAction(BaseModel):
    ref: str = Field(..., min_length=6, max_length=80)
    type: str                       # gate_decision, walk_in, unit_scan
    payload: dict = {}
    at: Optional[str] = None


class OfflineSyncRequest(BaseModel):
    actions: List[OfflineAction] = Field(default_factory=list, max_length=200)


@router.post("/offline-sync")
def offline_sync(payload: OfflineSyncRequest, current_user: User = Depends(require_roles(INCHARGE)),
                 db: Session = Depends(get_db)):
    """Sends gate work done without internet. Each action has a phone-made ref, so sending twice is safe."""
    from backend.routers import incharge as ic
    from backend.schemas import GatePassCreate, GatePassProcessRequest

    results = []
    for act in payload.actions:
        prev = db.query(InchargeOfflineAction).filter(InchargeOfflineAction.client_ref == act.ref).first()
        if prev:
            out = json.loads(prev.result_json or "{}")
            out["duplicate"] = True
            results.append(out)
            continue
        note = f" (done offline at {act.at})" if act.at else " (done offline)"
        try:
            p = act.payload or {}
            if act.type == "gate_decision":
                gp = _pass_for_incharge(db, current_user, int(p.get("pass_id") or 0))
                want = str(p.get("status") or "").upper()
                if (gp.status or "").upper() == want:
                    res = {"message": f"{_pass_token(gp.id)} was already {want}."}
                else:
                    res = ic.process_existing_gate_pass(
                        gp.id, GatePassProcessRequest(status=want, remarks=(p.get("remarks") or "Checked at gate") + note),
                        current_user=current_user, db=db)
            elif act.type == "walk_in":
                _site(db, current_user, int(p.get("warehouse_id") or 0))
                body = dict(p)
                body["remarks"] = (body.get("remarks") or "") + note
                res = ic.process_gate_pass(GatePassCreate(**body), current_user=current_user, db=db)
            elif act.type == "unit_scan":
                res = ic.incharge_verify_scanned_unit(
                    str(p.get("code") or ""), ic.InchargeUnitVerifyRequest(status=p.get("status") or "VERIFIED_IN_STORAGE"),
                    current_user=current_user, db=db)
            else:
                raise HTTPException(status_code=400, detail=f"Unknown offline action '{act.type}'.")
            out = {"ref": act.ref, "ok": True, "message": (res or {}).get("message", "Done.")}
        except HTTPException as e:
            db.rollback()
            out = {"ref": act.ref, "ok": False, "message": str(e.detail)}
        except Exception as e:  # bad payload from an old app version
            db.rollback()
            out = {"ref": act.ref, "ok": False, "message": f"Could not apply: {e}"}
        db.add(InchargeOfflineAction(incharge_id=current_user.id, client_ref=act.ref, action=act.type,
                                     done_at_phone=(act.at or "")[:40], result_json=json.dumps(out)))
        db.commit()
        results.append(out)
    return {"results": results, "sent": len(results), "failed": sum(1 for r in results if not r.get("ok"))}


# =====================================================================
# 2. Short / extra / damaged goods on arrival
# =====================================================================
class DiscrepancyCreate(BaseModel):
    received_qty: int = Field(..., ge=0)
    damaged_qty: int = Field(0, ge=0)
    notes: Optional[str] = None
    photo_urls: List[str] = Field(default_factory=list, max_length=6)


def _disc_json(d: ArrivalDiscrepancy) -> dict:
    return {
        "id": d.id, "gate_pass_id": d.gate_pass_id, "pass_token": _pass_token(d.gate_pass_id),
        "warehouse_id": d.warehouse_id, "warehouse_title": d.warehouse.title if d.warehouse else "",
        "kind": d.kind, "expected_qty": d.expected_qty, "received_qty": d.received_qty, "damaged_qty": d.damaged_qty,
        "notes": d.notes, "photos": json.loads(d.photos_json or "[]"), "status": d.status, "client_note": d.client_note,
        "vehicle_plate": d.gate_pass.vehicle_plate if d.gate_pass else None,
        "created_at": _fmt(d.created_at), "acknowledged_at": _fmt(d.acknowledged_at),
    }


@router.post("/gate-passes/{pass_id}/discrepancy")
def report_discrepancy(pass_id: int, payload: DiscrepancyCreate, current_user: User = Depends(require_roles(INCHARGE)),
                       db: Session = Depends(get_db)):
    gp = _pass_for_incharge(db, current_user, pass_id)
    expected = sum(int(lk.linked_quantity or 0) for lk in (gp.stock_links or [])) or int(gp.scanned_units_count or 0)
    if payload.damaged_qty > payload.received_qty:
        raise HTTPException(status_code=400, detail="Damaged cannot be more than received.")
    short = payload.received_qty < expected
    extra = payload.received_qty > expected
    if not (short or extra or payload.damaged_qty):
        raise HTTPException(status_code=400, detail="Count matches the pass and nothing is damaged. Nothing to report.")
    if payload.damaged_qty and not payload.photo_urls:
        raise HTTPException(status_code=400, detail="Add at least one photo of the damaged goods.")
    kind = "SHORT_AND_DAMAGED" if short and payload.damaged_qty else ("SHORT" if short else ("EXCESS" if extra else "DAMAGED"))
    d = ArrivalDiscrepancy(
        gate_pass_id=gp.id, warehouse_id=gp.warehouse_id, client_id=gp.client_id, incharge_id=current_user.id, kind=kind,
        expected_qty=expected, received_qty=payload.received_qty, damaged_qty=payload.damaged_qty,
        notes=(payload.notes or "").strip() or None, photos_json=json.dumps([u for u in payload.photo_urls if u]),
    )
    db.add(d)
    db.flush()
    parts = []
    if short:
        parts.append(f"{expected - payload.received_qty} short")
    if extra:
        parts.append(f"{payload.received_qty - expected} extra")
    if payload.damaged_qty:
        parts.append(f"{payload.damaged_qty} damaged")
    msg = (f"{_pass_token(gp.id)} ({gp.vehicle_plate}): expected {expected}, received {payload.received_qty} - "
           f"{', '.join(parts)}. {d.notes or ''}").strip()
    create_client_notification(db, gp.client_id, "ARRIVAL_DISCREPANCY", "Problem with goods arriving", msg, "GATE_PASS", gp.id)
    notify_superadmins(db, "ARRIVAL_DISCREPANCY", "Arrival problem reported", msg, "GATE_PASS", gp.id)
    db.commit()
    from backend.services import notification_emails as em
    em.site_alert(db, gp.warehouse, f"[KTM-WDC] Problem with goods arriving - {_pass_token(gp.id)}",
                  "Problem with goods arriving", "The warehouse in-charge found a problem while unloading.",
                  [("Gate pass", _pass_token(gp.id)), ("Vehicle", gp.vehicle_plate), ("Expected", expected),
                   ("Received", payload.received_qty), ("Damaged", payload.damaged_qty), ("Notes", d.notes)],
                  to_owner=False, extra_user=gp.client, tone="#b91c1c")
    if gp.client and gp.client.phone_number:
        from backend.services.sms_service import send_sms
        try:
            send_sms(db, gp.client.phone_number, f"KTM-WDC: {msg[:140]} Open the app to see photos.", purpose="ARRIVAL_DISCREPANCY")
        except Exception:
            pass
    db.refresh(d)
    return {"message": "Reported. The client has been told.", "discrepancy": _disc_json(d)}


@router.get("/discrepancies")
def list_discrepancies(current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    q = db.query(ArrivalDiscrepancy)
    if current_user.role == UserRole.COMMERCIAL_CLIENT:
        q = q.filter(ArrivalDiscrepancy.client_id == current_user.id)
    elif current_user.role == UserRole.WAREHOUSE_INCHARGE:
        q = q.filter(ArrivalDiscrepancy.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    elif current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Not allowed.")
    return [_disc_json(d) for d in q.order_by(ArrivalDiscrepancy.id.desc()).limit(50).all()]


class DiscrepancyAck(BaseModel):
    note: Optional[str] = None


@router.post("/discrepancies/{disc_id}/acknowledge")
def acknowledge_discrepancy(disc_id: int, payload: DiscrepancyAck, current_user: User = Depends(require_user),
                            db: Session = Depends(get_db)):
    d = db.query(ArrivalDiscrepancy).filter(ArrivalDiscrepancy.id == disc_id).first()
    if not d or (current_user.role != UserRole.SUPERADMIN and d.client_id != current_user.id):
        raise HTTPException(status_code=404, detail="Not found.")
    d.status = "ACKNOWLEDGED"
    d.client_note = (payload.note or "").strip() or d.client_note
    d.acknowledged_at = datetime.utcnow()
    if d.incharge_id:
        create_client_notification(db, d.incharge_id, "ARRIVAL_DISCREPANCY", f"Client replied - {_pass_token(d.gate_pass_id)}",
                                   d.client_note or "The client has seen your report.", "GATE_PASS", d.gate_pass_id)
    db.commit()
    return {"message": "Thank you. The warehouse has been told.", "discrepancy": _disc_json(d)}


# =====================================================================
# 3. Today's arrivals (with KTM truck distance)
# =====================================================================
@router.get("/arrivals-today")
def arrivals_today(current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    from backend.services.notification_sla_service import sweep_expired_sla_and_gate_passes
    sweep_expired_sla_and_gate_passes(db)
    ids = incharge_site_ids(db, current_user) if current_user.role != UserRole.SUPERADMIN else None
    q = db.query(GatePass).filter(GatePass.status == "PENDING")
    if ids is not None:
        q = q.filter(GatePass.warehouse_id.in_(ids or [-1]))
    rows = []
    for g in q.order_by(GatePass.created_at.asc()).limit(100).all():
        wh = g.warehouse
        row = {
            "id": g.id, "pass_token": _pass_token(g.id), "pass_type": g.pass_type, "warehouse_id": g.warehouse_id,
            "warehouse_title": wh.title if wh else "", "vehicle_plate": g.vehicle_plate, "driver_name": g.driver_name,
            "driver_phone": getattr(g, "driver_phone", None),
            "client_name": (g.client.company_name or g.client.full_name) if g.client else None,
            "client_phone": g.client.phone_number if g.client else None,
            "quantity": sum(int(lk.linked_quantity or 0) for lk in (g.stock_links or [])) or int(g.scanned_units_count or 0),
            "goods": g.remarks, "expires_at": _fmt(g.expires_at), "created_at": _fmt(g.created_at),
            "ktm_truck": False, "truck_status": None, "distance_km": None, "eta_minutes": None, "last_seen": None,
        }
        if g.dispatch_order_id:
            o = db.query(DispatchOrder).filter(DispatchOrder.id == g.dispatch_order_id).first()
            if o:
                row["ktm_truck"] = True
                row["truck_status"] = getattr(o.status, "value", str(o.status))
                if o.driver:
                    row["driver_phone"] = o.driver.phone_number
                if wh and o.live_lat is not None and g.pass_type == "INWARD":
                    m = _metres(o.live_lat, o.live_lng, wh.latitude, wh.longitude)
                    km = round(m / 1000.0 * 1.3, 1)      # roads are ~30% longer than a straight line
                    row["distance_km"] = km
                    row["eta_minutes"] = max(1, int(round(km / 20.0 * 60)))   # ~20 km/h in valley traffic
                    row["last_seen"] = _fmt(o.last_telemetry_at)
        rows.append(row)
    rows.sort(key=lambda r: (r["eta_minutes"] is None, r["eta_minutes"] or 0))
    return rows


# =====================================================================
# 5. Stock count by scanning stickers in one bay
# =====================================================================
class StockCountRequest(BaseModel):
    warehouse_id: int
    bay: str = Field(..., min_length=1, max_length=100)
    codes: List[str] = Field(default_factory=list, max_length=3000)
    apply_moves: bool = False


def _unit_json(u: InventoryUnit) -> dict:
    s = u.stock_item
    return {"serial": u.serial_or_container_no, "qr": u.qr_code_hash, "bay": u.place, "status": u.status,
            "item_name": s.item_name if s else "", "sku_code": s.sku_code if s else ""}


def _units_here(db: Session, warehouse_id: int) -> list:
    return (db.query(InventoryUnit).join(StockItem, InventoryUnit.stock_item_id == StockItem.id)
            .filter(StockItem.warehouse_id == warehouse_id, InventoryUnit.status.in_(IN_STORE),
                    InventoryUnit.is_group.isnot(True)).all())      # a pallet sticker stands for its boxes, it is not one more box


def _units_in_bay(db: Session, warehouse_id: int, bay: str) -> list:
    from backend.services.layout import bay_of
    key, bays = _bay_key(bay), bay_of(db, warehouse_id)    # a bay of the layout also covers its places
    return [u for u in _units_here(db, warehouse_id) if key in (_bay_key(u.place), bays.get(_bay_key(u.place)))]


@router.get("/warehouses/{warehouse_id}/bay-units")
def bay_units(warehouse_id: int, bay: str, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, warehouse_id)
    return [_unit_json(u) for u in (_units_in_bay(db, warehouse_id, bay) if wh.uses_bays else _units_here(db, warehouse_id))]


@router.post("/stock-count")
def stock_count(payload: StockCountRequest, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    bay = payload.bay.strip()
    if wh.uses_bays:
        from backend.services.layout import check_code
        bay = check_code(db, wh.id, bay)
        expected = _units_in_bay(db, wh.id, bay)
    else:
        # No bays here: a count covers the whole leased space of the client(s) whose boxes were scanned.
        bay = WHOLE_SPACE_TEXT
        scanned = [_find_unit(db, _clean_code(c)) for c in payload.codes if _clean_code(c)]
        owners = {u.stock_item.client_id for u in scanned if u and u.stock_item and u.stock_item.warehouse_id == wh.id}
        if not owners:
            raise HTTPException(status_code=400, detail="Scan the boxes in one client's space first. This warehouse has no bays.")
        expected = [u for u in _units_here(db, wh.id) if u.stock_item.client_id in owners]
    # A box that only a count marked as gone, but is here, changes places with one that is not here.
    from backend.services.stock_rules import swap_back_counted
    here = [u for u in (_find_unit(db, _clean_code(c)) for c in payload.codes if _clean_code(c))
            if u and u.stock_item and u.stock_item.warehouse_id == wh.id]
    if any([swap_back_counted(db, u, avoid={x.id for x in here}) for u in here]):
        owners = {u.stock_item.client_id for u in here}
        expected = _units_in_bay(db, wh.id, bay) if wh.uses_bays else [u for u in _units_here(db, wh.id) if u.stock_item.client_id in owners]
    expected_ids = {u.id for u in expected}
    found, extra, unknown, seen = set(), [], [], set()
    for raw in payload.codes:
        code = _clean_code(raw)
        if not code or code.upper() in seen:
            continue
        seen.add(code.upper())
        u = _find_unit(db, code)
        if not u or not u.stock_item or u.stock_item.warehouse_id != wh.id:
            unknown.append(code)
        else:
            for b in (db.query(InventoryUnit).filter(InventoryUnit.parent_unit_id == u.id, InventoryUnit.status.in_(IN_STORE)).all()
                      if u.is_group else [u]):
                if b.id in expected_ids:
                    found.add(b.id)
                elif b not in extra:
                    extra.append(b)
    missing = [u for u in expected if u.id not in found]
    moved = 0
    if payload.apply_moves and wh.uses_bays:
        for u in extra:
            if u.status in IN_STORE:
                u.bay_rack_location = bay
                moved += 1
        db.flush()
        for p in db.query(InventoryUnit).filter(InventoryUnit.is_group.is_(True), InventoryUnit.id.in_({u.parent_unit_id for u in extra if u.parent_unit_id} or [-1])).all():
            kids = db.query(InventoryUnit).filter(InventoryUnit.parent_unit_id == p.id, InventoryUnit.status.in_(IN_STORE)).all()
            if all(k.bay_rack_location == bay for k in kids):
                p.bay_rack_location = bay
    rec = StockCountSession(
        warehouse_id=wh.id, incharge_id=current_user.id, bay=bay, expected_count=len(expected),
        found_count=len(found), missing_json=json.dumps([_unit_json(u) for u in missing]),
        extra_json=json.dumps([_unit_json(u) for u in extra]), unknown_json=json.dumps(unknown),
        moves_applied=bool(payload.apply_moves and moved),
    )
    db.add(rec)
    db.flush()
    if missing:
        notify_superadmins(db, "STOCK_COUNT_MISSING", f"Stock count: {len(missing)} missing in {bay}",
                           f"{wh.title}: {len(missing)} of {len(expected)} stickers were not found in {bay}.",
                           "WAREHOUSE", wh.id)
    db.commit()
    return {
        "id": rec.id, "bay": rec.bay, "expected": len(expected), "found": len(found),
        "missing": [_unit_json(u) for u in missing], "extra": [_unit_json(u) for u in extra], "unknown": unknown,
        "moved": moved,
        "message": "All stickers found." if not (missing or extra or unknown) else
        f"{len(missing)} missing, {len(extra)} {'from another bay' if wh.uses_bays else 'not recorded in storage'}, {len(unknown)} unknown.",
    }


def _how_many(rows) -> int:
    return sum(int(x.get("n", 1)) if isinstance(x, dict) else 1 for x in json.loads(rows or "[]"))


class TypedCount(BaseModel):
    stock_item_id: int
    counted: int = Field(..., ge=0, le=1000000)


class TypedCountRequest(BaseModel):
    warehouse_id: int
    counts: List[TypedCount] = Field(..., min_length=1, max_length=500)


def _on_hand(s: StockItem) -> int:
    return int(s.total_quantity or 0) + int(s.reserved_quantity or 0)


@router.get("/stock-count/by-number")
def stock_to_count(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    """Every kind of goods in this warehouse with the number in the records, so the in-charge can count without scanning."""
    wh = _site(db, current_user, warehouse_id)
    rows = [s for s in db.query(StockItem).filter(StockItem.warehouse_id == wh.id).all() if _on_hand(s) > 0]
    people = {u.id: u.company_name or u.full_name for u in db.query(User).filter(User.id.in_({s.client_id for s in rows} or {-1})).all()}
    return sorted(({"stock_item_id": s.id, "item_name": s.item_name, "sku_code": s.sku_code, "place": s.place,
                    "client_name": people.get(s.client_id, ""), "on_hand": _on_hand(s), "on_hold": int(s.reserved_quantity or 0),
                    "unit_type": getattr(s.unit_type, "value", str(s.unit_type))} for s in rows),
                  key=lambda r: (r["client_name"], r["item_name"]))


@router.post("/stock-count/by-number")
def stock_count_by_number(payload: TypedCountRequest, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    """The in-charge counted and typed the numbers. Nothing changes by itself: a difference becomes a report the admin approves."""
    from backend.models import StockProblem
    from backend.routers.stock_flow import ProblemIn, report_problem
    wh = _site(db, current_user, payload.warehouse_id)
    counts = {c.stock_item_id: c.counted for c in payload.counts}
    items = db.query(StockItem).filter(StockItem.id.in_(counts), StockItem.warehouse_id == wh.id).all()
    if len(items) != len(counts):
        raise HTTPException(status_code=404, detail="Some of these goods are not in this warehouse. Pull down to refresh.")
    missing, extra, rows = [], [], []
    for s in items:
        diff = counts[s.id] - _on_hand(s)
        rows.append({"item_name": s.item_name, "records": _on_hand(s), "counted": counts[s.id]})
        if diff:
            (extra if diff > 0 else missing).append({"item_name": s.item_name, "sku_code": s.sku_code, "n": abs(diff), "id": s.id, "records": _on_hand(s)})
    rec = StockCountSession(
        warehouse_id=wh.id, incharge_id=current_user.id, bay="Counted by number", expected_count=sum(r["records"] for r in rows),
        found_count=sum(min(r["records"], r["counted"]) for r in rows), missing_json=json.dumps(missing), extra_json=json.dumps(extra),
        unknown_json="[]")
    db.add(rec)
    db.commit()
    told = 0
    for kind, part in (("MISSING", missing), ("EXTRA", extra)):
        for m in part:
            same = db.query(StockProblem).filter(StockProblem.stock_item_id == m["id"], StockProblem.kind == kind,
                                                 StockProblem.quantity == m["n"], StockProblem.status == "OPEN").first()
            if not same:      # counting twice does not send the same report twice
                report_problem(ProblemIn(stock_item_id=m["id"], kind=kind, quantity=min(m["n"], 20000),
                                         note=f"Counted {counts[m['id']]}, records say {m['records']}."), current_user=current_user, db=db)
                told += 1
    n = len(missing) + len(extra)
    return {"id": rec.id, "rows": rows, "different": n, "reports_sent": told,
            "message": "Everything is equal to the records." if not n else
            f"{n} not equal to the records. The client and KTM-WDC are told. The stock changes only after the admin approves."}


@router.get("/stock-count")
def stock_count_history(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, warehouse_id)
    rows = (db.query(StockCountSession).filter(StockCountSession.warehouse_id == warehouse_id)
            .order_by(StockCountSession.id.desc()).limit(30).all())
    return [{"id": r.id, "bay": r.bay, "expected": r.expected_count, "found": r.found_count,
             "missing": _how_many(r.missing_json), "extra": _how_many(r.extra_json),
             "unknown": len(json.loads(r.unknown_json or "[]")), "created_at": _fmt(r.created_at)} for r in rows]


# =====================================================================
# 6. Pick list for an outgoing gate pass
# =====================================================================
@router.get("/gate-passes/{pass_id}/pick-list")
def pick_list(pass_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    from backend.services.put_away import pick_line, walk_key
    gp = _pass_for_incharge(db, current_user, pass_id)
    lines, steps = [], []
    for lk in gp.stock_links or []:
        s = lk.stock_item
        if not s:
            continue
        qty = int(lk.linked_quantity or 0)
        p = pick_line(db, gp, s, qty)        # the oldest goods first
        steps += p["steps"]
        lines.append({
            "stock_item_id": s.id, "item_name": s.item_name, "sku_code": s.sku_code, "quantity": qty,
            "loaded": p["loaded"], "left": p["left"],
            "unit_type": getattr(s.unit_type, "value", str(s.unit_type)),
            "location": ", ".join(st["place"] for st in p["steps"][:4]) + (" ..." if len(p["steps"]) > 4 else "") or s.place,
            "pick_units": [{"serial": u.serial_or_container_no, "bay": u.place} for u, _n in p["chosen"][:200]],
        })
    lines.sort(key=lambda x: walk_key(_bay_key(x["location"].split(",")[0])))
    steps.sort(key=lambda x: walk_key(_bay_key(x["place"])))
    return {
        "pass_token": _pass_token(gp.id), "pass_type": gp.pass_type, "vehicle_plate": gp.vehicle_plate,
        "steps": steps, "total_left": sum(x["left"] for x in lines),
        "lines": lines, "total_units": sum(x["quantity"] for x in lines),
        "note": None if lines else "No stock entries are linked to this pass. Ask the client which goods to load.",
    }


# =====================================================================
# 7. Bay map
# =====================================================================
class BayUpsert(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    label: Optional[str] = None
    capacity_units: Optional[int] = Field(None, ge=1)


def _bay_map_from_layout(o: dict) -> dict:
    """The layout in the shape the Ops app's bay map already understands (how full = filled places)."""
    out = []
    for z in o["zones"]:
        for b in z["bays"]:
            usable = b["places"] - b["blocked"]
            pct = round(b["filled"] * 100 / usable) if usable else 100
            st = ("EMPTY" if not b["units"] and usable else "FULL" if b["filled"] >= usable
                  else "ALMOST_FULL" if pct >= 80 else "PARTLY_FULL")
            out.append({"id": None, "code": b["code"], "label": f"{b['filled']} of {b['places']} places filled", "capacity_units": None,
                        "used_units": b["units"], "items": b["filled"], "defined": True, "fill_percent": pct, "status": st})
    return {"warehouse_id": o["warehouse_id"], "title": o["title"], "uses_bays": True, "has_layout": True, "bays": out,
            "whole_space_units": 0, "utilization": o["utilization"], "units_without_place": o["units_without_place"],
            "summary": {s: sum(1 for b in out if b["status"] == s) for s in ("EMPTY", "PARTLY_FULL", "ALMOST_FULL", "FULL", "IN_USE")}}


@router.get("/warehouses/{warehouse_id}/bay-map")
def bay_map(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, warehouse_id)
    if wh.uses_bays:
        from backend.services import layout
        if layout.has_layout(db, wh.id):
            return _bay_map_from_layout(layout.overview(db, wh))
    bays = {}
    for b in (db.query(WarehouseBay).filter(WarehouseBay.warehouse_id == wh.id).all() if wh.uses_bays else []):
        bays[_bay_key(b.code)] = {"id": b.id, "code": b.code, "label": b.label, "capacity_units": b.capacity_units,
                                  "used_units": 0, "items": 0, "defined": True}
    items = db.query(StockItem).filter(StockItem.warehouse_id == wh.id).all()
    whole_space = 0
    for s in items:
        qty = int(s.total_quantity or 0) + int(getattr(s, "reserved_quantity", 0) or 0)
        if qty <= 0:
            continue
        if not s.in_bays:
            whole_space += qty
            continue
        key = _bay_key(s.bay_code or s.bay_rack_location)
        if not key:
            continue
        b = bays.setdefault(key, {"id": None, "code": s.bay_code or s.bay_rack_location, "label": None,
                                  "capacity_units": None, "used_units": 0, "items": 0, "defined": False})
        b["used_units"] += qty
        b["items"] += 1
    out = []
    for b in bays.values():
        cap = b["capacity_units"]
        if not b["used_units"]:
            st = "EMPTY"
        elif not cap:
            st = "IN_USE"
        else:
            pct = b["used_units"] / cap
            st = "FULL" if pct >= 1 else ("ALMOST_FULL" if pct >= 0.8 else "PARTLY_FULL")
        b["fill_percent"] = round(b["used_units"] * 100.0 / cap) if cap else None
        b["status"] = st
        out.append(b)
    out.sort(key=lambda b: _bay_key(b["code"]))
    return {"warehouse_id": wh.id, "title": wh.title, "uses_bays": wh.uses_bays, "bays": out, "whole_space_units": whole_space,
            "summary": {s: sum(1 for b in out if b["status"] == s) for s in ("EMPTY", "PARTLY_FULL", "ALMOST_FULL", "FULL", "IN_USE")}}


@router.post("/warehouses/{warehouse_id}/bays")
def upsert_bay(warehouse_id: int, payload: BayUpsert, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, warehouse_id)
    if not wh.uses_bays:
        raise HTTPException(status_code=400, detail="Only a Racked Warehouse has bays and racks. Ask the admin to change the type if this one has racks.")
    from backend.services.layout import has_layout
    if has_layout(db, wh.id):
        raise HTTPException(status_code=400, detail="This warehouse has a numbered layout. Add or change bays on the website: Layout & map.")
    code = " ".join(payload.code.split())
    existing = [b for b in db.query(WarehouseBay).filter(WarehouseBay.warehouse_id == wh.id).all() if _bay_key(b.code) == _bay_key(code)]
    b = existing[0] if existing else WarehouseBay(warehouse_id=wh.id, code=code)
    b.label = (payload.label or "").strip() or None
    b.capacity_units = payload.capacity_units
    if not existing:
        db.add(b)
    db.commit()
    return {"message": f"Bay {code} saved.", "id": b.id}


@router.delete("/warehouses/{warehouse_id}/bays/{bay_id}")
def delete_bay(warehouse_id: int, bay_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, warehouse_id)
    b = db.query(WarehouseBay).filter(WarehouseBay.id == bay_id, WarehouseBay.warehouse_id == warehouse_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="Bay not found.")
    db.delete(b)
    db.commit()
    return {"message": "Bay removed from the map. Stock records are not changed."}


# =====================================================================
# 8. Temperature log (cold storage)
# =====================================================================
class TemperatureCreate(BaseModel):
    warehouse_id: int
    temp_c: float = Field(..., ge=-60, le=80)
    humidity_pct: Optional[float] = Field(None, ge=0, le=100)
    notes: Optional[str] = None


def _temp_range(wh: Warehouse):
    lo, hi = wh.temp_min_c, wh.temp_max_c
    if lo is None and hi is None and wh.has_cold_storage:
        lo, hi = DEFAULT_COLD_RANGE
    return lo, hi


@router.post("/temperature")
def log_temperature(payload: TemperatureCreate, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    lo, hi = _temp_range(wh)
    bad = (lo is not None and payload.temp_c < lo) or (hi is not None and payload.temp_c > hi)
    rec = TemperatureLog(warehouse_id=wh.id, incharge_id=current_user.id, temp_c=payload.temp_c,
                         humidity_pct=payload.humidity_pct, out_of_range=bool(bad), notes=(payload.notes or "").strip() or None)
    db.add(rec)
    db.flush()
    if bad:
        msg = f"{wh.title}: {payload.temp_c} °C recorded (allowed {lo}–{hi} °C). {rec.notes or ''}".strip()
        _alert(db, wh, "TEMPERATURE_ALERT", "Cold storage temperature out of range", msg, "WAREHOUSE", wh.id,
               email_rows=[("Temperature", f"{payload.temp_c} °C"), ("Allowed", f"{lo} – {hi} °C"), ("Notes", rec.notes)],
               tone="#b91c1c")
    db.commit()
    return {"message": ("Saved. WARNING: outside the allowed range - admin and owner were alerted." if bad else "Saved."),
            "out_of_range": bool(bad), "min_c": lo, "max_c": hi}


@router.get("/temperature")
def temperature_history(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, warehouse_id)
    lo, hi = _temp_range(wh)
    rows = (db.query(TemperatureLog).filter(TemperatureLog.warehouse_id == wh.id)
            .order_by(TemperatureLog.id.desc()).limit(60).all())
    return {"min_c": lo, "max_c": hi, "readings": [
        {"id": r.id, "temp_c": r.temp_c, "humidity_pct": r.humidity_pct, "out_of_range": bool(r.out_of_range),
         "notes": r.notes, "created_at": _fmt(r.created_at)} for r in rows]}


# =====================================================================
# 9. SOS
# =====================================================================
class SosRequest(BaseModel):
    warehouse_id: int
    kind: str = "OTHER"         # FIRE, THEFT, MEDICAL, ATTACK, OTHER
    lat: Optional[float] = None
    lng: Optional[float] = None
    note: Optional[str] = None


@router.post("/sos")
def sos(payload: SosRequest, background: BackgroundTasks, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    kind = (payload.kind or "OTHER").upper()[:20]
    lat = payload.lat if payload.lat is not None else wh.latitude
    lng = payload.lng if payload.lng is not None else wh.longitude
    maps = f"https://maps.google.com/?q={lat},{lng}"
    desc = (f"SOS from {current_user.full_name} ({current_user.phone_number or '-'}) - {kind}. "
            f"{(payload.note or '').strip()} Location: {maps}").strip()
    rep = IncidentReport(warehouse_id=wh.id, incharge_id=current_user.id, incident_category=f"SOS_{kind}",
                         severity=IncidentSeverity.CRITICAL, description=desc, action_taken="SOS button pressed in Ops app",
                         admin_notified=True)
    db.add(rep)
    db.flush()
    from backend.services.tell import tell_sos
    phones = tell_sos(db, wh, rep, kind, f"SOS at {wh.title}", desc, by_user=current_user.id)
    db.commit()      # saved and on everybody's phone before the slower SMS and emails go out
    # Text messages (sandbox outbox until an SMS provider key is set)
    from backend.services.sms_service import send_sms
    phones |= {a.phone_number for a in db.query(User).filter(User.role == UserRole.SUPERADMIN).all() if a.phone_number}
    for ph in phones:
        try:
            send_sms(db, ph, f"KTM-WDC SOS: {wh.title} - {kind}. In-charge {current_user.full_name} {current_user.phone_number or ''}. {maps}", purpose="SOS")
        except Exception:
            pass
    from backend.routers.guard import _sos_emails
    background.add_task(_sos_emails, wh.id, f"SOS at {wh.title}", desc,
                        [("Type", kind), ("In-charge", current_user.full_name), ("Phone", current_user.phone_number), ("Note", payload.note), ("Map", maps)])
    return {"message": "SOS sent to the guards, warehouse owner, clients and KTM-WDC admin.", "incident_id": rep.id,
            "emergency_numbers": EMERGENCY_NUMBERS}


class SosDetails(BaseModel):
    kind: str = "OTHER"
    note: Optional[str] = None


@router.post("/sos/{incident_id}/details")
def sos_details(incident_id: int, payload: SosDetails, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    """After the SOS went out (held for 3 seconds): what kind of emergency it is, and a short note."""
    from backend.routers.guard import add_sos_details
    rep = db.query(IncidentReport).filter(IncidentReport.id == incident_id, IncidentReport.incharge_id == current_user.id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="SOS not found.")
    return add_sos_details(db, rep, payload.kind, (payload.note or "")[:500], f"in-charge {current_user.full_name}")


# =====================================================================
# 10. Visitor log
# =====================================================================
class VisitorIn(BaseModel):
    warehouse_id: int
    name: str = Field(..., min_length=2, max_length=255)
    phone: Optional[str] = None
    company: Optional[str] = None
    purpose: str = Field(..., min_length=2, max_length=255)
    photo_url: Optional[str] = None


def _visitor_json(v: WarehouseVisitor) -> dict:
    return {"id": v.id, "warehouse_id": v.warehouse_id, "name": v.name, "phone": v.phone, "company": v.company,
            "purpose": v.purpose, "photo_url": v.photo_url, "time_in": _fmt(v.time_in), "time_out": _fmt(v.time_out),
            "inside": v.time_out is None}


@router.post("/visitors")
def visitor_in(payload: VisitorIn, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, payload.warehouse_id)
    v = WarehouseVisitor(warehouse_id=payload.warehouse_id, incharge_id=current_user.id, name=payload.name.strip(),
                         phone=(payload.phone or "").strip() or None, company=(payload.company or "").strip() or None,
                         purpose=payload.purpose.strip(), photo_url=payload.photo_url or None)
    db.add(v)
    db.commit()
    return {"message": f"{v.name} signed in.", "visitor": _visitor_json(v)}


@router.post("/visitors/{visitor_id}/out")
def visitor_out(visitor_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    v = db.query(WarehouseVisitor).filter(WarehouseVisitor.id == visitor_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Visitor not found.")
    _site(db, current_user, v.warehouse_id)
    if v.time_out:
        raise HTTPException(status_code=400, detail="Already signed out.")
    v.time_out = datetime.utcnow()
    db.commit()
    return {"message": f"{v.name} signed out.", "visitor": _visitor_json(v)}


@router.get("/visitors")
def visitors(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, warehouse_id)
    rows = (db.query(WarehouseVisitor).filter(WarehouseVisitor.warehouse_id == warehouse_id)
            .order_by(WarehouseVisitor.id.desc()).limit(60).all())
    return [_visitor_json(v) for v in rows]


# =====================================================================
# 11. Daily checklist
# =====================================================================
CHECKLIST = [
    ("locks", "All locks and shutters checked"),
    ("seals", "Container / bay seals not broken"),
    ("fire", "Fire extinguishers in place and charged"),
    ("cctv", "CCTV working and recording"),
    ("lights", "Lights and power working"),
    ("leaks", "No water leaks or damp"),
    ("pests", "No rats / pests seen"),
    ("clean", "Floor clean, aisles clear"),
]


def _template(wh: Warehouse) -> list:
    items = [{"key": k, "label": lbl} for k, lbl in CHECKLIST]
    if wh.has_cold_storage:
        items.append({"key": "cold", "label": "Cold room door closed and cooling working"})
    return items


class ChecklistItem(BaseModel):
    key: str
    ok: bool
    note: Optional[str] = None


class ChecklistCreate(BaseModel):
    warehouse_id: int
    items: List[ChecklistItem] = Field(..., min_length=1)
    notes: Optional[str] = None
    photo_url: Optional[str] = None


@router.get("/checklist/template")
def checklist_template(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, warehouse_id)
    done = (db.query(DailyChecklist).filter(DailyChecklist.warehouse_id == wh.id, DailyChecklist.check_date == _today_npt())
            .order_by(DailyChecklist.id.desc()).first())
    return {"items": _template(wh), "today": _today_npt(), "done_today": bool(done),
            "today_failed": done.failed_count if done else None}


@router.post("/checklist")
def submit_checklist(payload: ChecklistCreate, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    labels = {i["key"]: i["label"] for i in _template(wh)}
    items = [{"key": i.key, "label": labels.get(i.key, i.key), "ok": bool(i.ok), "note": (i.note or "").strip() or None}
             for i in payload.items]
    failed = [i for i in items if not i["ok"]]
    rec = DailyChecklist(warehouse_id=wh.id, incharge_id=current_user.id, check_date=_today_npt(),
                         items_json=json.dumps(items), failed_count=len(failed),
                         notes=(payload.notes or "").strip() or None, photo_url=payload.photo_url or None)
    db.add(rec)
    db.flush()
    if failed:
        msg = f"{wh.title}: " + "; ".join(f"{i['label']}{' - ' + i['note'] if i['note'] else ''}" for i in failed)
        _alert(db, wh, "CHECKLIST_FAILED", f"Daily check: {len(failed)} problem(s)", msg, "WAREHOUSE", wh.id,
               email_rows=[("Problems", "; ".join(i["label"] for i in failed)), ("Notes", rec.notes)])
    db.commit()
    return {"message": "Checklist saved." + (f" {len(failed)} problem(s) sent to the owner and admin." if failed else " All OK."),
            "failed": len(failed)}


@router.get("/checklist")
def checklist_history(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, warehouse_id)
    rows = (db.query(DailyChecklist).filter(DailyChecklist.warehouse_id == warehouse_id)
            .order_by(DailyChecklist.id.desc()).limit(30).all())
    return [_checklist_json(r) for r in rows]


def _checklist_json(r: DailyChecklist) -> dict:
    return {"id": r.id, "date": r.check_date, "failed": r.failed_count, "items": json.loads(r.items_json or "[]"),
            "notes": r.notes, "photo_url": r.photo_url, "created_at": _fmt(r.created_at)}


# =====================================================================
# 12 + 13. Shift check-in / out and handover notes
# =====================================================================
class CheckIn(BaseModel):
    warehouse_id: int
    lat: float
    lng: float
    selfie_url: str = Field(..., min_length=5)


class CheckOut(BaseModel):
    lat: float
    lng: float
    selfie_url: str = Field(..., min_length=5)
    handover_note: Optional[str] = None
    open_items: Optional[str] = None


class HandoverCreate(BaseModel):
    warehouse_id: int
    notes: str = Field(..., min_length=3)
    open_items: Optional[str] = None


def _shift_json(s: InchargeShift) -> dict:
    hours = None
    if s.check_in_at:
        end = s.check_out_at or datetime.utcnow()
        hours = round((end - s.check_in_at).total_seconds() / 3600.0, 1)
    return {
        "id": s.id, "warehouse_id": s.warehouse_id, "warehouse_title": s.warehouse.title if s.warehouse else "",
        "incharge_name": s.incharge.full_name if s.incharge else "",
        "check_in_at": _fmt(s.check_in_at), "check_out_at": _fmt(s.check_out_at), "hours": hours,
        "in_distance_m": s.in_distance_m, "out_distance_m": s.out_distance_m,
        "in_on_site": s.in_distance_m is not None and s.in_distance_m <= ON_SITE_METRES,
        "out_on_site": None if s.out_distance_m is None else s.out_distance_m <= ON_SITE_METRES,
        "in_selfie_url": s.in_selfie_url, "out_selfie_url": s.out_selfie_url, "open": s.check_out_at is None,
    }


def _handover_json(h: ShiftHandover) -> dict:
    return {"id": h.id, "warehouse_id": h.warehouse_id, "from_name": h.from_incharge.full_name if h.from_incharge else "",
            "from_incharge_id": h.from_incharge_id, "notes": h.notes, "open_items": h.open_items,
            "read_by": h.read_by.full_name if h.read_by else None, "read_at": _fmt(h.read_at), "created_at": _fmt(h.created_at)}


def _open_shift(db: Session, user: User) -> Optional[InchargeShift]:
    return (db.query(InchargeShift).filter(InchargeShift.incharge_id == user.id, InchargeShift.check_out_at.is_(None))
            .order_by(InchargeShift.id.desc()).first())


@router.post("/shift/check-in")
def check_in(payload: CheckIn, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    if _open_shift(db, current_user):
        raise HTTPException(status_code=400, detail="You are already checked in. Check out first.")
    dist = _metres(payload.lat, payload.lng, wh.latitude, wh.longitude)
    s = InchargeShift(incharge_id=current_user.id, warehouse_id=wh.id, in_lat=payload.lat, in_lng=payload.lng,
                      in_distance_m=dist, in_selfie_url=payload.selfie_url)
    db.add(s)
    db.flush()
    away = dist is not None and dist > ON_SITE_METRES
    if away:
        notify_superadmins(db, "SHIFT_AWAY", f"Check-in away from {wh.title}",
                           f"{current_user.full_name} checked in {int(dist)} m from the warehouse.", "WAREHOUSE", wh.id)
    db.commit()
    db.refresh(s)
    return {"message": ("Checked in. Note: you seem to be away from the warehouse - admin can see this." if away
                        else "Checked in. Have a good shift."), "shift": _shift_json(s), "away_from_site": away}


@router.post("/shift/check-out")
def check_out(payload: CheckOut, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    s = _open_shift(db, current_user)
    if not s:
        raise HTTPException(status_code=400, detail="You are not checked in.")
    wh = s.warehouse
    s.check_out_at = datetime.utcnow()
    s.out_lat, s.out_lng, s.out_selfie_url = payload.lat, payload.lng, payload.selfie_url
    s.out_distance_m = _metres(payload.lat, payload.lng, wh.latitude, wh.longitude) if wh else None
    if (payload.handover_note or "").strip():
        db.add(ShiftHandover(warehouse_id=s.warehouse_id, from_incharge_id=current_user.id, shift_id=s.id,
                             notes=payload.handover_note.strip(), open_items=(payload.open_items or "").strip() or None))
    db.commit()
    db.refresh(s)
    return {"message": "Checked out. Thank you.", "shift": _shift_json(s)}


@router.get("/shift/current")
def shift_current(current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    s = _open_shift(db, current_user)
    ids = incharge_site_ids(db, current_user)
    unread = (db.query(ShiftHandover).filter(ShiftHandover.warehouse_id.in_(ids or [-1]),
                                             ShiftHandover.from_incharge_id != current_user.id,
                                             ShiftHandover.read_at.is_(None))
              .order_by(ShiftHandover.id.desc()).limit(10).all())
    return {"shift": _shift_json(s) if s else None, "unread_handovers": [_handover_json(h) for h in unread],
            "on_site_metres": ON_SITE_METRES}


@router.get("/shifts")
def shift_history(warehouse_id: Optional[int] = None, current_user: User = Depends(require_roles(INCHARGE)),
                  db: Session = Depends(get_db)):
    q = db.query(InchargeShift)
    if warehouse_id:
        _site(db, current_user, warehouse_id)
        q = q.filter(InchargeShift.warehouse_id == warehouse_id)
    else:
        q = q.filter(InchargeShift.incharge_id == current_user.id)
    return [_shift_json(s) for s in q.order_by(InchargeShift.id.desc()).limit(40).all()]


@router.post("/handovers")
def add_handover(payload: HandoverCreate, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, payload.warehouse_id)
    s = _open_shift(db, current_user)
    h = ShiftHandover(warehouse_id=payload.warehouse_id, from_incharge_id=current_user.id, shift_id=s.id if s else None,
                      notes=payload.notes.strip(), open_items=(payload.open_items or "").strip() or None)
    db.add(h)
    db.flush()
    from backend.services.tell import tell_incharges
    tell_incharges(db, h.warehouse_id, "SHIFT_HANDOVER", f"Handover note from {current_user.full_name}", h.notes[:300], "HANDOVER", h.id, skip=current_user.id)
    db.commit()
    return {"message": "Handover note saved for the next in-charge.", "handover": _handover_json(h)}


@router.get("/handovers")
def list_handovers(warehouse_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    _site(db, current_user, warehouse_id)
    rows = (db.query(ShiftHandover).filter(ShiftHandover.warehouse_id == warehouse_id)
            .order_by(ShiftHandover.id.desc()).limit(30).all())
    return [_handover_json(h) for h in rows]


@router.post("/handovers/{handover_id}/read")
def read_handover(handover_id: int, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    h = db.query(ShiftHandover).filter(ShiftHandover.id == handover_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Not found.")
    _site(db, current_user, h.warehouse_id)
    if not h.read_at and h.from_incharge_id != current_user.id:
        h.read_at = datetime.utcnow()
        h.read_by_id = current_user.id
        db.commit()
    return {"message": "Marked as read.", "handover": _handover_json(h)}


# =====================================================================
# 14. Repair requests to the owner
# =====================================================================
class RepairCreate(BaseModel):
    warehouse_id: int
    title: str = Field(..., min_length=3, max_length=255)
    details: Optional[str] = None
    photo_url: Optional[str] = None
    urgency: str = "NORMAL"


class RepairUpdate(BaseModel):
    status: str
    note: Optional[str] = None
    photo_url: Optional[str] = None


REPAIR_OWNER_STEPS = ("ACKNOWLEDGED", "IN_PROGRESS", "FIXED")
REPAIR_INCHARGE_STEPS = ("CLOSED", "OPEN")


def _repair_json(r: RepairRequest) -> dict:
    return {"id": r.id, "warehouse_id": r.warehouse_id, "warehouse_title": r.warehouse.title if r.warehouse else "",
            "title": r.title, "details": r.details, "photo_url": r.photo_url, "urgency": r.urgency, "status": r.status,
            "owner_note": r.owner_note, "fixed_photo_url": r.fixed_photo_url,
            "raised_by": r.raised_by.full_name if r.raised_by else "", "created_at": _fmt(r.created_at),
            "updated_at": _fmt(r.updated_at), "fixed_at": _fmt(r.fixed_at), "closed_at": _fmt(r.closed_at),
            "days_open": max(0, ((r.closed_at or datetime.utcnow()) - r.created_at).days) if r.created_at else 0}


@router.post("/repairs")
def create_repair(payload: RepairCreate, current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    wh = _site(db, current_user, payload.warehouse_id)
    urg = (payload.urgency or "NORMAL").upper()
    if urg not in ("LOW", "NORMAL", "URGENT"):
        urg = "NORMAL"
    r = RepairRequest(warehouse_id=wh.id, raised_by_id=current_user.id, title=payload.title.strip(),
                      details=(payload.details or "").strip() or None, photo_url=payload.photo_url or None, urgency=urg)
    db.add(r)
    db.flush()
    _alert(db, wh, "REPAIR_REQUEST", f"Repair needed at {wh.title}{' (URGENT)' if urg == 'URGENT' else ''}",
           f"{r.title}. {r.details or ''}".strip(), "REPAIR", r.id,
           email_rows=[("Repair", r.title), ("Details", r.details), ("Urgency", urg)],
           tone="#b91c1c" if urg == "URGENT" else "#0f172a")
    db.commit()
    db.refresh(r)
    return {"message": "Repair request sent to the owner.", "repair": _repair_json(r)}


@router.get("/repairs")
def list_repairs(warehouse_id: Optional[int] = None, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    q = db.query(RepairRequest)
    if current_user.role == UserRole.WAREHOUSE_INCHARGE:
        q = q.filter(RepairRequest.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    elif current_user.role == UserRole.PROPERTY_OWNER:
        own = [w.id for w in db.query(Warehouse).filter(Warehouse.owner_id == current_user.id).all()]
        q = q.filter(RepairRequest.warehouse_id.in_(own or [-1]))
    elif current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Not allowed.")
    if warehouse_id:
        q = q.filter(RepairRequest.warehouse_id == warehouse_id)
    return [_repair_json(r) for r in q.order_by(RepairRequest.id.desc()).limit(60).all()]


@router.put("/repairs/{repair_id}")
def update_repair(repair_id: int, payload: RepairUpdate, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    r = db.query(RepairRequest).filter(RepairRequest.id == repair_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Repair request not found.")
    wh = r.warehouse
    st = (payload.status or "").upper()
    is_owner = current_user.role == UserRole.PROPERTY_OWNER and wh and wh.owner_id == current_user.id
    is_admin = current_user.role == UserRole.SUPERADMIN
    is_incharge = current_user.role == UserRole.WAREHOUSE_INCHARGE and r.warehouse_id in incharge_site_ids(db, current_user)
    if st in REPAIR_OWNER_STEPS:
        if not (is_owner or is_admin):
            raise HTTPException(status_code=403, detail="Only the warehouse owner can update repair progress.")
        if r.status == "CLOSED":
            raise HTTPException(status_code=400, detail="This repair is already closed.")
    elif st in REPAIR_INCHARGE_STEPS:
        if not (is_incharge or is_admin):
            raise HTTPException(status_code=403, detail="Only the in-charge can confirm or reopen.")
        if st == "CLOSED" and r.status != "FIXED":
            raise HTTPException(status_code=400, detail="The owner has not marked this as fixed yet.")
    else:
        raise HTTPException(status_code=400, detail="Unknown status.")
    r.status = st
    if payload.note:
        r.owner_note = payload.note.strip() if (is_owner or is_admin) and st in REPAIR_OWNER_STEPS else \
            f"{r.owner_note or ''}\nIn-charge: {payload.note.strip()}".strip()
    if st == "FIXED":
        r.fixed_at = datetime.utcnow()
        if payload.photo_url:
            r.fixed_photo_url = payload.photo_url
        create_client_notification(db, r.raised_by_id, "REPAIR_UPDATE", f"Owner says fixed: {r.title}",
                                   "Please check and confirm in the Ops app.", "REPAIR", r.id)
    elif st in ("ACKNOWLEDGED", "IN_PROGRESS"):
        create_client_notification(db, r.raised_by_id, "REPAIR_UPDATE", f"Repair {st.replace('_', ' ').lower()}: {r.title}",
                                   r.owner_note or "The owner updated the repair.", "REPAIR", r.id)
    elif st == "CLOSED":
        r.closed_at = datetime.utcnow()
        if wh:
            create_client_notification(db, wh.owner_id, "REPAIR_UPDATE", f"Repair confirmed fixed: {r.title}",
                                       "The in-charge confirmed the repair. Thank you.", "REPAIR", r.id)
    elif st == "OPEN":
        r.fixed_at = None
        if wh:
            create_client_notification(db, wh.owner_id, "REPAIR_UPDATE", f"Repair reopened: {r.title}",
                                       payload.note or "The in-charge says it is not fixed yet.", "REPAIR", r.id)
    db.commit()
    db.refresh(r)
    return {"message": f"Repair marked {st.replace('_', ' ').lower()}.", "repair": _repair_json(r)}


# =====================================================================
# Owner / admin: what happened at the site
# =====================================================================
@router.get("/site-activity")
def site_activity(warehouse_id: Optional[int] = None, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Shifts, visitors, daily checks, temperatures and repairs for the owner's own warehouses (admin: all)."""
    if current_user.role == UserRole.PROPERTY_OWNER:
        ids = [w.id for w in db.query(Warehouse).filter(Warehouse.owner_id == current_user.id).all()]
    elif current_user.role == UserRole.SUPERADMIN:
        ids = None
    elif current_user.role == UserRole.WAREHOUSE_INCHARGE:
        ids = incharge_site_ids(db, current_user)
    else:
        raise HTTPException(status_code=403, detail="Not allowed.")
    if warehouse_id:
        if ids is not None and warehouse_id not in ids:
            raise HTTPException(status_code=403, detail="Not your warehouse.")
        ids = [warehouse_id]

    def scope(q, col):
        return q if ids is None else q.filter(col.in_(ids or [-1]))

    shifts = scope(db.query(InchargeShift), InchargeShift.warehouse_id).order_by(InchargeShift.id.desc()).limit(30).all()
    vis = scope(db.query(WarehouseVisitor), WarehouseVisitor.warehouse_id).order_by(WarehouseVisitor.id.desc()).limit(30).all()
    checks = scope(db.query(DailyChecklist), DailyChecklist.warehouse_id).order_by(DailyChecklist.id.desc()).limit(30).all()
    temps = scope(db.query(TemperatureLog), TemperatureLog.warehouse_id).order_by(TemperatureLog.id.desc()).limit(30).all()
    reps = scope(db.query(RepairRequest), RepairRequest.warehouse_id).order_by(RepairRequest.id.desc()).limit(30).all()
    titles = {w.id: w.title for w in db.query(Warehouse).filter(Warehouse.id.in_({x.warehouse_id for x in vis + checks + temps} or {-1})).all()}
    return {
        "shifts": [_shift_json(s) for s in shifts],
        "visitors": [{**_visitor_json(v), "warehouse_title": titles.get(v.warehouse_id, "")} for v in vis],
        "checklists": [{**_checklist_json(c), "warehouse_title": titles.get(c.warehouse_id, "")} for c in checks],
        "temperatures": [{"id": t.id, "warehouse_title": titles.get(t.warehouse_id, ""), "temp_c": t.temp_c,
                          "humidity_pct": t.humidity_pct, "out_of_range": bool(t.out_of_range), "created_at": _fmt(t.created_at)}
                         for t in temps],
        "repairs": [_repair_json(r) for r in reps],
    }
