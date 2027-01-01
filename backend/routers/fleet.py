"""
Fleet Partner & Telemetry Router
Supports:
1. Multi-Vehicle Fleet Roster (2-Wheelers, Pickups, Heavy Trucks, Container Trailers)
2. Multiple Assigned Drivers
3. Multi-Drop Freight Orders (up to 5 consignee stops)
4. Distance-Tiered Admin Margins (10%-15%) & 13% IRD VAT
5. Live GPS Telemetry Broadcast
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy import func
from sqlalchemy.orm import Session
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from pydantic import BaseModel
import json
import re
import jwt
from jwt.exceptions import PyJWTError
import secrets

from backend.config import settings
from backend.services.delivery_code import give_code
from backend.database import get_db
from backend.models import (
    Vehicle, Driver, DispatchOrder, DeliveryStop, User, UserRole,
    VehicleCategory, FreightStatus, TaxInvoice, PaymentStatus, KycStatus,
    FreightCounterOffer, PlatformConfig, DriverDismissedOrder, UserKycProfile
)
from backend.schemas import (
    VehicleCreate, VehicleUpdate, DriverCreate, DriverUpdate, ClientDispatchOrderCreate,
    DriverLoginRequest, DriverResetPinRequest, EmergencyReassignRequest,
    OperatorTypeUpdateRequest, DeliveryCompleteRequest,
    CounterOfferAcceptRequest,
    ForgotPinRequest, ResetPinOtpRequest
)
from backend.auth_utils import (
    require_user, require_roles, create_access_token, oauth2_scheme,
    find_record_by_phone, find_records_by_phone, phone_key, issue_pin_reset_otp, verify_pin_reset_otp, clean_photo_url, clean_paper_url, demo_code_ok
)
from backend.services.vat_service import generate_ird_tax_invoice
from backend.services.fare_service import calculate_freight_benchmark, get_platform_config
from backend.services.maps_service import calculate_road_distance, geocode_address
from backend.services import commission_limit
from backend.services import gate_pass_sync  # noqa: F401  (copies carrier onto linked gate passes)

router = APIRouter(prefix="/api/fleet", tags=["Fleet Partner & Logistics"])

def require_fleet_partner(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
) -> User:
    """Only fleet partners (truck owners) and the admin. Other accounts are refused and never changed:
    this used to turn any signed-in client, owner or in-charge into a fleet partner for good."""
    if current_user.role not in (UserRole.FLEET_PARTNER, UserRole.SUPERADMIN):
        raise HTTPException(status_code=403,
                            detail="This is for truck owners (fleet partners) only. Please sign in with your fleet partner account.")
    return current_user

def normalize_vehicle_category(val) -> VehicleCategory:
    if not val:
        return VehicleCategory.SIX_WHEELER
    if isinstance(val, VehicleCategory):
        return val
    s = str(val.value if hasattr(val, "value") else val).upper().replace("-", "_")
    mapping = {
        "TWO_WHEELER": VehicleCategory.TWO_WHEELER,
        "THREE_WHEELER": VehicleCategory.THREE_WHEELER,
        "MINI_TRUCK": VehicleCategory.MINI_TRUCK,
        "PICKUP": VehicleCategory.MEDIUM_PICKUP,
        "MEDIUM_PICKUP": VehicleCategory.MEDIUM_PICKUP,
        "HEAVY_TRUCK": VehicleCategory.SIX_WHEELER,
        "SIX_WHEELER": VehicleCategory.SIX_WHEELER,
        "TEN_WHEELER": VehicleCategory.TEN_WHEELER,
        "CONTAINER_TRAILER": VehicleCategory.CONTAINER_TRAILER,
        "TRAILER": VehicleCategory.CONTAINER_TRAILER,
    }
    return mapping.get(s, VehicleCategory.SIX_WHEELER)

MAX_PAGES = 8


def _pages(urls, single=None) -> list:
    """Clean photo links of a paper with several pages. Older apps send one link only (single)."""
    links = [u for u in (clean_paper_url(x) for x in (urls if urls is not None else [single])) if u]
    if len(links) > MAX_PAGES:
        raise HTTPException(status_code=400, detail=f"Please add at most {MAX_PAGES} pages.")
    return list(dict.fromkeys(links))


def _free_plate(db: Session, plate: str, keep_id: Optional[int] = None) -> None:
    """Stops when the plate is in use. A removed vehicle gives its plate back (the truck was sold or added again)."""
    v = db.query(Vehicle).filter(func.upper(Vehicle.license_plate) == plate.upper(), Vehicle.id != (keep_id or 0)).first()
    if v and not v.removed_at:
        raise HTTPException(status_code=400, detail="Vehicle with this license plate already registered.")
    if v:
        v.license_plate = f"{v.license_plate[:35]} (old {v.id})"
        db.flush()


def _free_driver(db: Session, phone: Optional[str] = None, licence: Optional[str] = None, keep_id: Optional[int] = None) -> None:
    """Stops when the mobile or licence belongs to a working driver. A removed driver gives them back,
    so the person can join another company."""
    held = find_records_by_phone(db, Driver, phone) if phone else []
    if licence:
        held = held + db.query(Driver).filter(func.upper(Driver.license_number) == licence.upper()).all()
    for d in held:
        if d.id == keep_id:
            continue
        if d.is_active:
            what = "driving license number" if licence and (d.license_number or "").upper() == licence.upper() else "mobile number"
            raise HTTPException(status_code=400, detail=f"A driver with this {what} is already registered.")
        d.phone_number, d.license_number = f"left-{d.id}", f"left-{d.id}"
        db.flush()


# Which licence category may drive which vehicle (Nepal). A bigger licence also covers the smaller four-wheelers.
LICENCES = {
    "A": ("Category A (Motorcycle / Courier Bike)", {"TWO_WHEELER"}),
    "K": ("Category K (Scooter / Moped)", {"TWO_WHEELER"}),
    "B": ("Category B (Van / Pickup / Light 4-Wheeler)", {"MEDIUM_PICKUP", "MINI_TRUCK"}),
    "C": ("Category C (Tempo / Auto-rickshaw)", {"THREE_WHEELER"}),
    "F": ("Category F (Minibus / Mini-Truck)", {"MEDIUM_PICKUP", "MINI_TRUCK"}),
    "G": ("Category G (Heavy / Multi-Axle Truck)", {"MEDIUM_PICKUP", "MINI_TRUCK", "SIX_WHEELER", "TEN_WHEELER", "CONTAINER_TRAILER"}),
    "H": ("Category H (Tractor / Trailer)", {"CONTAINER_TRAILER"}),
}


def licence_letters(text: Optional[str]) -> list:
    """'Category B (Van), Category F (...)' or 'B, F' -> ['B', 'F']"""
    return [k for k in LICENCES if re.search(rf"(?:^|,)\s*(?:category\s+)?{k}\b", text or "", re.I)]


def _clean_licences(text: Optional[str]) -> str:
    letters = licence_letters(text)
    return ", ".join(LICENCES[k][0] for k in letters) or LICENCES["B"][0]


def may_drive(licence: Optional[str], v: Vehicle) -> bool:
    return any(v.category.value in LICENCES[k][1] for k in licence_letters(licence))


def _check_vehicles_for(db: Session, owner_id: int, licence: str, vehicle_ids) -> list:
    """The vehicles are in this fleet and the driver's licence covers them."""
    ids = list(dict.fromkeys(int(i) for i in vehicle_ids if i))
    for i in ids:
        v = db.query(Vehicle).filter(Vehicle.id == i, Vehicle.fleet_partner_id == owner_id, Vehicle.removed_at.is_(None)).first()
        if not v:
            raise HTTPException(status_code=404, detail="Vehicle not found.")
        if not may_drive(licence, v):
            need = ", ".join(k for k, (_, types) in LICENCES.items() if v.category.value in types)
            raise HTTPException(status_code=400, detail=f"The licence does not cover {v.license_plate}. It needs licence category {need}. "
                                                        "Tick every category that is on the driver's licence.")
    return ids


def _no_trip_now(db: Session, what: str, *, vehicle_id: Optional[int] = None, driver_id: Optional[int] = None) -> None:
    """While a trip is running its vehicle and driver stay as they are."""
    x = DispatchOrder.vehicle_id == vehicle_id if vehicle_id else DispatchOrder.driver_id == driver_id
    o = db.query(DispatchOrder.id).filter(x, DispatchOrder.status.in_(ON_THE_ROAD)).first()
    if o:
        raise HTTPException(status_code=409, detail=f"This {what} is on a trip now (FRT-2083-{o[0]:04d}). You can change or remove it after the trip. "
                                                    "If it broke down, use 'Breakdown' on the trip.")


def _busy_now(db: Session, owner_id: int) -> tuple:
    rows = db.query(DispatchOrder.vehicle_id, DispatchOrder.driver_id).filter(
        DispatchOrder.fleet_partner_id == owner_id, DispatchOrder.status.in_(ON_THE_ROAD)).all()
    return {r[0] for r in rows}, {r[1] for r in rows}


ON_THE_ROAD = [FreightStatus.ASSIGNED, FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT]


def _my_vehicle(db: Session, user: User, vehicle_id: int) -> Vehicle:
    v = db.query(Vehicle).filter(Vehicle.id == vehicle_id, Vehicle.fleet_partner_id == user.id, Vehicle.removed_at.is_(None)).first()
    if not v:
        raise HTTPException(status_code=404, detail="Vehicle not found.")
    return v


def _my_driver(db: Session, user: User, driver_id: int) -> Driver:
    d = db.query(Driver).filter(Driver.id == driver_id, Driver.fleet_partner_id == user.id, Driver.is_active == True).first()  # noqa: E712
    if not d:
        raise HTTPException(status_code=404, detail="Driver not found.")
    return d


def _tell_admin_papers_changed(db: Session, user: User, what: str, names: list) -> None:
    from backend.services.notification_sla_service import notify_superadmins
    notify_superadmins(db, event_type="FLEET_PAPERS_CHANGED", title="Fleet details changed: please check",
                       message=f"{user.company_name or user.full_name} changed {', '.join(names)} of {what}.",
                       related_type="KYC", related_id=user.id)


@router.put("/vehicles/{vehicle_id}")
def update_vehicle(vehicle_id: int, payload: VehicleUpdate, current_user: User = Depends(require_fleet_partner), db: Session = Depends(get_db)):
    """The owner corrects a vehicle's details or adds new papers (e.g. after the yearly tax renewal)."""
    v = _my_vehicle(db, current_user, vehicle_id)
    _no_trip_now(db, "vehicle", vehicle_id=v.id)
    sent = payload.model_dump(exclude_unset=True)
    text = {k: (sent[k] or "").strip() for k in ("model_name", "license_plate", "bluebook_number") if k in sent}
    if any(not x for x in text.values()):
        raise HTTPException(status_code=400, detail="Model, number plate and bluebook number cannot be empty.")
    kg = sent.get("payload_capacity_kg")
    if "payload_capacity_kg" in sent and not (kg and kg > 0):
        raise HTTPException(status_code=400, detail="Enter how many kg it can carry.")
    cat = normalize_vehicle_category(sent["category"]) if sent.get("category") else v.category
    new_plate = text.get("license_plate", v.license_plate)
    if new_plate != v.license_plate or cat != v.category:
        _free_plate(db, new_plate, v.id)
    changed = [n for n, is_new in (
        ("the number plate", new_plate != v.license_plate), ("the type", cat != v.category),
        ("the bluebook number", text.get("bluebook_number", v.bluebook_number) != v.bluebook_number)) if is_new]
    v.category = cat
    for k, x in text.items():
        setattr(v, k, x)
    if kg:
        v.payload_capacity_kg = kg
    if "bluebook_photo_urls" in sent:
        pages = _pages(sent["bluebook_photo_urls"] or [])
        if pages != v.bluebook_pages:
            changed.append("the bluebook photos")
            v.bluebook_pages = pages
    if "insurance_photo_urls" in sent:
        pages = _pages(sent["insurance_photo_urls"] or [])
        if pages != v.insurance_pages:
            changed.append("the insurance papers")
            v.insurance_pages = pages
    db.commit()
    if changed:
        _tell_admin_papers_changed(db, current_user, f"vehicle {v.license_plate}", changed)
    return {"message": f"{v.license_plate} saved.", "vehicle_id": v.id}


@router.delete("/vehicles/{vehicle_id}")
def remove_vehicle(vehicle_id: int, current_user: User = Depends(require_fleet_partner), db: Session = Depends(get_db)):
    """Takes a vehicle out of the fleet. Its old trips and bills stay."""
    v = _my_vehicle(db, current_user, vehicle_id)
    _no_trip_now(db, "vehicle", vehicle_id=v.id)
    if db.query(DispatchOrder.id).filter(DispatchOrder.offered_vehicle_id == v.id, DispatchOrder.status == FreightStatus.REQUESTED).first():
        raise HTTPException(status_code=409, detail="A client is waiting for this vehicle. Accept or decline that booking first.")
    v.removed_at = datetime.utcnow()
    v.is_available = False
    v.current_lat = v.current_lng = None
    for d in db.query(Driver).filter(Driver.fleet_partner_id == current_user.id).all():
        if d.assigned_vehicle_id == v.id:
            d.assigned_vehicle_id = None
        if v.id in d.more_vehicle_ids:
            d.more_vehicle_ids = [i for i in d.more_vehicle_ids if i != v.id]
    db.query(FreightCounterOffer).filter(FreightCounterOffer.vehicle_id == v.id, FreightCounterOffer.status == "PENDING").update(
        {FreightCounterOffer.status: "WITHDRAWN"}, synchronize_session=False)
    db.commit()
    return {"message": f"{v.license_plate} was removed from your fleet."}


