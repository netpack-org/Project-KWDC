"""
Partner warehouses: the partner's own page, and the admin's switch. Rules: services/partner.py.

GET  /api/partner/overview                                  my buildings, zones and staff
POST /api/partner/staff                                     add an in-charge of my own
PUT  /api/partner/staff/{id}                                change their buildings / switch the account off or on
POST /api/partner/staff/{id}/reset-password | /pin          new password | PIN for the Ops app
POST /api/partner/warehouses/{id}/zones/{zid}/share         share a zone with KTM-WDC, or keep it private
GET  /api/partner/warehouses/{id}/report?month=2026-12      monthly report (partner and admin)
POST /api/admin/warehouses/{id}/partner                     admin: the owner's own staff run this building, yes or no
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.auth_utils import find_record_by_phone, get_password_hash, require_roles, validate_login_pin
from backend.database import get_db
from backend.models import KycStatus, User, UserRole, Warehouse, WarehouseInchargeAssignment, WarehousePlace, WarehouseZone
from backend.services import partner

router = APIRouter(tags=["Partner warehouses"])
OWNER = [UserRole.PROPERTY_OWNER]
MAX_STAFF = 50


def _mine(db: Session, user: User, warehouse_id: int) -> Warehouse:
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh or not partner.is_partner_of(user, wh):
        raise HTTPException(status_code=404, detail="This is not one of the warehouses you run.")
    return wh


def _buildings(db: Session, user: User) -> list:
    return db.query(Warehouse).filter(Warehouse.owner_id == user.id, Warehouse.run_by_partner.is_(True)).order_by(Warehouse.id).all()


def _staff(db: Session, user: User, staff_id: int) -> User:
    s = partner.staff_of(db, user.id).filter(User.id == staff_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Staff member not found.")
    return s


def _new_password() -> str:
    from backend.routers.admin import _temp_password
    return _temp_password()


def _set_buildings(db: Session, staff: User, wanted: list) -> None:
    rows = db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.incharge_id == staff.id,
                                                        WarehouseInchargeAssignment.is_active.is_(True)).all()
    have = set()
    for a in rows:
        if a.warehouse_id in wanted and a.warehouse_id not in have:
            have.add(a.warehouse_id)
        else:
            a.is_active = False
    for wid in dict.fromkeys(wanted):
        if wid not in have:
            db.add(WarehouseInchargeAssignment(incharge_id=staff.id, warehouse_id=wid, is_active=True))
    from backend.services.tell import tell_new_duty
    tell_new_duty(db, staff.id, set(wanted) - have, {a.warehouse_id for a in rows} - set(wanted))


@router.get("/api/partner/overview")
def overview(current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    sites = _buildings(db, current_user)
    ids = [w.id for w in sites]
    places = dict(db.query(WarehousePlace.zone_id, func.count(WarehousePlace.id)).filter(
        WarehousePlace.warehouse_id.in_(ids or [-1])).group_by(WarehousePlace.zone_id).all())
    zones = {}
    for z in db.query(WarehouseZone).filter(WarehouseZone.warehouse_id.in_(ids or [-1])).order_by(WarehouseZone.code):
        zones.setdefault(z.warehouse_id, []).append({"id": z.id, "code": z.code, "name": z.name, "kind": z.kind,
                                                     "places": int(places.get(z.id, 0)), "shared": not z.is_private})
    people = partner.staff_of(db, current_user.id).order_by(User.id).all() if sites else []
    at = {}
    for uid, wid in db.query(WarehouseInchargeAssignment.incharge_id, WarehouseInchargeAssignment.warehouse_id).filter(
            WarehouseInchargeAssignment.incharge_id.in_([p.id for p in people] or [-1]), WarehouseInchargeAssignment.is_active.is_(True)).distinct():
        at.setdefault(uid, []).append(wid)
    return {
        "warehouses": [{"id": w.id, "title": w.title, "uses_bays": w.uses_bays, "zones": zones.get(w.id, [])} for w in sites],
        "staff": [{"id": p.id, "full_name": p.full_name, "email": p.email, "phone_number": p.phone_number, "is_active": bool(p.is_active),
                   "has_pin": bool(p.login_pin_hash), "warehouse_ids": sorted(at.get(p.id, []))} for p in people],
    }


class StaffIn(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=80, pattern=r"^[^<>\"'`&\\]+$")
    email: EmailStr
    phone_number: str = Field(..., pattern=r"^\s*\+?[0-9][0-9 \-]{6,18}\s*$")
    warehouse_ids: List[int] = Field(..., min_length=1, max_length=100)
    login_pin: Optional[str] = None


class StaffChange(BaseModel):
    warehouse_ids: Optional[List[int]] = Field(None, max_length=100)
    is_active: Optional[bool] = None


class PinIn(BaseModel):
    pin: str


@router.post("/api/partner/staff")
def add_staff(payload: StaffIn, current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    sites = [_mine(db, current_user, i) for i in payload.warehouse_ids]
    if partner.staff_of(db, current_user.id).count() >= MAX_STAFF:
        raise HTTPException(status_code=400, detail=f"You can have at most {MAX_STAFF} staff accounts. Ask KTM-WDC if you need more.")
    email, phone = str(payload.email).strip().lower(), payload.phone_number.strip()
    if db.query(User.id).filter(func.lower(User.email) == email).first():
        raise HTTPException(status_code=400, detail="An account with this email address already exists.")
    if db.query(User.id).filter(User.phone_number == phone).first() or find_record_by_phone(db, User, phone):
        raise HTTPException(status_code=400, detail="An account with this mobile number already exists.")
    pin = validate_login_pin(payload.login_pin) if (payload.login_pin or "").strip() else None
    raw = _new_password()
    s = User(email=email, phone_number=phone, full_name=payload.full_name.strip(), company_name=current_user.company_name or current_user.full_name,
             operating_location=sites[0].district or "Kathmandu Valley", hashed_password=get_password_hash(raw), role=UserRole.WAREHOUSE_INCHARGE,
             is_active=True, is_verified=True, kyc_status=KycStatus.VERIFIED, employer_id=current_user.id,
             login_pin_hash=get_password_hash(pin) if pin else None)
    db.add(s)
    db.flush()
    _set_buildings(db, s, [w.id for w in sites])
    db.commit()
    return {"message": f"{s.full_name} was added.", "staff_id": s.id, "email": s.email, "temporary_password": raw}


@router.put("/api/partner/staff/{staff_id}")
def change_staff(staff_id: int, payload: StaffChange, current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    s = _staff(db, current_user, staff_id)
    if payload.warehouse_ids is not None:
        _set_buildings(db, s, [_mine(db, current_user, i).id for i in payload.warehouse_ids])
    if payload.is_active is not None:
        s.is_active = payload.is_active
    db.commit()
    return {"message": f"{s.full_name} was changed." if s.is_active else f"{s.full_name} can no longer sign in."}


@router.post("/api/partner/staff/{staff_id}/reset-password")
def new_staff_password(staff_id: int, current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    s = _staff(db, current_user, staff_id)
    raw = _new_password()
    s.hashed_password = get_password_hash(raw)
    db.commit()
    return {"message": f"New password for {s.full_name}.", "email": s.email, "temporary_password": raw}


@router.post("/api/partner/staff/{staff_id}/pin")
def staff_pin(staff_id: int, payload: PinIn, current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    s = _staff(db, current_user, staff_id)
    s.login_pin_hash = get_password_hash(validate_login_pin(payload.pin))
    db.commit()
    return {"message": f"PIN set. {s.full_name} signs in to the Ops app with {s.phone_number} and this PIN."}


class ShareIn(BaseModel):
    shared: bool


@router.post("/api/partner/warehouses/{warehouse_id}/zones/{zone_id}/share")
def share(warehouse_id: int, zone_id: int, payload: ShareIn, current_user: User = Depends(require_roles(OWNER)), db: Session = Depends(get_db)):
    wh = _mine(db, current_user, warehouse_id)
    z = db.query(WarehouseZone).filter(WarehouseZone.id == zone_id, WarehouseZone.warehouse_id == wh.id).first()
    if not z:
        raise HTTPException(status_code=404, detail="Zone not found.")
    partner.share_zone(db, wh, z, payload.shared)
    db.commit()
    return {"message": f"Zone {z.code} is shared. KTM-WDC can lease its places to clients." if payload.shared else
            f"Zone {z.code} is private. Only you and your staff see it."}


@router.get("/api/partner/warehouses/{warehouse_id}/report")
def month_report(warehouse_id: int, month: Optional[str] = None,
                 current_user: User = Depends(require_roles(OWNER + [UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    if current_user.role == UserRole.SUPERADMIN:
        wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id, Warehouse.run_by_partner.is_(True)).first()
        if not wh:
            raise HTTPException(status_code=404, detail="This is not a partner warehouse.")
    else:
        wh = _mine(db, current_user, warehouse_id)
    return partner.report(db, wh, month)


class PartnerSwitch(BaseModel):
    run_by_partner: bool


@router.post("/api/admin/warehouses/{warehouse_id}/partner")
def set_partner(warehouse_id: int, payload: PartnerSwitch, current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if payload.run_by_partner and (not wh.owner or wh.owner.role != UserRole.PROPERTY_OWNER):
        raise HTTPException(status_code=400, detail="The owner of this warehouse has no property owner account, so no one could run it.")
    msg = partner.switch(db, wh, payload.run_by_partner)
    db.commit()
    return {"message": msg, "run_by_partner": bool(wh.run_by_partner)}
