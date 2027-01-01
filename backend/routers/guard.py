"""
Security guards in the KTM-WDC Ops app.

A guard works at one warehouse gate. They sign in with mobile number + PIN and can:
  - see the trucks expected at their gate (open gate passes),
  - scan a gate-pass QR, a stock sticker or type a truck number,
  - let goods in / out (or refuse) - the same gate-pass step the in-charge does,
  - press and hold SOS (the app sends it only after a 3-second hold),
  - see what they did today.

Guards are added by their security agency (website), by the warehouse in-charge (Ops app,
for in-house guards) or by KTM-WDC admin.

Guard endpoints (guard token):
  POST /api/guard/login                 mobile + PIN -> token
  GET  /api/guard/me                    guard, warehouse, today's counts
  GET  /api/guard/gate                  trucks expected now + done today
  GET  /api/guard/scan?code=            what a scanned code is
  POST /api/guard/passes/{id}/decide    {decision: ALLOW | REFUSE, note}
  POST /api/guard/sticker-check         {code} record that a sticker was checked at the gate
  POST /api/guard/sos                   {kind, note, lat, lng}
  GET  /api/guard/log                   last 7 days of gate actions
Managers (in-charge of the site, admin, the guard's agency):
  GET  /api/guard/manage                guards at my warehouses
  POST /api/guard/manage                add a guard with a PIN
  POST /api/guard/manage/{id}/pin       set a new PIN
  POST /api/guard/manage/{id}/active    {is_active}
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from jwt.exceptions import PyJWTError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import (
    create_access_token, find_record_by_phone, get_password_hash, oauth2_scheme, require_roles, validate_login_pin,
    verify_password,
)
from backend.config import settings
from backend.database import get_db
from backend.models import (
    GatePass, GuardGateLog, GuardPersonnel, HandlingCharge, IncidentReport, IncidentSeverity, SecurityAgency, User, UserRole, Warehouse,
    WarehouseInchargeAssignment,
)

router = APIRouter(prefix="/api/guard", tags=["Security guard (Ops app)"])

NPT = timedelta(hours=5, minutes=45)
MANAGERS = [UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN, UserRole.SECURITY_AGENCY]
SOS_KINDS = ("FIRE", "THEFT", "MEDICAL", "ATTACK", "OTHER")


def _today_start_utc() -> datetime:
    npt_now = datetime.utcnow() + NPT
    return datetime(npt_now.year, npt_now.month, npt_now.day) - NPT


def _t(dt) -> str:
    return (dt + NPT).strftime("%I:%M %p").lstrip("0") if dt else ""


def _token(gp_id: int) -> str:
    return f"GP-2083-{gp_id:04d}"


# ---------------------------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------------------------
def require_guard(request: Request, token: Optional[str] = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> GuardPersonnel:
    if not token:
        raise HTTPException(status_code=401, detail="Please sign in with your mobile number and PIN.")
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except PyJWTError:
        raise HTTPException(status_code=401, detail="Your sign-in has expired. Please sign in again.")
    gid = payload.get("guard_id")
    if not gid or payload.get("kind") != "guard":
        raise HTTPException(status_code=401, detail="This screen is for security guards.")
    g = db.query(GuardPersonnel).filter(GuardPersonnel.id == int(gid)).first()
    if not g or not g.is_active:
        raise HTTPException(status_code=403, detail="Your guard account is switched off. Ask your supervisor.")
    from backend.auth_utils import still_signed_in
    if not still_signed_in(g, payload):
        raise HTTPException(status_code=401, detail="Your PIN was changed. Please sign in with the new PIN.")
    return g


class GuardLoginIn(BaseModel):
    phone_number: str
    pin: str


def _site(db: Session, g: GuardPersonnel) -> Warehouse:
    wh = db.query(Warehouse).filter(Warehouse.id == g.assigned_warehouse_id).first() if g.assigned_warehouse_id else None
    if not wh:
        raise HTTPException(status_code=400, detail="You are not posted at a warehouse yet. Ask your supervisor.")
    return wh


def _guard_json(db: Session, g: GuardPersonnel) -> dict:
    wh = db.query(Warehouse).filter(Warehouse.id == g.assigned_warehouse_id).first() if g.assigned_warehouse_id else None
    agency = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first() if g.agency_id else None
    incharges = []
    if wh:
        for a in db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.warehouse_id == wh.id,
                                                              WarehouseInchargeAssignment.is_active == True).all():  # noqa: E712
            u = db.query(User).filter(User.id == a.incharge_id).first()
            if u:
                incharges.append({"name": u.full_name, "phone": u.phone_number})
    return {
        "id": g.id, "full_name": g.guard_name, "phone_number": g.phone_number, "shift_type": g.shift_type,
        "profile_photo_url": g.profile_photo_url, "agency_name": agency.agency_name if agency else "In-house guard",
        "agency_phone": agency.emergency_contact_phone if agency else None,
        "warehouse": {"id": wh.id, "title": wh.title, "address": ", ".join(x for x in [wh.neighborhood_landmark, wh.municipality] if x),
                      "latitude": wh.latitude, "longitude": wh.longitude} if wh else None,
        "incharges": incharges,
        "owner_phone": wh.owner.phone_number if (wh and wh.owner) else None,
    }


@router.post("/login")
def guard_login(payload: GuardLoginIn, db: Session = Depends(get_db)):
    phone = (payload.phone_number or "").strip()
    g = None
    for cand in db.query(GuardPersonnel).filter(GuardPersonnel.login_pin_hash.isnot(None)).all():
        if _phone_key(cand.phone_number) == _phone_key(phone):
            g = cand
            break
    if not g or not verify_password((payload.pin or "").strip(), g.login_pin_hash):
        raise HTTPException(status_code=401, detail="Wrong mobile number or PIN. Your supervisor or in-charge sets your PIN.")
    if not g.is_active:
        raise HTTPException(status_code=403, detail="Your guard account is switched off. Ask your supervisor.")
    g.last_login_at = datetime.utcnow()
    db.commit()
    token = create_access_token({"sub": f"guard_{g.id}", "guard_id": g.id, "kind": "guard"}, expires_delta=timedelta(days=30))
    return {"access_token": token, "token_type": "bearer", "guard": _guard_json(db, g)}


def _phone_key(p) -> str:
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else d


@router.get("/me")
def guard_me(g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    start = _today_start_utc()
    rows = db.query(GuardGateLog).filter(GuardGateLog.guard_id == g.id, GuardGateLog.created_at >= start).all()
    out = _guard_json(db, g)
    out["today"] = {"let_in": sum(r.action == "LET_IN" for r in rows), "let_out": sum(r.action == "LET_OUT" for r in rows),
                    "refused": sum(r.action == "REFUSED" for r in rows), "stickers": sum(r.action.startswith("STICKER") for r in rows)}
    return out


class PhotoIn(BaseModel):
    photo_url: Optional[str] = None


@router.post("/profile-photo")
def guard_photo(payload: PhotoIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.auth_utils import clean_photo_url
    g.profile_photo_url = clean_photo_url(payload.photo_url) if payload.photo_url else None
    db.commit()
    return {"message": "Photo saved.", "profile_photo_url": g.profile_photo_url}


# ---------------------------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------------------------
def _pass_card(db: Session, gp: GatePass) -> dict:
    from backend.routers.app_home import _pass_brief
    b = _pass_brief(db, gp)
    inward = (gp.pass_type or "").upper() == "INWARD"
    b["direction"] = "IN" if inward else "OUT"
    b["created_time"] = _t(gp.created_at)
    b["loaded"] = bool(getattr(gp, "loaded_at", None))
    if not inward and not b["loaded"]:
        from backend.services.stock_rules import ready_to_leave
        why = ready_to_leave(db, gp)
        b["loaded"] = why is None
        b["wait_reason"] = why
    if not inward and b["loaded"]:
        from backend.services.handling import unpaid_reason
        unpaid = unpaid_reason(db, gp)
        if unpaid:  # "loaded" off also stops the older Ops app from offering the slide
            b["loaded"], b["wait_reason"], b["unpaid"] = False, unpaid, True
    if b.get("action"):
        if not inward and not b["loaded"]:
            b["action"] = None
        else:
            b["action"] = {"label": "Slide to let in" if inward else "Slide to let out", "kind": "approve_pass"}
    return b


def _log_json(db: Session, r: GuardGateLog) -> dict:
    return {"id": r.id, "action": r.action, "time": _t(r.created_at), "date": (r.created_at + NPT).strftime("%Y-%m-%d") if r.created_at else "",
            "pass_token": _token(r.gate_pass_id) if r.gate_pass_id else None, "vehicle_plate": r.vehicle_plate,
            "code": r.code, "note": r.note}


@router.get("/gate")
def guard_gate(g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.services.notification_sla_service import sweep_expired_sla_and_gate_passes
    wh = _site(db, g)
    sweep_expired_sla_and_gate_passes(db)
    open_passes = (db.query(GatePass).filter(GatePass.warehouse_id == wh.id, GatePass.status == "PENDING")
                   .order_by(GatePass.created_at.asc()).limit(60).all())
    done = (db.query(GuardGateLog).filter(GuardGateLog.guard_id == g.id, GuardGateLog.created_at >= _today_start_utc())
            .order_by(GuardGateLog.id.desc()).limit(40).all())
    # An inbound truck already let in is the in-charge's job now (counting the goods), not the gate's.
    cards = [_pass_card(db, p) for p in open_passes if not ((p.pass_type or "").upper() == "INWARD" and p.arrived_at)]
    return {
        "warehouse": {"id": wh.id, "title": wh.title},
        "coming_in": [c for c in cards if c["direction"] == "IN"],
        "going_out": [c for c in cards if c["direction"] == "OUT"],
        "done_today": [_log_json(db, r) for r in done],
        # Unloaded trucks still inside whose unloading is not paid: do not let them leave
        "hold": [{"pass_token": _token(c.gate_pass_id), "vehicle_plate": c.gate_pass.vehicle_plate, "amount_npr": c.amount_npr}
                 for c in db.query(HandlingCharge).filter(HandlingCharge.warehouse_id == wh.id, HandlingCharge.status == "DUE",
                                                          HandlingCharge.direction == "IN").order_by(HandlingCharge.id).limit(30).all()],
    }


@router.get("/scan")
def guard_scan(code: str, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.routers.app_home import lookup_code
    wh = _site(db, g)
    try:
        hit = lookup_code(db, [wh.id], code)
    except HTTPException as e:
        if e.status_code == 404 and "another warehouse" in str(e.detail):
            db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action="STICKER_WRONG_SITE", code=(code or "")[:255],
                                note="Sticker belongs to another warehouse"))
            db.commit()
        raise
    if hit["kind"] == "GATE_PASS":
        gp = db.query(GatePass).filter(GatePass.id == hit["id"]).first()
        return {"kind": "GATE_PASS", "matched_by": hit.get("matched_by"), **_pass_card(db, gp)}
    if hit["kind"] == "STOCK_UNIT":
        # Guards only check stickers; counting and bays stay with the in-charge.
        out_pass = (db.query(GatePass).filter(GatePass.warehouse_id == wh.id, GatePass.pass_type == "OUTWARD",
                                              GatePass.status.in_(("PENDING", "COMPLETED")),
                                              GatePass.created_at >= datetime.utcnow() - timedelta(days=2),
                                              GatePass.client_id == _unit_client(db, hit["code"]))
                    .order_by(GatePass.id.desc()).first())
        hit["action"] = {"label": "Slide: sticker checked", "kind": "sticker_ok"}
        hit["outward_pass"] = _token(out_pass.id) if out_pass else None
        hit["warning"] = None if out_pass else "No going-out pass for this client in the last 2 days. Do not let these goods leave - call the in-charge."
        return hit
    # Truck with no pass
    hit["action"] = None
    hit["message"] = "No gate pass for this truck. Do not let it in or out. Call the in-charge."
    return hit


def _unit_client(db: Session, code) -> Optional[int]:
    from backend.models import InventoryUnit
    u = db.query(InventoryUnit).filter(InventoryUnit.qr_code_hash == code).first()
    return u.stock_item.client_id if (u and u.stock_item) else None


class DecideIn(BaseModel):
    decision: str            # ALLOW or REFUSE
    note: Optional[str] = Field(None, max_length=300)
    skip_box_scan_reason: Optional[str] = Field(None, max_length=300)  # let out without scanning every box (recorded)


def _actor_user(db: Session, g: GuardPersonnel, wh: Warehouse) -> User:
    """The account recorded on the gate pass and stock lines for a guard's decision (the remarks name the guard):
    the site's in-charge, else whoever added the guard, else the guard's agency, else the warehouse owner."""
    a = db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.warehouse_id == wh.id,
                                                     WarehouseInchargeAssignment.is_active == True).first()  # noqa: E712
    if a:
        u = db.query(User).filter(User.id == a.incharge_id).first()
        if u:
            return u
    if g.added_by_user_id:
        u = db.query(User).filter(User.id == g.added_by_user_id).first()
        if u:
            return u
    if g.agency_id:
        ag = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first()
        if ag and ag.user:
            return ag.user
    return wh.owner or db.query(User).filter(User.role == UserRole.SUPERADMIN).first()


@router.post("/passes/{pass_id}/decide")
def guard_decide(pass_id: int, payload: DecideIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.routers.incharge import process_existing_gate_pass
    from backend.schemas import GatePassProcessRequest
    wh = _site(db, g)
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp or gp.warehouse_id != wh.id:
        raise HTTPException(status_code=404, detail="This gate pass is not for your gate.")
    decision = (payload.decision or "").upper()
    if decision not in ("ALLOW", "REFUSE"):
        raise HTTPException(status_code=400, detail="decision must be ALLOW or REFUSE.")
    note = (payload.note or "").strip()
    if decision == "REFUSE" and len(note) < 3:
        raise HTTPException(status_code=400, detail="Write why you refused (for example: wrong truck, goods do not match).")
    inward = (gp.pass_type or "").upper() == "INWARD"
    who = f"guard {g.guard_name} ({g.phone_number})"
    remarks = (f"Let {'in' if inward else 'out'} at gate by {who}" if decision == "ALLOW" else f"Refused at gate by {who}: {note}")
    if decision == "ALLOW" and note:
        remarks += f" - {note}"
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"{_token(gp.id)} is already {str(gp.status).lower()}.")
    from backend.services.notification_sla_service import create_client_notification
    from backend.services.stock_rules import pass_progress
    if inward and gp.arrived_at:
        raise HTTPException(status_code=400, detail=f"{_token(gp.id)} is already let in. The in-charge is checking the goods.")
    if decision == "ALLOW" and inward:
        # Letting the truck in does NOT check the goods in: the in-charge scans or counts them first.
        if not gp.arrived_at:
            gp.arrived_at = datetime.utcnow()
        gp.remarks = f"{gp.remarks or ''} | {remarks}".strip(" |")[:1000]
        from backend.services.tell import tell_truck_arrived
        tell_truck_arrived(db, gp)
        db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action="LET_IN", gate_pass_id=gp.id, vehicle_plate=gp.vehicle_plate,
                            note=note or None))
        for a in db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.warehouse_id == wh.id,
                                                              WarehouseInchargeAssignment.is_active == True).all():  # noqa: E712
            create_client_notification(db, a.incharge_id, "GUARD_GATE", f"{_token(gp.id)} truck let in - check the goods",
                                       f"{remarks}. Truck {gp.vehicle_plate or '-'}. Count the goods and approve them, so the client can use them.",
                                       "GATE_PASS", gp.id)
        db.commit()
        return {"message": "Let in. The in-charge will now count the goods.", "status": gp.status, "action": "LET_IN"}
    if decision == "ALLOW" and not inward:
        # Guards don't count boxes: the in-charge loads the truck and taps Finish loading first.
        from backend.services.stock_rules import ready_to_leave
        why = ready_to_leave(db, gp)
        if why:
            raise HTTPException(status_code=400, detail=why + " Do not let it out yet. Call the in-charge.")
        from backend.services import handling
        handling.ensure_charge(db, gp)
        why = handling.unpaid_reason(db, gp)
        if why:
            raise HTTPException(status_code=400, detail=why + " Do not let it out yet.")
    res = process_existing_gate_pass(pass_id, GatePassProcessRequest(status="COMPLETED" if decision == "ALLOW" else "REJECTED",
                                                                     remarks=remarks),
                                     current_user=_actor_user(db, g, wh), db=db)
    action = ("LET_IN" if inward else "LET_OUT") if decision == "ALLOW" else "REFUSED"
    db.refresh(gp)
    if who not in (gp.remarks or ""):
        gp.remarks = f"{gp.remarks or ''} | {remarks}".strip(" |")[:1000]
    db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action=action, gate_pass_id=gp.id, vehicle_plate=gp.vehicle_plate,
                        note=note or None))
    # The in-charge of the site hears about it straight away
    for a in db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.warehouse_id == wh.id,
                                                          WarehouseInchargeAssignment.is_active == True).all():  # noqa: E712
        create_client_notification(db, a.incharge_id, "GUARD_GATE", f"{_token(gp.id)} {action.replace('_', ' ').lower()}",
                                   f"{remarks}. Truck {gp.vehicle_plate or '-'}.", "GATE_PASS", gp.id)
    db.commit()
    msg = {"LET_IN": "Let in. The in-charge has been told.", "LET_OUT": "Let out. The in-charge has been told.",
           "REFUSED": "Refused. The client and in-charge have been told."}[action]
    return {"message": msg, "status": res.get("status"), "action": action}


class StickerIn(BaseModel):
    code: str = Field(..., min_length=3, max_length=255)
    note: Optional[str] = Field(None, max_length=300)


@router.post("/sticker-check")
def guard_sticker_check(payload: StickerIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.routers.app_home import lookup_code
    wh = _site(db, g)
    hit = lookup_code(db, [wh.id], payload.code)
    if hit["kind"] != "STOCK_UNIT":
        raise HTTPException(status_code=400, detail="This is not a stock sticker.")
    db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action="STICKER_OK", code=hit["code"],
                        note=(payload.note or f"{hit.get('item_name') or ''} - {hit.get('client_name') or ''}").strip(" -")[:300]))
    db.commit()
    return {"message": "Sticker check saved."}


class GuardSosIn(BaseModel):
    kind: str = "OTHER"
    note: Optional[str] = Field(None, max_length=500)
    lat: Optional[float] = None
    lng: Optional[float] = None


def _sos_emails(warehouse_id: int, title: str, desc: str, rows: list) -> None:
    from backend.database import SessionLocal
    from backend.services import notification_emails as em
    db = SessionLocal()
    try:
        em.site_alert(db, db.get(Warehouse, warehouse_id), f"[KTM-WDC] {title}", title, desc, rows, tone="#b91c1c")
    except Exception as e:
        print("SOS email not sent:", e)
    finally:
        db.close()


def _sos_without_site(db: Session, g: GuardPersonnel, payload: GuardSosIn) -> dict:
    """A guard who is not posted at a warehouse still gets help: the admins and the agency are told."""
    from backend.routers.incharge_tools import EMERGENCY_NUMBERS
    from backend.services.notification_sla_service import create_client_notification, notify_superadmins
    from backend.services.sms_service import send_sms
    where = f" Location: https://maps.google.com/?q={payload.lat},{payload.lng}" if payload.lat is not None else " Location not known."
    desc = f"SOS from security guard {g.guard_name} ({g.phone_number}), not posted at a warehouse. {(payload.note or '').strip()}{where}"
    notify_superadmins(db, "SOS", f"SOS from guard {g.guard_name}", desc)
    phones = {a.phone_number for a in db.query(User).filter(User.role == UserRole.SUPERADMIN).all() if a.phone_number}
    ag = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first() if g.agency_id else None
    if ag:
        create_client_notification(db, ag.user_id, "SOS", f"SOS from guard {g.guard_name}", desc)
        if ag.emergency_contact_phone:
            phones.add(ag.emergency_contact_phone)
    db.commit()
    for ph in phones:
        try:
            send_sms(db, ph, f"KTM-WDC {desc}"[:300], purpose="SOS")
        except Exception:
            pass
    return {"message": "SOS sent to KTM-WDC admin" + (" and your agency." if ag else "."), "incident_id": None,
            "emergency_numbers": EMERGENCY_NUMBERS}


@router.post("/sos")
def guard_sos(payload: GuardSosIn, background: BackgroundTasks, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.routers.incharge_tools import EMERGENCY_NUMBERS
    from backend.services.notification_sla_service import create_client_notification
    from backend.services.sms_service import send_sms
    wh = db.query(Warehouse).filter(Warehouse.id == g.assigned_warehouse_id).first() if g.assigned_warehouse_id else None
    if not wh:
        return _sos_without_site(db, g, payload)
    kind = (payload.kind or "OTHER").upper()
    kind = kind if kind in SOS_KINDS else "OTHER"
    lat = payload.lat if payload.lat is not None else wh.latitude
    lng = payload.lng if payload.lng is not None else wh.longitude
    maps = f"https://maps.google.com/?q={lat},{lng}"
    desc = (f"SOS from security guard {g.guard_name} ({g.phone_number}) - {kind}. "
            f"{(payload.note or '').strip()} Location: {maps}").strip()
    rep = IncidentReport(warehouse_id=wh.id, guard_id=g.id, incident_category=f"SOS_{kind}", severity=IncidentSeverity.CRITICAL,
                         description=desc, action_taken="SOS held for 3 seconds in the Ops app (guard)", admin_notified=True)
    db.add(rep)
    db.flush()
    from backend.services.tell import tell_sos
    phones = tell_sos(db, wh, rep, kind, f"SOS at {wh.title} (guard)", desc, by_guard=g.id)
    phones |= {a.phone_number for a in db.query(User).filter(User.role == UserRole.SUPERADMIN).all() if a.phone_number}
    if g.agency_id:
        ag = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first()
        if ag:
            if ag.emergency_contact_phone:
                phones.add(ag.emergency_contact_phone)
            create_client_notification(db, ag.user_id, "SOS", f"SOS at {wh.title} (guard)", desc, "INCIDENT", rep.id)
    db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action="SOS", note=f"{kind} {(payload.note or '')}".strip()[:500]))
    db.commit()      # saved and on everybody's phone before the slower SMS and emails go out
    for ph in phones:
        try:
            send_sms(db, ph, f"KTM-WDC SOS: {wh.title} - {kind}. Guard {g.guard_name} {g.phone_number}. {maps}", purpose="SOS")
        except Exception:
            pass
    background.add_task(_sos_emails, wh.id, f"SOS at {wh.title} (guard)", desc,
                        [("Type", kind), ("Guard", g.guard_name), ("Phone", g.phone_number), ("Note", payload.note), ("Map", maps)])
    return {"message": "SOS sent to the in-charge, warehouse owner, clients, guards and KTM-WDC admin.", "incident_id": rep.id,
            "emergency_numbers": EMERGENCY_NUMBERS}


class SosDetailsIn(BaseModel):
    kind: str = "OTHER"
    note: Optional[str] = Field(None, max_length=500)


@router.post("/sos/{incident_id}/details")
def guard_sos_details(incident_id: int, payload: SosDetailsIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    """After the SOS went out: what kind of emergency it is, and a short note."""
    rep = db.query(IncidentReport).filter(IncidentReport.id == incident_id, IncidentReport.guard_id == g.id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="SOS not found.")
    return add_sos_details(db, rep, payload.kind, payload.note, f"guard {g.guard_name}")


def add_sos_details(db: Session, rep: IncidentReport, kind: str, note: Optional[str], who: str) -> dict:
    from backend.services.tell import tell_sos
    kind = (kind or "OTHER").upper()
    kind = kind if kind in SOS_KINDS else "OTHER"
    rep.incident_category = f"SOS_{kind}"
    extra = f" | Update from {who}: {kind}. {(note or '').strip()}".rstrip()
    rep.description = ((rep.description or "") + extra)[:4000]
    wh = db.query(Warehouse).filter(Warehouse.id == rep.warehouse_id).first()
    if wh:
        tell_sos(db, wh, rep, kind, f"SOS update at {wh.title}: {kind}", extra.strip(" |"),
                 by_user=None if rep.guard_id else rep.incharge_id, by_guard=rep.guard_id, update=True)
    db.commit()
    return {"message": "Details added to the SOS."}


@router.get("/log")
def guard_log(g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    rows = (db.query(GuardGateLog).filter(GuardGateLog.guard_id == g.id,
                                          GuardGateLog.created_at >= datetime.utcnow() - timedelta(days=7))
            .order_by(GuardGateLog.id.desc()).limit(200).all())
    return {"items": [_log_json(db, r) for r in rows]}


# ---------------------------------------------------------------------------------------------
# Managers: in-charge (their sites), admin (all), security agency (their guards)
# ---------------------------------------------------------------------------------------------
def _manager_scope(db: Session, user: User):
    """(warehouse ids or None for all, agency or None)"""
    if user.role == UserRole.SUPERADMIN:
        return None, None
    if user.role == UserRole.SECURITY_AGENCY:
        ag = db.query(SecurityAgency).filter(SecurityAgency.user_id == user.id).first()
        if not ag:
            raise HTTPException(status_code=400, detail="Register your security agency first.")
        return None, ag
    from backend.routers.incharge import incharge_site_ids
    return incharge_site_ids(db, user), None


def _can_manage(db: Session, user: User, g: GuardPersonnel) -> bool:
    sites, ag = _manager_scope(db, user)
    if ag is not None:
        return g.agency_id == ag.id
    return sites is None or g.assigned_warehouse_id in sites


def _manage_json(db: Session, g: GuardPersonnel) -> dict:
    wh = db.query(Warehouse).filter(Warehouse.id == g.assigned_warehouse_id).first() if g.assigned_warehouse_id else None
    agency = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first() if g.agency_id else None
    last = db.query(GuardGateLog).filter(GuardGateLog.guard_id == g.id).order_by(GuardGateLog.id.desc()).first()
    return {"id": g.id, "full_name": g.guard_name, "phone_number": g.phone_number, "shift_type": g.shift_type,
            "is_active": bool(g.is_active), "has_pin": bool(g.login_pin_hash), "warehouse_id": g.assigned_warehouse_id,
            "warehouse_title": wh.title if wh else None, "agency_name": agency.agency_name if agency else "In-house",
            "last_seen": f"{(last.created_at + NPT).strftime('%Y-%m-%d')} {_t(last.created_at)}" if last else None}


@router.get("/manage")
def manage_list(current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    sites, ag = _manager_scope(db, current_user)
    q = db.query(GuardPersonnel)
    if ag is not None:
        q = q.filter(GuardPersonnel.agency_id == ag.id)
    elif sites is not None:
        q = q.filter(GuardPersonnel.assigned_warehouse_id.in_(sites or [-1]))
    return {"guards": [_manage_json(db, g) for g in q.order_by(GuardPersonnel.id.desc()).limit(300).all()]}


def clean_shift(v: Optional[str]) -> str:
    s = (v or "DAY").strip().upper()
    if s not in ("DAY", "NIGHT"):
        raise HTTPException(status_code=400, detail="Choose the shift: Day or Night.")
    return s


@router.get("/free")
def free_guards(current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    """Guards of the approved security agencies who have no warehouse now. An in-charge picks from this list."""
    _, ag = _manager_scope(db, current_user)
    q = (db.query(GuardPersonnel, SecurityAgency).join(SecurityAgency, SecurityAgency.id == GuardPersonnel.agency_id)
         .filter(SecurityAgency.is_verified.is_(True), GuardPersonnel.is_active.is_(True), GuardPersonnel.assigned_warehouse_id.is_(None)))
    if ag is not None:
        q = q.filter(SecurityAgency.id == ag.id)
    return {"guards": [{"id": g.id, "full_name": g.guard_name, "phone_number": g.phone_number, "agency_id": a.id, "agency_name": a.agency_name,
                        "agency_phone": a.emergency_contact_phone, "has_pin": bool(g.login_pin_hash), "profile_photo_url": g.profile_photo_url}
                       for g, a in q.order_by(SecurityAgency.agency_name, GuardPersonnel.guard_name).limit(500).all()]}


class AssignIn(BaseModel):
    warehouse_id: int
    shift_type: str


def _tell_agency(db: Session, g: GuardPersonnel, title: str, text: str) -> None:
    from backend.services.notification_sla_service import create_client_notification
    ag = db.query(SecurityAgency).filter(SecurityAgency.id == g.agency_id).first() if g.agency_id else None
    if ag and ag.user_id:
        create_client_notification(db, ag.user_id, "GUARD_POSTED", title, text, "GUARD", g.id)


@router.post("/manage/{guard_id}/assign")
def assign_free_guard(guard_id: int, payload: AssignIn, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    sites, ag = _manager_scope(db, current_user)
    shift = clean_shift(payload.shift_type)
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh or (sites is not None and wh.id not in sites):
        raise HTTPException(status_code=404, detail="Warehouse not found on your list.")
    g = (db.query(GuardPersonnel).join(SecurityAgency, SecurityAgency.id == GuardPersonnel.agency_id)
         .filter(GuardPersonnel.id == guard_id, SecurityAgency.is_verified.is_(True), GuardPersonnel.is_active.is_(True)).first())
    if not g or (ag is not None and g.agency_id != ag.id):
        raise HTTPException(status_code=404, detail="Pick a guard of a listed security agency.")
    # Two in-charges may pick the same guard in the same moment: only the first one gets them.
    n = db.query(GuardPersonnel).filter(GuardPersonnel.id == g.id, GuardPersonnel.assigned_warehouse_id.is_(None)).update(
        {"assigned_warehouse_id": wh.id, "shift_type": shift}, synchronize_session=False)
    if not n:
        db.rollback()
        raise HTTPException(status_code=409, detail="This guard already has a warehouse. Pick another one.")
    db.refresh(g)
    from backend.services.push_service import queue_push
    words = f"{wh.title}, {shift.lower()} shift"
    queue_push(db, "You have a new place of duty", words, guard_ids=[g.id], data={"kind": "post"})
    _tell_agency(db, g, f"{g.guard_name} has a new place of duty", f"{words}. Chosen by {current_user.full_name}.")
    db.commit()
    return {"message": f"{g.guard_name} now guards {wh.title} ({shift.lower()} shift).", "guard": _manage_json(db, g)}


class ShiftIn(BaseModel):
    shift_type: str


@router.post("/manage/{guard_id}/shift")
def change_shift(guard_id: int, payload: ShiftIn, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    g = db.query(GuardPersonnel).filter(GuardPersonnel.id == guard_id).first()
    if not g or not _can_manage(db, current_user, g):
        raise HTTPException(status_code=404, detail="Guard not found.")
    g.shift_type = clean_shift(payload.shift_type)
    from backend.services.push_service import queue_push
    queue_push(db, "Your shift changed", f"You now have the {g.shift_type.lower()} shift.", guard_ids=[g.id], data={"kind": "post"})
    db.commit()
    return {"message": f"{g.guard_name}: {g.shift_type.lower()} shift."}


@router.post("/manage/{guard_id}/release")
def release_guard(guard_id: int, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    """The guard leaves this warehouse and is free again for others."""
    g = db.query(GuardPersonnel).filter(GuardPersonnel.id == guard_id).first()
    if not g or not _can_manage(db, current_user, g) or not g.assigned_warehouse_id:
        raise HTTPException(status_code=404, detail="Guard not found at your warehouse.")
    if not g.agency_id:
        raise HTTPException(status_code=409, detail="This guard is not from an agency. Switch the guard off instead.")
    wh = db.query(Warehouse).filter(Warehouse.id == g.assigned_warehouse_id).first()
    g.assigned_warehouse_id = None
    from backend.services.push_service import queue_push
    queue_push(db, "Your duty ended", f"You are no longer posted at {wh.title if wh else 'the warehouse'}.", guard_ids=[g.id], data={"kind": "post"})
    _tell_agency(db, g, f"{g.guard_name} is free again", f"No longer posted at {wh.title if wh else 'the warehouse'}.")
    db.commit()
    return {"message": f"{g.guard_name} was taken off {wh.title if wh else 'the warehouse'}."}


class GuardCreateIn(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=255)
    phone_number: str = Field(..., min_length=7, max_length=50)
    warehouse_id: int
    pin: str
    shift_type: str = "DAY"


def _phone_taken(db: Session, phone: str, except_id: Optional[int] = None) -> bool:
    key = _phone_key(phone)
    for g in db.query(GuardPersonnel).filter(GuardPersonnel.login_pin_hash.isnot(None)).all():
        if g.id != except_id and _phone_key(g.phone_number) == key:
            return True
    return False


@router.post("/manage")
def manage_create(payload: GuardCreateIn, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    sites, ag = _manager_scope(db, current_user)
    if sites is not None:
        raise HTTPException(status_code=403, detail="In-charges do not add guards any more. Pick a free guard of a listed security agency. (Update your app to see the list.)")
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    pin = validate_login_pin(payload.pin)
    if _phone_taken(db, payload.phone_number):
        raise HTTPException(status_code=400, detail="A guard with this mobile number already has an app PIN.")
    g = GuardPersonnel(agency_id=ag.id if ag else None, guard_name=payload.full_name.strip(), phone_number=payload.phone_number.strip(),
                       assigned_warehouse_id=wh.id, shift_type=clean_shift(payload.shift_type), is_active=True,
                       login_pin_hash=get_password_hash(pin), added_by_user_id=current_user.id)
    db.add(g)
    db.commit()
    return {"message": f"{g.guard_name} can now sign in to the KTM-WDC Ops app as a guard with this mobile number and PIN.",
            "guard": _manage_json(db, g)}


class PinIn(BaseModel):
    pin: str


@router.post("/manage/{guard_id}/pin")
def manage_pin(guard_id: int, payload: PinIn, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    g = db.query(GuardPersonnel).filter(GuardPersonnel.id == guard_id).first()
    if not g or not _can_manage(db, current_user, g):
        raise HTTPException(status_code=404, detail="Guard not found.")
    pin = validate_login_pin(payload.pin)
    if _phone_taken(db, g.phone_number, except_id=g.id):
        raise HTTPException(status_code=400, detail="Another guard with this mobile number already has an app PIN.")
    g.login_pin_hash = get_password_hash(pin)
    db.commit()
    return {"message": f"New PIN saved for {g.guard_name}."}


class ActiveIn(BaseModel):
    is_active: bool


@router.post("/manage/{guard_id}/active")
def manage_active(guard_id: int, payload: ActiveIn, current_user: User = Depends(require_roles(MANAGERS)), db: Session = Depends(get_db)):
    g = db.query(GuardPersonnel).filter(GuardPersonnel.id == guard_id).first()
    if not g or not _can_manage(db, current_user, g):
        raise HTTPException(status_code=404, detail="Guard not found.")
    g.is_active = bool(payload.is_active)
    db.commit()
    return {"message": f"{g.guard_name} is now {'on duty (can sign in)' if g.is_active else 'switched off (cannot sign in)'}."}


@router.get("/passes/{pass_id}/boxes")
def guard_pass_boxes(pass_id: int, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    from backend.services.stock_rules import pass_progress
    wh = _site(db, g)
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp or gp.warehouse_id != wh.id:
        raise HTTPException(status_code=404, detail="This gate pass is not for your gate.")
    return pass_progress(db, gp)


class BoxScanIn(BaseModel):
    code: str = Field(..., min_length=3, max_length=255)


@router.post("/passes/{pass_id}/scan-box")
def guard_scan_box(pass_id: int, payload: BoxScanIn, g: GuardPersonnel = Depends(require_guard), db: Session = Depends(get_db)):
    """Scan each box (or pallet) as it goes onto / comes off a truck. Wrong boxes get a clear DO NOT LET OUT."""
    from backend.services.stock_rules import scan_box_for_pass
    wh = _site(db, g)
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp or gp.warehouse_id != wh.id:
        raise HTTPException(status_code=404, detail="This gate pass is not for your gate.")
    res = scan_box_for_pass(db, gp, payload.code, _actor_user(db, g, wh).id, f"guard {g.guard_name}")
    db.add(GuardGateLog(guard_id=g.id, warehouse_id=wh.id, action="BOX_OK" if res.get("ok") else "BOX_STOPPED",
                        gate_pass_id=gp.id, code=(payload.code or "")[:255], note=(res.get("message") or "")[:300]))
    db.commit()
    return res