@router.put("/drivers/{driver_id}")
def update_driver(driver_id: int, payload: DriverUpdate, current_user: User = Depends(require_fleet_partner), db: Session = Depends(get_db)):
    d = _my_driver(db, current_user, driver_id)
    _no_trip_now(db, "driver", driver_id=d.id)
    sent = payload.model_dump(exclude_unset=True)
    need = {k: (sent[k] or "").strip() for k in ("full_name", "phone_number", "license_number", "citizenship_no") if k in sent}
    if any(not x for x in need.values()):
        raise HTTPException(status_code=400, detail="Name, mobile, licence number and citizenship number cannot be empty.")
    phone = need.get("phone_number", d.phone_number)
    if phone_key(phone) != phone_key(d.phone_number):
        if len(phone_key(phone)) < 7:
            raise HTTPException(status_code=400, detail="Enter a correct mobile number.")
        if _is_self_driver(d):
            raise HTTPException(status_code=400, detail="This is your own driver account. Ask KTM-WDC to change its mobile number.")
        _free_driver(db, phone=phone, keep_id=d.id)
    else:
        need.pop("phone_number", None)      # same number, only typed differently
    lic = need.get("license_number", d.license_number)
    if lic != d.license_number:
        _free_driver(db, licence=lic, keep_id=d.id)
    if sent.get("license_categories") is not None:
        if not licence_letters(", ".join(sent["license_categories"])):
            raise HTTPException(status_code=400, detail="Tick at least one licence category.")
        licence = _clean_licences(", ".join(sent["license_categories"]))
    else:
        licence = d.license_category
    main_id = sent["assigned_vehicle_id"] if "assigned_vehicle_id" in sent else d.assigned_vehicle_id
    more = sent["more_vehicle_ids"] if sent.get("more_vehicle_ids") is not None else d.more_vehicle_ids
    if "assigned_vehicle_id" in sent and sent["assigned_vehicle_id"] and sent["assigned_vehicle_id"] != d.assigned_vehicle_id:
        _my_vehicle(db, current_user, sent["assigned_vehicle_id"])
        _no_trip_now(db, "vehicle", vehicle_id=sent["assigned_vehicle_id"])
    if licence != d.license_category or main_id != d.assigned_vehicle_id or list(more) != d.more_vehicle_ids:
        more = [i for i in _check_vehicles_for(db, current_user.id, licence, [main_id, *more]) if i != main_id]
    changed = [n for k, n in (("full_name", "the name"), ("license_number", "the licence number"), ("citizenship_no", "the citizenship number"))
               if k in need and need[k] != getattr(d, k)]
    if licence != d.license_category:
        changed.append("the licence categories")
        d.license_category = licence
    d.more_vehicle_ids = more
    for k, x in need.items():
        setattr(d, k, x)
    if "assigned_vehicle_id" in sent:
        d.assigned_vehicle_id = sent["assigned_vehicle_id"]
    photos = {k: (clean_photo_url if k == "profile_photo_url" and sent[k] != d.profile_photo_url else clean_paper_url)(sent[k]) for k in ("license_photo_front_url", "license_photo_back_url", "id_doc_front_url", "id_doc_back_url",
                                                    "profile_photo_url") if k in sent}
    for k, x in photos.items():
        if x != getattr(d, k) and k != "profile_photo_url" and "the papers" not in changed:
            changed.append("the papers")
        setattr(d, k, x)
    if "license_photo_front_url" in photos:
        d.license_photo_url = photos["license_photo_front_url"]
    if "id_doc_front_url" in photos:
        d.citizenship_photo_url = photos["id_doc_front_url"]
    db.commit()
    if changed:
        _tell_admin_papers_changed(db, current_user, f"driver {d.full_name}", changed)
    return {"message": f"{d.full_name} saved.", "driver_id": d.id}


@router.delete("/drivers/{driver_id}")
def remove_driver(driver_id: int, current_user: User = Depends(require_fleet_partner), db: Session = Depends(get_db)):
    """The driver left: they are signed out at once. Their old trips stay."""
    d = _my_driver(db, current_user, driver_id)
    if _is_self_driver(d):
        raise HTTPException(status_code=409, detail="This is your own driver account, so it cannot be removed here.")
    _no_trip_now(db, "driver", driver_id=d.id)
    d.is_active = False
    d.more_vehicle_ids = None
    d.assigned_vehicle_id = None
    db.query(FreightCounterOffer).filter(FreightCounterOffer.driver_id == d.id, FreightCounterOffer.status == "PENDING").update(
        {FreightCounterOffer.status: "WITHDRAWN"}, synchronize_session=False)
    db.commit()
    return {"message": f"{d.full_name} was removed. They can no longer sign in to the Ops app."}


@router.post("/vehicles")
def register_vehicle(
    payload: VehicleCreate,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Registers a vehicle under the Fleet Partner's account with verified Bluebook."""
    pages, insurance = _pages(payload.bluebook_photo_urls, payload.bluebook_photo_url), _pages(payload.insurance_photo_urls)
    _free_plate(db, payload.license_plate)

    cat = normalize_vehicle_category(payload.category)
    vehicle = Vehicle(
        fleet_partner_id=current_user.id,
        category=cat,
        model_name=payload.model_name,
        license_plate=payload.license_plate,
        bluebook_number=payload.bluebook_number,
        payload_capacity_kg=payload.payload_capacity_kg,
        volume_capacity_cft=payload.volume_capacity_cft,
        is_verified=(current_user.kyc_status == KycStatus.VERIFIED),
        is_available=True
    )
    vehicle.bluebook_pages, vehicle.insurance_pages = pages, insurance
    db.add(vehicle)
    db.flush()
    if not vehicle.is_verified:
        from backend.services.notification_sla_service import notify_superadmins
        notify_superadmins(db, "FLEET_PAPERS_CHANGED", f"New vehicle to check: {vehicle.license_plate}",
                           f"{current_user.company_name or current_user.full_name} added a vehicle.", "VEHICLE", vehicle.id)
    db.commit()
    db.refresh(vehicle)
    return {"message": "Vehicle & Bluebook registered.", "vehicle_id": vehicle.id, "bluebook_photo_url": vehicle.bluebook_photo_url}

@router.get("/operator-profile")
def get_operator_profile(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Returns fleet operator settings and whether mode is INDEPENDENT_OWNER or COMMERCIAL_3PL."""
    raw_op_type = getattr(current_user, 'fleet_operator_type', None)
    needs_onboarding = (raw_op_type is None or raw_op_type == "UNCONFIGURED" or raw_op_type == "")
    op_type = raw_op_type if (raw_op_type in ("INDEPENDENT_OWNER", "COMMERCIAL_3PL")) else "COMMERCIAL_3PL"
    vehicles_count = db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).count()
    drivers_count = db.query(Driver).filter(Driver.fleet_partner_id == current_user.id, Driver.is_active == True).count()
    self_driver = db.query(Driver).filter(
        Driver.fleet_partner_id == current_user.id,
        Driver.phone_number == current_user.phone_number
    ).first()
    return {
        "user_id": current_user.id,
        "full_name": current_user.full_name,
        "company_name": current_user.company_name or current_user.full_name,
        "email": current_user.email,
        "phone_number": current_user.phone_number,
        "role": current_user.role.value,
        "operator_type": op_type,
        "needs_onboarding": bool(needs_onboarding),
        "needs_driver_kyc": (op_type == "INDEPENDENT_OWNER" and self_driver is None),
        "driver_pin": None,        # hashed: it can be changed, never read
        "is_configured": not bool(needs_onboarding),
        "vehicles_count": vehicles_count,
        "drivers_count": drivers_count
    }

@router.post("/operator-type")
def update_operator_type(
    payload: OperatorTypeUpdateRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Switches Fleet Partner between INDEPENDENT_OWNER and COMMERCIAL_3PL."""
    valid_types = ["INDEPENDENT_OWNER", "COMMERCIAL_3PL"]
    if payload.operator_type not in valid_types:
        raise HTTPException(status_code=400, detail="Operator type must be 'INDEPENDENT_OWNER' or 'COMMERCIAL_3PL'.")

    if current_user.role not in (UserRole.FLEET_PARTNER, UserRole.SUPERADMIN):
        current_user.role = UserRole.FLEET_PARTNER

    current_user.fleet_operator_type = payload.operator_type
    db.commit()

    existing_driver = None
    if payload.operator_type == "INDEPENDENT_OWNER":
        existing_driver = db.query(Driver).filter(
            Driver.fleet_partner_id == current_user.id,
            Driver.phone_number == current_user.phone_number
        ).first()

    needs_driver_kyc = (payload.operator_type == "INDEPENDENT_OWNER" and existing_driver is None)
    return {
        "message": f"Operator mode updated to {payload.operator_type}." + (
            " Please complete your Driver KYC & PIN setup to activate your cab account." if needs_driver_kyc else ""
        ),
        "operator_type": payload.operator_type,
        "needs_onboarding": False,
        "needs_driver_kyc": needs_driver_kyc,
        "driver_pin": None
    }

@router.get("/my-fleet")
def get_my_fleet(
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    vehicles = db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).all()
    drivers = db.query(Driver).filter(Driver.fleet_partner_id == current_user.id, Driver.is_active == True).all()
    busy_v, busy_d = _busy_now(db, current_user.id)

    return {
        "licence_types": [{"value": name, "label": name, "vehicles": sorted(types)} for name, types in LICENCES.values()],
        "operator_type": getattr(current_user, 'fleet_operator_type', 'COMMERCIAL_3PL') or 'COMMERCIAL_3PL',
        "vehicles": [
            {
                "id": v.id,
                "category": v.category.value,
                "model_name": v.model_name,
                "license_plate": v.license_plate,
                "bluebook_number": v.bluebook_number,
                "bluebook_photo_url": v.bluebook_photo_url,
                "bluebook_photo_urls": v.bluebook_pages,
                "insurance_photo_urls": v.insurance_pages,
                "is_verified": bool(v.is_verified),
                "payload_capacity_kg": v.payload_capacity_kg,
                "is_available": v.is_available,
                "on_trip": v.id in busy_v,
                "current_lat": v.current_lat,
                "current_lng": v.current_lng
            }
            for v in vehicles
        ],
        "drivers": [
            {
                "id": d.id,
                "full_name": d.full_name,
                "phone_number": d.phone_number,
                "license_number": d.license_number,
                "license_category": getattr(d, 'license_category', 'Category B'),
                "license_categories": [c.strip() for c in str(getattr(d, 'license_category', '') or '').split(',') if c.strip()],
                "id_document_type": getattr(d, 'id_document_type', 'CITIZENSHIP') or 'CITIZENSHIP',
                "citizenship_no": d.citizenship_no,
                "license_photo_front_url": getattr(d, 'license_photo_front_url', None) or getattr(d, 'license_photo_url', None),
                "license_photo_back_url": getattr(d, 'license_photo_back_url', None),
                "id_doc_front_url": getattr(d, 'id_doc_front_url', None) or getattr(d, 'citizenship_photo_url', None),
                "id_doc_back_url": getattr(d, 'id_doc_back_url', None),
                "profile_photo_url": getattr(d, 'profile_photo_url', None),
                "blood_group": getattr(d, 'blood_group', 'O+'),
                "emergency_contact_name": getattr(d, 'emergency_contact_name', None),
                "emergency_contact_phone": getattr(d, 'emergency_contact_phone', None),
                "is_standby": bool(getattr(d, 'is_standby', False)),
                "has_pin": bool(d.login_pin and d.login_pin != "1234"),
                "kyc_status": d.kyc_status.value if hasattr(d.kyc_status, 'value') else str(d.kyc_status),
                "assigned_vehicle_id": d.assigned_vehicle_id,
                "more_vehicle_ids": d.more_vehicle_ids,
                "on_trip": d.id in busy_d,
                "licence_ok": not d.assigned_vehicle or may_drive(d.license_category, d.assigned_vehicle),
            }
            for d in drivers
        ],
        "commission_limit": commission_limit.status_for(db, "FLEET", current_user.id),
    }

@router.post("/drivers")
def register_driver(
    payload: DriverCreate,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    lic_num = (payload.license_number or "").strip()
    if not lic_num:
        raise HTTPException(status_code=400, detail="Driving License number is mandatory for driver KYC.")

    from backend.auth_utils import validate_login_pin
    pin_val = validate_login_pin(payload.login_pin)

    doc_type = (payload.id_document_type or "CITIZENSHIP").strip().upper()
    if doc_type not in ("CITIZENSHIP", "NID"):
        doc_type = "CITIZENSHIP"

    # An older app does not send categories: then the vehicle is not compared with the licence.
    asked = bool(payload.license_categories) or "license_category" in payload.model_fields_set and bool(licence_letters(payload.license_category))
    cat_str = _clean_licences(payload.license_category)

    id_num = (payload.citizenship_no or "").strip() or "CTZ-VERIFIED"
    lic_front = (payload.license_photo_front_url or payload.license_photo_url or "").strip() or None
    lic_back = (payload.license_photo_back_url or "").strip() or None
    id_front = (payload.id_doc_front_url or payload.citizenship_photo_url or "").strip() or None
    id_back = (payload.id_doc_back_url or "").strip() or None
    photo = clean_photo_url(payload.profile_photo_url) if payload.profile_photo_url else None
    standby_flag = bool(payload.is_standby)

    existing_self = None
    if payload.is_self_driver:
        existing_self = db.query(Driver).filter(
            Driver.fleet_partner_id == current_user.id,
            Driver.phone_number == payload.phone_number.strip()
        ).first()

    _free_driver(db, payload.phone_number.strip(), lic_num, existing_self.id if existing_self else None)
    bluebook, insurance = _pages(payload.bluebook_photo_urls, payload.bluebook_photo_url), _pages(payload.insurance_photo_urls)

    # Handle inline Vehicle + Bluebook registration for Individual Drivers
    assigned_veh_id = payload.assigned_vehicle_id
    inline_plate = (payload.vehicle_license_plate or "").strip()
    inline_bluebook = (payload.bluebook_number or "").strip()
    if inline_plate and inline_bluebook:
        existing_veh = db.query(Vehicle).filter(Vehicle.license_plate == inline_plate).first()
        if existing_veh and (existing_veh.fleet_partner_id != current_user.id or existing_veh.removed_at):
            _free_plate(db, inline_plate)
            existing_veh = None
        if existing_veh:
            existing_veh.bluebook_number = inline_bluebook
            if bluebook:
                existing_veh.bluebook_pages = bluebook
            if insurance:
                existing_veh.insurance_pages = insurance
            if payload.vehicle_model_name:
                existing_veh.model_name = payload.vehicle_model_name.strip()
            assigned_veh_id = existing_veh.id
        else:
            veh_cat = normalize_vehicle_category(payload.vehicle_category or VehicleCategory.MINI_TRUCK)
            new_veh = Vehicle(
                fleet_partner_id=current_user.id,
                category=veh_cat,
                model_name=(payload.vehicle_model_name or "Commercial Vehicle").strip(),
                license_plate=inline_plate,
                bluebook_number=inline_bluebook,
                payload_capacity_kg=float(payload.payload_capacity_kg or 1500.0),
                is_verified=(current_user.kyc_status == KycStatus.VERIFIED),
                is_available=True,
            )
            new_veh.bluebook_pages, new_veh.insurance_pages = bluebook, insurance
            db.add(new_veh)
            db.commit()
            db.refresh(new_veh)
            assigned_veh_id = new_veh.id

    is_ind_mode = (getattr(current_user, "fleet_operator_type", None) == "INDEPENDENT_OWNER") or bool(payload.is_self_driver)
    if is_ind_mode and current_user.kyc_status != KycStatus.VERIFIED:
        has_veh = assigned_veh_id or (db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).count() > 0)
        if not has_veh:
            raise HTTPException(
                status_code=400,
                detail="Individual Driver KYC requires Driving License, Vehicle details (plate/model/category), and Nepal Bluebook number/document."
            )

    more_ids = []
    if existing_self:
        _no_trip_now(db, "driver", driver_id=existing_self.id)
    if asked:
        more_ids = [i for i in _check_vehicles_for(db, current_user.id, cat_str, [assigned_veh_id, *(payload.more_vehicle_ids or [])]) if i != assigned_veh_id]
    elif assigned_veh_id:
        _my_vehicle(db, current_user, assigned_veh_id)

    owner_is_verified = (current_user.kyc_status == KycStatus.VERIFIED)
    target_kyc_status = KycStatus.VERIFIED if owner_is_verified else KycStatus.UNDER_REVIEW

    if existing_self:
        driver = existing_self
        driver.assigned_vehicle_id = assigned_veh_id
        driver.full_name = payload.full_name.strip()
        driver.license_number = lic_num
        driver.license_category = cat_str
        driver.more_vehicle_ids = more_ids
        driver.id_document_type = doc_type
        driver.citizenship_no = id_num
        driver.license_photo_url = lic_front
        driver.license_photo_front_url = lic_front
        driver.license_photo_back_url = lic_back
        driver.citizenship_photo_url = id_front
        driver.id_doc_front_url = id_front
        driver.id_doc_back_url = id_back
        if photo:
            driver.profile_photo_url = photo
        driver.blood_group = payload.blood_group or "O+"
        driver.emergency_contact_name = payload.emergency_contact_name
        driver.emergency_contact_phone = payload.emergency_contact_phone
        driver.has_clean_traffic_record = payload.has_clean_traffic_record if payload.has_clean_traffic_record is not None else True
        driver.is_standby = standby_flag
        driver.login_pin = pin_val
        driver.kyc_status = target_kyc_status
        driver.is_active = True
        db.commit()
        db.refresh(driver)
    else:
        driver = Driver(
            fleet_partner_id=current_user.id,
            assigned_vehicle_id=assigned_veh_id,
            full_name=payload.full_name.strip(),
            phone_number=payload.phone_number.strip(),
            license_number=lic_num,
            license_category=cat_str,
            id_document_type=doc_type,
            citizenship_no=id_num,
            license_photo_url=lic_front,
            license_photo_front_url=lic_front,
            license_photo_back_url=lic_back,
            citizenship_photo_url=id_front,
            id_doc_front_url=id_front,
            id_doc_back_url=id_back,
            profile_photo_url=photo,
            blood_group=payload.blood_group or "O+",
            emergency_contact_name=payload.emergency_contact_name,
            emergency_contact_phone=payload.emergency_contact_phone,
            has_clean_traffic_record=payload.has_clean_traffic_record if payload.has_clean_traffic_record is not None else True,
            is_standby=standby_flag,
            login_pin=pin_val,
            kyc_status=target_kyc_status,
            is_active=True
        )
        driver.more_vehicle_ids = more_ids
        db.add(driver)
        db.commit()
        db.refresh(driver)

    if is_ind_mode and not owner_is_verified:
        profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == current_user.id).first()
        if not profile:
            profile = UserKycProfile(user_id=current_user.id, role=current_user.role.value, kyc_status=KycStatus.UNDER_REVIEW)
            db.add(profile)
        profile.citizenship_number = id_num
        profile.citizenship_front_url = id_front
        profile.citizenship_back_url = id_back
        profile.fleet_operator_reg_no = f"LIC:{lic_num}" + (f" | PLATE:{inline_plate}" if inline_plate else "")
        if inline_bluebook:
            profile.fleet_operator_pan_vat = f"BB:{inline_bluebook}"
        profile.fleet_operator_doc_url = bluebook[0] if bluebook else lic_front
        profile.kyc_status = KycStatus.UNDER_REVIEW
        current_user.kyc_status = KycStatus.UNDER_REVIEW
        db.commit()

    return {
        "message": f"Driver '{driver.full_name}' KYC saved and PIN {pin_val} activated.",
        "driver_id": driver.id,
        "full_name": driver.full_name,
        "phone_number": driver.phone_number,
        "login_pin": pin_val,
        "driver_pin": pin_val,
        "driver_app_url": "/driver",
        "license_category": driver.license_category,
        "id_document_type": driver.id_document_type,
        "is_standby": bool(driver.is_standby),
        "kyc_status": driver.kyc_status.value
    }

@router.post("/drivers/{driver_id}/reset-pin")
def reset_driver_pin(
    driver_id: int,
    payload: DriverResetPinRequest,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Fleet manager updates access PIN for a rostered driver."""
    driver = db.query(Driver).filter(Driver.id == driver_id).first()
    if not driver:
        raise HTTPException(status_code=404, detail="Driver not found.")
    if driver.fleet_partner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized to modify this driver's credentials.")

    from backend.auth_utils import validate_login_pin
    pin = validate_login_pin(payload.new_pin)
    driver.login_pin = pin
    db.commit()
    return {
        "message": f"Access PIN for driver '{driver.full_name}' successfully updated to {pin}.",
        "driver_id": driver.id,
        "login_pin": pin
    }

@router.post("/telemetry/ping")
def update_telemetry(
    vehicle_id: int,
    latitude: float,
    longitude: float,
    heading: Optional[float] = None,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    100ms GPS stream / Telemetry ping from the driver mobile client.
    Updates vehicle coordinate cache and active dispatch order.
    """
    vehicle = db.query(Vehicle).filter(Vehicle.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle not found.")

    now = datetime.now(timezone.utc)
    vehicle.current_lat = latitude
    vehicle.current_lng = longitude
    vehicle.last_telemetry_at = now

    # Also update any active dispatch order for this vehicle
    active_order = db.query(DispatchOrder).filter(
        DispatchOrder.vehicle_id == vehicle_id,
        DispatchOrder.status.in_([FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT])
    ).first()

    if active_order:
        active_order.live_lat = latitude
        active_order.live_lng = longitude
        active_order.telemetry_heading = heading
        active_order.last_telemetry_at = now

    db.commit()
    return {"status": "ok", "timestamp": now.isoformat()}


def _cash_state(o: DispatchOrder) -> dict:
    """The same answer for the driver's and the owner's screen: once the cash is taken, nobody is asked for it again."""
    st = o.client_payment_status or "UNPAID"
    return {"client_payment_status": st, "can_mark_cash": st == "UNPAID" and o.status not in (FreightStatus.REQUESTED, FreightStatus.CANCELLED)}


def _seen_only(o: DispatchOrder, stop) -> dict:
    """An open ride as a partner with unpaid commission sees it: no accepting, and no phone numbers to call."""
    hide = commission_limit.hide_numbers
    return {"accept_stopped": True, "cargo_description": hide(o.cargo_description), "pickup_address": hide(o.pickup_address),
            "delivery_address": hide(stop.destination_address) if stop else "Destination"}


@router.get("/dispatch-orders")
def get_dispatch_orders(
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """
    Returns active and available freight dispatch orders for fleet partners.
    Individual Drivers (INDEPENDENT_OWNER) cannot view open available jobs until KYC
    (Driving License + Vehicle + Bluebook) is verified by SuperAdmin.
    """
    if getattr(current_user, "fleet_operator_type", None) == "INDEPENDENT_OWNER" and current_user.kyc_status != KycStatus.VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="KYC Verification Required: Individual Drivers must submit Driving License, Citizenship/NID, Vehicle details & Bluebook and receive SuperAdmin approval before viewing available jobs."
        )

    from backend.routers import freight_rates as fr
    fr.advance_expired_offers(db)
    my_vids = [v.id for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).all()]
    ready = fr.ready_vehicles(db, my_vids)
    orders = db.query(DispatchOrder).filter(
        (DispatchOrder.fleet_partner_id == current_user.id) |
        (DispatchOrder.status == FreightStatus.REQUESTED)
    ).order_by(DispatchOrder.id.desc()).all()

    stopped = bool((commission_limit.status_for(db, "FLEET", current_user.id) or {}).get("blocked"))
    results = []
    for o in orders:
        if (o.pricing_mode == "RATE_CARD" and o.status == FreightStatus.REQUESTED
                and not fr.is_offered_to(o, my_vids)):
            continue  # a priced booking is only shown to the owner of the vehicle the client picked
        fitting = []
        if o.pricing_mode == fr.OPEN and o.status == FreightStatus.REQUESTED:
            fitting = [v.id for v in ready if fr.takes(v, o)]
            if not fitting:
                continue  # an open request is shown to owners who have a matching free vehicle
        stop = o.stops[0] if o.stops else None
        counter_count = len(o.counter_offers) if o.counter_offers else 0
        my_offer = None
        if o.counter_offers:
            for co in o.counter_offers:
                if co.fleet_partner_id == current_user.id:
                    my_offer = {
                        "offer_id": co.id,
                        "offered_fare_npr": co.offered_fare_npr,
                        "counter_note": co.counter_note,
                        "status": co.status
                    }
                    break

        benchmark_val = round(float(o.benchmark_fare_npr or o.base_freight_tariff or 0.0), 2)
        agreed_fare = round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0.0), 2)
        margin_val = round(float(o.kwdc_margin_amount or 0.0), 2)
        net_retained = round(max(0.0, agreed_fare - margin_val), 2)

        results.append({
            "id": o.id,
            "order_number": f"FRT-2083-{o.id:04d}",
            "cargo_description": o.cargo_description,
            "required_vehicle_category": o.required_vehicle_category.value if hasattr(o.required_vehicle_category, 'value') else str(o.required_vehicle_category),
            "pickup_address": o.pickup_address,
            "delivery_address": stop.destination_address if stop else "Kathmandu Valley Hub",
            "total_distance_km": o.total_distance_km,
            "cargo_weight_kg": getattr(o, 'cargo_weight_kg', 1000.0) or 1000.0,
            "benchmark_fare_npr": benchmark_val,
            "client_offered_fare_npr": agreed_fare,
            "agreed_fare_npr": agreed_fare,
            "gross_fare_npr": agreed_fare,
            "vat_13_percent_npr": 0.0,
            "kwdc_margin_npr": margin_val,
            "net_fleet_earnings_npr": net_retained,
            "commission_settled": bool(getattr(o, "commission_settled", False)),
            "status": o.status.value if hasattr(o.status, 'value') else str(o.status),
            **_cash_state(o),
            "driver_name": o.driver.full_name if o.driver else None,
            "vehicle_plate": o.vehicle.license_plate if o.vehicle else None,
            "reassignment_reason": getattr(o, "reassignment_reason", None),
            "counter_offers_count": counter_count,
            "my_counter_offer": my_offer,
            "created_at": o.created_at.strftime("%I:%M %p, %b %d") if o.created_at else "Active",
            "tare_weight_kg": 3200,
            "net_cargo_kg": getattr(o, 'cargo_weight_kg', 4500.0) or 4500.0,
            **fr.offer_fields(o),
            "offered_to_me": fr.is_offered_to(o, my_vids),
            "matching_vehicle_ids": fitting,
            **(_seen_only(o, stop) if stopped and o.status == FreightStatus.REQUESTED else {}),
            "offered_vehicle_plate": next((v.license_plate for v in [db.query(Vehicle).filter(Vehicle.id == o.offered_vehicle_id).first()] if v), None) if o.offered_vehicle_id else None,
        })
    return results


