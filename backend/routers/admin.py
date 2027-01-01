"""
SuperAdmin Master Operations & Governance Router for KTM-WDC
Governs:
1. Auditing & Approving Property Listings (Lockout Rule enforcement)
2. Executing & Emailing Master Commercial Contracts via Brevo
3. Post-Approval Governance & Feature Overrides
4. Client Booking Activation (Starting Owner Cashflow)
5. Warehouse Incharge Staff Provisioning & Management (Internal staff under Admin)
6. Reviewing Facility Incharge Logs & Gate Pass Operations
7. Live Fleet Telemetry Radar (Central Dispatch Stream)
8. Space Owner Monthly Disbursements & Commission Settlement (90% Owner / 10% KWDC)
9. Maintenance Hold & Space Freeze Manager
10. Platform User Directory, RBAC & KYC Governance
"""
import json
import secrets
import string
from datetime import datetime, timezone, timedelta
from typing import Optional, List
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from backend.database import get_db, get_db_info
from backend.models import (
    Warehouse, WarehouseRequest, User, UserRole,
    BookingStatus, TaxInvoice, PaymentStatus, WarehouseActivityLog,
    WarehouseInchargeAssignment, KycStatus, Vehicle, Driver, GatePass, IncidentReport, UserKycProfile,
    PlatformConfig, StockAuctionItem, LienNotificationLog, WarehouseChangeRequest, PhysicalAuditStatus,
    SmsOutboxLog, SecurityAgency, StockItem, HeavyEquipment, StockInsurancePolicy,
    ScheduledSpaceRequest, ClientFeatureRequest, ClientNotification
)
from backend.schemas import ScheduledSpaceRequestProcess, ClientFeatureRequestProcess
from backend.services.notification_sla_service import (
    create_client_notification, try_activate_booking_option_a, sweep_expired_sla_and_gate_passes
)
from backend.auth_utils import require_user, require_roles, get_password_hash, resolve_warehouse_incharge, resolve_warehouses_incharges_map, validate_login_pin
from backend.services import lease_units, partner, price_plan
from backend.services.sms_service import get_sms_provider_mode
from backend.services.contract_service import generate_master_lease_contract
from backend.services.email_service import send_contract_approval_email, send_otp_email
from backend.services.fare_service import get_platform_config, calculate_freight_benchmark
from backend.services.overdue_monitor import push_lien_notification, execute_stock_forfeiture_and_auction, run_overdue_sweep

router = APIRouter(prefix="/api/admin", tags=["SuperAdmin Governance"])

# ---------------------------------------------------------------------------
# Pydantic Request Models
# ---------------------------------------------------------------------------
class InchargeProvisionRequest(BaseModel):
    full_name: str
    email: str
    phone_number: str
    warehouse_id: Optional[int] = None            # older callers: one warehouse
    warehouse_ids: Optional[List[int]] = None     # one in-charge can look after several warehouses
    password: Optional[str] = None
    login_pin: Optional[str] = None   # optional phone + PIN sign-in for the Field Ops app


class InchargeWarehousesRequest(BaseModel):
    warehouse_ids: List[int] = []                 # the full list this in-charge looks after (may be empty)


class InchargePinRequest(BaseModel):
    pin: str

class InchargeReassignRequest(BaseModel):
    warehouse_id: int

class PayoutDisburseRequest(BaseModel):
    transaction_ref: str
    payment_method: str = "CONNECT_IPS"

class MaintenanceActionRequest(BaseModel):
    action: str  # "APPROVE" or "RELEASE"
    admin_notes: Optional[str] = None

class UserStatusUpdateRequest(BaseModel):
    is_active: bool

class UserKycUpdateRequest(BaseModel):
    kyc_status: str
    admin_notes: Optional[str] = None
    flagged_fields: Optional[List[str]] = None

class WarehouseReviewRequest(BaseModel):
    decision: str # APPROVE, NEEDS_CHANGES, REJECT
    admin_notes: Optional[str] = None

class AdminVerifyPaymentRequest(BaseModel):
    payment_reference: Optional[str] = None
    notes: Optional[str] = None

class AdminRateGuidanceUpdate(BaseModel):
    ranges: dict

class AdminMatchBookRequest(BaseModel):
    warehouse_id: int
    requested_sqft: float = 0
    lease_unit: str = "AREA"            # AREA, PLACE, BAY, BUILDING
    unit_count: Optional[int] = None
    booking_duration_type: str = "MONTHLY"
    duration_value: int = 3
    admin_notes: Optional[str] = None

class AdminExpiringActionRequest(BaseModel):
    message: Optional[str] = None
    extra_duration_value: Optional[int] = 1
    duration_type: Optional[str] = "MONTHLY"

class AssignInchargeAuditRequest(BaseModel):
    incharge_id: int
    notes: Optional[str] = None

class WarehouseTariffUpdateRequest(BaseModel):
    client_rate_per_sqft: float
    owner_rate_per_sqft: Optional[float] = None
    # Racked warehouse only. Not sent = keep; 0 = not offered (prices are per month, VAT included)
    price_per_place: Optional[float] = Field(None, ge=0)
    price_per_bay: Optional[float] = Field(None, ge=0)
    price_whole_building: Optional[float] = Field(None, ge=0)
    rack_area_sqft: Optional[float] = Field(None, ge=0)
    client_rates: Optional[dict] = None   # {"D", "W", "M3", "M6", "Y1"}, see services/price_plan.py. Not sent = keep
    notes: Optional[str] = None

class LeaseDiscountRequest(BaseModel):
    M3: float = Field(..., ge=0, le=50)
    M6: float = Field(..., ge=0, le=50)
    Y1: float = Field(..., ge=0, le=50)

class FareConfigUpdateRequest(BaseModel):
    platform_margin_percent: Optional[float] = 10.0
    flag_drop_van_pickup: Optional[float] = 1200.0
    flag_drop_mini_truck: Optional[float] = 1800.0
    flag_drop_heavy_truck: Optional[float] = 3200.0
    flag_drop_container_trailer: Optional[float] = 5000.0
    rate_per_km_van_pickup: Optional[float] = 65.0
    rate_per_km_mini_truck: Optional[float] = 85.0
    rate_per_km_heavy_truck: Optional[float] = 125.0
    rate_per_km_container_trailer: Optional[float] = 175.0
    weight_rate_per_tonne: Optional[float] = 150.0
    vat_rate_percent: Optional[float] = 0.0
    fuel_multiplier: Optional[float] = 1.0


# ---------------------------------------------------------------------------
# 1. PROPERTY AUDITS & APPROVALS (RULE 1: PHYSICAL AUDIT & LOCKOUT)
# ---------------------------------------------------------------------------
@router.get("/overview-summary")
def get_admin_overview_summary(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lightweight aggregate counts for SuperAdmin Overview KPIs and sidebar badges in 1 fast call."""
    active_statuses = [BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]
    total_contracted_sqft = db.query(
        func.coalesce(func.sum(WarehouseRequest.allocated_billed_sqft), 0.0)
    ).filter(WarehouseRequest.status.in_(active_statuses)).scalar() or 0.0
    active_leases_count = db.query(func.count(WarehouseRequest.id)).filter(
        WarehouseRequest.status.in_(active_statuses)
    ).scalar() or 0

    pending_schedule = db.query(func.count(ScheduledSpaceRequest.id)).filter(
        ScheduledSpaceRequest.status.in_(["NEW", "IN_REVIEW", "PENDING_REVIEW"])
    ).scalar() or 0
    pending_feature = db.query(func.count(ClientFeatureRequest.id)).filter(
        ClientFeatureRequest.status == "PENDING_REVIEW"
    ).scalar() or 0
    unread_notif = db.query(func.count(ClientNotification.id)).filter(
        ClientNotification.user_id == current_user.id,
        ClientNotification.is_read == False
    ).scalar() or 0
    now_naive = datetime.utcnow()
    soon_cutoff = now_naive + timedelta(days=30)
    expiring_count = db.query(func.count(WarehouseRequest.id)).filter(
        WarehouseRequest.status.in_(active_statuses),
        WarehouseRequest.lease_end_date.isnot(None),
        WarehouseRequest.lease_end_date <= soon_cutoff,
    ).scalar() or 0

    return {
        "pending_audits": db.query(func.count(Warehouse.id)).filter(Warehouse.is_approved == False).scalar() or 0,
        "pending_kyc": db.query(func.count(User.id)).filter(User.kyc_status == KycStatus.UNDER_REVIEW).scalar() or 0,
        "pending_vehicles": db.query(func.count(Vehicle.id)).filter(Vehicle.is_verified == False, Vehicle.removed_at.is_(None)).scalar() or 0,  # noqa: E712
        "pending_machineries": db.query(func.count(HeavyEquipment.id)).filter(HeavyEquipment.is_approved == False).scalar() or 0,  # noqa: E712
        "total_warehouses": db.query(func.count(Warehouse.id)).scalar() or 0,
        "bookings_count": db.query(func.count(WarehouseRequest.id)).scalar() or 0,
        "active_leases": int(active_leases_count),
        "total_contracted_sqft": float(total_contracted_sqft),
        "gross_monthly_volume_npr": float(db.query(func.coalesce(func.sum(WarehouseRequest.total_monthly_bill), 0.0))
                                          .filter(WarehouseRequest.status.in_(active_statuses)).scalar() or 0.0),
        "owners_count": db.query(func.count(User.id)).filter(User.role == UserRole.PROPERTY_OWNER).scalar() or 0,
        "clients_count": db.query(func.count(User.id)).filter(User.role == UserRole.COMMERCIAL_CLIENT).scalar() or 0,
        "expiring_leases_count": int(expiring_count),
        "pending_schedule_requests": int(pending_schedule),
        "pending_feature_requests": int(pending_feature),
        "client_requests_count": int(pending_schedule + pending_feature),
        "unread_notifications_count": int(unread_notif),
        "incharges_count": db.query(func.count(User.id)).filter(User.role == UserRole.WAREHOUSE_INCHARGE).scalar() or 0,
        "vehicles_count": db.query(func.count(Vehicle.id)).scalar() or 0,
        "machineries_count": db.query(func.count(HeavyEquipment.id)).scalar() or 0,
        "holds_count": db.query(func.count(Warehouse.id)).filter(
            (Warehouse.is_on_maintenance_hold == True) | (Warehouse.hold_reason_note.isnot(None))
        ).scalar() or 0,
        "auctions_count": db.query(func.count(StockAuctionItem.id)).scalar() or 0,
        "insurance_count": db.query(func.count(StockInsurancePolicy.id)).scalar() or 0,
        "users_count": db.query(func.count(User.id)).scalar() or 0,
    }


@router.get("/pending-warehouses")
@router.get("/pending")
def get_pending_warehouses(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all properties awaiting SuperAdmin / Incharge inspection & approval."""
    pending = (
        db.query(Warehouse)
        .options(
            joinedload(Warehouse.owner),
            joinedload(Warehouse.photos),
            joinedload(Warehouse.incharge_auditor),
        )
        .filter(Warehouse.is_approved == False)
        .order_by(Warehouse.created_at.desc())
        .all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, pending)
    results = []
    for w in pending:
        inc_info = incharge_map.get(w.id, {"id": None, "name": None, "phone": None})
        client_rate = float(w.client_rate_per_sqft if getattr(w, "client_rate_per_sqft", None) is not None else w.monthly_rate_per_sqft)
        results.append({
            "id": w.id,
            "owner_name": w.owner.full_name if w.owner else "Property Owner",
            "owner_email": w.owner.email if w.owner else "-",
            "owner_phone": w.owner.phone_number if w.owner else "-",
            "title": w.title,
            "space_type": w.space_type.value if hasattr(w.space_type, "value") else str(w.space_type),
            "total_sqft": w.total_sqft,
            "monthly_rate_per_sqft": w.monthly_rate_per_sqft,
            "owner_rate_per_sqft": w.monthly_rate_per_sqft,
            "client_rate_per_sqft": client_rate,
            "owner_rates": price_plan.owner_plan(w),
            "client_rates": price_plan.client_plan(w),
            "client_rates_set": bool(w.client_rates_json),
            "is_shared": w.shared,
            "neighborhood_landmark": w.neighborhood_landmark,
            "district": w.district,
            "latitude": w.latitude,
            "longitude": w.longitude,
            "road_access_ft": w.road_access_ft,
            "physical_audit_status": w.physical_audit_status.value if hasattr(w.physical_audit_status, "value") else str(w.physical_audit_status or "PENDING_INSPECTION"),
            "assigned_incharge_id": inc_info["id"],
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "is_on_maintenance_hold": bool(w.is_on_maintenance_hold),
            "photos": [p.photo_url for p in (w.photos or []) if p.photo_url],
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()],
            "created_at": w.created_at.strftime("%Y-%m-%d %H:%M") if w.created_at else "Recent"
        })
    return results


@router.get("/warehouses")
def get_all_admin_warehouses(
    status_filter: Optional[str] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Lists ALL registered warehouses across the platform with operational status tags,
    occupancy metrics, Owner Rate vs Client Base Tariff, and assigned Incharge details.
    """
    all_wh = (
        db.query(Warehouse)
        .options(
            joinedload(Warehouse.owner),
            joinedload(Warehouse.photos),
            joinedload(Warehouse.incharge_auditor),
        )
        .order_by(Warehouse.created_at.desc())
        .all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, all_wh)
    place_counts = lease_units.counts(db, [w.id for w in all_wh if w.uses_bays])
    results = []
    for w in all_wh:
        tot = float(w.total_sqft or 0.0)
        avail = float(w.available_sqft or 0.0)
        occ = round(max(0.0, tot - avail), 2)
        occ_pct = round((occ / tot) * 100.0, 1) if tot > 0 else 0.0
        owner_rate = float(w.monthly_rate_per_sqft or 45.0)
        client_rate = float(w.client_rate_per_sqft if getattr(w, "client_rate_per_sqft", None) is not None else owner_rate)

        inc_info = incharge_map.get(w.id, {"id": None, "name": None, "phone": None})

        tags = []
        if w.is_approved:
            tags.append("verified")
        else:
            tags.append("pending_audit")
        if occ > 0 or place_counts.get(w.id, {}).get("places_leased"):
            tags.append("on_lease")
        else:
            tags.append("empty")
        if w.is_on_maintenance_hold:
            tags.append("on_hold")

        if status_filter and status_filter != "all" and status_filter not in tags:
            continue

        results.append({
            "id": w.id,
            "title": w.title,
            "owner_name": w.owner.full_name if w.owner else "Property Owner",
            "owner_phone": w.owner.phone_number if w.owner else "-",
            "space_type": w.space_type.value if hasattr(w.space_type, "value") else str(w.space_type),
            "district": w.district,
            "neighborhood_landmark": w.neighborhood_landmark,
            "total_sqft": tot,
            "available_sqft": avail,
            "occupied_sqft": occ,
            "occupancy_percent": occ_pct,
            "owner_rate_per_sqft": owner_rate,
            "client_rate_per_sqft": client_rate,
            "owner_rates": price_plan.owner_plan(w),
            "client_rates": price_plan.client_plan(w),
            "client_rates_set": bool(w.client_rates_json),
            "uses_bays": w.uses_bays,
            "places": place_counts.get(w.id),
            "run_by_partner": bool(w.run_by_partner),
            "is_shared": w.shared,
            "price_per_place": w.price_per_place,
            "price_per_bay": w.price_per_bay,
            "price_whole_building": w.price_whole_building,
            "rack_area_sqft": w.rack_area_sqft,
            "is_approved": bool(w.is_approved),
            "is_available": bool(w.is_available),
            "is_on_maintenance_hold": bool(w.is_on_maintenance_hold),
            "hold_reason_note": w.hold_reason_note,
            "physical_audit_status": w.physical_audit_status.value if hasattr(w.physical_audit_status, "value") else str(w.physical_audit_status or "PENDING_INSPECTION"),
            "assigned_incharge_id": inc_info["id"],
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "status_tags": tags,
            "photos": [p.photo_url for p in (w.photos or []) if p.photo_url],
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()],
            "created_at": w.created_at.strftime("%Y-%m-%d %H:%M") if w.created_at else "Recent"
        })
    return results


@router.post("/warehouses/{warehouse_id}/assign-incharge")
def assign_incharge_for_inspection(
    warehouse_id: int,
    payload: AssignInchargeAuditRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Assigns a Warehouse Incharge staff member to inspect a property before final approval."""
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    inc = db.query(User).filter(
        User.id == payload.incharge_id,
        User.role == UserRole.WAREHOUSE_INCHARGE
    ).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Warehouse Incharge staff member not found.")
    if inc.employer_id:
        raise HTTPException(status_code=400, detail=f"{inc.full_name} is a partner's own staff. The inspection must be done by a KTM-WDC in-charge.")

    existing = db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.warehouse_id == wh.id,
        WarehouseInchargeAssignment.incharge_id == inc.id,
        WarehouseInchargeAssignment.is_active == True
    ).first()
    if not existing:
        db.add(WarehouseInchargeAssignment(
            warehouse_id=wh.id,
            incharge_id=inc.id,
            is_active=True
        ))

    wh.audited_by_incharge_id = inc.id
    if not wh.is_approved:
        wh.physical_audit_status = PhysicalAuditStatus.AUDIT_SCHEDULED
    if payload.notes:
        wh.physical_audit_notes = payload.notes.strip()

    db.add(WarehouseActivityLog(
        warehouse_id=wh.id,
        incharge_id=inc.id,
        log_type="PHYSICAL_INSPECTION_ASSIGNED",
        summary=f"Assigned {inc.full_name} for on-site physical audit of {wh.title}",
        detailed_notes=payload.notes or "SuperAdmin dispatched on-site inspector to verify area, access road & fire safety."
    ))
    create_client_notification(db, inc.id, "SITE_ASSIGNED", f"Please inspect: {wh.title}",
                               f"{wh.district}. Check the building and send your report. {payload.notes or ''}".strip(), "WAREHOUSE", wh.id)
    db.commit()
    return {
        "message": f"Assigned '{inc.full_name}' to inspect '{wh.title}'.",
        "warehouse_id": wh.id,
        "incharge_id": inc.id,
        "incharge_name": inc.full_name,
        "physical_audit_status": wh.physical_audit_status.value
    }