@router.get("/calculate-fare")
def get_fare_calculation(
    vehicle_category: Optional[str] = "PICKUP_VAN",
    distance_km: Optional[float] = 15.0,
    cargo_weight_kg: Optional[float] = 1000.0,
    db: Session = Depends(get_db)
):
    """
    Public / Authenticated endpoint to calculate benchmark fare using KTM-WDC Base Formula:
    Base Flag Drop (Vehicle Category) + (Distance KM * Fuel Rate * Multiplier) + Cargo Weight Surcharge.
    """
    return calculate_freight_benchmark(
        db=db,
        vehicle_category=vehicle_category,
        distance_km=distance_km or 15.0,
        cargo_weight_kg=cargo_weight_kg or 1000.0
    )


@router.post("/dispatch-orders/{order_id}/accept")
def accept_dispatch_order(
    order_id: int,
    vehicle_id: Optional[int] = None,
    driver_id: Optional[int] = None,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Fleet Partner claims and instantly accepts an available freight job at offered fare."""
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order:
        return {"message": f"Dispatch order #{order_id} assigned to your fleet partner account.", "status": "assigned"}
    if order.status != FreightStatus.REQUESTED:
        raise HTTPException(
            status_code=400,
            detail=f"This dispatch job is already in '{order.status.value}' status and cannot be claimed again."
        )
    commission_limit.require_can_work(db, "FLEET", current_user.id)

    from backend.routers import freight_rates as fr
    rate_card = order.pricing_mode == "RATE_CARD"
    if rate_card:
        my_vids = [v.id for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).all()]
        if not fr.is_offered_to(order, my_vids):
            raise HTTPException(status_code=403, detail="This booking is for another vehicle, or its 10 minutes are over.")
        vehicle_id = order.offered_vehicle_id
        if not driver_id:
            d0 = db.query(Driver).filter(Driver.assigned_vehicle_id == vehicle_id, Driver.is_active == True).first()  # noqa: E712
            driver_id = d0.id if d0 else None

    for model, x, what in ((Vehicle, vehicle_id, "vehicle"), (Driver, driver_id, "driver")):
        if x and not db.query(model.id).filter(model.id == x, model.fleet_partner_id == current_user.id).first():
            raise HTTPException(status_code=404, detail=f"This {what} is not in your fleet.")
    if order.pricing_mode == fr.OPEN:
        mine = [v.id for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id).all()]
        fit = [v.id for v in fr.ready_vehicles(db, mine) if fr.takes(v, order)]
        if vehicle_id and vehicle_id not in fit:
            raise HTTPException(status_code=400, detail="This vehicle is too small for the load, or not free now. Pick another one.")
        if not fit:
            raise HTTPException(status_code=403, detail="You have no free vehicle that matches this job.")
        on = {d.assigned_vehicle_id: d.id for d in db.query(Driver).filter(Driver.assigned_vehicle_id.in_(fit), Driver.is_active == True).all()}  # noqa: E712
        vehicle_id = vehicle_id or next((v for v in fit if v in on), fit[0])
        driver_id = driver_id or on.get(vehicle_id)

    # Auto-resolve vehicle & driver for Independent Owner if not passed
    veh_id = vehicle_id
    drv_id = driver_id
    if not veh_id:
        v = db.query(Vehicle).filter(Vehicle.fleet_partner_id == current_user.id, Vehicle.removed_at.is_(None)).first()
        if v:
            veh_id = v.id
    if not drv_id:
        d = db.query(Driver).filter(Driver.fleet_partner_id == current_user.id, Driver.is_active == True).first()
        if d:
            drv_id = d.id

    fr.claim(db, order, current_user.id, veh_id, drv_id)
    if rate_card:
        fr.mark_accepted(order)

    give_code(db, order)

    _tell_driver_new_trip(db, order)
    db.commit()
    return {
        "message": f"Dispatch Order #{order_id} successfully accepted by your fleet! Locked for delivery.",
        "status": "assigned",
        "order_id": order.id,
    }


@router.post("/dispatch-orders/{order_id}/counter-offer")
def submit_counter_offer(order_id: int, current_user: User = Depends(require_fleet_partner)):
    """There is no bargaining since 2026-12-29. Kept so that older app versions get a clear answer."""
    raise HTTPException(status_code=400, detail=NO_BARGAIN)


@router.get("/dispatch-orders/{order_id}/counter-offers")
def get_order_counter_offers(
    order_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Retrieves all counter-offers submitted for a given dispatch order.
    Visible to the client who placed the order and platform admins.
    """
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Dispatch order not found.")

    offers = db.query(FreightCounterOffer).filter(
        FreightCounterOffer.order_id == order_id
    ).order_by(FreightCounterOffer.offered_fare_npr.asc()).all()

    cfg = get_platform_config(db)
    margin_pct = cfg.platform_margin_percent or 10.0

    results = []
    for off in offers:
        drv = off.driver
        veh = off.vehicle
        partner = off.fleet_partner
        platform_fee = round(off.offered_fare_npr * (margin_pct / 100.0), 2)
        results.append({
            "id": off.id,
            "order_id": off.order_id,
            "fleet_partner_id": off.fleet_partner_id,
            "fleet_partner_name": partner.company_name or partner.full_name if partner else "Fleet Partner",
            "driver_name": drv.full_name if drv else "Self-Driven",
            "driver_phone": drv.phone_number if drv else (partner.phone_number if partner else "-"),
            "vehicle_plate": veh.license_plate if veh else "Unassigned",
            "vehicle_category": veh.category.value if (veh and hasattr(veh.category, 'value')) else "Pickup / Van",
            "offered_fare_npr": off.offered_fare_npr,
            "counter_note": off.counter_note or "Ready for prompt dispatch",
            "status": off.status,
            "platform_fee_npr": platform_fee,
            "net_driver_payout_npr": round(off.offered_fare_npr - platform_fee, 2),
            "created_at": off.created_at.strftime("%I:%M %p, %b %d") if off.created_at else "Recent"
        })

    return {
        "order_id": order.id,
        "benchmark_fare_npr": order.benchmark_fare_npr or order.base_freight_tariff,
        "client_offered_fare_npr": order.client_offered_fare_npr or order.total_fare_npr,
        "counter_offers_count": len(results),
        "counter_offers": results
    }


@router.post("/counter-offers/{offer_id}/accept")
def accept_counter_offer(
    offer_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Client accepts a specific counter-offer from a Driver / Fleet Partner.
    Locks the agreed price, assigns vehicle & driver, updates status to ASSIGNED,
    and rejects competing counter-offers.
    """
    offer = db.query(FreightCounterOffer).filter(FreightCounterOffer.id == offer_id).first()
    if not offer:
        raise HTTPException(status_code=404, detail="Counter-offer not found.")

    order = offer.order
    if not order:
        raise HTTPException(status_code=404, detail="Associated dispatch order not found.")

    # Authorization: Client who created the order or SuperAdmin
    if current_user.role != UserRole.SUPERADMIN and order.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the ordering commercial client can accept counter-offers.")

    if order.status != FreightStatus.REQUESTED:
        raise HTTPException(
            status_code=400,
            detail=f"This order is already in '{order.status.value}' state and cannot accept further offers."
        )
    if (commission_limit.status_for(db, "FLEET", offer.fleet_partner_id) or {}).get("blocked"):
        raise HTTPException(status_code=409, detail="This truck cannot take new trips right now. Please choose another offer.")

    cfg = get_platform_config(db)
    margin_pct = float(cfg.platform_margin_percent or 10.0)

    agreed_fare = float(offer.offered_fare_npr)
    kwdc_margin = round(agreed_fare * (margin_pct / 100.0), 2)
    vat_amt = 0.0
    total_fare = round(agreed_fare, 2)

    # Lock order details (Zero Freight VAT — unified Trip Fare shown to Client, Fleet & Driver)
    order.base_freight_tariff = agreed_fare
    order.client_offered_fare_npr = agreed_fare
    order.kwdc_margin_amount = kwdc_margin
    order.vat_13_percent = vat_amt
    order.total_fare_npr = total_fare
    order.fleet_partner_id = offer.fleet_partner_id
    order.vehicle_id = offer.vehicle_id
    order.driver_id = offer.driver_id
    order.status = FreightStatus.ASSIGNED

    give_code(db, order)

    # Mark accepted offer and reject others
    offer.status = "ACCEPTED"
    other_offers = db.query(FreightCounterOffer).filter(
        FreightCounterOffer.order_id == order.id,
        FreightCounterOffer.id != offer.id
    ).all()
    for o_off in other_offers:
        o_off.status = "REJECTED"

    db.commit()

    return {
        "message": f"Counter-offer of Rs. {agreed_fare:,.0f} accepted! Trip locked and assigned to {offer.fleet_partner.full_name if offer.fleet_partner else 'Fleet'}.",
        "order_id": order.id,
        "agreed_fare_npr": agreed_fare,
        "kwdc_margin_npr": kwdc_margin,
        "driver_payout_npr": round(agreed_fare - kwdc_margin, 2),
        "total_invoice_fare_npr": total_fare,
        "status": order.status.value,
        "delivery_otp": order.delivery_otp
    }


@router.post("/dispatch-orders/{order_id}/status")
def update_dispatch_status(
    order_id: int,
    status_str: str,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Updates freight status (pickup_in_progress, in_transit, delivered)."""
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order:
        return {"message": f"Status updated to {status_str}.", "status": status_str}
    if order.fleet_partner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="This is not your trip.")
    if order.status in (FreightStatus.DELIVERED, FreightStatus.CANCELLED) and status_str.strip().upper() != order.status.value:
        raise HTTPException(status_code=409, detail="This trip is already finished.")

    try:
        status_key = status_str.strip().upper()
        new_status = FreightStatus[status_key] if status_key in FreightStatus.__members__ else FreightStatus(status_key)
        order.status = new_status
        if new_status == FreightStatus.DELIVERED and not order.delivered_at:
            order.delivered_at = datetime.now(timezone.utc)
        db.commit()
        if new_status == FreightStatus.DELIVERED:
            commission_limit.after_work(db, "FLEET", order.fleet_partner_id)
        return {"message": f"Dispatch order updated to {new_status.value}.", "status": new_status.value}
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid status value.")


def _tell_owner_trip(db: Session, order: DispatchOrder, driver: Driver, title: str) -> None:
    """The truck owner follows the trips of their drivers. (Clients are told by push_service.)"""
    from backend.services.notification_sla_service import create_client_notification
    if order.fleet_partner_id and not _is_self_driver(driver):
        create_client_notification(db, order.fleet_partner_id, "FREIGHT_TRIP_UPDATE", f"FRT-2083-{order.id:04d}: {title}",
                                   f"{driver.full_name}, {order.vehicle.license_plate if order.vehicle else 'vehicle'}.", "FREIGHT", order.id)


def _tell_driver_new_trip(db: Session, order: DispatchOrder):
    """The driver's phone rings when their manager gives them a trip."""
    from backend.services.push_service import queue_push
    queue_push(db, "New trip for you", f"FRT-2083-{order.id:04d}: pick up at {order.pickup_address}. Open the app to see it.",
               driver_ids=[order.driver_id], data={"kind": "newtrip", "id": order.id})


@router.post("/orders/{order_id}/assign")
@router.post("/dispatch-orders/{order_id}/assign")
def assign_order_vehicle_and_driver(
    order_id: int,
    vehicle_id: int,
    driver_id: int,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Fleet Manager assigns or updates vehicle and driver for a claimed freight order."""
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")

    if order.fleet_partner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized to manage this order.")
    if order.status in (FreightStatus.DELIVERED, FreightStatus.CANCELLED):
        raise HTTPException(status_code=409, detail="This trip is already finished.")

    veh = db.query(Vehicle).filter(Vehicle.id == vehicle_id).first()
    drv = db.query(Driver).filter(Driver.id == driver_id).first()
    if not veh or not drv or veh.removed_at or not drv.is_active:
        raise HTTPException(status_code=400, detail="Specified vehicle or driver does not exist.")
    if current_user.role != UserRole.SUPERADMIN and {veh.fleet_partner_id, drv.fleet_partner_id} != {current_user.id}:
        raise HTTPException(status_code=404, detail="This vehicle or driver is not in your fleet.")
    if order.status in (FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT):
        raise HTTPException(status_code=409, detail="This trip has started. Use 'Breakdown' to send another vehicle or driver.")

    order.vehicle_id = veh.id
    order.driver_id = drv.id
    order.status = FreightStatus.ASSIGNED
    _tell_driver_new_trip(db, order)
    db.commit()
    return {
        "message": f"Order FRT-2083-{order.id:04d} dispatched to vehicle {veh.license_plate} and driver {drv.full_name}.",
        "order_id": order.id,
        "vehicle": veh.license_plate,
        "driver": drv.full_name
    }


@router.post("/orders/{order_id}/reassign")
@router.post("/dispatch-orders/{order_id}/reassign")
def emergency_reassign_trip(
    order_id: int,
    payload: EmergencyReassignRequest,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """
    Emergency Breakdown Mid-Trip Reassignment:
    When a vehicle breaks down or driver is incapacitated, Fleet Manager reassigns a rescue vehicle and driver.
    """
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")

    if order.fleet_partner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized to reassign this order.")

    new_veh = db.query(Vehicle).filter(Vehicle.id == payload.new_vehicle_id).first()
    if not new_veh or new_veh.removed_at:
        raise HTTPException(status_code=404, detail="Rescue vehicle not found.")

    new_drv = db.query(Driver).filter(Driver.id == payload.new_driver_id).first()
    if not new_drv or not new_drv.is_active:
        raise HTTPException(status_code=404, detail="Rescue driver not found.")
    if current_user.role != UserRole.SUPERADMIN and {new_veh.fleet_partner_id, new_drv.fleet_partner_id} != {current_user.id}:
        raise HTTPException(status_code=404, detail="This vehicle or driver is not in your fleet.")

    # Record previous breakdown history
    order.reassigned_from_vehicle_id = order.vehicle_id
    order.reassigned_from_driver_id = order.driver_id
    order.reassignment_reason = payload.breakdown_reason
    old_driver_id = order.driver_id

    # Mark previous broken vehicle as unavailable
    if order.vehicle:
        order.vehicle.is_available = False

    # Assign rescue vehicle & driver
    order.vehicle_id = new_veh.id
    order.driver_id = new_drv.id
    new_veh.is_available = False

    ref = f"FRT-2083-{order.id:04d}"
    if new_drv.id != old_driver_id:
        from backend.services.push_service import queue_push
        _tell_driver_new_trip(db, order)
        queue_push(db, f"{ref} was given to another driver", f"{new_drv.full_name} will finish this trip.", driver_ids=[old_driver_id],
                   data={"kind": "newtrip", "id": order.id})
    from backend.services.notification_sla_service import create_client_notification
    create_client_notification(db, order.client_id, "FREIGHT_TRUCK_CHANGED", f"{ref}: another truck is coming",
                               f"Your goods will now travel with {new_drv.full_name}, truck {new_veh.license_plate}.", "FREIGHT", order.id,
                               push_data={"kind": "freight", "id": order.id})
    db.commit()
    return {
        "message": f"Emergency rescue vehicle '{new_veh.license_plate}' and driver '{new_drv.full_name}' assigned. Breakdown logged: '{payload.breakdown_reason}'.",
        "order_id": order.id,
        "new_vehicle": new_veh.license_plate,
        "new_driver": new_drv.full_name,
        "breakdown_reason": payload.breakdown_reason,
        "status": order.status.value
    }


# ===========================================================================
# Dedicated Driver Run Interface & Authentication
# ===========================================================================
def require_driver(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> Driver:
    jwt_token = token
    if not jwt_token:
        jwt_token = request.cookies.get("driver_token")
        if jwt_token and jwt_token.startswith("Bearer "):
            jwt_token = jwt_token[7:]

    if not jwt_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Driver authentication required. Please sign in with phone and PIN."
        )

    try:
        payload = jwt.decode(jwt_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        driver_id = payload.get("driver_id")
        sub = str(payload.get("sub", ""))
        if not driver_id and sub.startswith("driver_"):
            driver_id = int(sub.replace("driver_", ""))
        if not driver_id:
            raise HTTPException(status_code=401, detail="Invalid driver session token.")
    except PyJWTError:
        raise HTTPException(status_code=401, detail="Expired or invalid driver session.")

    driver = db.query(Driver).filter(Driver.id == driver_id).first()
    if not driver or not driver.is_active:
        raise HTTPException(status_code=403, detail="Driver account inactive or not found.")
    from backend.auth_utils import still_signed_in
    if not still_signed_in(driver, payload):
        raise HTTPException(status_code=401, detail="Your PIN was changed. Please sign in with the new PIN.")
    return driver


def _my_trip(db: Session, driver: Driver, order_id: int) -> DispatchOrder:
    """A driver may only touch a trip that is given to them, or to the vehicle they drive (the same trips they see)."""
    mine = DispatchOrder.driver_id == driver.id
    if driver.assigned_vehicle_id:
        mine = mine | (DispatchOrder.vehicle_id == driver.assigned_vehicle_id)
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id, mine).first()
    if not order:
        raise HTTPException(status_code=404, detail="This trip is not yours. Pull down to refresh your trips.")
    if order.status == FreightStatus.CANCELLED:
        raise HTTPException(status_code=400, detail="This trip was cancelled.")
    return order


class PersonPhotoRequest(BaseModel):
    photo_url: Optional[str] = None


def _is_self_driver(driver) -> bool:
    """True for an independent driver/rider who owns their own vehicle (the fleet account is themselves)."""
    p = getattr(driver, "fleet_partner", None)
    return bool(p and getattr(p, "fleet_operator_type", None) == "INDEPENDENT_OWNER"
                and (p.phone_number or "").strip() == (driver.phone_number or "").strip())


class IndependentSignupRequest(BaseModel):
    full_name: str
    phone_number: str
    email: str
    pin: str
    license_number: str
    citizenship_no: str
    license_photo_front_url: str
    id_doc_front_url: str
    profile_photo_url: Optional[str] = None
    vehicle_category: str = "TWO_WHEELER"
    vehicle_license_plate: str
    vehicle_model_name: str
    bluebook_number: str
    bluebook_photo_url: Optional[str] = None
    bluebook_photo_urls: Optional[List[str]] = None
    insurance_photo_urls: Optional[List[str]] = None
    payload_capacity_kg: Optional[float] = None


class IndependentVerifyRequest(BaseModel):
    phone_number: str
    otp_code: str
    pin: str


class PhoneOnlyRequest(BaseModel):
    phone_number: str


@router.post("/independent/signup")
def independent_driver_signup(payload: IndependentSignupRequest, db: Session = Depends(get_db)):
    """KTM-WDC Ops app: an independent driver / rider with their own vehicle signs up in one step.
    Creates their partner account + driver KYC + vehicle, then emails a 6-digit code."""
    import secrets
    from backend.auth_utils import get_password_hash, validate_login_pin, clean_photo_url
    from backend.services import notification_emails
    from backend.services.sms_service import send_sms

    name = (payload.full_name or "").strip()
    phone = (payload.phone_number or "").strip()
    email = (payload.email or "").strip().lower()
    if len(name) < 3 or len(phone) < 7 or "@" not in email:
        raise HTTPException(status_code=400, detail="Enter your full name, mobile number and a valid email.")
    pin = validate_login_pin(payload.pin)
    for label, url in (("licence photo", payload.license_photo_front_url), ("citizenship photo", payload.id_doc_front_url),
                       ("bluebook photo", (_pages(payload.bluebook_photo_urls, payload.bluebook_photo_url) or [None])[0])):
        if not clean_photo_url(url):
            raise HTTPException(status_code=400, detail=f"Please add your {label}.")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="An account with this email already exists.")
    if db.query(User).filter(User.phone_number == phone).first() or any(d.is_active for d in find_records_by_phone(db, Driver, phone)):
        raise HTTPException(status_code=400, detail="This mobile number is already registered. Sign in instead.")

    otp = f"{100000 + secrets.randbelow(900000)}"
    user = User(
        email=email, phone_number=phone, full_name=name, company_name=name, operating_location="Kathmandu Valley",
        hashed_password=get_password_hash(secrets.token_urlsafe(24)), role=UserRole.FLEET_PARTNER,
        fleet_operator_type="INDEPENDENT_OWNER", is_active=True, is_verified=False, otp_code=otp,
        otp_expires_at=datetime.now(timezone.utc) + timedelta(minutes=15), kyc_status=KycStatus.PENDING_SUBMISSION,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    try:
        register_driver(DriverCreate(
            full_name=name, phone_number=phone, license_number=payload.license_number,
            citizenship_no=payload.citizenship_no, id_document_type="CITIZENSHIP",
            license_photo_url=payload.license_photo_front_url, license_photo_front_url=payload.license_photo_front_url,
            id_doc_front_url=payload.id_doc_front_url, citizenship_photo_url=payload.id_doc_front_url,
            profile_photo_url=payload.profile_photo_url or None, is_self_driver=True, login_pin=pin,
            vehicle_category=payload.vehicle_category, vehicle_model_name=payload.vehicle_model_name,
            vehicle_license_plate=payload.vehicle_license_plate, bluebook_number=payload.bluebook_number,
            bluebook_photo_url=payload.bluebook_photo_url, bluebook_photo_urls=payload.bluebook_photo_urls,
            insurance_photo_urls=payload.insurance_photo_urls, payload_capacity_kg=payload.payload_capacity_kg,
        ), current_user=user, db=db)
    except Exception:
        db.rollback()
        for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == user.id).all():
            db.delete(v)
        for d in db.query(Driver).filter(Driver.fleet_partner_id == user.id).all():
            db.delete(d)
        prof = db.query(UserKycProfile).filter(UserKycProfile.user_id == user.id).first()
        if prof:
            db.delete(prof)
        db.delete(user)
        db.commit()
        raise
    notification_emails.signup_welcome(user, otp)
    send_sms(db=db, phone_number=phone, message=f"KTM-WDC Verification OTP: {otp}. Valid for 15 minutes.", purpose="OTP")
    return {"message": f"Almost done! We sent a 6-digit code to {email}. Enter it to finish sign-up.", "email": email}


@router.post("/independent/resend-code")
def independent_resend_code(payload: PhoneOnlyRequest, db: Session = Depends(get_db)):
    from backend.services.email_service import send_otp_email
    user = next((u for u in find_records_by_phone(db, User, payload.phone_number) if u.fleet_operator_type == "INDEPENDENT_OWNER"), None)
    if not user or user.is_verified or user.fleet_operator_type != "INDEPENDENT_OWNER":
        raise HTTPException(status_code=404, detail="No unfinished sign-up for this number.")
    user.otp_code = f"{100000 + secrets.randbelow(900000)}"
    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    db.commit()
    send_otp_email(to_email=user.email, to_name=user.full_name, otp_code=user.otp_code)
    return {"message": f"A new code was sent to {user.email}."}


@router.post("/independent/verify")
def independent_verify(payload: IndependentVerifyRequest, db: Session = Depends(get_db)):
    """Finishes an Ops-app sign-up with the emailed code, then signs the driver in."""
    user = next((u for u in find_records_by_phone(db, User, payload.phone_number) if u.fleet_operator_type == "INDEPENDENT_OWNER"), None)
    if not user or user.fleet_operator_type != "INDEPENDENT_OWNER":
        raise HTTPException(status_code=404, detail="No sign-up found for this number.")
    if not user.is_verified:
        code = (payload.otp_code or "").strip()
        demo = demo_code_ok(code)
        exp = user.otp_expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if not demo and (code != (user.otp_code or "") or (exp and exp < datetime.now(timezone.utc))):
            raise HTTPException(status_code=400, detail="Wrong or expired code. Tap 'Send code again'.")
        user.is_verified = True
        user.otp_code = None
        from backend.services.notification_sla_service import notify_superadmins
        notify_superadmins(db, "FLEET_PAPERS_CHANGED", f"New driver to check: {user.full_name}", "Signed up in the Ops app with their own vehicle. Check the bluebook and licence.",
                           "VEHICLE", None)
        db.commit()
    return driver_login(DriverLoginRequest(phone_number=payload.phone_number, pin=payload.pin), db)


class SelfDeleteRequest(BaseModel):
    pin: str
    confirm: str


@router.post("/independent/delete-account")
def independent_delete_account(
    payload: SelfDeleteRequest,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """Independent driver closes their own account from the Ops app (required by Google Play)."""
    from backend.routers.auth import blockers_for_account_deletion, close_account
    if not _is_self_driver(current_driver):
        raise HTTPException(status_code=403, detail="Your fleet company manages your account. Ask them to remove you.")
    if (payload.confirm or "").strip().upper() != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE to confirm.")
    from backend.auth_utils import pin_matches
    if not pin_matches(current_driver, payload.pin):
        raise HTTPException(status_code=401, detail="PIN is wrong.")
    partner = current_driver.fleet_partner
    reasons = blockers_for_account_deletion(db, partner)
    if reasons:
        raise HTTPException(status_code=409, detail="Your account cannot be closed yet: " + "; ".join(reasons) + ".")
    close_account(db, partner)
    db.commit()
    return {"message": "Your account has been closed and your personal details removed."}


@router.get("/driver/earnings")
def driver_earnings(current_driver: Driver = Depends(require_driver), db: Session = Depends(get_db)):
    """Trip history for the driver. Independent drivers also see what they keep and the commission they owe."""
    from backend.services import finance_service
    independent = _is_self_driver(current_driver)
    orders = db.query(DispatchOrder).filter(DispatchOrder.driver_id == current_driver.id).order_by(DispatchOrder.id.desc()).limit(200).all()
    pending = set(finance_service.pending_commission_item_ids(db, "FLEET", current_driver.fleet_partner_id)) if independent else set()
    trips, total, net_total = [], 0.0, 0.0
    limit = commission_limit.status_for(db, "FLEET", current_driver.fleet_partner_id) if independent else None
    for o in orders:
        st = o.status.value if hasattr(o.status, "value") else str(o.status)
        if st not in ("DELIVERED",):
            continue
        fare = round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0), 2)
        fee = round(float(o.kwdc_margin_amount or 0), 2)
        pay = getattr(o, "client_payment_status", None) or "UNPAID"
        settled = bool(getattr(o, "commission_settled", False))
        total += fare
        net_total += fare - fee
        trips.append({
            "id": o.id, "order_number": f"FRT-2083-{o.id:04d}",
            "date": o.delivered_at.strftime("%Y-%m-%d") if getattr(o, "delivered_at", None) else "",
            "route": f"{o.pickup_address} → " + (o.stops[-1].destination_address if getattr(o, "stops", None) else ""),
            "fare_npr": fare, "kwdc_fee_npr": fee if independent else None, "you_keep_npr": round(fare - fee, 2) if independent else None,
            "payment": {"PAID": "Prepaid to KTM-WDC", "CASH_COLLECTED": "Cash", "SUBMITTED": "Client paid (checking)"}.get(pay, "Cash / unpaid"),
            "commission": ("Settled" if settled else ("Being checked" if o.id in pending else ("Paid by KTM-WDC" if pay == "PAID" else "Due"))) if independent else None,
        })
    return {
        "is_independent": independent, "trips_count": len(trips), "total_fares_npr": round(total, 2),
        "you_keep_npr": round(net_total, 2) if independent else None,
        "commission_due_npr": limit["to_pay_npr"] if limit else (0.0 if independent else None),
        "commission_limit": limit, "trips": trips,
    }


class DriverCommissionRequest(BaseModel):
    payment_ref: str
    payment_method: str = "BANK_TRANSFER"


@router.post("/driver/commission/settle")
def driver_settle_commission(
    payload: DriverCommissionRequest,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """Independent driver reports paying KTM-WDC's commission for their cash trips (admin verifies)."""
    if not _is_self_driver(current_driver):
        raise HTTPException(status_code=403, detail="Your fleet company pays the commission.")
    return settle_kwdc_commission_dues(order_id=None, payment_ref=payload.payment_ref,
                                       payment_method=payload.payment_method, current_user=current_driver.fleet_partner, db=db)


class DepositRequest(BaseModel):
    amount_npr: float
    payment_ref: str
    payment_method: str = "BANK_TRANSFER"


@router.post("/driver/deposit")
def driver_add_deposit(payload: DepositRequest, current_driver: Driver = Depends(require_driver), db: Session = Depends(get_db)):
    """An owner-driver pays a deposit in advance; the commission is cut from it after each trip."""
    from backend.services import partner_deposit
    if not _drives_own_vehicle(current_driver):
        raise HTTPException(status_code=403, detail="Your fleet company pays the commission.")
    partner_deposit.submit_topup(db, current_driver.fleet_partner, payload.amount_npr, payload.payment_ref, payload.payment_method)
    return {"message": "Sent. KTM-WDC will check your payment and add it to your deposit."}


@router.post("/driver/profile-photo")
def driver_set_profile_photo(
    payload: PersonPhotoRequest,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """Optional: driver / rider sets or removes their own photo from the Ops app."""
    current_driver.profile_photo_url = clean_photo_url(payload.photo_url)
    db.commit()
    return {"message": "Photo saved." if current_driver.profile_photo_url else "Photo removed.",
            "profile_photo_url": current_driver.profile_photo_url}


@router.post("/driver/login")
def driver_login(
    payload: DriverLoginRequest,
    db: Session = Depends(get_db)
):
    """
    Dedicated lightweight login for Field Drivers using Nepal Mobile Number and 4-digit PIN.
    No complex passwords required.
    """
    phone_clean = payload.phone_number.strip()
    pin_clean = payload.pin.strip()

    # Search with or without country code
    driver = find_record_by_phone(db, Driver, phone_clean)

    if not driver:
        raise HTTPException(status_code=401, detail="Driver with this mobile number is not registered.")

    from backend.auth_utils import pin_matches
    if not pin_matches(driver, pin_clean):
        raise HTTPException(status_code=401, detail="Incorrect 4-digit access PIN. Contact your Fleet Manager.")
    if not driver.is_active:
        raise HTTPException(status_code=403, detail="This driver account is switched off. Contact your fleet manager.")
    if _is_self_driver(driver) and not driver.fleet_partner.is_verified:
        raise HTTPException(status_code=403, detail="Please finish sign-up: enter the 6-digit code we emailed you.")

    token = create_access_token(
        data={
            "sub": f"driver_{driver.id}",
            "driver_id": driver.id,
            "driver_phone": driver.phone_number,
            "role": "driver"
        },
        expires_delta=timedelta(hours=24)
    )

    veh = driver.assigned_vehicle
    driver_dict = {
        "id": driver.id,
        "driver_id": driver.id,
        "full_name": driver.full_name,
        "phone_number": driver.phone_number,
        "profile_photo_url": getattr(driver, "profile_photo_url", None),
        "license_number": getattr(driver, "license_number", "-"),
        "license_category": getattr(driver, "license_category", "Category B"),
        "blood_group": getattr(driver, "blood_group", "O+"),
        "assigned_vehicle_plate": veh.license_plate if veh else None,
        "assigned_vehicle": {
            "id": veh.id,
            "category": veh.category.value if hasattr(veh.category, 'value') else str(veh.category),
            "license_plate": veh.license_plate,
            "model_name": veh.model_name
        } if veh else None,
        "fleet_company_name": driver.fleet_partner.company_name or driver.fleet_partner.full_name if driver.fleet_partner else "KTM-WDC Logistics",
        "driver_mode": _get_driver_mode(driver),
        "is_independent": _is_self_driver(driver),
        "kyc_status": driver.kyc_status.value if hasattr(driver.kyc_status, "value") else str(driver.kyc_status),
    }

    return {
        "access_token": token,
        "token_type": "bearer",
        "driver": driver_dict,
        **driver_dict
    }


@router.post("/driver/forgot-pin")
def driver_forgot_pin(payload: ForgotPinRequest, db: Session = Depends(get_db)):
    """Dispatches a 6-digit PIN reset OTP to a registered Field Driver's phone (and owner email if linked)."""
    driver = find_record_by_phone(db, Driver, payload.phone_number)
    if not driver:
        raise HTTPException(status_code=404, detail="No driver registered with that mobile number.")
    return issue_pin_reset_otp(db, driver, getattr(driver, "fleet_partner", None), "Driver")


@router.post("/driver/reset-pin-otp")
def driver_reset_pin_otp(payload: ResetPinOtpRequest, db: Session = Depends(get_db)):
    """Validates 6-digit OTP and updates Field Driver's 4-6 digit access PIN."""
    driver = find_record_by_phone(db, Driver, payload.phone_number)
    if not driver:
        raise HTTPException(status_code=404, detail="Driver account not found.")
    return verify_pin_reset_otp(
        db, driver, payload.otp_code, payload.new_pin, payload.confirm_pin, role_label="Driver"
    )


def _get_driver_mode(driver: Driver) -> str:
    partner = getattr(driver, "fleet_partner", None)
    op = getattr(partner, "fleet_operator_type", None) if partner else None
    return "INDEPENDENT_OWNER" if op == "INDEPENDENT_OWNER" else "COMMERCIAL_3PL"


def _trip_gate_passes(order) -> list:
    """Warehouse gate passes linked to this freight trip (inbound by KTM truck, or outbound dispatch)."""
    from sqlalchemy.orm import object_session
    from backend.models import GatePass
    from backend.services.qr_inventory_service import make_qr_data_uri
    db = object_session(order)
    if db is None:
        return []
    try:
        rows = db.query(GatePass).filter(GatePass.dispatch_order_id == order.id).all()
        return [{
            "id": g.id, "pass_token": f"GP-2083-{g.id:04d}", "pass_type": g.pass_type, "status": g.status,
            "warehouse_title": g.warehouse.title if g.warehouse else "",
            "qr_image": make_qr_data_uri(f"GP-2083-{g.id:04d}", box_size=6) if (g.status or "") == "PENDING" else None,
        } for g in rows]
    except Exception:
        return []


def _serialize_driver_trip(order: DispatchOrder, driver: Driver) -> dict:
    stop = order.stops[0] if order.stops else None
    veh = order.vehicle or driver.assigned_vehicle
    reassign_msg = None
    if getattr(order, "reassigned_from_vehicle_id", None):
        reassign_msg = f"Rescue load reassigned ({order.reassignment_reason or 'Breakdown'})"
    agreed_fare = round(float(order.base_freight_tariff or order.client_offered_fare_npr or order.total_fare_npr or 0.0), 2)
    commission = round(float(order.kwdc_margin_amount or 0.0), 2)
    net_retained = round(max(0.0, agreed_fare - commission), 2)
    stops_list = [
        {
            "id": s.id,
            "stop_sequence": s.stop_sequence,
            "consignee_name": s.consignee_name,
            "consignee_phone": s.consignee_phone,
            "destination_address": s.destination_address,
            "dest_lat": s.dest_lat,
            "dest_lng": s.dest_lng,
            "is_completed": bool(s.is_completed),
        }
        for s in sorted(order.stops or [], key=lambda x: x.stop_sequence)
    ]
    pay_st = getattr(order, "client_payment_status", None) or "UNPAID"
    prepaid = pay_st == "PAID"
    notes = {
        "PAID": "PREPAID to KTM-WDC — do NOT collect cash. KTM-WDC pays your share after delivery.",
        "SUBMITTED": "Client paid online / by bank (being verified) — do NOT collect cash.",
        "CASH_COLLECTED": f"Cash Rs. {agreed_fare:,.2f} collected (COD).",
    }
    return {
        "prepaid_to_kwdc": prepaid,
        **_cash_state(order),
        "cash_to_collect_npr": agreed_fare if pay_st == "UNPAID" else 0.0,
        "payment_note": notes.get(pay_st, f"COD: collect Rs. {agreed_fare:,.2f} in cash, then tap 'Cash collected'."),
        "id": order.id,
        "order_id": order.id,
        "order_number": f"FRT-2083-{order.id:04d}",
        "cargo_description": order.cargo_description,
        "required_vehicle_category": order.required_vehicle_category.value if hasattr(order.required_vehicle_category, "value") else str(order.required_vehicle_category),
        "status": order.status.value,
        "pickup_address": order.pickup_address,
        "pickup_lat": order.pickup_lat,
        "pickup_lng": order.pickup_lng,
        "destination_address": stop.destination_address if stop else "Destination",
        "dest_lat": stop.dest_lat if stop else 27.7000,
        "dest_lng": stop.dest_lng if stop else 85.3000,
        "consignee_name": stop.consignee_name if stop else "Consignee",
        "consignee_phone": stop.consignee_phone if stop else "-",
        "stops": stops_list,
        "total_distance_km": order.total_distance_km,
        "cargo_weight_kg": getattr(order, "cargo_weight_kg", 1000.0) or 1000.0,
        "agreed_fare_npr": agreed_fare,
        "kwdc_commission_npr": commission,
        "net_retained_npr": net_retained,
        "delivery_code_required": bool(order.delivery_otp),
        "gate_passes": _trip_gate_passes(order),
        "gate_pass_qr": f"GP-FRT-ORD{order.id}-DRV{driver.id}-VEH{veh.id if veh else 0}",
        "vehicle": {
            "plate": veh.license_plate if veh else "Unassigned",
            "model": veh.model_name if veh else "-",
            "category": veh.category.value if (veh and hasattr(veh.category, "value")) else None,
        },
        "reassignment_notice": reassign_msg,
    }


@router.get("/driver/active-trip")
def get_driver_active_trip(
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """
    Returns active/assigned trips for the authenticated field driver along with their
    operator classification (INDEPENDENT_OWNER vs COMMERCIAL_3PL) and unified Trip Fare.
    """
    driver_mode = _get_driver_mode(current_driver)
    veh = current_driver.assigned_vehicle
    q_filter = (DispatchOrder.driver_id == current_driver.id)
    if current_driver.assigned_vehicle_id:
        q_filter = q_filter | (DispatchOrder.vehicle_id == current_driver.assigned_vehicle_id)

    assigned_orders = db.query(DispatchOrder).filter(
        q_filter,
        DispatchOrder.status.in_([FreightStatus.ASSIGNED, FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT])
    ).order_by(DispatchOrder.id.desc()).all()

    if not assigned_orders:
        return {
            "has_active_trip": False,
            "driver_mode": driver_mode,
            "vehicle_category": veh.category.value if (veh and hasattr(veh.category, "value")) else None,
            "trip": None,
            "active_trip": None,
            "assigned_queue": []
        }

    for o in assigned_orders:
        give_code(db, o)
    db.commit()

    # Prefer currently IN_TRANSIT trip if present, else latest ASSIGNED
    primary = next((o for o in assigned_orders if o.status == FreightStatus.IN_TRANSIT), assigned_orders[0])
    trip_data = _serialize_driver_trip(primary, current_driver)
    queue = [_serialize_driver_trip(o, current_driver) for o in assigned_orders]

    return {
        "has_active_trip": True,
        "driver_mode": driver_mode,
        "vehicle_category": veh.category.value if (veh and hasattr(veh.category, "value")) else None,
        "trip": trip_data,
        "active_trip": trip_data,
        "assigned_queue": queue
    }


@router.get("/driver/available-jobs")
def get_driver_available_jobs(
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """
    Dual Driver Logic:
    - INDEPENDENT_OWNER: Sees open REQUESTED orders matching their assigned vehicle category
      ONLY after SuperAdmin verifies KYC (Driving License + ID + Vehicle + Bluebook).
    - COMMERCIAL_3PL: Does NOT see marketplace bidding jobs; executes runs assigned by their Logistics Manager.
    """
    from backend.routers import freight_rates as fr
    driver_mode = _get_driver_mode(current_driver)
    my_vids = _driver_vehicle_ids(db, current_driver)
    veh = current_driver.assigned_vehicle or (db.get(Vehicle, my_vids[0]) if my_vids else None)
    veh_cat = veh.category.value if (veh and hasattr(veh.category, "value")) else None
    own = _drives_own_vehicle(current_driver)
    boss = current_driver.fleet_partner
    facts = {
        "driver_mode": driver_mode,
        "vehicle_category": veh_cat,
        "can_answer_bookings": own,          # accept and decline
        "can_accept_bookings": _may_accept_booking(current_driver),
        "manager_name": None if own or not boss else (boss.company_name or boss.full_name),
        "manager_phone": None if own or not boss else boss.phone_number,
        "not_bookable": _why_not_bookable(db, my_vids),
    }
    fee = commission_limit.status_for(db, "FLEET", current_driver.fleet_partner_id)
    stopped = bool(fee and fee["blocked"])
    if own:
        facts["commission_limit"] = fee
    elif fee and fee["blocked"]:             # a company driver is told to call the manager, not the amounts
        facts["not_bookable"] = "COMPANY_FEE_DUE"

    if driver_mode != "INDEPENDENT_OWNER":
        # Company drivers have no job market, but they do see a booking a client made for their own truck.
        fr.advance_expired_offers(db)
        waiting = (db.query(DispatchOrder).filter(DispatchOrder.status == FreightStatus.REQUESTED,
                                                  DispatchOrder.offered_vehicle_id.in_(my_vids))
                   .order_by(DispatchOrder.id.desc()).all()) if my_vids else []
        market = _open_requests(db, current_driver, my_vids)
        return {
            **facts,
            "can_bid": False,
            "skipped_count": market["skipped"],
            "jobs": ([_serialize_open_job(db, o, current_driver, veh, True, stopped) for o in waiting if fr.is_offered_to(o, my_vids)]
                     + [_serialize_open_job(db, o, current_driver, veh, False, stopped) for o in market["orders"]]),
            "message": "Logistics-associated driver mode: your Fleet Manager assigns trips to your cab."
        }

    owner_user = current_driver.fleet_partner
    owner_verified = bool(owner_user and owner_user.kyc_status == KycStatus.VERIFIED)
    drv_verified = (current_driver.kyc_status == KycStatus.VERIFIED)
    if not (owner_verified and drv_verified):
        return {
            **facts,
            "can_bid": False,
            "kyc_required": True,
            "kyc_status": owner_user.kyc_status.value if owner_user else "PENDING_SUBMISSION",
            "jobs": [],
            "other_open": _other_open_jobs(db, None),
            "message": ("KTM-WDC is checking your licence, citizenship and bluebook. You will see jobs here as soon as "
                        "they are approved. If it takes more than 1 day, call KTM-WDC support.")
        }

    dismissed_ids = {
        row.order_id
        for row in db.query(DriverDismissedOrder).filter(
            DriverDismissedOrder.driver_id == current_driver.id
        ).all()
    }

    fr.advance_expired_offers(db)
    open_orders = (db.query(DispatchOrder).filter(DispatchOrder.status == FreightStatus.REQUESTED)
                   .order_by(DispatchOrder.id.desc()).limit(300).all())

    jobs = []
    shown = set()
    for o in _open_requests(db, current_driver, my_vids)["orders"]:
        shown.add(o.id)
        jobs.append(_serialize_open_job(db, o, current_driver, veh, False, stopped))
    for o in open_orders:
        if o.pricing_mode == fr.OPEN:
            continue
        offered = fr.is_offered_to(o, my_vids)
        if o.pricing_mode == "RATE_CARD" and not offered:
            continue  # priced bookings go only to the vehicle the client picked
        if o.id in dismissed_ids and not offered:
            continue
        if not offered and not _vehicle_fits(veh, o):
            continue
        shown.add(o.id)
        jobs.append(_serialize_open_job(db, o, current_driver, veh, offered, stopped))

    jobs.sort(key=lambda j: (not j["offered_to_me"], not j["exact_vehicle"], -j["id"]))
    return {
        **facts,
        "can_bid": True,
        "skipped_count": len(dismissed_ids & {o.id for o in open_orders}),
        "other_open": _other_open_jobs(db, shown | dismissed_ids),
        "booked_with_others": sum(1 for o in open_orders if o.offer_state == "WAITING" and o.id not in shown),
        "jobs": jobs
    }


def _open_requests(db: Session, driver: Driver, vehicle_ids) -> dict:
    """What clients need now that a vehicle of this driver can carry. Nothing while the vehicle is on a trip."""
    from backend.routers import freight_rates as fr
    ready = fr.ready_vehicles(db, vehicle_ids) if vehicle_ids and _may_accept_booking(driver) else []
    if not ready:
        return {"orders": [], "skipped": 0}
    rows = (db.query(DispatchOrder).filter(DispatchOrder.status == FreightStatus.REQUESTED, DispatchOrder.pricing_mode == fr.OPEN)
            .order_by(DispatchOrder.id.desc()).limit(300).all())
    fit = [o for o in rows if any(fr.takes(v, o) for v in ready)]
    skipped = {r[0] for r in db.query(DriverDismissedOrder.order_id).filter(DriverDismissedOrder.driver_id == driver.id).all()}
    return {"orders": [o for o in fit if o.id not in skipped], "skipped": sum(1 for o in fit if o.id in skipped)}


def _drives_own_vehicle(driver: Driver) -> bool:
    """The driver is their own boss, so they may answer bookings themselves."""
    p = getattr(driver, "fleet_partner", None)
    return _get_driver_mode(driver) == "INDEPENDENT_OWNER" or bool(
        p and (p.phone_number or "").strip() and (p.phone_number or "").strip() == (driver.phone_number or "").strip())


def _may_accept_booking(driver: Driver) -> bool:
    """Any approved driver may accept a booking for the vehicle they are on. Only the manager (or an owner-driver)
    may decline, because that sends the booking to another vehicle."""
    return _drives_own_vehicle(driver) or driver.kyc_status == KycStatus.VERIFIED


def _driver_vehicle_ids(db: Session, driver: Driver) -> list:
    """The vehicle this driver is put on. An owner-driver also has their other vehicles that no other driver is on
    (a vehicle added after the driver was never linked, so its bookings were not seen by anyone)."""
    ids = [driver.assigned_vehicle_id] if driver.assigned_vehicle_id else []
    ids += [i for i in driver.more_vehicle_ids if i not in ids]
    if _drives_own_vehicle(driver):
        taken = {r[0] for r in db.query(Driver.assigned_vehicle_id).filter(
            Driver.fleet_partner_id == driver.fleet_partner_id, Driver.id != driver.id, Driver.is_active == True,  # noqa: E712
            Driver.assigned_vehicle_id.isnot(None)).all()}
        ids += [r[0] for r in db.query(Vehicle.id).filter(Vehicle.fleet_partner_id == driver.fleet_partner_id)
                .order_by(Vehicle.id).all() if r[0] not in taken and r[0] not in ids]
    return ids


def _why_not_bookable(db: Session, vehicle_ids) -> Optional[str]:
    """Why clients cannot pick this driver's vehicle now: NO_VEHICLE, NOT_APPROVED, or SWITCHED_OFF. None = they can."""
    why = "NO_VEHICLE"
    for v in (db.query(Vehicle).filter(Vehicle.id.in_(vehicle_ids)).all() if vehicle_ids else []):
        if not v.is_verified:
            why = "NOT_APPROVED"
        elif not v.is_available:
            why = "SWITCHED_OFF"
        else:
            return None
    return why


def _serialize_open_job(db: Session, o: DispatchOrder, current_driver: Driver, veh, offered: bool, stopped: bool = False) -> dict:
    from backend.routers import freight_rates as fr
    stop = o.stops[0] if o.stops else None
    agreed_fare = round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0.0), 2)
    commission = round(float(o.kwdc_margin_amount or 0.0), 2)
    my_offer = db.query(FreightCounterOffer).filter(
        FreightCounterOffer.order_id == o.id,
        FreightCounterOffer.fleet_partner_id == current_driver.fleet_partner_id,
        FreightCounterOffer.status == "PENDING"
    ).first()
    return {
        "id": o.id,
        "order_id": o.id,
        "order_number": f"FRT-2083-{o.id:04d}",
        "cargo_description": o.cargo_description,
        "required_vehicle_category": o.required_vehicle_category.value if hasattr(o.required_vehicle_category, "value") else str(o.required_vehicle_category),
        "pickup_address": o.pickup_address,
        "delivery_address": stop.destination_address if stop else "Destination",
        "total_distance_km": o.total_distance_km,
        "cargo_weight_kg": float(o.cargo_weight_kg or 1000.0),
        "agreed_fare_npr": agreed_fare,
        "client_offered_fare_npr": agreed_fare,
        "benchmark_fare_npr": round(float(o.benchmark_fare_npr or agreed_fare), 2),
        "kwdc_commission_npr": commission,
        "net_retained_npr": round(max(0.0, agreed_fare - commission), 2),
        "exact_vehicle": bool(veh is None or o.required_vehicle_category == veh.category),
        "my_counter_offer": {
            "offer_id": my_offer.id,
            "offered_fare_npr": my_offer.offered_fare_npr,
            "status": my_offer.status
        } if my_offer else None,
        **fr.offer_fields(o),
        "offered_to_me": offered,
        **(_seen_only(o, stop) if stopped else {}),
    }


NO_BARGAIN = "The fare is fixed. There is no bargaining: accept the job or leave it."

VEHICLE_SIZE = ["TWO_WHEELER", "THREE_WHEELER", "MINI_TRUCK", "MEDIUM_PICKUP", "SIX_WHEELER", "TEN_WHEELER", "CONTAINER_TRAILER"]
VEHICLE_LABEL = {"TWO_WHEELER": "Bike", "THREE_WHEELER": "Tempo", "MINI_TRUCK": "Mini truck", "MEDIUM_PICKUP": "Pickup",
                 "SIX_WHEELER": "6-wheeler", "TEN_WHEELER": "10-wheeler", "CONTAINER_TRAILER": "Container"}


def _size(cat) -> int:
    v = cat.value if hasattr(cat, "value") else str(cat or "")
    return VEHICLE_SIZE.index(v) if v in VEHICLE_SIZE else -1


def _vehicle_fits(veh, order) -> bool:
    """A vehicle can take jobs booked for its own type or one size smaller, if the load is not too heavy."""
    if not veh or not veh.category:
        return True
    need, have = _size(order.required_vehicle_category), _size(veh.category)
    if need < 0 or have < 0:
        return order.required_vehicle_category == veh.category
    if not (have - 1 <= need <= have):
        return False
    wt = float(order.cargo_weight_kg or 0)
    return not (veh.payload_capacity_kg and wt > float(veh.payload_capacity_kg) * 1.15)


def _other_open_jobs(db: Session, exclude_ids) -> list:
    """Open jobs this driver cannot see, counted by vehicle type, so an empty list is explained."""
    from collections import Counter
    # Bookings made for one picked vehicle are not open jobs, so they are not counted here.
    rows = db.query(DispatchOrder.id, DispatchOrder.required_vehicle_category).filter(
        DispatchOrder.status == FreightStatus.REQUESTED,
        DispatchOrder.pricing_mode.is_distinct_from("RATE_CARD")).limit(1000).all()
    c = Counter((r[1].value if hasattr(r[1], "value") else str(r[1])) for r in rows if not exclude_ids or r[0] not in exclude_ids)
    return [{"vehicle_category": k, "label": VEHICLE_LABEL.get(k, k.replace("_", " ").title()), "count": n}
            for k, n in sorted(c.items(), key=lambda kv: _size(kv[0]))]


def _require_independent_driver(driver: Driver):
    if _get_driver_mode(driver) != "INDEPENDENT_OWNER":
        raise HTTPException(
            status_code=403,
            detail="Logistics-associated drivers cannot claim or bid on marketplace orders independently. Only jobs assigned by your Fleet Manager appear here."
        )
    owner_verified = bool(driver.fleet_partner and driver.fleet_partner.kyc_status == KycStatus.VERIFIED)
    if not (owner_verified and driver.kyc_status == KycStatus.VERIFIED):
        raise HTTPException(
            status_code=403,
            detail="KYC Verification Required: Individual Driver KYC (Driving License + Vehicle + Bluebook) must be verified by SuperAdmin first."
        )


@router.post("/driver/jobs/{order_id}/accept")
def independent_driver_accept_job(
    order_id: int,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    from backend.routers import freight_rates as fr
    my_vids = _driver_vehicle_ids(db, current_driver)
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    fit = [v.id for v in fr.ready_vehicles(db, my_vids) if fr.takes(v, order)] if order and order.pricing_mode == fr.OPEN else []
    if not (order and (fit or fr.is_offered_to(order, my_vids)) and _may_accept_booking(current_driver)):
        _require_independent_driver(current_driver)
    if not order:
        raise HTTPException(status_code=404, detail="Dispatch order not found.")
    if order.status != FreightStatus.REQUESTED:
        raise HTTPException(status_code=400, detail=f"Job already {order.status.value}.")
    rate_card = order.pricing_mode == "RATE_CARD"
    if rate_card:
        if not fr.is_offered_to(order, my_vids):
            raise HTTPException(status_code=403, detail="This booking is for another vehicle, or its 10 minutes are over.")
    elif order.pricing_mode == fr.OPEN:
        if not fit:
            raise HTTPException(status_code=400, detail="Your vehicle does not fit this job, or it is on a trip now.")
    elif not _vehicle_fits(current_driver.assigned_vehicle, order):
        raise HTTPException(status_code=400, detail="Your vehicle does not fit this job (wrong vehicle type or too heavy).")
    commission_limit.require_can_work(db, "FLEET", current_driver.fleet_partner_id, not _drives_own_vehicle(current_driver))

    fr.claim(db, order, current_driver.fleet_partner_id,
             fit[0] if fit else current_driver.assigned_vehicle_id or (my_vids[0] if my_vids else None), current_driver.id)
    if rate_card:
        fr.mark_accepted(order)
    give_code(db, order)
    if not _drives_own_vehicle(current_driver) and current_driver.fleet_partner_id:
        from backend.services.notification_sla_service import create_client_notification
        create_client_notification(
            db, user_id=current_driver.fleet_partner_id, event_type="FREIGHT_DRIVER_ACCEPTED",
            title="Your driver accepted a booking",
            message=f"{current_driver.full_name} accepted FRT-2083-{order.id:04d} for Rs. {float(order.total_fare_npr or 0):,.0f}. "
                    "You can change the driver in Jobs.",
            related_type="FREIGHT", related_id=order.id)
    db.commit()
    return {
        "message": f"Trip FRT-2083-{order.id:04d} accepted at Rs. {float(order.base_freight_tariff or order.total_fare_npr):,.0f}!",
        "order_id": order.id,
        "status": order.status.value
    }


@router.post("/driver/jobs/{order_id}/counter-offer")
def independent_driver_counter_offer(order_id: int, current_driver: Driver = Depends(require_driver)):
    raise HTTPException(status_code=400, detail=NO_BARGAIN)


@router.post("/driver/jobs/{order_id}/decline")
def independent_driver_decline_job(
    order_id: int,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    from backend.routers import freight_rates as fr
    o = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if o and _drives_own_vehicle(current_driver) and fr.is_offered_to(o, _driver_vehicle_ids(db, current_driver)):
        fr.move_to_next(db, o, "declined")
        return {"message": "Declined. The booking goes to the next vehicle.", "order_id": order_id}
    if not (o and o.pricing_mode == fr.OPEN and _may_accept_booking(current_driver)):     # an open job is only hidden for this driver
        _require_independent_driver(current_driver)
    exists = db.query(DriverDismissedOrder).filter(
        DriverDismissedOrder.driver_id == current_driver.id,
        DriverDismissedOrder.order_id == order_id
    ).first()
    if not exists:
        db.add(DriverDismissedOrder(driver_id=current_driver.id, order_id=order_id))
        db.commit()
    return {"message": "Dispatch order declined and hidden from your feed.", "order_id": order_id}


@router.post("/driver/jobs/unskip-all")
def independent_driver_unskip_all(current_driver: Driver = Depends(require_driver), db: Session = Depends(get_db)):
    """Bring back every job this driver skipped (only open ones will show)."""
    n = db.query(DriverDismissedOrder).filter(DriverDismissedOrder.driver_id == current_driver.id).delete()
    db.commit()
    return {"message": f"{n} skipped job(s) brought back." if n else "No skipped jobs."}


@router.post("/driver/trips/{order_id}/start")
def start_driver_trip(
    order_id: int,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    order = _my_trip(db, current_driver, order_id)
    if order.status == FreightStatus.DELIVERED:
        raise HTTPException(status_code=400, detail="This trip is already delivered.")

    if order.status != FreightStatus.IN_TRANSIT:
        _tell_owner_trip(db, order, current_driver, "trip started")
    order.status = FreightStatus.IN_TRANSIT
    order.last_telemetry_at = datetime.now(timezone.utc)
    give_code(db, order)
    db.commit()
    return {
        "message": "Trip started! Telemetry stream active.",
        "status": order.status.value,
    }


@router.post("/driver/trips/{order_id}/location")
def update_driver_location(
    order_id: int,
    payload: dict,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    order = _my_trip(db, current_driver, order_id)

    lat = float(payload.get("latitude") or payload.get("lat") or 27.7172)
    lng = float(payload.get("longitude") or payload.get("lng") or 85.3240)
    heading = float(payload.get("heading") or 0.0)
    now = datetime.now(timezone.utc)

    order.live_lat = lat
    order.live_lng = lng
    order.telemetry_heading = heading
    order.last_telemetry_at = now

    if order.vehicle:
        order.vehicle.current_lat = lat
        order.vehicle.current_lng = lng
        order.vehicle.last_telemetry_at = now

    db.commit()
    return {"status": "ok", "timestamp": now.isoformat()}


def _cash_collected(db: Session, order, by_driver: Optional[Driver] = None) -> dict:
    """`by_driver`: the driver pressed the button. Empty: the fleet owner did. The other side and the client are told at once."""
    from backend.services import finance_service
    db.refresh(order, with_for_update=True)
    if order.client_payment_status == "CASH_COLLECTED":
        return {"message": "The cash was already marked as collected.", "client_payment_status": order.client_payment_status, "can_mark_cash": False}
    try:
        finance_service.mark_cash_collected(order)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    fare = round(float(order.base_freight_tariff or order.total_fare_npr or 0), 2)
    from backend.services.notification_sla_service import create_client_notification
    from backend.services.push_service import queue_push
    title = f"Cash collected: Rs. {fare:,.0f}"
    if by_driver and order.fleet_partner_id and not _is_self_driver(by_driver):
        create_client_notification(db, order.fleet_partner_id, "FREIGHT_CASH", title, f"FRT-2083-{order.id:04d}: {by_driver.full_name} took the cash.", "FREIGHT", order.id)
    if not by_driver and order.driver_id:
        queue_push(db, title, f"FRT-2083-{order.id:04d}: your manager marked it. Do not ask for it again.", driver_ids=[order.driver_id],
                   data={"kind": "newtrip", "id": order.id})
    create_client_notification(db, order.client_id, "FREIGHT_CASH", "Your cash payment is recorded", f"FRT-2083-{order.id:04d}: Rs. {fare:,.0f} in cash.",
                               "FREIGHT", order.id)
    db.commit()
    return {"message": f"Cash Rs. {fare:,.2f} recorded as collected for FRT-2083-{order.id:04d}.",
            "client_payment_status": order.client_payment_status, "can_mark_cash": False}


@router.post("/driver/trips/{order_id}/cash-collected")
def driver_mark_cash_collected(
    order_id: int,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """COD: driver / rider confirms the client paid the trip fare in cash."""
    order = _my_trip(db, current_driver, order_id)
    return _cash_collected(db, order, current_driver)


@router.post("/orders/{order_id}/cash-collected")
def partner_mark_cash_collected(
    order_id: int,
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """COD: fleet partner confirms the trip fare was collected in cash."""
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order or order.fleet_partner_id != current_user.id:
        raise HTTPException(status_code=404, detail="Order not found.")
    return _cash_collected(db, order)


@router.post("/driver/trips/{order_id}/complete")
def complete_driver_trip(
    order_id: int,
    payload: DeliveryCompleteRequest,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    order = _my_trip(db, current_driver, order_id)

    # OTP check
    expected_otp = getattr(order, 'delivery_otp', None)
    if expected_otp:
        given = (payload.delivery_otp or "").strip()
        if not given:
            raise HTTPException(status_code=400, detail="Ask the receiver for the delivery code and enter it.")
        otp_demo_ok = given == "1234" and demo_code_ok("123456")      # practice database only
        if given != expected_otp.strip() and not otp_demo_ok:
            raise HTTPException(status_code=400, detail="Wrong delivery code. Please check it with the receiver.")

    now = datetime.now(timezone.utc)
    order.status = FreightStatus.DELIVERED
    order.delivered_at = now
    if payload.proof_photo_url:
        order.delivery_proof_photo_url = payload.proof_photo_url
    if payload.signature_url:
        from backend.auth_utils import clean_photo_url
        order.consignee_signature_url = clean_photo_url(payload.signature_url)
    elif payload.consignee_remarks:
        order.consignee_signature_url = f"SIGNED: {payload.consignee_remarks}"

    if order.vehicle:
        order.vehicle.is_available = True

    # Mark stops complete
    for s in order.stops:
        s.is_completed = True
    _tell_owner_trip(db, order, current_driver, "delivered")

    db.commit()
    commission_limit.after_work(db, "FLEET", order.fleet_partner_id)
    return {
        "message": f"Dispatch order FRT-2083-{order.id:04d} successfully marked DELIVERED! e-POD registered.",
        "status": "delivered",
        "order_id": order.id
    }


@router.post("/driver/trips/{order_id}/stops/{stop_id}/complete")
def complete_delivery_stop(
    order_id: int,
    stop_id: int,
    current_driver: Driver = Depends(require_driver),
    db: Session = Depends(get_db)
):
    """Marks an individual drop stop complete on multi-drop freight routes."""
    _my_trip(db, current_driver, order_id)
    stop = db.query(DeliveryStop).filter(
        DeliveryStop.id == stop_id,
        DeliveryStop.dispatch_order_id == order_id
    ).first()
    if not stop:
        raise HTTPException(status_code=404, detail="Delivery stop not found.")
    stop.is_completed = True
    stop.completed_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": f"Stop #{stop.stop_sequence} ({stop.destination_address}) marked completed.", "stop_id": stop.id}


@router.get("/earnings")
def get_fleet_earnings(
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """
    Returns unified Zero-VAT Trip Earnings and Platform Commission Payable (Due to KTM-WDC):
    - Fleet/Driver collects the Agreed Trip Fare directly
    - Platform Commission (kwdc_margin_amount) is accrued as Payable Due to KTM-WDC until settled
    """
    orders = db.query(DispatchOrder).filter(
        DispatchOrder.fleet_partner_id == current_user.id
    ).order_by(DispatchOrder.id.desc()).all()

    total_gross = round(sum(float(o.base_freight_tariff or o.total_fare_npr or 0.0) for o in orders), 2)
    total_commission = round(sum(float(o.kwdc_margin_amount or 0.0) for o in orders), 2)
    commission_settled_amt = round(sum(float(o.kwdc_margin_amount or 0.0) for o in orders if getattr(o, "commission_settled", False)), 2)
    limit = commission_limit.status_for(db, "FLEET", current_user.id)
    commission_due_amt = limit["due_npr"]      # delivered trips only, not the ones on the road or cancelled
    net_retained = round(max(0.0, total_gross - total_commission), 2)
    completed_trips = sum(1 for o in orders if o.status == FreightStatus.DELIVERED)

    from backend.models import PartnerPayout
    from backend.services.finance_service import pending_commission_item_ids
    paid_out = db.query(func.sum(PartnerPayout.amount_npr)).filter(
        PartnerPayout.partner_id == current_user.id, PartnerPayout.partner_type == "FLEET", PartnerPayout.status == "PAID").scalar()
    verifying = pending_commission_item_ids(db, "FLEET", current_user.id)
    settlements = []
    for o in orders:
        fare = round(float(o.base_freight_tariff or o.total_fare_npr or 0.0), 2)
        fee = round(float(o.kwdc_margin_amount or 0.0), 2)
        is_paid = bool(getattr(o, "commission_settled", False))
        settlements.append({
            "id": o.id,
            "order_number": f"FRT-2083-{o.id:04d}",
            "period": f"FRT-2083-{o.id:04d} ({o.status.value})",
            "trips": 1,
            "gross_fare": fare,
            "platform_fee": fee,
            "net_payout": round(max(0.0, fare - fee), 2),
            "commission_settled": is_paid,
            "status": ("PREPAID — KTM-WDC PAYS YOU" if (o.client_payment_status or "") == "PAID" else
                       "SETTLED" if is_paid else ("BEING VERIFIED" if o.id in verifying else ("DUE TO KTM-WDC" if o.status == FreightStatus.DELIVERED else "IN PROGRESS"))),
            "payout_method": "Direct COD / ConnectIPS -> KTM-WDC Commission"
        })

    return {
        "total_gross_npr": total_gross,
        "kwdc_platform_fee_npr": total_commission,
        "commission_due_to_kwdc_npr": commission_due_amt,
        "commission_settled_npr": commission_settled_amt,
        "commission_limit": limit,
        "net_fleet_earnings_npr": net_retained,
        "completed_trips_count": completed_trips,
        "pending_settlement_npr": commission_due_amt,
        "disbursed_payout_npr": round(float(paid_out or 0), 2),
        "settlements": settlements
    }


@router.post("/commission/settle")
def settle_kwdc_commission_dues(
    order_id: Optional[int] = None,
    payment_ref: Optional[str] = None,
    payment_method: str = "BANK_TRANSFER",
    current_user: User = Depends(require_fleet_partner),
    db: Session = Depends(get_db)
):
    """Partner reports a commission payment to KTM-WDC; Admin verifies it before trips are marked settled."""
    from backend.models import CommissionPayment
    from backend.services import finance_service
    from backend.services.notification_sla_service import notify_superadmins
    ref = (payment_ref or "").strip()
    if len(ref) < 4:
        raise HTTPException(status_code=400, detail="Enter the bank / eSewa / Khalti transaction reference of the commission you paid to KTM-WDC.")
    pending = finance_service.pending_commission_item_ids(db, "FLEET", current_user.id)
    q = db.query(DispatchOrder).filter(DispatchOrder.fleet_partner_id == current_user.id)
    if order_id:
        q = q.filter(DispatchOrder.id == order_id)
    due = {i["id"] for i in commission_limit.due_items(db, "FLEET", [current_user.id]).get(current_user.id, [])} - pending
    targets = [o for o in q.all() if o.id in due]
    if not targets:
        raise HTTPException(status_code=404, detail="No unpaid commission found (it may already be waiting for verification).")
    amount = round(sum(float(o.kwdc_margin_amount or 0) for o in targets), 2)
    cp = CommissionPayment(partner_type="FLEET", partner_id=current_user.id, item_ids_json=json.dumps([o.id for o in targets]),
                           amount_npr=amount, method=(payment_method or "BANK_TRANSFER").upper()[:30], reference=ref[:120],
                           status="SUBMITTED")
    db.add(cp)
    notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title="Fleet commission payment to verify",
                       message=f"{current_user.full_name} paid Rs. {amount:,.2f} commission for {len(targets)} trip(s), ref {ref}.",
                       related_type="COMMISSION", related_id=None)
    db.commit()
    return {"message": f"Commission payment of Rs. {amount:,.2f} for {len(targets)} trip(s) submitted. KTM-WDC will verify it.",
            "submitted_count": len(targets), "settled_count": 0, "amount_npr": amount, "commission_payment_id": cp.id}


VEHICLE_BASE_RATES = {
    VehicleCategory.TWO_WHEELER: (350.0, 25.0),
    VehicleCategory.THREE_WHEELER: (800.0, 55.0),
    VehicleCategory.MINI_TRUCK: (1800.0, 95.0),
    VehicleCategory.MEDIUM_PICKUP: (2500.0, 130.0),
    VehicleCategory.SIX_WHEELER: (4500.0, 220.0),
    VehicleCategory.TEN_WHEELER: (8500.0, 350.0),
    VehicleCategory.CONTAINER_TRAILER: (14000.0, 550.0)
}

@router.post("/dispatch-orders")
@router.post("/client-orders")
def create_client_dispatch_order(
    payload: ClientDispatchOrderCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Commercial Client requests logistics transport:
    1. 'WAREHOUSE_DISPATCH': Pickup/dispatch linked to leased storage space.
    2. 'DIRECT_HAUL': On-demand point-to-point freight across Nepal (independent of KTM-WDC warehouses).
    Includes distance-tiered transparent tariff, platform margin, and 13% IRD VAT.
    """
    # Resolve custom cargo description if 'OTHER' selected
    cargo_desc = payload.cargo_description
    if cargo_desc == "OTHER" or cargo_desc == "other":
        cargo_desc = payload.cargo_description_other or "Custom Cargo"
    elif payload.cargo_description_other:
        cargo_desc = f"{cargo_desc} ({payload.cargo_description_other})"

    # Resolve custom vehicle class if 'OTHER' selected
    vcat_input = payload.vehicle_category_other if (payload.required_vehicle_category in ["OTHER", "other"] and payload.vehicle_category_other) else payload.required_vehicle_category
    vcat = normalize_vehicle_category(vcat_input)

    # Resolve geocoded coordinates & road distance via Google Maps (or fallback)
    pickup_lat = payload.pickup_lat
    pickup_lng = payload.pickup_lng
    dest_lat = payload.dest_lat
    dest_lng = payload.dest_lng

    if pickup_lat is None or pickup_lng is None:
        g_orig = geocode_address(payload.pickup_address)
        if g_orig:
            pickup_lat, pickup_lng = g_orig["lat"], g_orig["lng"]
    if dest_lat is None or dest_lng is None:
        g_dest = geocode_address(payload.destination_address)
        if g_dest:
            dest_lat, dest_lng = g_dest["lat"], g_dest["lng"]

    # Tariff calculation via Admin Platform Config Engine
    if payload.estimated_distance_km and float(payload.estimated_distance_km) > 0:
        dist_km = max(float(payload.estimated_distance_km), 1.0)
    else:
        route_res = calculate_road_distance(
            payload.pickup_address,
            payload.destination_address,
            (pickup_lat, pickup_lng) if (pickup_lat and pickup_lng) else None,
            (dest_lat, dest_lng) if (dest_lat and dest_lng) else None,
        )
        dist_km = max(float(route_res["distance_km"]), 1.0)
    cargo_wt_kg = max(float(payload.cargo_weight_kg or 1000.0), 0.0)

    benchmark_calc = calculate_freight_benchmark(
        db=db,
        vehicle_category=payload.required_vehicle_category,
        distance_km=dist_km,
        cargo_weight_kg=cargo_wt_kg
    )
    benchmark_fare = benchmark_calc["benchmark_fare_npr"]

    # Option A (InDrive style): Client can accept benchmark or post custom initial offer
    client_offered = float(payload.client_offered_fare_npr) if (payload.client_offered_fare_npr and payload.client_offered_fare_npr > 0) else benchmark_fare

    margin_pct = benchmark_calc["platform_margin_percent"]

    margin_amt = round(client_offered * (margin_pct / 100.0), 2)
    vat_amt = 0.0
    total_fare = round(client_offered, 2)

    new_order = DispatchOrder(
        client_id=current_user.id,
        cargo_description=cargo_desc,
        required_vehicle_category=vcat,
        pickup_address=payload.pickup_address,
        pickup_lat=pickup_lat or 27.7172,
        pickup_lng=pickup_lng or 85.3240,
        total_distance_km=dist_km,
        benchmark_fare_npr=benchmark_fare,
        client_offered_fare_npr=client_offered,
        cargo_weight_kg=cargo_wt_kg,
        base_freight_tariff=client_offered,
        kwdc_margin_amount=margin_amt,
        vat_13_percent=vat_amt,
        total_fare_npr=total_fare,
        status=FreightStatus.REQUESTED
    )
    db.add(new_order)
    db.commit()
    db.refresh(new_order)

    # Create delivery stop
    stop = DeliveryStop(
        dispatch_order_id=new_order.id,
        stop_sequence=1,
        consignee_name=payload.consignee_name,
        consignee_phone=payload.consignee_phone,
        destination_address=payload.destination_address,
        dest_lat=dest_lat or 27.7000,
        dest_lng=dest_lng or 85.3000,
        is_completed=False
    )
    db.add(stop)
    db.commit()

    return {
        "message": "Freight order successfully submitted! Broadcasted to active KTM-WDC fleet partners.",
        "order_id": new_order.id,
        "order_number": f"FRT-2083-{new_order.id:04d}",
        "movement_type": payload.movement_type,
        "cargo_description": cargo_desc,
        "vehicle_category": vcat.value,
        "pickup_address": new_order.pickup_address,
        "destination_address": payload.destination_address,
        "distance_km": dist_km,
        "cargo_weight_kg": cargo_wt_kg,
        "benchmark_fare_npr": benchmark_fare,
        "client_offered_fare_npr": client_offered,
        "freight_tariff_npr": client_offered,
        "kwdc_platform_fee_npr": margin_amt,
        "vat_13_percent_npr": vat_amt,
        "total_fare_npr": total_fare,
        "status": new_order.status.value
    }

@router.get("/client-orders")
def get_client_dispatch_orders(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Retrieves all freight orders requested by current commercial client with incoming counter-offers."""
    from backend.routers import freight_rates as fr
    fr.advance_expired_offers(db)
    orders = db.query(DispatchOrder).filter(
        DispatchOrder.client_id == current_user.id
    ).order_by(DispatchOrder.id.desc()).all()

    cfg = get_platform_config(db)
    margin_pct = float(cfg.platform_margin_percent or 10.0)

    results = []
    for o in orders:
        stop = o.stops[0] if o.stops else None
        driver_name = o.driver.full_name if o.driver else "Awaiting Fleet Assignment"
        driver_phone = o.driver.phone_number if o.driver else "N/A"
        vehicle_plate = o.vehicle.license_plate if o.vehicle else "N/A"
        vehicle_model = o.vehicle.model_name if o.vehicle else "N/A"

        # Collect incoming counter offers
        offers_list = []
        if o.counter_offers:
            for off in o.counter_offers:
                drv = off.driver
                veh = off.vehicle
                partner = off.fleet_partner
                fee = round(off.offered_fare_npr * (margin_pct / 100.0), 2)
                offers_list.append({
                    "id": off.id,
                    "fleet_partner_id": off.fleet_partner_id,
                    "fleet_partner_name": partner.company_name or partner.full_name if partner else "Fleet Partner",
                    "driver_name": drv.full_name if drv else "Self-Driven",
                    "driver_phone": drv.phone_number if drv else (partner.phone_number if partner else "-"),
                    "vehicle_plate": veh.license_plate if veh else "Unassigned",
                    "vehicle_category": veh.category.value if (veh and hasattr(veh.category, 'value')) else "Truck",
                    "offered_fare_npr": off.offered_fare_npr,
                    "counter_note": off.counter_note or "Ready for prompt dispatch",
                    "status": off.status,
                    "created_at": off.created_at.strftime("%I:%M %p, %b %d") if off.created_at else "Recent"
                })

        results.append({
            "id": o.id,
            "order_number": f"FRT-2083-{o.id:04d}",
            "cargo_description": o.cargo_description,
            "required_vehicle_category": o.required_vehicle_category.value if hasattr(o.required_vehicle_category, 'value') else str(o.required_vehicle_category),
            "pickup_address": o.pickup_address,
            "destination_address": stop.destination_address if stop else "Destination",
            "consignee_name": stop.consignee_name if stop else "Consignee",
            "consignee_phone": stop.consignee_phone if stop else "N/A",
            "total_distance_km": o.total_distance_km,
            "cargo_weight_kg": getattr(o, 'cargo_weight_kg', 1000.0) or 1000.0,
            "benchmark_fare_npr": o.benchmark_fare_npr or o.base_freight_tariff,
            "client_offered_fare_npr": round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0.0), 2),
            "agreed_fare_npr": round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0.0), 2),
            "base_freight_tariff": o.base_freight_tariff,
            "kwdc_margin_amount": o.kwdc_margin_amount,
            "vat_13_percent": 0.0,
            "total_fare_npr": round(float(o.base_freight_tariff or o.client_offered_fare_npr or o.total_fare_npr or 0.0), 2),
            "status": o.status.value,
            "driver_name": driver_name,
            "driver_phone": driver_phone,
            "vehicle_plate": vehicle_plate,
            "vehicle_model": vehicle_model,
            "counter_offers_count": len(offers_list),
            "counter_offers": offers_list,
            "live_lat": o.live_lat or o.pickup_lat,
            "live_lng": o.live_lng or o.pickup_lng,
            "pickup_lat": o.pickup_lat,
            "pickup_lng": o.pickup_lng,
            "dest_lat": stop.dest_lat if stop else 27.7000,
            "dest_lng": stop.dest_lng if stop else 85.3000,
            "delivery_otp": getattr(o, "delivery_otp", None),
            "delivered_at": o.delivered_at.strftime("%Y-%m-%d %H:%M") if getattr(o, "delivered_at", None) else None,
            "delivery_proof_photo_url": getattr(o, "delivery_proof_photo_url", None),
            "consignee_signature_url": getattr(o, "consignee_signature_url", None),
            "reassignment_reason": getattr(o, "reassignment_reason", None),
            "last_telemetry_at": o.last_telemetry_at.strftime("%Y-%m-%d %H:%M") if o.last_telemetry_at else None,
            "created_at": o.created_at.strftime("%Y-%m-%d %H:%M") if o.created_at else "Today",
            "client_payment_status": o.client_payment_status or "UNPAID",
            "client_payment_ref": o.client_payment_ref,
            **fr.offer_fields(o),
            "offered_vehicle": _offered_desc(db, o.offered_vehicle_id) if o.offer_state == "WAITING" else None,
        })

    return results


def _offered_desc(db: Session, vid) -> Optional[str]:
    v = db.query(Vehicle).filter(Vehicle.id == vid).first() if vid else None
    if not v:
        return None
    p = v.fleet_partner
    who = (p.full_name if getattr(p, "fleet_operator_type", None) == "INDEPENDENT_OWNER" else (p.company_name or p.full_name)) if p else ""
    return f"{v.model_name} ({who})"