class WarehouseTypeRequest(BaseModel):
    space_type: str


@router.post("/warehouses/{warehouse_id}/space-type")
def set_warehouse_space_type(
    warehouse_id: int,
    payload: WarehouseTypeRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Corrects the warehouse type. Bays and racks are shown only for a Racked Warehouse; saved places are never deleted."""
    from backend.models import SpaceType
    from backend.services.space_types import SPACE_TYPES
    names = {v: en for v, en, _, _ in SPACE_TYPES}
    new = (payload.space_type or "").strip().upper()
    if new not in names:
        raise HTTPException(status_code=400, detail="Choose a type from the list.")
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if wh.uses_bays and new != "RACKED_WAREHOUSE" and db.query(WarehouseRequest.id).filter(
            WarehouseRequest.warehouse_id == wh.id, WarehouseRequest.lease_unit.in_(["PLACE", "BAY", "BUILDING"]), lease_units.ALIVE).first():
        raise HTTPException(status_code=409, detail="Clients lease pallet places, bays or the whole building here. Close those leases before changing the type.")
    wh.space_type = SpaceType(new)
    if new == "COLD_STORAGE":
        wh.has_cold_storage = True
    db.commit()
    return {"message": f"'{wh.title}' is now: {names[new]}.", "warehouse_id": wh.id, "space_type": new, "uses_bays": wh.uses_bays, "is_shared": wh.shared}


class WarehouseSharedRequest(BaseModel):
    is_shared: bool


@router.post("/warehouses/{warehouse_id}/shared")
def set_warehouse_shared(
    warehouse_id: int,
    payload: WarehouseSharedRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Shared: clients choose how much space they lease. Not shared: one client leases the whole warehouse."""
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if not payload.is_shared:
        renters = db.query(WarehouseRequest.client_id).filter(WarehouseRequest.warehouse_id == wh.id, lease_units.ALIVE).distinct().count()
        if renters > 1:
            raise HTTPException(status_code=409, detail=f"{renters} clients lease space here now, so it is a shared warehouse.")
        if wh.uses_bays and lease_units.price(wh, "BUILDING") <= 0:
            raise HTTPException(status_code=400, detail="Set the price for the whole building first (Set Tariff).")
    wh.is_shared = payload.is_shared
    db.commit()
    return {"message": f"'{wh.title}' is now {'shared: clients choose how much space they lease' if wh.is_shared else 'leased whole to one client'}.",
            "warehouse_id": wh.id, "is_shared": wh.shared}


@router.post("/warehouses/{warehouse_id}/set-tariff")
def set_warehouse_client_tariff(
    warehouse_id: int,
    payload: WarehouseTariffUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Allows SuperAdmin to set the Client-facing Base Tariff Rate independently
    from the Property Owner's base rate (without reducing Owner payouts).
    """
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if payload.client_rate_per_sqft < 5:
        raise HTTPException(status_code=400, detail="Client base tariff must be at least Rs. 5/sq ft.")

    if payload.client_rates is not None:
        wh.client_rates_json = json.dumps(price_plan.clean(payload.client_rates, price_plan.LONG + (price_plan.SHORT if wh.shared else ())))
    wh.client_rate_per_sqft = round(float(payload.client_rate_per_sqft), 2)
    if payload.owner_rate_per_sqft is not None and payload.owner_rate_per_sqft >= 5:
        wh.monthly_rate_per_sqft = round(float(payload.owner_rate_per_sqft), 2)

    extra = ""
    sent = {k: v for k, v in payload.model_dump().items()
            if k in ("price_per_place", "price_per_bay", "price_whole_building", "rack_area_sqft") and v is not None}
    if sent:
        if not wh.uses_bays:
            raise HTTPException(status_code=400, detail="Only a Racked Warehouse is leased by pallet place, bay or whole building.")
        if sent.get("rack_area_sqft", 0) > float(wh.total_sqft or 0):
            raise HTTPException(status_code=400, detail="The racks cannot take more floor than the building has.")
        for k, v in sent.items():
            setattr(wh, k, round(float(v), 2) or None)
        extra = " " + "; ".join(lease_units.unit_price_text(u, lease_units.price(wh, u)) for u in ("PLACE", "BAY", "BUILDING")
                                if lease_units.price(wh, u) > 0)

    db.commit()
    return {
        "message": f"Updated '{wh.title}' — Client Tariff: Rs. {wh.client_rate_per_sqft}/sqft (Owner Rate: Rs. {wh.monthly_rate_per_sqft}/sqft).{extra}",
        "warehouse_id": wh.id,
        "client_rate_per_sqft": wh.client_rate_per_sqft,
        "owner_rate_per_sqft": wh.monthly_rate_per_sqft
    }

@router.post("/warehouses/{warehouse_id}/approve")
@router.post("/warehouses/{warehouse_id}/audit")
def approve_warehouse_listing(
    warehouse_id: int,
    payload: dict = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    SuperAdmin signs off on the physical audit.
    Generates Master Commercial Lease PDF, records the physical lockout, and sends email.
    """
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    if warehouse.is_approved:
        return {"message": "Warehouse is already approved."}

    # Generate master commercial contract
    owner = warehouse.owner or db.query(User).filter(User.id == warehouse.owner_id).first()
    contract_data = generate_master_lease_contract(warehouse, owner) if owner else {}
    contract_url = contract_data.get("contract_number", f"KWDC-MLA-2083-{warehouse.id:04d}")

    # Approve & Lock
    warehouse.is_approved = True
    warehouse.is_available = True
    warehouse.physical_lockout_enforced = True
    warehouse.lease_contract_url = contract_url
    db.commit()

    # Send Notification Email + In-App Property Owner Notification
    email_sent = False
    if owner:
        from backend.services import notification_emails
        email_sent = notification_emails.warehouse_approved_owner(warehouse, owner, contract_data)
        create_client_notification(
            db,
            user_id=owner.id,
            event_type="STORAGE_APPROVED",
            title=f"Storage Approved: {warehouse.title}",
            message=(
                f"Your facility '{warehouse.title}' passed audit and is now LIVE for booking. "
                f"Terms & Conditions ({contract_url}) are ready."
            ),
            related_type="WAREHOUSE",
            related_id=warehouse.id,
            commit=True,
        )

    return {
        "message": f"Warehouse '{warehouse.title}' successfully audited and approved!",
        "warehouse_id": warehouse.id,
        "contract_url": contract_url,
        "email_dispatched": email_sent,
        "physical_lockout_enforced": True
    }


@router.post("/warehouses/{warehouse_id}/review")
def review_warehouse_listing(
    warehouse_id: int,
    payload: WarehouseReviewRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Allows SuperAdmin to request changes or reject a warehouse listing and notify the Property Owner."""
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    dec = (payload.decision or "").strip().upper()
    if dec == "APPROVE":
        return approve_warehouse_listing(warehouse_id=warehouse_id, current_user=current_user, db=db)
    if dec not in ("NEEDS_CHANGES", "REJECT"):
        raise HTTPException(status_code=400, detail="Decision must be APPROVE, NEEDS_CHANGES, or REJECT.")

    wh.is_approved = False
    wh.is_available = False
    wh.physical_audit_status = PhysicalAuditStatus.REPAIRS_REQUIRED
    if payload.admin_notes:
        wh.physical_audit_notes = payload.admin_notes.strip()

    if wh.owner_id:
        create_client_notification(
            db,
            user_id=wh.owner_id,
            event_type="STORAGE_CHANGES" if dec == "NEEDS_CHANGES" else "STORAGE_REJECTED",
            title=f"Storage {'Needs Changes' if dec == 'NEEDS_CHANGES' else 'Rejected'}: {wh.title}",
            message=payload.admin_notes or f"SuperAdmin marked '{wh.title}' as {dec.replace('_', ' ')}.",
            related_type="WAREHOUSE",
            related_id=wh.id,
        )
    db.commit()
    return {"message": f"Warehouse '{wh.title}' marked {dec}. Owner notified.", "status": dec}

@router.put("/warehouses/{warehouse_id}/admin-override")
def admin_override_features(
    warehouse_id: int,
    total_sqft: Optional[float] = None,
    monthly_rate: Optional[float] = None,
    three_phase: Optional[bool] = None,
    forklift_ramp: Optional[bool] = None,
    cctv: Optional[bool] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """SuperAdmin feature override."""
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    if total_sqft is not None:
        diff = total_sqft - warehouse.total_sqft
        warehouse.total_sqft = total_sqft
        warehouse.available_sqft = max(0.0, warehouse.available_sqft + diff)
    if monthly_rate is not None:
        warehouse.monthly_rate_per_sqft = monthly_rate
    if three_phase is not None:
        warehouse.has_three_phase_power = three_phase
    if forklift_ramp is not None:
        warehouse.has_forklift_ramp = forklift_ramp
    if cctv is not None:
        warehouse.has_cctv = cctv

    db.commit()
    return {
        "message": "Warehouse specifications updated successfully.",
        "warehouse_id": warehouse.id,
        "total_sqft": warehouse.total_sqft,
        "available_sqft": warehouse.available_sqft,
        "monthly_rate_per_sqft": warehouse.monthly_rate_per_sqft
    }


# ---------------------------------------------------------------------------
# 2. CLIENT LEASES & ACTIVATION (CONTINUOUS SQ FT CONTRACTING)
# ---------------------------------------------------------------------------
@router.get("/bookings")
def get_all_bookings(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all client booking requests and active tenancies with 2-hour SLA and deposit status."""
    sweep_expired_sla_and_gate_passes(db)
    bookings = (
        db.query(WarehouseRequest)
        .options(joinedload(WarehouseRequest.client), joinedload(WarehouseRequest.warehouse))
        .order_by(WarehouseRequest.created_at.desc())
        .all()
    )
    results = []
    for b in bookings:
        results.append({
            "id": b.id,
            "client_name": b.client.full_name,
            "client_email": b.client.email,
            "client_phone": b.client.phone_number,
            "warehouse_title": b.warehouse.title,
            "warehouse_id": b.warehouse_id,
            "requested_sqft": b.requested_sqft,
            "allocated_billed_sqft": b.allocated_billed_sqft,
            "space_text": b.space_text,
            "monthly_base_rent": b.monthly_base_rent,
            "kwdc_margin_amount": b.kwdc_margin_amount,
            "vat_13_percent": b.vat_13_percent,
            "total_monthly_bill": b.total_monthly_bill,
            "security_deposit_npr": float(getattr(b, "security_deposit_npr", 0.0) or 0.0),
            "deposit_status": getattr(b, "deposit_status", "NONE") or "NONE",
            "advance_payment_status": getattr(b, "advance_payment_status", "PAYMENT_DUE") or "PAYMENT_DUE",
            "payment_reference": getattr(b, "payment_reference", None),
            "admin_confirmed": bool(getattr(b, "admin_confirmed", False)),
            "sla_status": getattr(b, "sla_status", "HOLD_ACTIVE") or "HOLD_ACTIVE",
            "sla_expires_at": b.sla_expires_at.isoformat() if getattr(b, "sla_expires_at", None) else None,
            "lease_start_date": b.lease_start_date.strftime("%Y-%m-%d") if b.lease_start_date else None,
            "lease_end_date": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None,
            "booking_stage": (
                "ACTIVE_LEASED" if b.status in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED)
                else ("CANCELLED" if b.status == BookingStatus.CANCELLED
                      else ("PAYMENT_VERIFIED" if (getattr(b, "advance_payment_status", "") or "").upper() in ("VERIFIED", "PAID")
                            else ("PAYMENT_SUBMITTED" if (getattr(b, "advance_payment_status", "") or "").upper() == "SUBMITTED"
                                  else "BOOKED")))
            ),
            "status": b.status.value,
            "created_at": b.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results


@router.post("/bookings/{booking_id}/verify-payment")
def admin_verify_booking_payment(
    booking_id: int,
    payload: Optional[AdminVerifyPaymentRequest] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Section 6 step: Admin verifies client's submitted booking payment before warehouse assignment."""
    sweep_expired_sla_and_gate_passes(db)
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.status == BookingStatus.CANCELLED or getattr(booking, "sla_status", "") == "EXPIRED":
        raise HTTPException(status_code=400, detail="2-Hour SLA hold expired or booking was cancelled.")

    from backend.services import finance_service
    ref = ((payload.payment_reference or "").strip() if payload else "") or booking.payment_reference or ""
    finance_service.confirm_booking_payment(db, booking, method="BANK_TRANSFER", reference=ref, verified_by=current_user)
    if booking.status == BookingStatus.ACTIVE_LEASED:
        finance_service.refresh_overdue_state(db, booking)

    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{booking.warehouse_id}"
    create_client_notification(
        db,
        user_id=booking.client_id,
        event_type="PAYMENT_VERIFIED",
        title=f"Payment Verified: {wh_title}",
        message=(
            f"SuperAdmin verified payment for booking #{booking.id} at {wh_title}. "
            f"Admin will assign the warehouse next to activate your lease."
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    from backend.services import notification_emails
    pay_client = booking.client or db.query(User).filter(User.id == booking.client_id).first()
    if pay_client:
        notification_emails.payment_confirmed_client(booking, pay_client, "Bank transfer")
    return {
        "message": f"Payment verified for booking #{booking.id}. Click 'Assign Warehouse' to activate the lease.",
        "booking_id": booking.id,
        "advance_payment_status": "VERIFIED",
        "booking_stage": "PAYMENT_VERIFIED",
    }


@router.post("/bookings/{booking_id}/assign-warehouse")
def admin_assign_warehouse_to_booking(
    booking_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Section 6 final step: Assigns the warehouse after Payment Verified and activates the client lease."""
    sweep_expired_sla_and_gate_passes(db)
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.status in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED):
        return {"message": "Warehouse already assigned and lease active.", "status": "ACTIVE"}
    if booking.status == BookingStatus.CANCELLED or getattr(booking, "sla_status", "") == "EXPIRED":
        raise HTTPException(status_code=400, detail="2-Hour SLA hold expired or booking was cancelled.")
    adv_st = (getattr(booking, "advance_payment_status", "PAYMENT_DUE") or "PAYMENT_DUE").upper()
    if adv_st not in ("VERIFIED", "PAID"):
        raise HTTPException(status_code=400, detail="Payment must be verified first before assigning the warehouse.")

    wh = booking.warehouse
    if wh and wh.available_sqft < booking.allocated_billed_sqft:
        raise HTTPException(status_code=400, detail=f"Only {wh.available_sqft:,.2f} sq ft available.")

    booking.admin_confirmed = True
    booking.admin_confirmed_at = datetime.now(timezone.utc)
    activated = try_activate_booking_option_a(db, booking)
    if not activated:
        raise HTTPException(status_code=400, detail="Unable to assign warehouse within active SLA / capacity limits.")
    db.commit()
    return {
        "message": f"Warehouse assigned & Lease #{booking.id} is now ACTIVE in client's My Active Leases!",
        "booking_id": booking.id,
        "status": "ACTIVE_LEASED",
        "booking_stage": "ACTIVE_LEASED",
        "warehouse_available_sqft": wh.available_sqft if wh else None,
        "lease_start": booking.lease_start_date.strftime("%Y-%m-%d"),
        "lease_end": booking.lease_end_date.strftime("%Y-%m-%d"),
    }

@router.post("/bookings/{booking_id}/activate")
def activate_booking(
    booking_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Option A Dual Confirmation:
    SuperAdmin confirms booking within 2-hour SLA. If Client Payment is already PAID, activates immediately;
    otherwise records Admin confirmation and notifies Client to complete payment within the SLA window.
    """
    sweep_expired_sla_and_gate_passes(db)
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking request not found.")

    if booking.status in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED):
        return {"message": "Booking is already active.", "status": "ACTIVE"}

    if booking.status == BookingStatus.CANCELLED or getattr(booking, "sla_status", "") == "EXPIRED":
        raise HTTPException(status_code=400, detail="2-Hour SLA hold expired or booking was cancelled.")

    warehouse = booking.warehouse
    if warehouse.available_sqft < booking.allocated_billed_sqft:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot activate: only {warehouse.available_sqft:,.2f} sq ft available."
        )

    now_utc = datetime.now(timezone.utc)
    booking.admin_confirmed = True
    booking.admin_confirmed_at = now_utc

    activated = try_activate_booking_option_a(db, booking)
    if not activated:
        wh_title = warehouse.title if warehouse else f"Warehouse #{booking.warehouse_id}"
        dep = float(getattr(booking, "security_deposit_npr", 0.0) or 0.0)
        due = round(float(booking.total_monthly_bill or 0.0) + dep, 2)
        create_client_notification(
            db,
            user_id=booking.client_id,
            event_type="REQUEST_APPROVED",
            title=f"Admin Confirmed: Complete Payment for {wh_title}",
            message=(
                f"SuperAdmin approved booking #{booking.id} at {wh_title}. "
                f"Complete advance + deposit payment (Rs. {due:,.2f}) within the 2-hour SLA to activate."
            ),
            related_type="BOOKING",
            related_id=booking.id,
        )
        db.commit()
        return {
            "message": f"Admin confirmed booking #{booking.id}! Waiting for client payment within the 2-hour SLA.",
            "warehouse_available_sqft": warehouse.available_sqft,
            "status": "PENDING_CLIENT_PAYMENT",
            "admin_confirmed": True,
        }

    db.commit()
    return {
        "message": f"Booking #{booking.id} activated! {booking.space_text} leased.",
        "warehouse_available_sqft": warehouse.available_sqft,
        "status": "ACTIVE",
        "admin_confirmed": True,
        "lease_start": booking.lease_start_date.strftime("%Y-%m-%d"),
        "lease_end": booking.lease_end_date.strftime("%Y-%m-%d")
    }


@router.post("/bookings/{booking_id}/reject")
def reject_booking(
    booking_id: int,
    reason: Optional[str] = "Space unavailable per operational review.",
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.status == BookingStatus.ACTIVE_LEASED:
        raise HTTPException(status_code=400, detail="Cannot reject an already active lease.")

    booking.status = BookingStatus.CANCELLED
    booking.sla_status = "CANCELLED"
    from backend.services import finance_service
    finance_service.create_booking_refund(db, booking, f"Booking rejected: {reason}")
    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{booking.warehouse_id}"
    create_client_notification(
        db,
        user_id=booking.client_id,
        event_type="REQUEST_REJECTED",
        title=f"Booking Rejected: {wh_title}",
        message=f"Booking #{booking.id} for {wh_title} was declined by SuperAdmin. Reason: {reason}",
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    from backend.services import notification_emails
    rej_client = booking.client or db.query(User).filter(User.id == booking.client_id).first()
    if rej_client:
        notification_emails.booking_rejected(booking, rej_client, reason or "")
    return {"message": f"Booking #{booking.id} rejected and SLA hold released.", "status": "CANCELLED"}


# ---------------------------------------------------------------------------
# 3. WAREHOUSE INCHARGE PROVISIONING & STAFF MANAGEMENT
# (Staff accounts created & provisioned by Admin and issued to Incharge)
# ---------------------------------------------------------------------------
@router.get("/incharges")
def get_all_incharges(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Returns all Warehouse Incharge staff accounts provisioned by SuperAdmin,
    along with their assigned facility names and operational activity metrics.
    """
    incharges = db.query(User).filter(User.role == UserRole.WAREHOUSE_INCHARGE).order_by(User.created_at.desc()).all()
    bosses = {u.id: (u.company_name or u.full_name) for u in db.query(User).filter(User.id.in_({i.employer_id for i in incharges if i.employer_id} or [-1]))}
    results = []
    for inc in incharges:
        rows = (db.query(WarehouseInchargeAssignment)
                .filter(WarehouseInchargeAssignment.incharge_id == inc.id, WarehouseInchargeAssignment.is_active == True)
                .order_by(WarehouseInchargeAssignment.assigned_date.asc()).all())
        sites, seen = [], set()
        for a in rows:   # one in-charge can look after several warehouses
            if a.warehouse_id in seen or not a.warehouse:
                continue
            seen.add(a.warehouse_id)
            sites.append({"id": a.warehouse_id, "title": a.warehouse.title, "district": a.warehouse.district})
        assigned_warehouse_id = sites[0]["id"] if sites else None
        assigned_warehouse_title = ", ".join(s["title"] for s in sites) if sites else "Unassigned / Roaming"
        assigned_date = rows[0].assigned_date.strftime("%Y-%m-%d") if rows else None
        logs_count = db.query(WarehouseActivityLog).filter(WarehouseActivityLog.incharge_id == inc.id).count()

        results.append({
            "id": inc.id,
            "full_name": inc.full_name,
            "email": inc.email,
            "phone_number": inc.phone_number,
            "has_app_pin": bool(inc.login_pin_hash),
            "is_active": inc.is_active,
            "is_verified": inc.is_verified,
            "kyc_status": inc.kyc_status.value,
            "assigned_warehouse_id": assigned_warehouse_id,
            "assigned_warehouse_title": assigned_warehouse_title,
            "warehouses": sites,
            "partner_name": bosses.get(inc.employer_id),       # a partner's own staff, not KTM-WDC's
            "assigned_date": assigned_date,
            "logs_count": logs_count,
            "created_at": inc.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results

@router.post("/incharges")
def provision_incharge_staff(
    payload: InchargeProvisionRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    SuperAdmin provisions a new Warehouse Incharge staff account:
    - Creates staff user with WAREHOUSE_INCHARGE role.
    - Assigns to specific warehouse facility.
    - Generates or sets temporary password.
    - Pre-verifies account (is_active=True, is_verified=True, kyc_status=APPROVED).
    - Returns credentials bundle for immediate sharing to incharge via SMS/WhatsApp/Email.
    """
    email_clean = payload.email.strip().lower()
    phone_clean = payload.phone_number.strip()

    if db.query(User).filter(User.email == email_clean).first():
        raise HTTPException(status_code=400, detail="A staff user with this email address already exists.")

    if db.query(User).filter(User.phone_number == phone_clean).first():
        raise HTTPException(status_code=400, detail="A staff user with this mobile number already exists.")

    wanted = []
    for wid in list(payload.warehouse_ids or []) + ([payload.warehouse_id] if payload.warehouse_id else []):
        if wid and wid not in wanted:
            wanted.append(wid)
    sites = []
    for wid in wanted:
        w = db.query(Warehouse).filter(Warehouse.id == wid).first()
        if not w:
            raise HTTPException(status_code=404, detail=f"Selected warehouse facility #{wid} does not exist.")
        sites.append(w)
    warehouse = sites[0] if sites else None

    # Determine password
    raw_password = payload.password.strip() if payload.password and payload.password.strip() else "Kw" + secrets.token_urlsafe(9)
    pin_clean = validate_login_pin(payload.login_pin) if (payload.login_pin or "").strip() else None

    incharge_user = User(
        email=email_clean,
        phone_number=phone_clean,
        full_name=payload.full_name.strip(),
        company_name="KTM-WDC Facility Operations",
        operating_location=(warehouse.district or "Kathmandu") if warehouse else "Kathmandu Valley",
        hashed_password=get_password_hash(raw_password),
        role=UserRole.WAREHOUSE_INCHARGE,
        is_active=True,
        is_verified=True,
        kyc_status=KycStatus.VERIFIED,
        login_pin_hash=get_password_hash(pin_clean) if pin_clean else None
    )
    db.add(incharge_user)
    db.commit()
    db.refresh(incharge_user)

    for w in sites:
        db.add(WarehouseInchargeAssignment(incharge_id=incharge_user.id, warehouse_id=w.id, is_active=True))
    if sites:
        db.commit()

    return {
        "message": f"Warehouse Incharge '{incharge_user.full_name}' provisioned successfully!",
        "incharge_id": incharge_user.id,
        "full_name": incharge_user.full_name,
        "email": incharge_user.email,
        "phone_number": incharge_user.phone_number,
        "temporary_password": raw_password,
        "login_pin": pin_clean,
        "assigned_facility_id": warehouse.id if warehouse else None,
        "assigned_facility_ids": [w.id for w in sites],
        "assigned_facility_name": ", ".join(w.title for w in sites) if sites else "Unassigned (Assign via Property Audits)",
        "login_portal_url": "https://ktmwdc.vercel.app/login"
    }

# ---------------------------------------------------------------------------
# ADMIN OFFICIALS (Leasing / Operations / Finance): only the Super Admin creates and manages them.
# ---------------------------------------------------------------------------
class OfficialCreateRequest(BaseModel):
    full_name: str
    email: str
    phone_number: str
    scope: str                       # LEASING / OPERATIONS / FINANCE
    password: Optional[str] = None   # blank = a random temporary password


class OfficialUpdateRequest(BaseModel):
    scope: Optional[str] = None
    is_active: Optional[bool] = None
    full_name: Optional[str] = None
    phone_number: Optional[str] = None


def require_full_superadmin(current_user: User = Depends(require_roles([UserRole.SUPERADMIN]))) -> User:
    from backend.services.official_scope import is_full_superadmin
    if not is_full_superadmin(current_user):
        raise HTTPException(status_code=403, detail="Only the Super Admin can do this.")
    return current_user


def _official_scope(value: str) -> str:
    from backend.services.official_scope import SCOPES
    s = (value or "").strip().upper()
    if s not in SCOPES:
        raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(SCOPES)}.")
    return s


def _official_json(u: User) -> dict:
    from backend.services.official_scope import SCOPES
    return {"id": u.id, "full_name": u.full_name, "email": u.email, "phone_number": u.phone_number,
            "scope": u.admin_scope, "role_title": SCOPES.get(u.admin_scope or "", "Super Admin"),
            "is_active": u.is_active, "created_at": u.created_at.strftime("%Y-%m-%d") if u.created_at else None}


def _temp_password() -> str:
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
    return "KWDC@" + "".join(secrets.choice(chars) for _ in range(8))


@router.get("/officials")
def list_officials(current_user: User = Depends(require_full_superadmin), db: Session = Depends(get_db)):
    from backend.services.official_scope import SCOPES
    rows = (db.query(User).filter(User.role == UserRole.SUPERADMIN)
            .order_by(User.admin_scope.isnot(None), User.created_at.asc()).all())
    return {"officials": [_official_json(u) for u in rows], "roles": [{"value": k, "label": v} for k, v in SCOPES.items()]}


@router.post("/officials")
def create_official(payload: OfficialCreateRequest, current_user: User = Depends(require_full_superadmin),
                    db: Session = Depends(get_db)):
    scope = _official_scope(payload.scope)
    email = payload.email.strip().lower()
    phone = payload.phone_number.strip()
    if not payload.full_name.strip() or "@" not in email or not phone:
        raise HTTPException(status_code=400, detail="Name, email and mobile number are needed.")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="An account with this email already exists.")
    if db.query(User).filter(User.phone_number == phone).first():
        raise HTTPException(status_code=400, detail="An account with this mobile number already exists.")
    raw = (payload.password or "").strip() or _temp_password()
    if len(raw) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
    u = User(email=email, phone_number=phone, full_name=payload.full_name.strip(), company_name="KTM-WDC",
             operating_location="Kathmandu Valley", hashed_password=get_password_hash(raw), role=UserRole.SUPERADMIN,
             admin_scope=scope, is_active=True, is_verified=True, kyc_status=KycStatus.VERIFIED)
    db.add(u)
    db.commit()
    db.refresh(u)
    return {**_official_json(u), "temporary_password": raw, "login_portal_url": "https://ktmwdc.vercel.app/login",
            "message": f"{u.full_name} can now sign in as {_official_json(u)['role_title']}."}


def _get_official(db: Session, official_id: int) -> User:
    u = db.query(User).filter(User.id == official_id, User.role == UserRole.SUPERADMIN).first()
    if not u or not u.admin_scope:
        raise HTTPException(status_code=404, detail="Official not found. (The Super Admin account cannot be changed here.)")
    return u


@router.put("/officials/{official_id}")
def update_official(official_id: int, payload: OfficialUpdateRequest, current_user: User = Depends(require_full_superadmin),
                    db: Session = Depends(get_db)):
    u = _get_official(db, official_id)
    if payload.scope is not None:
        u.admin_scope = _official_scope(payload.scope)
    if payload.is_active is not None:
        u.is_active = bool(payload.is_active)
    if payload.full_name and payload.full_name.strip():
        u.full_name = payload.full_name.strip()
    if payload.phone_number and payload.phone_number.strip():
        phone = payload.phone_number.strip()
        if db.query(User).filter(User.phone_number == phone, User.id != u.id).first():
            raise HTTPException(status_code=400, detail="Another account already uses this mobile number.")
        u.phone_number = phone
    db.commit()
    return {**_official_json(u), "message": f"{u.full_name} updated."}


@router.post("/officials/{official_id}/reset-password")
def reset_official_password(official_id: int, current_user: User = Depends(require_full_superadmin),
                            db: Session = Depends(get_db)):
    u = _get_official(db, official_id)
    raw = _temp_password()
    u.hashed_password = get_password_hash(raw)
    db.commit()
    return {"message": f"New temporary password for {u.full_name}.", "temporary_password": raw, "email": u.email}


@router.post("/incharges/{incharge_id}/set-pin")
def admin_set_incharge_pin(
    incharge_id: int,
    payload: InchargePinRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Sets / resets the phone + PIN sign-in for a warehouse in-charge (KTM-WDC Ops app)."""
    inc = db.query(User).filter(User.id == incharge_id, User.role == UserRole.WAREHOUSE_INCHARGE).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Warehouse in-charge not found.")
    pin = validate_login_pin(payload.pin)
    inc.login_pin_hash = get_password_hash(pin)
    db.commit()
    return {"message": f"App PIN set for {inc.full_name}. They sign in with {inc.phone_number} + this PIN.",
            "phone_number": inc.phone_number}


@router.put("/incharges/{incharge_id}/warehouses")
def set_incharge_warehouses(
    incharge_id: int,
    payload: InchargeWarehousesRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Sets every warehouse this in-charge looks after. Warehouses left out are taken off; others stay as they were."""
    inc = db.query(User).filter(User.id == incharge_id, User.role == UserRole.WAREHOUSE_INCHARGE).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incharge staff member not found.")
    wanted = []
    for wid in payload.warehouse_ids or []:
        if wid not in wanted:
            if not db.query(Warehouse.id).filter(Warehouse.id == wid).first():
                raise HTTPException(status_code=404, detail=f"Warehouse #{wid} not found.")
            wanted.append(wid)
    partner.refuse_other_sites(inc, db.query(Warehouse).filter(Warehouse.id.in_(wanted or [-1])).all())
    active = db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.incharge_id == inc.id, WarehouseInchargeAssignment.is_active == True).all()
    have = set()
    for a in active:
        if a.warehouse_id in wanted and a.warehouse_id not in have:
            have.add(a.warehouse_id)
        else:
            a.is_active = False          # taken off (or a duplicate row)
    for wid in wanted:
        if wid not in have:
            db.add(WarehouseInchargeAssignment(incharge_id=inc.id, warehouse_id=wid, is_active=True))
    from backend.services.tell import tell_new_duty
    tell_new_duty(db, inc.id, set(wanted) - have, {a.warehouse_id for a in active} - set(wanted))
    db.commit()
    n = len(wanted)
    return {"message": f"{inc.full_name} now looks after {n} warehouse{'' if n == 1 else 's'}.", "warehouse_ids": wanted}


@router.put("/incharges/{incharge_id}/reassign")
def reassign_incharge_facility(
    incharge_id: int,
    payload: InchargeReassignRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    inc = db.query(User).filter(User.id == incharge_id, User.role == UserRole.WAREHOUSE_INCHARGE).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incharge staff member not found.")

    warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Selected warehouse facility not found.")

    partner.refuse_other_sites(inc, [warehouse])
    # Older call: ADD this warehouse; the in-charge keeps their other warehouses (one in-charge, many warehouses).
    # To take warehouses off, use PUT /incharges/{id}/warehouses.
    if not db.query(WarehouseInchargeAssignment).filter(
            WarehouseInchargeAssignment.incharge_id == inc.id, WarehouseInchargeAssignment.warehouse_id == warehouse.id,
            WarehouseInchargeAssignment.is_active == True).first():
        db.add(WarehouseInchargeAssignment(incharge_id=inc.id, warehouse_id=warehouse.id, is_active=True))
        from backend.services.tell import tell_new_duty
        tell_new_duty(db, inc.id, [warehouse.id])
        db.commit()

    return {"message": f"Staff '{inc.full_name}' now also looks after '{warehouse.title}'."}

@router.put("/incharges/{incharge_id}/status")
def toggle_incharge_status(
    incharge_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    inc = db.query(User).filter(User.id == incharge_id, User.role == UserRole.WAREHOUSE_INCHARGE).first()
    if not inc:
        raise HTTPException(status_code=404, detail="Incharge staff member not found.")

    inc.is_active = not inc.is_active
    db.commit()
    status_str = "Activated" if inc.is_active else "Suspended"
    return {"message": f"Incharge staff '{inc.full_name}' is now {status_str}.", "is_active": inc.is_active}


# ---------------------------------------------------------------------------
# 4. FACILITY LOGS & SECURITY OPERATIONS
# ---------------------------------------------------------------------------
def _batch_lookup_wh_and_users(db: Session, rows: list, user_attr: str = "incharge_id"):
    """Batch loads Warehouse and User maps in <=2 queries to eliminate N+1 queries on logs/incidents."""
    wh_ids = list({r.warehouse_id for r in rows if getattr(r, "warehouse_id", None)})
    u_ids = list({getattr(r, user_attr) for r in rows if getattr(r, user_attr, None)})
    wh_map = {w.id: w for w in db.query(Warehouse).filter(Warehouse.id.in_(wh_ids)).all()} if wh_ids else {}
    u_map = {u.id: u for u in db.query(User).filter(User.id.in_(u_ids)).all()} if u_ids else {}
    return wh_map, u_map


@router.get("/incharge-logs")
def get_incharge_logs(
    warehouse_id: Optional[int] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all activity and inspection logs submitted by Warehouse Incharges (optionally filtered per warehouse)."""
    q = db.query(WarehouseActivityLog)
    if warehouse_id is not None:
        q = q.filter(WarehouseActivityLog.warehouse_id == warehouse_id)
    logs = q.order_by(WarehouseActivityLog.created_at.desc()).all()
    wh_map, inc_map = _batch_lookup_wh_and_users(db, logs, "incharge_id")
    results = []
    for l in logs:
        wh = wh_map.get(l.warehouse_id)
        inc = inc_map.get(l.incharge_id)
        results.append({
            "id": l.id,
            "warehouse_id": l.warehouse_id,
            "warehouse_title": wh.title if wh else "Storage Facility",
            "incharge_name": inc.full_name if inc else "Staff",
            "incharge_phone": inc.phone_number if inc else "-",
            "log_type": l.log_type,
            "summary": l.summary,
            "detailed_notes": l.detailed_notes,
            "admin_reviewed": l.admin_reviewed,
            "admin_feedback": l.admin_feedback,
            "timestamp": l.created_at.strftime("%Y-%m-%d %H:%M") if l.created_at else "Recent"
        })
    return results

@router.post("/incharge-logs/{log_id}/feedback")
def submit_admin_feedback(
    log_id: int,
    feedback: str,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    log = db.query(WarehouseActivityLog).filter(WarehouseActivityLog.id == log_id).first()
    if not log:
        raise HTTPException(status_code=404, detail="Log not found.")

    log.admin_reviewed = True
    log.admin_feedback = feedback
    if log.incharge_id and (feedback or "").strip():
        create_client_notification(db, log.incharge_id, "REPORT_FEEDBACK", "KTM-WDC replied to your report", feedback.strip()[:300], "INCIDENT", log.id)
    db.commit()
    return {"message": "Feedback submitted to Warehouse Incharge."}


@router.get("/incident-reports")
def get_admin_incident_reports(
    warehouse_id: Optional[int] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all Warehouse Incharge & Security hazard/police incident reports (optionally filtered per warehouse)."""
    q = db.query(IncidentReport)
    if warehouse_id is not None:
        q = q.filter(IncidentReport.warehouse_id == warehouse_id)
    reports = q.order_by(IncidentReport.created_at.desc()).all()
    wh_map, rep_map = _batch_lookup_wh_and_users(db, reports, "incharge_id")
    results = []
    for r in reports:
        wh = wh_map.get(r.warehouse_id)
        reporter = rep_map.get(r.incharge_id)
        results.append({
            "id": r.id,
            "warehouse_id": r.warehouse_id,
            "warehouse_title": wh.title if wh else f"Warehouse #{r.warehouse_id}",
            "reporter_name": reporter.full_name if reporter else "Facility Staff",
            "reporter_phone": reporter.phone_number if reporter else "-",
            "incident_category": r.incident_category,
            "severity": r.severity.value if hasattr(r.severity, "value") else str(r.severity),
            "description": r.description,
            "action_taken": r.action_taken,
            "police_alert_dispatched": bool(r.police_alert_dispatched),
            "timestamp": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "Recent"
        })
    return results


# ---------------------------------------------------------------------------
# 5. LIVE FLEET TELEMETRY RADAR (CENTRAL DISPATCH RADAR)
# ---------------------------------------------------------------------------
@router.get("/fleet-radar")
def get_fleet_telemetry_radar(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Returns all registered fleet vehicles and live GPS telemetry metrics for SuperAdmin central dispatch.
    """
    vehicles = db.query(Vehicle).filter(Vehicle.removed_at.is_(None)).all()
    results = []

    hubs = [
        {"node": "Teku Freight Terminal", "lat": 27.6950, "lng": 85.3060},
        {"node": "Balaju Industrial Ring Road", "lat": 27.7350, "lng": 85.3010},
        {"node": "Koteshwor Junction", "lat": 27.6785, "lng": 85.3490},
        {"node": "Kalimati Cargo Hub", "lat": 27.6985, "lng": 85.2930},
        {"node": "Birgunj ICD Corridor", "lat": 27.0330, "lng": 84.8580},
    ]

    for idx, v in enumerate(vehicles):
        driver_name = getattr(v, "assigned_driver", None).full_name if getattr(v, "assigned_driver", None) else "Unassigned / Fleet Pool"
        driver_phone = getattr(v, "assigned_driver", None).phone_number if getattr(v, "assigned_driver", None) else "-"
        partner_name = v.fleet_partner.company_name or v.fleet_partner.full_name if getattr(v, "fleet_partner", None) else "Independent Partner"

        hub = hubs[idx % len(hubs)]
        lat = getattr(v, "current_lat", None) or getattr(v, "current_latitude", None) or hub["lat"]
        lng = getattr(v, "current_lng", None) or getattr(v, "current_longitude", None) or hub["lng"]
        is_avail = getattr(v, "is_available", True) or getattr(v, "is_active", True)
        speed = getattr(v, "current_speed_kmh", None) or (32.0 if is_avail else 0.0)
        v_cat = getattr(v, "category", None) or getattr(v, "vehicle_category", "mini_truck")
        v_cat_str = v_cat.value if hasattr(v_cat, "value") else str(v_cat)
        payload_tons = round(getattr(v, "payload_capacity_kg", 5000.0) / 1000.0, 1)

        results.append({
            "id": v.id,
            "license_plate": v.license_plate,
            "vehicle_category": v_cat_str,
            "payload_capacity_tons": payload_tons,
            "bluebook_number": v.bluebook_number or f"BB-2081-{v.id:04d}",
            "is_active": is_avail,
            "driver_name": driver_name,
            "driver_phone": driver_phone,
            "partner_name": partner_name,
            "current_node": hub["node"],
            "latitude": lat,
            "longitude": lng,
            "speed_kmh": speed,
            "telemetry_status": "BROADCASTING_LIVE" if is_avail else "IDLE_OFFLINE"
        })
    return results


@router.get("/vehicles")
def get_all_admin_vehicles(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Master SuperAdmin Vehicle & Bluebook Registry across all Fleet Partners & Independent Drivers."""
    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.fleet_partner), joinedload(Vehicle.drivers))
        .filter(Vehicle.removed_at.is_(None))
        .order_by(Vehicle.id.desc())
        .all()
    )
    results = []
    for v in vehicles:
        partner = v.fleet_partner
        drivers_list = v.drivers or []
        driver_summary = ", ".join(f"{d.full_name} ({d.phone_number})" for d in drivers_list) if drivers_list else "Unassigned / Fleet Pool"
        cat_str = v.category.value if hasattr(v.category, "value") else str(v.category)
        results.append({
            "id": v.id,
            "license_plate": v.license_plate,
            "model_name": v.model_name,
            "category": cat_str,
            "payload_capacity_kg": v.payload_capacity_kg,
            "payload_capacity_tons": round((v.payload_capacity_kg or 0.0) / 1000.0, 2),
            "volume_capacity_cft": v.volume_capacity_cft or 0.0,
            "bluebook_number": v.bluebook_number,
            "bluebook_photo_url": v.bluebook_photo_url,
            "bluebook_photo_urls": v.bluebook_pages,
            "insurance_photo_urls": v.insurance_pages,
            "is_verified": bool(v.is_verified),
            "is_available": bool(v.is_available),
            "fleet_partner_id": v.fleet_partner_id,
            "partner_name": (partner.company_name or partner.full_name) if partner else "Fleet Partner",
            "partner_phone": partner.phone_number if partner else "-",
            "partner_kyc_status": partner.kyc_status.value if partner and hasattr(partner.kyc_status, "value") else "PENDING_SUBMISSION",
            "operator_type": (getattr(partner, "fleet_operator_type", None) or "COMMERCIAL_3PL") if partner else "COMMERCIAL_3PL",
            "assigned_drivers": driver_summary,
            "created_at": v.created_at.strftime("%Y-%m-%d") if v.created_at else "-"
        })
    return results


@router.post("/vehicles/{vehicle_id}/verify")
def admin_verify_vehicle_bluebook(
    vehicle_id: int,
    verified: bool = True,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Approves or suspends a registered vehicle's DoTM Bluebook verification."""
    v = db.query(Vehicle).filter(Vehicle.id == vehicle_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Vehicle not found.")
    if v.fleet_partner_id and bool(v.is_verified) != bool(verified):
        create_client_notification(db, v.fleet_partner_id, "VEHICLE_APPROVED" if verified else "VEHICLE_STOPPED",
                                   f"{v.license_plate} is approved" if verified else f"{v.license_plate} is stopped",
                                   "This vehicle can take trips now." if verified else "Check its bluebook papers in the app, or call KTM-WDC.",
                                   "VEHICLE", v.id)
    v.is_verified = verified
    db.commit()
    state = "Bluebook verified" if verified else "suspended / unverified"
    return {"message": f"Vehicle '{v.license_plate}' ({v.model_name}) {state}.", "is_verified": v.is_verified}


# ---------------------------------------------------------------------------
# 6. SPACE OWNER DISBURSEMENTS & PAYOUTS LEDGER (FIN-TECH RECONCILIATION)
# ---------------------------------------------------------------------------
@router.get("/payouts")
def get_owner_disbursement_ledger(
    status: Optional[str] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Owner payouts created when rent is actually collected (first payment on lease start, then each paid
    monthly bill): 90% of the VAT-exclusive rent goes to the Property Owner, 10% is the KTM-WDC fee.
    """
    from backend.models import OwnerPayout
    q = db.query(OwnerPayout)
    if status:
        q = q.filter(OwnerPayout.status == status.upper())
    results = []
    for p in q.order_by(OwnerPayout.status.asc(), OwnerPayout.created_at.desc()).all():
        b = db.query(WarehouseRequest).filter(WarehouseRequest.id == p.booking_id).first()
        wh = b.warehouse if b else None
        owner = db.query(User).filter(User.id == p.owner_id).first()
        results.append({
            "payout_id": p.id,
            "booking_id": p.booking_id,
            "lease_number": f"KWDC-LEASE-{p.booking_id:04d}",
            "period_label": p.period_label,
            "warehouse_id": wh.id if wh else None,
            "warehouse_title": wh.title if wh else "Storage Space",
            "warehouse_location": f"{wh.district or 'Kathmandu'}, {wh.neighborhood_landmark or 'Bagmati'}" if wh else "-",
            "owner_name": owner.full_name if owner else "-",
            "owner_email": owner.email if owner else "-",
            "owner_phone": owner.phone_number if owner else "-",
            "owner_bank": " / ".join(x for x in [getattr(owner, "bank_name", None), getattr(owner, "bank_account_number", None)] if x) if owner else "",
            "client_name": b.client.full_name if b and b.client else "-",
            "allocated_sqft": b.allocated_billed_sqft if b else 0,
            "space_text": b.space_text if b else "",
            "monthly_gross_rent": p.gross_base_rent,
            "kwdc_platform_fee_10pct": p.platform_fee,
            "net_owner_payout_90pct": p.amount_npr,
            "payout_status": "DISBURSED" if p.status == "PAID" else "APPROVED_PENDING_DISBURSEMENT",
            "status": p.status,
            "method": p.method,
            "reference": p.reference,
            "paid_at": p.paid_at.strftime("%Y-%m-%d") if p.paid_at else None,
            "disbursement_cycle": "After rent is received",
            "lease_start_date": b.lease_start_date.strftime("%Y-%m-%d") if b and b.lease_start_date else "-",
        })
    return results


def _pay_owner_payouts(db: Session, payouts: list, method: str, reference: str, admin: User) -> float:
    from backend.services import finance_service, notification_emails
    if not payouts:
        raise HTTPException(status_code=400, detail="No payout is due.")
    ref = (reference or "").strip()
    if len(ref) < 4:
        raise HTTPException(status_code=400, detail="Enter the bank / ConnectIPS transaction reference of the transfer you made.")
    total = 0.0
    for p in payouts:
        finance_service.pay_owner_payout(db, p, method=method, reference=ref, paid_by=admin)
        total += float(p.amount_npr or 0)
        create_client_notification(
            db, user_id=p.owner_id, event_type="OWNER_PAYOUT",
            title=f"Rental Payout Sent: Rs. {float(p.amount_npr):,.2f}",
            message=f"Payout for Lease #KWDC-LEASE-{p.booking_id:04d} ({p.period_label}) sent via {method} (Ref: {ref}).",
            related_type="PAYOUT", related_id=p.id,
        )
    db.commit()
    for p in payouts:
        b = db.query(WarehouseRequest).filter(WarehouseRequest.id == p.booking_id).first()
        owner = db.query(User).filter(User.id == p.owner_id).first()
        if b and owner:
            notification_emails.owner_payout_sent(b, owner, b.warehouse, p.amount_npr, method, ref)
    return round(total, 2)


@router.post("/payouts/{booking_id}/disburse")
def disburse_owner_payout(
    booking_id: int,
    payload: PayoutDisburseRequest,
    payout_id: Optional[int] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Record that KTM-WDC has transferred the owner's share. Pays one payout (payout_id) or all DUE payouts of the lease."""
    from backend.models import OwnerPayout
    q = db.query(OwnerPayout).filter(OwnerPayout.booking_id == booking_id, OwnerPayout.status == "DUE")
    if payout_id:
        q = q.filter(OwnerPayout.id == payout_id)
    total = _pay_owner_payouts(db, q.all(), payload.payment_method, payload.transaction_ref, current_user)
    return {
        "message": f"Owner payout of Rs. {total:,.2f} for Lease #KWDC-LEASE-{booking_id:04d} recorded as sent via {payload.payment_method}.",
        "transaction_ref": payload.transaction_ref,
        "disbursement_status": "DISBURSED",
        "amount_npr": total,
    }


# ---------------------------------------------------------------------------
# 7. MAINTENANCE HOLD & SPACE FREEZE MANAGER
# ---------------------------------------------------------------------------
@router.get("/maintenance-holds")
def get_maintenance_hold_requests(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Returns all warehouse maintenance holds requested by property owners."""
    holds = db.query(Warehouse).filter(
        (Warehouse.is_on_maintenance_hold == True) | (Warehouse.hold_reason_note.isnot(None))
    ).order_by(Warehouse.created_at.desc()).all()

    results = []
    for w in holds:
        results.append({
            "warehouse_id": w.id,
            "warehouse_title": w.title,
            "owner_name": w.owner.full_name,
            "owner_phone": w.owner.phone_number,
            "total_sqft": w.total_sqft,
            "available_sqft": w.available_sqft,
            "is_on_maintenance_hold": w.is_on_maintenance_hold,
            "hold_reason_note": w.hold_reason_note or "Routine inspection and maintenance.",
            "is_available": w.is_available,
            "created_at": w.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results

@router.post("/maintenance-holds/{warehouse_id}/action")
def manage_maintenance_hold(
    warehouse_id: int,
    payload: MaintenanceActionRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    action_upper = payload.action.upper()
    if action_upper == "APPROVE":
        wh.is_on_maintenance_hold = True
        wh.is_available = False
        msg = f"Maintenance hold on '{wh.title}' APPROVED. Space temporarily frozen from public marketplace."
    elif action_upper == "RELEASE":
        wh.is_on_maintenance_hold = False
        wh.hold_reason_note = None
        if wh.is_approved:
            wh.is_available = True
        msg = f"Maintenance hold on '{wh.title}' RELEASED. Space restored to active marketplace capacity."
    else:
        raise HTTPException(status_code=400, detail="Invalid action. Must be 'APPROVE' or 'RELEASE'.")

    if wh.owner_id:
        create_client_notification(db, wh.owner_id, "WAREHOUSE_HOLD",
                                   f"{wh.title}: " + ("closed for repair" if action_upper == "APPROVE" else "open again"),
                                   "Your repair request was approved. New clients cannot book it for now." if action_upper == "APPROVE"
                                   else "The repair hold is over. Clients can book it again.", "WAREHOUSE", wh.id)
    db.commit()
    return {"message": msg, "is_on_maintenance_hold": wh.is_on_maintenance_hold, "is_available": wh.is_available}


# ---------------------------------------------------------------------------
# 8. PLATFORM USER DIRECTORY & RBAC GOVERNANCE
# ---------------------------------------------------------------------------
@router.get("/users")
def get_all_users(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all registered platform users with verification and KYC status."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    results = []
    for u in users:
        # SuperAdmin is the platform auditor/guarantor, inherently verified and exempt from operational KYC
        is_superadmin = (u.role == UserRole.SUPERADMIN)
        kyc_val = "EXEMPT" if is_superadmin else u.kyc_status.value
        results.append({
            "id": u.id,
            "full_name": u.full_name,
            "email": u.email,
            "phone_number": u.phone_number,
            "role": u.role.value,
            "operating_location": u.operating_location,
            "is_active": u.is_active,
            "is_verified": True if is_superadmin else bool(u.is_verified),
            "kyc_status": kyc_val,
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "Recent"
        })
    return results

@router.post("/users/{user_id}/status")
def toggle_user_account_status(
    user_id: int,
    payload: UserStatusUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    if u.role == UserRole.SUPERADMIN and u.id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot deactivate the active SuperAdmin session.")

    u.is_active = payload.is_active
    db.commit()
    state = "Active" if u.is_active else "Suspended"
    return {"message": f"User account '{u.full_name}' is now {state}.", "is_active": u.is_active}

@router.get("/users/{user_id}/kyc")
def get_user_kyc_dossier(
    user_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Retrieves full role-specific KYC dossier for SuperAdmin audit."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")

    profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == u.id).first()
    fleet_vehicles = []
    fleet_drivers = []
    if u.role == UserRole.FLEET_PARTNER:
        for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == u.id, Vehicle.removed_at.is_(None)).all():
            fleet_vehicles.append({
                "id": v.id,
                "category": v.category.value if hasattr(v.category, "value") else str(v.category),
                "model_name": v.model_name,
                "license_plate": v.license_plate,
                "bluebook_number": v.bluebook_number,
                "bluebook_photo_url": v.bluebook_photo_url,
                "bluebook_photo_urls": v.bluebook_pages,
                "insurance_photo_urls": v.insurance_pages,
                "payload_capacity_kg": v.payload_capacity_kg,
                "is_verified": bool(v.is_verified),
            })
        for d in db.query(Driver).filter(Driver.fleet_partner_id == u.id, Driver.is_active == True).all():
            fleet_drivers.append({
                "id": d.id,
                "full_name": d.full_name,
                "phone_number": d.phone_number,
                "license_number": d.license_number,
                "license_category": d.license_category,
                "id_document_type": getattr(d, "id_document_type", "CITIZENSHIP"),
                "citizenship_no": d.citizenship_no,
                "license_photo_front_url": getattr(d, "license_photo_front_url", None) or getattr(d, "license_photo_url", None),
                "license_photo_back_url": getattr(d, "license_photo_back_url", None),
                "id_doc_front_url": getattr(d, "id_doc_front_url", None) or getattr(d, "citizenship_photo_url", None),
                "id_doc_back_url": getattr(d, "id_doc_back_url", None),
                "profile_photo_url": getattr(d, "profile_photo_url", None),
                "kyc_status": d.kyc_status.value if hasattr(d.kyc_status, "value") else str(d.kyc_status),
            })

    machines, operators, agency = [], [], None
    if u.role == UserRole.EQUIPMENT_OWNER:
        from backend.models import EquipmentOperator
        for m in db.query(HeavyEquipment).filter(HeavyEquipment.owner_id == u.id).all():
            machines.append({"id": m.id, "equipment_type": m.equipment_type, "model_name": m.model_name,
                             "registration_no": m.registration_no, "capacity_ton": m.capacity_ton, "photo_url": m.photo_url,
                             "hourly_rate_npr": m.hourly_rate_npr, "daily_rate_npr": m.daily_rate_npr,
                             "monthly_rate_npr": m.monthly_rate_npr, "is_approved": bool(m.is_approved)})
        for o in db.query(EquipmentOperator).filter(EquipmentOperator.owner_id == u.id).all():
            operators.append({"id": o.id, "full_name": o.full_name, "phone_number": o.phone_number,
                              "certification_no": o.certification_no, "profile_photo_url": o.profile_photo_url})
    if u.role == UserRole.SECURITY_AGENCY:
        from backend.models import SecurityAgency, GuardPersonnel
        ag = db.query(SecurityAgency).filter(SecurityAgency.user_id == u.id).first()
        if ag:
            agency = {"id": ag.id, "agency_name": ag.agency_name, "license_no": ag.home_ministry_license_no,
                      "emergency_contact_phone": ag.emergency_contact_phone, "is_verified": bool(ag.is_verified),
                      "guards": [{"id": g.id, "guard_name": g.guard_name, "phone_number": g.phone_number,
                                  "shift_type": g.shift_type, "profile_photo_url": g.profile_photo_url}
                                 for g in db.query(GuardPersonnel).filter(GuardPersonnel.agency_id == ag.id).all()]}

    return {
        "user_id": u.id,
        "full_name": u.full_name,
        "email": u.email,
        "phone_number": u.phone_number,
        "role": u.role.value,
        "equipment_operator_type": getattr(u, "equipment_operator_type", None),
        "machines": machines,
        "operators": operators,
        "agency": agency,
        "fleet_operator_type": getattr(u, "fleet_operator_type", None),
        "kyc_status": u.kyc_status.value,
        "is_verified": u.is_verified,
        "profile_photo_url": getattr(u, "profile_photo_url", None),
        "vehicles": fleet_vehicles,
        "drivers": fleet_drivers,
        "profile": {
            "contact_phone": profile.contact_phone if profile else None,
            # Property Owner: strictly Citizenship and Bank Account proof
            "citizenship_number": profile.citizenship_number if profile else None,
            "citizenship_front_url": profile.citizenship_front_url if profile else None,
            "citizenship_back_url": profile.citizenship_back_url if profile else None,
            "bank_name": profile.bank_name if profile else None,
            "bank_account_number": profile.bank_account_number if profile else None,
            "bank_account_name": profile.bank_account_name if profile else None,
            "bank_branch": profile.bank_branch if profile else None,
            "bank_proof_doc_url": profile.bank_proof_doc_url if profile else None,
            # Commercial Client
            "company_name": profile.company_name if profile else u.company_name,
            "company_reg_number": profile.company_reg_number if profile else None,
            "company_pan_vat": profile.company_pan_vat or u.kyc_pan_vat if profile else u.kyc_pan_vat,
            "company_reg_doc_url": profile.company_reg_doc_url if profile else None,
            "company_pan_doc_url": profile.company_pan_doc_url if profile else None,
            "authorized_signatory_name": profile.authorized_signatory_name if profile else None,
            "authorized_signatory_doc_url": profile.authorized_signatory_doc_url if profile else None,
            # Fleet Partner
            "fleet_operator_pan_vat": profile.fleet_operator_pan_vat if profile else None,
            "fleet_operator_reg_no": profile.fleet_operator_reg_no if profile else None,
            "fleet_operator_doc_url": profile.fleet_operator_doc_url if profile else None,
            "admin_review_notes": profile.admin_review_notes if profile else None,
            "owner_pan_number": getattr(profile, "owner_pan_number", None) if profile else None,
            "owner_pan_doc_url": getattr(profile, "owner_pan_doc_url", None) if profile else None,
            "resubmission_fields": json.loads(getattr(profile, "resubmission_fields_json", None) or "[]") if profile else [],
            "kyc_history": json.loads(getattr(profile, "kyc_history_json", None) or "[]") if profile else [],
            "verified_at": profile.verified_at.strftime("%Y-%m-%d %H:%M") if profile and profile.verified_at else None
        } if profile else None
    }

@router.post("/users/{user_id}/kyc-verify")
def set_user_kyc_status(
    user_id: int,
    payload: UserKycUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")

    profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == u.id).first()
    now = datetime.now(timezone.utc)
    status_upper = payload.kyc_status.upper()

    def _append_history(status_label: str, reason: str, flagged: list[str] | None = None):
        if not profile:
            return
        try:
            hist = json.loads(getattr(profile, "kyc_history_json", None) or "[]")
        except Exception:
            hist = []
        hist.append({
            "status": status_label,
            "actor": current_user.email,
            "at": now.strftime("%Y-%m-%d %H:%M UTC"),
            "reason": reason or f"Marked {status_label}",
            "flagged_fields": flagged or [],
        })
        profile.kyc_history_json = json.dumps(hist)

    if status_upper in ["APPROVED", "VERIFIED"]:
        u.kyc_status = KycStatus.VERIFIED
        u.is_verified = True
        u.kyc_verified_at = now
        if profile:
            profile.kyc_status = KycStatus.VERIFIED
            profile.verified_at = now
            profile.resubmission_fields_json = None
            if payload.admin_notes:
                profile.admin_review_notes = payload.admin_notes
            _append_history("VERIFIED", payload.admin_notes or "Approved by SuperAdmin")
        if u.role == UserRole.FLEET_PARTNER:
            for d in db.query(Driver).filter(Driver.fleet_partner_id == u.id).all():
                d.kyc_status = KycStatus.VERIFIED
            for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == u.id).all():
                v.is_verified = True
        create_client_notification(
            db,
            user_id=u.id,
            event_type="KYC_APPROVED",
            title="KYC Verification Approved",
            message=payload.admin_notes or "Your KYC & payout banking verification has been approved by KTM-WDC Admin.",
            related_type="KYC",
            related_id=u.id,
        )
    elif status_upper == "RESUBMISSION_REQUESTED":
        flagged = [f.strip() for f in (payload.flagged_fields or []) if f and f.strip()]
        u.kyc_status = KycStatus.RESUBMISSION_REQUESTED
        u.is_verified = True  # Keeps login active so user can fix & re-upload flagged documents
        if profile:
            profile.kyc_status = KycStatus.RESUBMISSION_REQUESTED
            profile.resubmission_fields_json = json.dumps(flagged)
            profile.admin_review_notes = payload.admin_notes or "Please re-upload the flagged KYC document(s)."
            _append_history("RESUBMISSION_REQUESTED", profile.admin_review_notes, flagged)
        create_client_notification(
            db,
            user_id=u.id,
            event_type="KYC_RESUBMISSION",
            title="KYC Re-submission Requested",
            message=(
                f"Flagged docs: {', '.join(flagged) if flagged else 'Documents'}. "
                + (payload.admin_notes or "Please re-upload the highlighted documents.")
            ),
            related_type="KYC",
            related_id=u.id,
        )
    elif status_upper == "REJECTED":
        u.kyc_status = KycStatus.REJECTED
        if profile:
            profile.kyc_status = KycStatus.REJECTED
            profile.resubmission_fields_json = None
            if payload.admin_notes:
                profile.admin_review_notes = payload.admin_notes
            _append_history("REJECTED", payload.admin_notes or "Final KYC rejection by SuperAdmin")
        if u.role == UserRole.FLEET_PARTNER:
            for d in db.query(Driver).filter(Driver.fleet_partner_id == u.id).all():
                d.kyc_status = KycStatus.REJECTED
            for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == u.id).all():
                v.is_verified = False
        create_client_notification(
            db,
            user_id=u.id,
            event_type="KYC_REJECTED",
            title="KYC Application Rejected",
            message=payload.admin_notes or "Your KYC submission was rejected by compliance review.",
            related_type="KYC",
            related_id=u.id,
        )
    else:
        u.kyc_status = KycStatus.UNDER_REVIEW
        if profile:
            profile.kyc_status = KycStatus.UNDER_REVIEW
            _append_history("UNDER_REVIEW", payload.admin_notes or "Returned to review")

    db.commit()
    from backend.services import notification_emails
    if status_upper in ["APPROVED", "VERIFIED"]:
        notification_emails.kyc_approved(u, payload.admin_notes or "")
    elif status_upper == "RESUBMISSION_REQUESTED":
        notification_emails.kyc_resubmission(
            u, [f.strip() for f in (payload.flagged_fields or []) if f and f.strip()], payload.admin_notes or ""
        )
    elif status_upper == "REJECTED":
        notification_emails.kyc_rejected(u, payload.admin_notes or "")
    return {"message": f"KYC status for '{u.full_name}' updated to {u.kyc_status.value}.", "kyc_status": u.kyc_status.value}

@router.get("/system-status")
def get_system_status(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Returns database backend status and high-level platform health metrics."""
    db_info = get_db_info()
    user_count = db.query(User).count()
    unverified_count = db.query(User).filter(User.is_verified == False).count()
    pending_kyc_count = db.query(User).filter(User.kyc_status == KycStatus.UNDER_REVIEW).count()
    wh_count = db.query(Warehouse).count()
    return {
        "database": db_info["label"],
        "database_engine": db_info["engine"],
        "is_sqlite_fallback": db_info["is_sqlite"],
        "user_count": user_count,
        "unverified_email_count": unverified_count,
        "pending_kyc_count": pending_kyc_count,
        "warehouse_count": wh_count,
        "active_admin": current_user.email
    }

@router.post("/users/{user_id}/verify-email")
def admin_verify_user_email(
    user_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Allows SuperAdmin to manually verify an account's email if OTP email delivery is delayed."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    u.is_verified = True
    u.otp_code = None
    db.commit()
    return {"message": f"Email verified and activated for '{u.full_name}' ({u.email}).", "is_verified": True}

@router.post("/users/{user_id}/resend-otp")
def admin_resend_user_otp(
    user_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Regenerates OTP and re-dispatches to user's email, returning OTP code to SuperAdmin for emergency onboarding."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    otp_code = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    u.otp_code = otp_code
    u.otp_expires_at = now + timedelta(minutes=15)
    db.commit()
    email_sent = send_otp_email(to_email=u.email, to_name=u.full_name, otp_code=otp_code)
    return {
        "message": f"New OTP generated for {u.email}.",
        "otp_code": otp_code,
        "email_dispatched": email_sent
    }

@router.get("/invoices")
def get_admin_invoices(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Retrieves all IRD Schedule 13 electronic tax invoices for platform accounting."""
    invoices = db.query(TaxInvoice).order_by(TaxInvoice.issued_at.desc()).all()
    results = []
    for inv in invoices:
        results.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "buyer_name": inv.buyer_name,
            "buyer_pan_vat": inv.buyer_pan_vat or "N/A",
            "seller_name": inv.seller_name,
            "seller_pan_vat": inv.seller_pan_vat,
            "taxable_base_amount": inv.taxable_base_amount,
            "kwdc_admin_margin": inv.kwdc_admin_margin,
            "vat_13_percent": inv.vat_13_percent,
            "gross_total_npr": inv.gross_total_npr,
            "qr_payload": inv.qr_payload,
            "payment_status": inv.payment_status.value if hasattr(inv.payment_status, "value") else str(inv.payment_status),
            "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
            "storage_booking_id": inv.storage_booking_id,
            "freight_order_id": inv.freight_order_id,
            "lease_bill_id": inv.lease_bill_id,
            "fiscal_year": inv.fiscal_year,
            "is_provisional": bool(inv.is_provisional),
            "pdf_url": None if str(inv.invoice_number or "").startswith("DRAFT") else f"/api/finance/invoices/{inv.id}/pdf",
        })
    return results


# ---------------------------------------------------------------------------
# 11. SUPERADMIN FREIGHT TARIFF & PLATFORM MARGIN CONTROLLER (OPTION A)
# ---------------------------------------------------------------------------
@router.get("/fare-config")
def get_fare_tariff_config(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Returns current platform margin % and base formula tariff parameters.
    Includes simulated 15 KM corridor benchmark calculations across vehicle types.
    """
    cfg = get_platform_config(db)

    # Simulate 15km benchmark samples for admin instant preview
    sample_categories = [
        ("PICKUP_VAN", "Pickup / Tata Ace / Bolero (< 1.5T)", 1000.0),
        ("MINI_TRUCK", "Mini Truck / Canter (1.5T - 3.5T)", 2500.0),
        ("HEAVY_TRUCK", "Heavy Truck (3.5T - 10T)", 6000.0),
        ("CONTAINER_TRAILER", "Container / Trailer (> 10T)", 12000.0)
    ]
    simulations = []
    for cat_code, cat_label, weight_kg in sample_categories:
        calc = calculate_freight_benchmark(
            db=db,
            vehicle_category=cat_code,
            distance_km=15.0,
            cargo_weight_kg=weight_kg
        )
        simulations.append({
            "category_code": cat_code,
            "category_label": cat_label,
            "distance_km": 15.0,
            "weight_kg": weight_kg,
            "benchmark_fare_npr": calc["benchmark_fare_npr"],
            "platform_revenue_npr": calc["platform_revenue_npr"],
            "driver_payout_npr": calc["driver_payout_npr"],
            "formula_breakdown": calc["formula_description"]
        })

    return {
        "config_key": cfg.config_key,
        "platform_margin_percent": cfg.platform_margin_percent,
        "flag_drops": {
            "van_pickup": cfg.flag_drop_van_pickup,
            "mini_truck": cfg.flag_drop_mini_truck,
            "heavy_truck": cfg.flag_drop_heavy_truck,
            "container_trailer": cfg.flag_drop_container_trailer
        },
        "rates_per_km": {
            "van_pickup": cfg.rate_per_km_van_pickup,
            "mini_truck": cfg.rate_per_km_mini_truck,
            "heavy_truck": cfg.rate_per_km_heavy_truck,
            "container_trailer": cfg.rate_per_km_container_trailer
        },
        "weight_rate_per_tonne": cfg.weight_rate_per_tonne,
        "fuel_multiplier": cfg.fuel_multiplier,
        "vat_rate_percent": cfg.vat_rate_percent,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
        "simulations_15km": simulations
    }


@router.post("/fare-config")
def update_fare_tariff_config(
    payload: FareConfigUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    SuperAdmin updates the platform margin % and freight tariff base formula parameters.
    Changes apply dynamically to all subsequent benchmark calculations.
    """
    cfg = get_platform_config(db)

    if payload.platform_margin_percent is not None:
        cfg.platform_margin_percent = max(0.0, min(100.0, float(payload.platform_margin_percent)))
    if payload.flag_drop_van_pickup is not None:
        cfg.flag_drop_van_pickup = max(0.0, float(payload.flag_drop_van_pickup))
    if payload.flag_drop_mini_truck is not None:
        cfg.flag_drop_mini_truck = max(0.0, float(payload.flag_drop_mini_truck))
    if payload.flag_drop_heavy_truck is not None:
        cfg.flag_drop_heavy_truck = max(0.0, float(payload.flag_drop_heavy_truck))
    if payload.flag_drop_container_trailer is not None:
        cfg.flag_drop_container_trailer = max(0.0, float(payload.flag_drop_container_trailer))

    if payload.rate_per_km_van_pickup is not None:
        cfg.rate_per_km_van_pickup = max(0.0, float(payload.rate_per_km_van_pickup))
    if payload.rate_per_km_mini_truck is not None:
        cfg.rate_per_km_mini_truck = max(0.0, float(payload.rate_per_km_mini_truck))
    if payload.rate_per_km_heavy_truck is not None:
        cfg.rate_per_km_heavy_truck = max(0.0, float(payload.rate_per_km_heavy_truck))
    if payload.rate_per_km_container_trailer is not None:
        cfg.rate_per_km_container_trailer = max(0.0, float(payload.rate_per_km_container_trailer))

    if payload.weight_rate_per_tonne is not None:
        cfg.weight_rate_per_tonne = max(0.0, float(payload.weight_rate_per_tonne))
    if payload.fuel_multiplier is not None:
        cfg.fuel_multiplier = max(0.1, float(payload.fuel_multiplier))
    if payload.vat_rate_percent is not None:
        cfg.vat_rate_percent = max(0.0, float(payload.vat_rate_percent))

    db.commit()
    db.refresh(cfg)

    return {
        "message": f"Freight tariff & platform margin updated successfully! Platform margin set to {cfg.platform_margin_percent}%.",
        "platform_margin_percent": cfg.platform_margin_percent,
        "fuel_multiplier": cfg.fuel_multiplier,
        "weight_rate_per_tonne": cfg.weight_rate_per_tonne
    }


# ---------------------------------------------------------------------------
# 12. WAREHOUSEMAN'S LIEN (60-DAY RULE), REMINDER PUSH & AUCTION LEDGER
# ---------------------------------------------------------------------------
class LienReminderRequest(BaseModel):
    stage: str # OVERDUE_MONTH_1, NOTICE_15_DAYS, NOTICE_7_DAYS, GATE_FROZEN_5_DAYS, FINAL_NOTICE_48_HOURS, FORFEITED_AUCTION
    custom_message: Optional[str] = None

class AuctionUpdateRequest(BaseModel):
    auction_status: str # CATALOGUED, AUCTION_ACTIVE, SOLD, REDEEMED
    reserve_price_npr: Optional[float] = None
    winning_bid_npr: Optional[float] = None
    buyer_name: Optional[str] = None
    buyer_phone: Optional[str] = None
    admin_notes: Optional[str] = None


@router.get("/lien-overdue-leases")
def get_lien_and_overdue_leases(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all leases with their advance payment status, overdue countdowns, and notification logs."""
    bookings = (
        db.query(WarehouseRequest)
        .options(joinedload(WarehouseRequest.client), joinedload(WarehouseRequest.warehouse))
        .order_by(WarehouseRequest.created_at.desc())
        .all()
    )
    now = datetime.now(timezone.utc)
    results = []
    for b in bookings:
        days_left = None
        if b.default_countdown_deadline:
            dl = b.default_countdown_deadline
            if dl.tzinfo is None:
                dl = dl.replace(tzinfo=timezone.utc)
            days_left = max(0, (dl - now).days)

        results.append({
            "id": b.id,
            "lease_ref": f"KWDC-LEASE-{b.id:04d}",
            "client_name": b.client.full_name if b.client else "Client",
            "client_email": b.client.email if b.client else "-",
            "warehouse_title": b.warehouse.title if b.warehouse else "Warehouse",
            "allocated_billed_sqft": b.allocated_billed_sqft,
            "space_text": b.space_text,
            "booking_duration_type": getattr(b, "booking_duration_type", "MONTHLY"),
            "duration_days": getattr(b, "duration_days", 90),
            "total_monthly_bill": b.total_monthly_bill,
            "status": b.status.value,
            "advance_payment_status": getattr(b, "advance_payment_status", "PAYMENT_DUE"),
            "is_gate_frozen": bool(getattr(b, "is_gate_frozen", False)),
            "is_forfeited": bool(getattr(b, "is_forfeited", False)),
            "days_to_forfeiture": days_left,
            "last_reminder_stage": getattr(b, "last_reminder_stage", None),
            "last_reminder_sent_at": b.last_reminder_sent_at.strftime("%Y-%m-%d %H:%M") if getattr(b, "last_reminder_sent_at", None) else None,
            "notifications_count": len(b.lien_notifications) if getattr(b, "lien_notifications", None) else 0
        })
    return results


@router.post("/bookings/{booking_id}/push-lien-reminder")
def admin_push_lien_reminder(
    booking_id: int,
    payload: LienReminderRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Admin dispatches an escalating overdue notice (Month 1, 15 Days, 7 Days, 5 Days Freeze,
    48 Hours Final Notice, or Day 60 Stock Forfeiture & Auction).
    """
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")

    valid_stages = [
        "OVERDUE_MONTH_1", "NOTICE_15_DAYS", "NOTICE_7_DAYS",
        "GATE_FROZEN_5_DAYS", "FINAL_NOTICE_48_HOURS", "FORFEITED_AUCTION"
    ]
    if payload.stage not in valid_stages:
        raise HTTPException(status_code=400, detail=f"Invalid stage. Choose one of {valid_stages}")

    return push_lien_notification(db, booking, payload.stage, payload.custom_message)


@router.post("/lien-sweep")
def admin_trigger_lien_sweep(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Executes automated 60-day overdue escalation check across all unpaid leases."""
    actions = run_overdue_sweep(db)
    return {
        "message": f"Overdue sweep completed. {len(actions)} lease alert(s) / action(s) triggered.",
        "actions": actions
    }


@router.get("/auctions")
def get_admin_auction_lots(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists all forfeited stock lots transferred to KTM-WDC for liquidation auction."""
    lots = db.query(StockAuctionItem).order_by(StockAuctionItem.forfeited_at.desc()).all()
    return [
        {
            "id": l.id,
            "lot_number": l.lot_number,
            "booking_id": l.booking_id,
            "warehouse_title": l.warehouse.title if l.warehouse else f"Warehouse #{l.warehouse_id}",
            "former_client_name": l.client.full_name if l.client else "Defaulted Tenant",
            "item_summary": l.item_summary,
            "estimated_valuation_npr": l.estimated_valuation_npr,
            "arrears_owed_npr": l.arrears_owed_npr,
            "reserve_price_npr": l.reserve_price_npr,
            "winning_bid_npr": l.winning_bid_npr,
            "auction_status": l.auction_status,
            "buyer_name": l.buyer_name,
            "forfeited_at": l.forfeited_at.strftime("%Y-%m-%d") if l.forfeited_at else "",
            "auction_scheduled_at": l.auction_scheduled_at.strftime("%Y-%m-%d") if l.auction_scheduled_at else "",
            "admin_notes": l.admin_notes
        }
        for l in lots
    ]


@router.post("/auctions/{auction_id}/update")
def update_auction_lot(
    auction_id: int,
    payload: AuctionUpdateRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    lot = db.query(StockAuctionItem).filter(StockAuctionItem.id == auction_id).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Auction lot not found.")
    from backend.services.official_scope import is_full_superadmin
    if payload.auction_status.upper() == "SOLD" and not is_full_superadmin(current_user):
        raise HTTPException(status_code=403, detail="Only the Super Admin can give the final yes to sell auction goods.")

    lot.auction_status = payload.auction_status.upper()
    if payload.reserve_price_npr is not None:
        lot.reserve_price_npr = float(payload.reserve_price_npr)
    if payload.winning_bid_npr is not None:
        lot.winning_bid_npr = float(payload.winning_bid_npr)
    if payload.buyer_name is not None:
        lot.buyer_name = payload.buyer_name
    if payload.buyer_phone is not None:
        lot.buyer_phone = payload.buyer_phone
    if payload.admin_notes is not None:
        lot.admin_notes = payload.admin_notes
    if lot.auction_status == "SOLD":
        lot.sold_at = datetime.now(timezone.utc)

    db.commit()
    return {
        "message": f"Auction Lot {lot.lot_number} updated to {lot.auction_status}.",
        "auction_status": lot.auction_status
    }


# ---------------------------------------------------------------------------
# 13. OWNER CHANGE REQUESTS (15-DAY DELISTING & RATE REVISIONS)
# ---------------------------------------------------------------------------
class AdminChangeProcessRequest(BaseModel):
    status: str # APPROVED or REJECTED
    admin_notes: Optional[str] = None

@router.get("/change-requests")
def get_owner_change_requests(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    reqs = db.query(WarehouseChangeRequest).order_by(WarehouseChangeRequest.created_at.desc()).all()
    return [
        {
            "id": r.id,
            "warehouse_id": r.warehouse_id,
            "warehouse_title": r.warehouse.title if r.warehouse else f"Warehouse #{r.warehouse_id}",
            "owner_name": r.owner.full_name if r.owner else "Owner",
            "request_type": r.request_type,
            "requested_rate_per_sqft": r.requested_rate_per_sqft,
            "requested_rates": json.loads(r.requested_rates_json or "{}"),
            "rate_now": r.warehouse.monthly_rate_per_sqft if r.warehouse else None,
            "rates_now": price_plan.owner_plan(r.warehouse) if r.warehouse else None,
            "client_rate_now": price_plan.client_plan(r.warehouse)["M1"] if r.warehouse else None,
            "reason_note": r.reason_note,
            "status": r.status,
            "admin_notes": r.admin_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else ""
        }
        for r in reqs
    ]

@router.post("/change-requests/{req_id}/process")
def process_owner_change_request(
    req_id: int,
    payload: AdminChangeProcessRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    req = db.query(WarehouseChangeRequest).filter(WarehouseChangeRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Change request not found.")

    decision = payload.status.upper()
    if decision not in ("APPROVED", "REJECTED"):
        raise HTTPException(status_code=400, detail="Status must be APPROVED or REJECTED.")
    if req.status != "PENDING_REVIEW":
        raise HTTPException(status_code=409, detail="This request was answered already.")

    req.status = decision
    req.admin_notes = payload.admin_notes
    req.processed_at = datetime.now(timezone.utc)

    wh = req.warehouse
    if decision == "APPROVED" and wh:
        if req.request_type == "DELISTING_15_DAYS":
            wh.is_available = False
            wh.hold_reason_note = f"Owner Delisting Approved: {req.reason_note}"
        elif req.request_type == "RATE_REVISION" and req.requested_rate_per_sqft and req.requested_rate_per_sqft > 0:
            wh.monthly_rate_per_sqft = float(req.requested_rate_per_sqft)
            if req.requested_rates_json:
                wh.owner_rates_json = req.requested_rates_json

    what = "take it off the list" if req.request_type == "DELISTING_15_DAYS" else "change the rent"
    create_client_notification(db, req.owner_id, "WAREHOUSE_REQUEST",
                               f"Request {decision.lower()}: {wh.title if wh else 'your warehouse'}",
                               f"Your request to {what} was {decision.lower()}. {payload.admin_notes or ''}".strip(), "WAREHOUSE", req.warehouse_id)
    db.commit()
    return {
        "message": f"Owner change request #{req.id} ({req.request_type}) marked {decision}.",
        "status": decision
    }


@router.get("/sms-outbox")
def get_admin_sms_outbox(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Returns recent OTP & system SMS dispatches (ideal for zero-cost Sandbox/QA OTP inspection)."""
    logs = db.query(SmsOutboxLog).order_by(SmsOutboxLog.created_at.desc()).limit(50).all()
    return {
        "provider_mode": get_sms_provider_mode(),
        "logs": [
            {
                "id": l.id,
                "phone_number": l.phone_number,
                "message": l.message,
                "purpose": l.purpose,
                "provider": l.provider,
                "status": l.status,
                "external_ref": l.external_ref,
                "created_at": l.created_at.strftime("%Y-%m-%d %H:%M:%S") if l.created_at else "",
            }
            for l in logs
        ],
    }


@router.get("/holdover-leases")
def get_holdover_leases(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists expired leases whose clients still hold un-cleared inventory in storage."""
    now_naive = datetime.utcnow()
    expired = db.query(WarehouseRequest).filter(
        WarehouseRequest.is_forfeited == False,
        WarehouseRequest.lease_end_date != None,
        WarehouseRequest.lease_end_date < now_naive,
    ).all()
    alerts = []
    for lease in expired:
        items = db.query(StockItem).filter(
            StockItem.client_id == lease.client_id,
            StockItem.warehouse_id == lease.warehouse_id,
        ).all()
        rem_units = sum(int(i.total_quantity or 0) + int(getattr(i, "reserved_quantity", 0) or 0) for i in items)
        if rem_units > 0:
            alerts.append({
                "booking_id": lease.id,
                "warehouse_title": lease.warehouse.title if lease.warehouse else f"Warehouse #{lease.warehouse_id}",
                "client_name": lease.client.full_name if lease.client else "Client",
                "client_phone": lease.client.phone_number if lease.client else "-",
                "lease_end_date": lease.lease_end_date.strftime("%Y-%m-%d"),
                "remaining_units": rem_units,
            })
    return alerts


@router.get("/security-agencies")
def get_admin_security_agencies(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists registered security agencies awaiting or holding Home Ministry license verification."""
    agencies = db.query(SecurityAgency).order_by(SecurityAgency.created_at.desc()).all()
    return [
        {
            "id": a.id,
            "user_id": a.user_id,
            "owner_name": a.user.full_name if a.user else "Agency Admin",
            "agency_name": a.agency_name,
            "home_ministry_license_no": a.home_ministry_license_no,
            "emergency_contact_phone": a.emergency_contact_phone,
            "is_verified": bool(a.is_verified),
            "guard_count": len(a.guards or []),
            "created_at": a.created_at.strftime("%Y-%m-%d") if a.created_at else "",
        }
        for a in agencies
    ]


@router.get("/security-overview")
def security_overview(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    """Which agency and which guards look after each warehouse."""
    from backend.models import GuardPersonnel, IncidentReport, WarehouseInchargeAssignment
    agencies = {a.id: a for a in db.query(SecurityAgency).all()}
    whs = db.query(Warehouse.id, Warehouse.title, Warehouse.municipality, Warehouse.district, Warehouse.is_approved).order_by(Warehouse.title).all()
    titles = {w.id: w.title for w in whs}
    incharges = {}
    for wid, name, phone in (db.query(WarehouseInchargeAssignment.warehouse_id, User.full_name, User.phone_number)
                             .join(User, User.id == WarehouseInchargeAssignment.incharge_id).filter(WarehouseInchargeAssignment.is_active == True)):  # noqa: E712
        incharges.setdefault(wid, []).append({"name": name, "phone": phone})
    at = {}
    for g in db.query(GuardPersonnel).order_by(GuardPersonnel.guard_name).all():
        ag = agencies.get(g.agency_id)
        at.setdefault(g.assigned_warehouse_id if g.assigned_warehouse_id in titles else None, []).append({
            "id": g.id, "name": g.guard_name, "phone": g.phone_number, "shift": g.shift_type, "is_active": bool(g.is_active),
            "has_pin": bool(g.login_pin_hash), "last_sign_in": g.last_login_at.isoformat() if g.last_login_at else None,
            "agency_id": g.agency_id, "agency": ag.agency_name if ag else None, "agency_phone": ag.emergency_contact_phone if ag else None,
            "agency_verified": bool(ag.is_verified) if ag else None})
    sos = db.query(IncidentReport).filter(IncidentReport.incident_category.like("SOS%")).order_by(IncidentReport.id.desc()).limit(10).all()
    return {
        "warehouses": [{"id": w.id, "title": w.title, "place": ", ".join(x for x in (w.municipality, w.district) if x), "is_approved": bool(w.is_approved),
                        "incharges": incharges.get(w.id, []), "guards": at.get(w.id, [])} for w in whs],
        "unposted": at.get(None, []),
        "sos": [{"id": r.id, "warehouse": titles.get(r.warehouse_id, "-"), "kind": r.incident_category[4:].replace("_", " ").title() or "Other",
                 "text": r.description, "at": r.created_at.isoformat() if r.created_at else None} for r in sos],
    }


def _people_with_phone(db: Session, number: str) -> dict:
    """Everybody who signs in to an app with this mobile number."""
    from backend.auth_utils import phone_key
    from backend.models import EquipmentOperator, GuardPersonnel
    key = phone_key(number)
    if len(key) < 10:
        raise HTTPException(status_code=400, detail="Write the full 10-digit mobile number.")
    ids = lambda model: [r.id for r in db.query(model).filter(model.phone_number.like(f"%{key[-4:]}")).all() if phone_key(r.phone_number) == key]  # noqa: E731
    return {"user_ids": ids(User), "driver_ids": ids(Driver), "guard_ids": ids(GuardPersonnel), "operator_ids": ids(EquipmentOperator)}


@router.get("/phone-notifications")
def phone_notifications(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    """Which phones can be reached while the app is closed, and what happened to the last messages."""
    from backend.models import PushLog, PushToken
    from backend.services.push_service import check_receipts
    note = None
    try:
        check_receipts(db)
    except Exception as e:
        db.rollback()
        note = f"Expo did not answer, so the list may be a little old ({type(e).__name__})."
    since = datetime.utcnow() - timedelta(hours=24)
    phones = {"client": 0, "ops": 0}
    for app, n in db.query(PushToken.app, func.count(PushToken.id)).group_by(PushToken.app).all():
        phones["ops" if app == "ops" else "client"] += n
    count = dict(db.query(PushLog.status, func.count(PushLog.id)).filter(PushLog.created_at >= since).group_by(PushLog.status).all())
    return {"phones": phones, "last_24h": {k: count.get(k, 0) for k in ("SENT", "DELIVERED", "FAILED")}, "note": note,
            "rows": [{"title": x.title, "who": x.who, "status": x.status, "error": x.error, "sos": x.channel == "sos",
                      "at": x.created_at.isoformat()} for x in db.query(PushLog).order_by(PushLog.id.desc()).limit(15).all()]}


class PushTestIn(BaseModel):
    phone_number: str = Field(..., max_length=20)
    sos: bool = False


@router.post("/phone-notifications/test")
def phone_notification_test(payload: PushTestIn, current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    """Rings one person's phone, to see that it works while the app is closed."""
    from backend.models import PushToken
    from backend.services.push_service import queue_push
    who = _people_with_phone(db, payload.phone_number)
    if not any(who.values()):
        raise HTTPException(status_code=404, detail="Nobody has an account with this mobile number.")
    n = db.query(PushToken).filter(PushToken.user_id.in_(who["user_ids"]) | PushToken.driver_id.in_(who["driver_ids"])
                                   | PushToken.guard_id.in_(who["guard_ids"]) | PushToken.operator_id.in_(who["operator_ids"])).count()
    if not n:
        raise HTTPException(status_code=409, detail="This person's phone is not connected yet. They must install the new app, sign in and allow notifications.")
    queue_push(db, "TEST of the SOS sound" if payload.sos else "Test from KTM-WDC", "This is only a test. Nothing is wrong." if payload.sos else "Phone notifications work.",
               data={"kind": "test"}, channel="sos" if payload.sos else "default", **who)
    db.commit()
    return {"message": f"Test sent to {n} phone(s)."}


@router.get("/backups")
def list_backups(current_user: User = Depends(require_roles([UserRole.SUPERADMIN]))):
    from backend.services import backup
    from backend.services.cloud_storage import is_supabase_storage_enabled
    if not is_supabase_storage_enabled():
        return {"ready": False, "rows": [], "keep": backup.KEEP}
    try:
        return {"ready": True, "rows": backup.saved(), "keep": backup.KEEP}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"The file storage did not answer: {str(e)[:150]}")


@router.post("/backups")
def make_backup(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    from backend.services import backup
    from backend.services.cloud_storage import is_supabase_storage_enabled
    if not is_supabase_storage_enabled():
        raise HTTPException(status_code=400, detail="File storage is not set up, so there is no place for a backup.")
    try:
        r = backup.make(db)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"The backup was not made: {str(e)[:150]}")
    return {"message": f"Backup made: {r['rows']} records.", **r}


@router.post("/backups/{name}/link")
def backup_link(name: str, current_user: User = Depends(require_roles([UserRole.SUPERADMIN]))):
    from backend.services import backup
    from backend.services.cloud_storage import private_open_url
    if not backup.NAME.fullmatch(name):
        raise HTTPException(status_code=404, detail="Backup not found.")
    url = private_open_url(f"backups/{name}", 300, download=name)
    if not url:
        raise HTTPException(status_code=404, detail="Backup not found.")
    return {"url": url}


@router.post("/security-agencies/{agency_id}/verify")
def verify_security_agency(
    agency_id: int,
    payload: dict,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    agency = db.query(SecurityAgency).filter(SecurityAgency.id == agency_id).first()
    if not agency:
        raise HTTPException(status_code=404, detail="Security agency not found.")

    approve = bool(payload.get("approve", True))
    agency.is_verified = approve
    if agency.user:
        if approve:
            agency.user.is_verified = True
        agency.user.kyc_status = KycStatus.VERIFIED if approve else KycStatus.REJECTED
        create_client_notification(db, agency.user_id, "KYC_APPROVED" if approve else "KYC_REJECTED",
                                   "Your agency is approved" if approve else "Your agency is not approved",
                                   "You can now add guards." if approve else "Please check your papers or call KTM-WDC.")
    db.commit()
    return {
        "message": f"Security agency '{agency.agency_name}' is now {'VERIFIED' if approve else 'UNVERIFIED'}.",
        "is_verified": agency.is_verified,
    }


# ---------------------------------------------------------------------------
# 12. CLIENT SCHEDULED WAREHOUSE REQUESTS & ADDITIONAL FEATURE REQUESTS
# ---------------------------------------------------------------------------
@router.get("/schedule-requests")
def get_admin_scheduled_space_requests(
    status: Optional[str] = None,
    location: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    rows = db.query(ScheduledSpaceRequest).order_by(ScheduledSpaceRequest.created_at.desc()).all()
    results = []
    st_filter = (status or "").strip().upper()
    loc_filter = (location or "").strip().lower()
    for r in rows:
        if st_filter and r.status.upper() != st_filter:
            continue
        if loc_filter and loc_filter not in (r.location_preference or "").lower():
            continue
        c_date = r.created_at.strftime("%Y-%m-%d") if r.created_at else ""
        if date_from and c_date and c_date < date_from:
            continue
        if date_to and c_date and c_date > date_to:
            continue
        needs = []
        if r.special_needs_json:
            try:
                needs = json.loads(r.special_needs_json)
            except Exception:
                needs = []
        results.append({
            "id": r.id,
            "client_id": r.client_id,
            "client_name": r.client.full_name if r.client else "Client",
            "client_email": r.client.email if r.client else "-",
            "client_phone": r.client.phone_number if r.client else "-",
            "required_sqft": r.required_sqft,
            "lease_unit": r.lease_unit or "AREA",
            "unit_count": r.unit_count,
            "space_text": r.space_text,
            "location_preference": r.location_preference,
            "duration_type": r.duration_type,
            "duration_value": r.duration_value,
            "preferred_start_date": r.preferred_start_date,
            "goods_type": r.goods_type,
            "special_needs": needs,
            "notes": r.notes,
            "status": r.status,
            "matched_warehouse_id": r.matched_warehouse_id,
            "matched_warehouse_title": r.matched_warehouse.title if r.matched_warehouse else None,
            "admin_notes": r.admin_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        })
    return results


@router.post("/schedule-requests/{req_id}/process")
def process_scheduled_space_request(
    req_id: int,
    payload: ScheduledSpaceRequestProcess,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    req = db.query(ScheduledSpaceRequest).filter(ScheduledSpaceRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Scheduled request not found.")
    decision = payload.status.upper()
    if decision not in ("NEW", "IN_REVIEW", "MATCHED", "BOOKED", "CLOSED", "APPROVED", "REJECTED"):
        raise HTTPException(status_code=400, detail="Invalid request status.")
    req.status = decision
    if payload.matched_warehouse_id is not None:
        req.matched_warehouse_id = payload.matched_warehouse_id
    req.admin_notes = payload.admin_notes
    req.processed_at = datetime.utcnow()

    create_client_notification(
        db,
        user_id=req.client_id,
        event_type="REQUEST_REJECTED" if decision in ("REJECTED", "CLOSED") else "REQUEST_APPROVED",
        title=f"Warehouse Request #{req.id}: {decision}",
        message=(
            f"Your space requirement ({req.space_text} in {req.location_preference}) "
            f"is now {decision}." + (f" Note: {payload.admin_notes}" if payload.admin_notes else "")
        ),
        related_type="SCHEDULE_REQUEST",
        related_id=req.id,
    )
    db.commit()
    return {"message": f"Schedule request #{req.id} updated to {decision}.", "status": req.status}


@router.get("/schedule-requests/{req_id}/matches")
def ranked_matches_for_schedule_request(
    req_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Approved warehouses ranked for this request: space within 10% first, then 10-20% more; nearer and better-featured first."""
    from backend.services.space_match import rank_warehouses
    from backend.routers.warehouses import get_warehouse_features_list

    req = db.query(ScheduledSpaceRequest).filter(ScheduledSpaceRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Scheduled request not found.")
    whs = db.query(Warehouse).filter(
        Warehouse.is_approved == True,  # noqa: E712
        Warehouse.available_sqft > 0,
    ).all()
    whs = [w for w in whs if not getattr(w, "is_on_maintenance_hold", False)]
    return rank_warehouses(req, whs, get_warehouse_features_list, lease_units.offers_for(db, whs))


@router.post("/schedule-requests/{req_id}/match-book")
def match_and_book_schedule_request(
    req_id: int,
    payload: AdminMatchBookRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Matches a Client Warehouse Request to a live warehouse and creates a Lease Booking in Section 6 flow."""
    from backend.services.vat_service import generate_ird_tax_invoice

    req = db.query(ScheduledSpaceRequest).filter(ScheduledSpaceRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Scheduled request not found.")
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Selected warehouse not found.")
    if not wh.is_approved:
        raise HTTPException(status_code=400, detail="Selected warehouse must be approved first.")
    if db.query(User.kyc_status).filter(User.id == req.client_id).scalar() != KycStatus.VERIFIED:
        raise HTTPException(status_code=400, detail="This client's KYC is not approved yet. Approve it first, then book the warehouse.")
    lease_units.lock(db, wh)
    unit = lease_units.clean_unit(wh, payload.lease_unit)
    if wh.uses_bays and lease_units.blocking_hold(db, wh, unit):
        raise HTTPException(status_code=409, detail="Another booking for this space is on its 2-hour hold. Try again later.")
    space = lease_units.quote(db, wh, unit, payload.unit_count, payload.requested_sqft, req.client_id)
    calc = price_plan.cost(wh, space, payload.booking_duration_type, payload.duration_value)
    client_rate = calc["monthly_rate"]
    now_naive = datetime.utcnow()
    booking = WarehouseRequest(
        client_id=req.client_id,
        warehouse_id=wh.id,
        requested_sqft=space["sqft"],
        allocated_billed_sqft=space["sqft"],
        lease_unit=unit,
        unit_count=space["count"],
        monthly_base_rent=calc["base_rent"],
        kwdc_margin_amount=0.0,
        vat_13_percent=calc["vat_13_percent"],
        total_monthly_bill=calc["total_bill"],
        booking_duration_type=calc["booking_duration_type"],
        duration_value=calc["duration_value"],
        duration_days=calc["duration_days"],
        client_intended_use=req.goods_type or "Commercial Freight",
        security_deposit_npr=calc["security_deposit_npr"],
        deposit_status="DUE" if calc["security_deposit_npr"] > 0 else "NONE",
        vat_inclusive_rate=client_rate,
        terms_accepted=False,
        sla_expires_at=now_naive + timedelta(hours=2),
        sla_status="HOLD_ACTIVE",
        admin_confirmed=False,
        advance_payment_status="PAYMENT_DUE",
        status=BookingStatus.PENDING_REVIEW,
    )
    db.add(booking)
    db.flush()
    lease_units.give_places(db, booking.id, space["place_ids"])
    db.commit()
    db.refresh(booking)

    cli = db.query(User).filter(User.id == req.client_id).first()
    inv_no = f"DRAFT-BK-{booking.id:05d}"  # official number is given when payment is confirmed
    inv_data = generate_ird_tax_invoice(
        invoice_number=inv_no,
        buyer_name=cli.full_name if cli else "Commercial Client",
        buyer_pan=cli.kyc_pan_vat if cli else None,
        service_type=f"STORAGE_{calc['booking_duration_type']}",
        base_tariff=calc["total_bill"],
        margin_percent=0.0,
        vat_inclusive=True,
    )
    db.add(TaxInvoice(
        invoice_number=inv_no,
        storage_booking_id=booking.id,
        buyer_name=cli.full_name if cli else "Commercial Client",
        buyer_pan_vat=cli.kyc_pan_vat if cli else "N/A",
        taxable_base_amount=inv_data["taxable_amount"],
        kwdc_admin_margin=0.0,
        vat_13_percent=inv_data["vat_13_percent"],
        gross_total_npr=inv_data["gross_total_npr"],
        qr_payload=inv_data["qr_payload"],
        payment_status=PaymentStatus.UNPAID,
    ))

    req.status = "BOOKED"
    req.matched_warehouse_id = wh.id
    req.admin_notes = payload.admin_notes or f"Matched and booked {wh.title} (Lease Booking #{booking.id})."
    req.processed_at = now_naive

    create_client_notification(
        db,
        user_id=req.client_id,
        event_type="CONTRACT_READY",
        title=f"Space Matched & Booked: {wh.title}",
        message=(
            f"Admin matched your request #SR-{req.id} to {wh.title} ({booking.space_text}). "
            f"Submit payment for Booking #{booking.id} in Pending Bookings."
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    return {
        "message": f"Matched & Booked {wh.title} -> Lease Booking #{booking.id} created!",
        "booking_id": booking.id,
        "request_status": "BOOKED",
    }


@router.get("/feature-requests")
def get_admin_feature_requests(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    rows = db.query(ClientFeatureRequest).order_by(ClientFeatureRequest.created_at.desc()).all()
    out = []
    for r in rows:
        feats = []
        try:
            feats = json.loads(r.requested_features_json or "[]")
        except Exception:
            feats = []
        out.append({
            "id": r.id,
            "client_id": r.client_id,
            "client_name": r.client.full_name if r.client else "Client",
            "client_phone": r.client.phone_number if r.client else "-",
            "warehouse_id": r.warehouse_id,
            "warehouse_title": r.warehouse.title if r.warehouse else f"Warehouse #{r.warehouse_id}",
            "booking_id": r.booking_id,
            "requested_features": feats,
            "notes": r.notes,
            "status": r.status,
            "estimated_addon_charge_npr": r.estimated_addon_charge_npr,
            "admin_notes": r.admin_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        })
    return out


@router.post("/feature-requests/{req_id}/process")
def process_client_feature_request(
    req_id: int,
    payload: ClientFeatureRequestProcess,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    req = db.query(ClientFeatureRequest).filter(ClientFeatureRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Feature request not found.")
    decision = payload.status.upper()
    if decision not in ("APPROVED", "BILLED_SEPARATELY", "REJECTED"):
        raise HTTPException(status_code=400, detail="Status must be APPROVED, BILLED_SEPARATELY, or REJECTED.")
    req.status = decision
    req.estimated_addon_charge_npr = float(payload.estimated_addon_charge_npr or 0.0)
    req.admin_notes = payload.admin_notes
    req.processed_at = datetime.utcnow()

    wh_title = req.warehouse.title if req.warehouse else f"Warehouse #{req.warehouse_id}"
    create_client_notification(
        db,
        user_id=req.client_id,
        event_type="FEATURE_UPDATE",
        title=f"Feature Request #{req.id} {decision}: {wh_title}",
        message=(
            f"Admin updated your additional feature request for {wh_title} to {decision}."
            + (f" Add-on charge (separate billing): Rs. {req.estimated_addon_charge_npr:,.2f}." if req.estimated_addon_charge_npr > 0 else "")
            + (f" Note: {payload.admin_notes}" if payload.admin_notes else "")
        ),
        related_type="FEATURE_REQUEST",
        related_id=req.id,
    )
    db.commit()
    return {"message": f"Feature request #{req.id} updated to {decision}.", "status": req.status}


# ---------------------------------------------------------------------------
# 13. ADMIN PRIORITY NOTIFICATIONS (CLIENT PRIOR SERVICES POPUP & DRAWER)
# ---------------------------------------------------------------------------
@router.get("/notifications")
def get_admin_notifications(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Returns persistent SuperAdmin priority notifications plus pending client prior request counts & expiring lease sweep."""
    sweep_expired_sla_and_gate_passes(db)
    # Auto-emit once-per-lease expiring warning (<= 7 days left)
    now_naive = datetime.utcnow()
    warn_cutoff = now_naive + timedelta(days=7)
    expiring_soon = db.query(WarehouseRequest).filter(
        WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]),
        WarehouseRequest.lease_end_date.isnot(None),
        WarehouseRequest.lease_end_date <= warn_cutoff,
    ).all()
    for exp_b in expiring_soon:
        already = db.query(ClientNotification.id).filter(
            ClientNotification.user_id == current_user.id,
            ClientNotification.event_type == "ADMIN_LEASE_EXPIRING",
            ClientNotification.related_id == exp_b.id,
        ).first()
        if not already:
            wh_t = exp_b.warehouse.title if exp_b.warehouse else f"Warehouse #{exp_b.warehouse_id}"
            days_left = max(0, (exp_b.lease_end_date.replace(tzinfo=None) - now_naive).days)
            create_client_notification(
                db,
                user_id=current_user.id,
                event_type="ADMIN_LEASE_EXPIRING",
                title=f"Lease Expiring in {days_left}d: {wh_t}",
                message=f"Lease #{exp_b.id} ({exp_b.space_text}) ends on {exp_b.lease_end_date.strftime('%Y-%m-%d')}.",
                related_type="BOOKING",
                related_id=exp_b.id,
            )
    db.commit()

    rows = (
        db.query(ClientNotification)
        .filter(ClientNotification.user_id == current_user.id)
        .order_by(ClientNotification.created_at.desc(), ClientNotification.id.desc())
        .limit(80)
        .all()
    )
    unread_count = (
        db.query(func.count(ClientNotification.id))
        .filter(
            ClientNotification.user_id == current_user.id,
            ClientNotification.is_read == False
        )
        .scalar() or 0
    )
    pending_schedule = (
        db.query(func.count(ScheduledSpaceRequest.id))
        .filter(ScheduledSpaceRequest.status.in_(["NEW", "IN_REVIEW", "PENDING_REVIEW"]))
        .scalar() or 0
    )
    pending_feature = (
        db.query(func.count(ClientFeatureRequest.id))
        .filter(ClientFeatureRequest.status == "PENDING_REVIEW")
        .scalar() or 0
    )
    return {
        "unread_count": int(unread_count),
        "pending_schedule_count": int(pending_schedule),
        "pending_feature_count": int(pending_feature),
        "client_requests_count": int(pending_schedule),
        "total_pending_client_requests": int(pending_schedule + pending_feature),
        "notifications": [
            {
                "id": n.id,
                "event_type": n.event_type,
                "title": n.title,
                "message": n.message,
                "related_type": n.related_type,
                "related_id": n.related_id,
                "is_read": bool(n.is_read),
                "created_at": n.created_at.strftime("%Y-%m-%d %H:%M") if n.created_at else "",
            }
            for n in rows
        ],
    }


@router.get("/directory/{role_key}")
def get_admin_role_directory(
    role_key: str,
    q: Optional[str] = None,
    status: Optional[str] = None,
    kyc_status: Optional[str] = None,
    location: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    per_page: int = 15,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Paginated & filterable directory for Property Owners (`owners`) and Commercial Clients (`clients`)."""
    rk = role_key.strip().lower()
    if rk in ("owners", "owner", "property_owner"):
        target_role = UserRole.PROPERTY_OWNER
    elif rk in ("clients", "client", "commercial_client"):
        target_role = UserRole.COMMERCIAL_CLIENT
    else:
        raise HTTPException(status_code=400, detail="role_key must be 'owners' or 'clients'.")

    users = db.query(User).filter(User.role == target_role).order_by(User.created_at.desc(), User.id.desc()).all()
    q_low = (q or "").strip().lower()
    loc_low = (location or "").strip().lower()
    st_low = (status or "").strip().lower()
    kyc_up = (kyc_status or "").strip().upper()

    wh_counts = dict(
        db.query(Warehouse.owner_id, func.count(Warehouse.id))
        .group_by(Warehouse.owner_id)
        .all()
    )
    lease_counts = dict(
        db.query(WarehouseRequest.client_id, func.count(WarehouseRequest.id))
        .filter(WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]))
        .group_by(WarehouseRequest.client_id)
        .all()
    )

    filtered = []
    for u in users:
        if q_low and q_low not in f"{u.full_name} {u.email} {u.phone_number} {u.company_name or ''}".lower():
            continue
        if loc_low and loc_low not in (u.operating_location or "").lower():
            continue
        if st_low == "active" and not u.is_active:
            continue
        if st_low == "suspended" and u.is_active:
            continue
        kval = u.kyc_status.value if hasattr(u.kyc_status, "value") else str(u.kyc_status)
        if kyc_up and kval.upper() != kyc_up:
            continue
        c_date = u.created_at.strftime("%Y-%m-%d") if u.created_at else ""
        if date_from and c_date and c_date < date_from:
            continue
        if date_to and c_date and c_date > date_to:
            continue
        filtered.append({
            "id": u.id,
            "full_name": u.full_name,
            "company_name": u.company_name,
            "email": u.email,
            "phone_number": u.phone_number,
            "operating_location": u.operating_location or "Kathmandu Valley",
            "kyc_status": kval,
            "is_active": bool(u.is_active),
            "is_verified": bool(u.is_verified),
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "",
            "spaces_count": int(wh_counts.get(u.id, 0)),
            "active_leases_count": int(lease_counts.get(u.id, 0)),
        })

    per_page = max(1, min(50, int(per_page or 15)))
    total = len(filtered)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(total_pages, int(page or 1)))
    start = (page - 1) * per_page
    return {
        "role": target_role.value,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "items": filtered[start : start + per_page],
    }


@router.get("/search")
def search_people_box(q: str = "", current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    """The admin search box: a person by name, phone, email or place."""
    from backend.services.people_search import search_people
    return search_people(db, q[:100])


@router.get("/users/{user_id}/detail")
def get_admin_user_detail(
    user_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Detailed drawer view for an Owner or Client (spaces/leases + KYC + history)."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    dossier = get_user_kyc_dossier(user_id=user_id, current_user=current_user, db=db)
    spaces = [
        {
            "id": w.id,
            "title": w.title,
            "district": w.district,
            "total_sqft": w.total_sqft,
            "available_sqft": w.available_sqft,
            "monthly_rate_per_sqft": w.monthly_rate_per_sqft,
            "is_approved": bool(w.is_approved),
        }
        for w in db.query(Warehouse).filter(Warehouse.owner_id == u.id).order_by(Warehouse.id.desc()).all()
    ]
    leases = [
        {
            "id": b.id,
            "warehouse_title": b.warehouse.title if b.warehouse else f"Warehouse #{b.warehouse_id}",
            "allocated_billed_sqft": b.allocated_billed_sqft,
            "space_text": b.space_text,
            "total_monthly_bill": b.total_monthly_bill,
            "status": b.status.value,
            "advance_payment_status": b.advance_payment_status,
            "lease_end_date": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None,
        }
        for b in db.query(WarehouseRequest).filter(WarehouseRequest.client_id == u.id).order_by(WarehouseRequest.id.desc()).all()
    ]
    dossier["company_name"] = u.company_name
    dossier["operating_location"] = u.operating_location
    dossier["is_active"] = bool(u.is_active)
    dossier["created_at"] = u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else ""
    dossier["spaces"] = spaces
    dossier["leases"] = leases
    return dossier


@router.get("/expiring-leases")
def get_expiring_leases(
    days: Optional[int] = 30,
    custom_from: Optional[str] = None,
    custom_to: Optional[str] = None,
    location: Optional[str] = None,
    min_sqft: Optional[float] = None,
    max_sqft: Optional[float] = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    """Lists active leases nearing expiry filtered by timeframe, location, and space capacity."""
    now_naive = datetime.utcnow()
    rows = (
        db.query(WarehouseRequest)
        .options(joinedload(WarehouseRequest.client), joinedload(WarehouseRequest.warehouse))
        .filter(
            WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]),
            WarehouseRequest.lease_end_date.isnot(None),
        )
        .order_by(WarehouseRequest.lease_end_date.asc())
        .all()
    )
    loc_low = (location or "").strip().lower()
    out = []
    for b in rows:
        end_dt = b.lease_end_date.replace(tzinfo=None)
        days_left = (end_dt - now_naive).days
        end_str = end_dt.strftime("%Y-%m-%d")
        if custom_from or custom_to:
            if custom_from and end_str < custom_from:
                continue
            if custom_to and end_str > custom_to:
                continue
        elif days is not None:
            if days_left > int(days):
                continue

        wh = b.warehouse
        loc_full = f"{wh.district or ''} {wh.municipality or ''} {wh.neighborhood_landmark or ''}" if wh else ""
        if loc_low and loc_low not in loc_full.lower():
            continue
        sqft = float(b.allocated_billed_sqft or 0.0)
        if min_sqft is not None and sqft < float(min_sqft):
            continue
        if max_sqft is not None and max_sqft > 0 and sqft > float(max_sqft):
            continue

        urgency = "CRITICAL" if days_left <= 7 else ("HIGH" if days_left <= 15 else "UPCOMING")
        out.append({
            "booking_id": b.id,
            "warehouse_id": b.warehouse_id,
            "warehouse_title": wh.title if wh else f"Warehouse #{b.warehouse_id}",
            "location": f"{wh.municipality or ''}, {wh.district or ''}".strip(", ") if wh else "-",
            "client_id": b.client_id,
            "client_name": b.client.full_name if b.client else "Client",
            "client_email": b.client.email if b.client else "-",
            "client_phone": b.client.phone_number if b.client else "-",
            "allocated_sqft": sqft,
            "space_text": b.space_text,
            "lease_end_date": end_str,
            "days_remaining": days_left,
            "urgency": urgency,
        })
    return out


@router.post("/bookings/{booking_id}/contact-client")
def contact_expiring_lease_client(
    booking_id: int,
    payload: AdminExpiringActionRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    b = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="Lease not found.")
    wh_t = b.warehouse.title if b.warehouse else f"Warehouse #{b.warehouse_id}"
    msg = (payload.message or "").strip() or (
        f"Your lease #{b.id} at {wh_t} ({b.space_text}) expires on "
        f"{b.lease_end_date.strftime('%Y-%m-%d') if b.lease_end_date else 'soon'}. Reply to renew or clear stock."
    )
    create_client_notification(
        db,
        user_id=b.client_id,
        event_type="LEASE_EXPIRY_NOTICE",
        title=f"Lease Renewal / Expiry Notice: {wh_t}",
        message=msg,
        related_type="BOOKING",
        related_id=b.id,
        commit=True,
    )
    return {"message": f"Expiry reminder dispatched to client for Lease #{b.id}."}


@router.post("/bookings/{booking_id}/start-renewal")
def start_expiring_lease_renewal(
    booking_id: int,
    payload: AdminExpiringActionRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    b = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="Lease not found.")
    extra_val = max(1, int(payload.extra_duration_value or 1))
    dtype = (payload.duration_type or b.booking_duration_type or "MONTHLY").upper()
    extra_days = extra_val * {"DAILY": 1, "WEEKLY": 7, "YEARLY": 365}.get(dtype, 30)
    b.duration_days = (b.duration_days or 90) + extra_days
    base_end = b.lease_end_date or datetime.now(timezone.utc)
    b.lease_end_date = base_end + timedelta(days=extra_days)
    wh_t = b.warehouse.title if b.warehouse else f"Warehouse #{b.warehouse_id}"
    create_client_notification(
        db,
        user_id=b.client_id,
        event_type="LEASE_RENEWAL_STARTED",
        title=f"Lease Renewal Extended (+{extra_days}d): {wh_t}",
        message=f"Admin extended Lease #{b.id} until {b.lease_end_date.strftime('%Y-%m-%d')}.",
        related_type="BOOKING",
        related_id=b.id,
    )
    db.commit()
    return {
        "message": f"Lease #{b.id} renewed by +{extra_days} days (New end date: {b.lease_end_date.strftime('%Y-%m-%d')}).",
        "lease_end_date": b.lease_end_date.strftime("%Y-%m-%d"),
    }


@router.get("/rate-guidance")
def admin_get_rate_guidance(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    from backend.routers.warehouses import get_rate_guidance_ranges
    return {"ranges": get_rate_guidance_ranges(db)}


@router.get("/lease-discount")
def get_lease_discount(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    """How many percent cheaper than the 1-month rent the system suggests for 3, 6 and 12+ months."""
    return price_plan.discount(db)


@router.post("/rate-guidance/lease-discount")
def set_lease_discount(payload: LeaseDiscountRequest, current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    get_platform_config(db).lease_discount_json = json.dumps(payload.model_dump())
    db.commit()
    return {"message": "Saved. Owners see the new suggestions from now on.", **price_plan.discount(db)}


@router.post("/rate-guidance")
def admin_update_rate_guidance(
    payload: AdminRateGuidanceUpdate,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    cfg = get_platform_config(db)
    cfg.rate_guidance_json = json.dumps(payload.ranges or {})
    db.commit()
    return {"message": "Default owner rate guidance ranges saved!", "ranges": payload.ranges}


@router.post("/notifications/{notif_id}/read")
def mark_admin_notification_read(
    notif_id: int,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    notif = db.query(ClientNotification).filter(
        ClientNotification.id == notif_id,
        ClientNotification.user_id == current_user.id
    ).first()
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")
    notif.is_read = True
    notif.read_at = datetime.utcnow()
    db.commit()
    return {"message": "Notification marked read.", "id": notif.id}


@router.post("/notifications/read-all")
def mark_all_admin_notifications_read(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    unread = db.query(ClientNotification).filter(
        ClientNotification.user_id == current_user.id,
        ClientNotification.is_read == False
    ).all()
    now_dt = datetime.utcnow()
    for n in unread:
        n.is_read = True
        n.read_at = now_dt
    db.commit()
    return {"message": f"Marked {len(unread)} admin notifications read.", "marked": len(unread)}


# ---------------------------------------------------------------- clean-up before go-live (Super Admin only)
class UserCleanupRequest(BaseModel):
    confirm: str
    code: str


@router.get("/user-cleanup")
def user_cleanup_preview(current_user: User = Depends(require_full_superadmin), db: Session = Depends(get_db)):
    """Who and what would be deleted (everyone except admins and warehouse owners). Changes nothing."""
    from backend.services import user_cleanup
    return user_cleanup.preview(db)


@router.get("/user-cleanup/backup")
def user_cleanup_backup(current_user: User = Depends(require_full_superadmin), db: Session = Depends(get_db)):
    from backend.services import user_cleanup
    return user_cleanup.backup(db)


@router.post("/user-cleanup")
def user_cleanup_run(payload: UserCleanupRequest, current_user: User = Depends(require_full_superadmin),
                     db: Session = Depends(get_db)):
    from backend.services import user_cleanup
    if payload.confirm.strip() != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE to confirm.")
    try:
        done = user_cleanup.run(db, payload.code)
    except user_cleanup.ListChanged:
        raise HTTPException(status_code=409, detail="The list has changed since you looked. Press Show the list again.")
    except Exception as e:
        print(f"[USER CLEANUP] failed, nothing deleted: {e}")
        raise HTTPException(status_code=500, detail="It did not work, and nothing was deleted. Please tell your developer.")
    return {"message": f"Deleted {done['users']} accounts and {done['records']} records. Admins, warehouse owners and warehouses are kept.", **done}
