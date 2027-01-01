"""
Warehouse & Real Estate Router for KTM-WDC
Enforces:
1. 10% Floor Block Partitioning Engine
2. Zero Holding Liability for KWDC when idle
3. Property Owner listing in pending state
4. Permanent lockout of owner modifications once approved by Admin
5. Maintenance hold with mandatory reason note
6. Privacy Shield (Owner & Client identities masked)
"""
import json
import math
import random
import hashlib
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from backend.database import get_db
from backend.models import (
    Warehouse, WarehouseRequest, WarehousePhoto, User, UserRole, KycStatus,
    BookingStatus, SpaceType, AreaUnit, TaxInvoice, PaymentStatus,
    StockItem, StockMovementLog, InventoryUnit, InventoryUnitType, GatePass,
    GatePassStockLink, ClientSavedAddress, LienNotificationLog, WarehouseChangeRequest,
    WarehouseActivityLog, IncidentReport, DispatchOrder, DeliveryStop,
    VehicleCategory, FreightStatus, ClientNotification, ScheduledSpaceRequest,
    ClientFeatureRequest, StockInsurancePolicy, WarehouseInchargeAssignment, SavedWarehouse
)
from backend.schemas import (
    WarehouseCreate, MaintenanceHoldRequest, BookingRequestCreate,
    BookingModifyRequest, StockItemCreate, StockItemUpdate, StockDispatchRequest,
    SavedAddressCreate, OwnerChangeRequestCreate, WarehouseMediaDetailsUpdate,
    MultiVehicleGatePassCreate, ScheduledSpaceRequestCreate, ClientFeatureRequestCreate,
    InboundKtmTruckRequest
)
from backend.auth_utils import require_user, get_current_user, require_roles, resolve_warehouse_incharge, resolve_warehouses_incharges_map
from backend.services.unit_converter import to_sqft, from_sqft_to_all, get_warehouse_usable_capacity
from backend.services.vat_service import generate_ird_tax_invoice
from backend.services.overdue_monitor import calculate_flexible_storage_cost
from backend.services.notification_sla_service import (
    create_client_notification, notify_superadmins, try_activate_booking_option_a, sweep_expired_sla_and_gate_passes
)
from backend.services.qr_inventory_service import build_stock_qr_hash, generate_unit_sticker_data
from backend.services.fare_service import calculate_freight_benchmark, get_platform_config
from backend.services.contract_service import generate_client_storage_contract, generate_master_lease_contract
from backend.services import lease_units, price_plan
from backend.config import settings
from backend.services.delivery_code import give_code

router = APIRouter(prefix="/api/warehouses", tags=["Warehouses & Storage"])


# Tick boxes that have no column of their own are kept as words in amenities_json.
_FLAG_WORDS = {"has_security_guard": "Security Guard", "has_fire_safety": "Fire Safety", "has_forklift_access": "Forklift",
               "has_raised_dock": "Loading Dock"}


def _amenity_words(w: Warehouse) -> List[str]:
    try:
        parsed = json.loads(w.amenities_json or "[]")
        return [str(x).strip() for x in parsed if str(x).strip()] if isinstance(parsed, list) else []
    except ValueError:
        return []


def _with_flags(words: List[str], payload) -> Optional[str]:
    """The amenity words after the tick boxes that were sent. Boxes that were not sent stay as they were."""
    words = list(words)
    for flag, word in _FLAG_WORDS.items():
        if flag in payload.model_fields_set:
            words = [x for x in words if x != word] + ([word] if getattr(payload, flag) else [])
    return json.dumps(words) if words else None


def get_warehouse_features_list(w: Warehouse) -> List[str]:
    """Builds deduplicated human-readable amenity/facility tags for filtering and expanded views."""
    feats: List[str] = []
    if getattr(w, "amenities_json", None):
        try:
            parsed = json.loads(w.amenities_json)
            if isinstance(parsed, list):
                feats.extend(str(x).strip() for x in parsed if str(x).strip())
        except Exception:
            pass
    if getattr(w, "has_cctv", False):
        feats.append("CCTV Surveillance")
    if getattr(w, "has_forklift_ramp", False):
        feats.extend(["Loading Dock", "Forklift"])
    if getattr(w, "has_three_phase_power", False):
        feats.extend(["Electricity Backup", "Generator Backup"])
    if getattr(w, "has_cold_storage", False):
        feats.append("Climate Control")
    if float(getattr(w, "road_access_ft", 0) or 0) >= 20:
        feats.append("Parking Area")
    # Deduplicate preserving order
    seen = set()
    unique: List[str] = []
    for f in feats:
        key = f.lower()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _get_stock_lock_info(db: Session, stock_item: StockItem) -> dict:
    """
    Returns whether a StockItem is locked by an active or completed GatePass.
    Unlocked ONLY if no links exist or all links were cancelled/rejected/expired.
    """
    links = (
        db.query(GatePassStockLink)
        .join(GatePass, GatePassStockLink.gate_pass_id == GatePass.id)
        .filter(GatePassStockLink.stock_item_id == stock_item.id)
        .order_by(GatePassStockLink.id.desc())
        .all()
    )
    for lk in links:
        gp = lk.gate_pass
        gp_status = (getattr(gp, "status", "PENDING") or "PENDING").upper()
        if gp_status in ("REJECTED", "CANCELLED", "EXPIRED"):
            continue
        if gp_status in ("PENDING", "IN_PROGRESS", "APPROVED", "COMPLETED") or lk.lock_active:
            return {
                "is_locked": True,
                "has_active_lock": gp_status != "COMPLETED",
                "gate_pass_id": gp.id,
                "pass_token": f"GP-2083-{gp.id:04d}",
                "pass_status": gp_status,
                "pass_type": gp.pass_type,
            }

    # Backward compatibility check if GatePass linked directly via GatePass.stock_item_id
    legacy_gps = (
        db.query(GatePass)
        .filter(GatePass.stock_item_id == stock_item.id)
        .order_by(GatePass.id.desc())
        .all()
    )
    for gp in legacy_gps:
        gp_status = (getattr(gp, "status", "PENDING") or "PENDING").upper()
        if gp_status in ("REJECTED", "CANCELLED", "EXPIRED"):
            continue
        return {
            "is_locked": True,
            "has_active_lock": gp_status != "COMPLETED",
            "gate_pass_id": gp.id,
            "pass_token": f"GP-2083-{gp.id:04d}",
            "pass_status": gp_status,
            "pass_type": gp.pass_type,
        }

    return {
        "is_locked": False,
        "has_active_lock": False,
        "gate_pass_id": None,
        "pass_token": None,
        "pass_status": None,
        "pass_type": None,
    }


def get_client_rate(w: Warehouse) -> float:
    """Return SuperAdmin-configured client tariff if set, else owner base rate."""
    if getattr(w, "client_rate_per_sqft", None) is not None and float(w.client_rate_per_sqft) > 0:
        return float(w.client_rate_per_sqft)
    return float(w.monthly_rate_per_sqft or 0.0)


def normalize_space_type(val) -> SpaceType:
    if not val:
        return SpaceType.COVERED_GODOWN
    s = str(val.value if hasattr(val, "value") else val).upper()
    mapping = {
        "RESIDENTIAL_BASEMENT": SpaceType.RESIDENTIAL_BASEMENT,
        "COMMERCIAL_SHUTTER": SpaceType.COMMERCIAL_SHUTTER,
        "COVERED_GODOWN": SpaceType.COVERED_GODOWN,
        "WALLED_LAND_PLOT": SpaceType.WALLED_LAND_PLOT,
        "RACKED_WAREHOUSE": SpaceType.RACKED_WAREHOUSE,
        "COLD_STORAGE": SpaceType.COLD_STORAGE,
        "BONDED_WAREHOUSE": SpaceType.BONDED_WAREHOUSE,
        "DRY_STORAGE": SpaceType.COVERED_GODOWN,
        "HEAVY_INDUSTRIAL": SpaceType.COVERED_GODOWN,
        "OPEN_YARD": SpaceType.WALLED_LAND_PLOT
    }
    return mapping.get(s, SpaceType.COVERED_GODOWN)

def normalize_area_unit(val) -> AreaUnit:
    if not val:
        return AreaUnit.SQFT
    if isinstance(val, AreaUnit):
        return val
    s = str(val.value if hasattr(val, "value") else val).upper()
    try:
        return AreaUnit[s]
    except KeyError:
        return AreaUnit.SQFT

DEFAULT_RATE_GUIDANCE = {
    "RACKED_WAREHOUSE": {"min": 32.0, "max": 55.0, "label": "Racked Warehouse (bays & racks)"},  # same as a godown until admin sets it
    "COVERED_GODOWN": {"min": 32.0, "max": 55.0, "label": "Covered Industrial Godown"},
    "COLD_STORAGE": {"min": 75.0, "max": 135.0, "label": "Cold Storage / Reefer"},
    "WALLED_LAND_PLOT": {"min": 12.0, "max": 28.0, "label": "Walled Open Yard"},
    "COMMERCIAL_FLOOR": {"min": 42.0, "max": 80.0, "label": "Commercial Floor / Shutter"},
    "RESIDENTIAL_BASEMENT": {"min": 25.0, "max": 48.0, "label": "Residential / Commercial Basement"},
    "OTHER": {"min": 30.0, "max": 60.0, "label": "Specialized Storage"},
}


def _sorted_warehouse_photos(warehouse: Optional[Warehouse]) -> list:
    if not warehouse or not getattr(warehouse, "photos", None):
        return []
    return sorted(
        [p for p in warehouse.photos if getattr(p, "photo_url", None)],
        key=lambda p: (
            not bool(getattr(p, "is_cover", False)),
            int(getattr(p, "sort_order", 0) or 0),
            int(getattr(p, "id", 0) or 0),
        ),
    )


def get_rate_guidance_ranges(db: Session) -> dict:
    cfg = get_platform_config(db)
    ranges = {k: dict(v) for k, v in DEFAULT_RATE_GUIDANCE.items()}
    raw = getattr(cfg, "rate_guidance_json", None) if cfg else None
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if k in ranges and isinstance(v, dict):
                        if "min" in v:
                            ranges[k]["min"] = float(v["min"])
                        if "max" in v:
                            ranges[k]["max"] = float(v["max"])
        except Exception:
            pass
    return ranges


@router.get("/space-types")
def list_space_types():
    """The one list of warehouse types. Only the racked type has bays and racks."""
    from backend.services.space_types import as_json
    return as_json()


@router.get("/rate-guidance")
def get_owner_rate_guidance(
    space_type: str = "COVERED_GODOWN",
    district: str = "Kathmandu",
    total_sqft: float = 5000.0,
    db: Session = Depends(get_db),
):
    """
    Returns Admin-editable default or live market-aligned rate guidance (Rs./sq ft/month)
    based on space type, district, and size without blocking owner submission.
    """
    stype = normalize_space_type(space_type).name
    ranges = get_rate_guidance_ranges(db)
    from backend.services.space_types import GUIDANCE_KEY
    cfg_band = ranges.get(GUIDANCE_KEY.get(stype, stype), ranges["OTHER"])

    market_q = db.query(Warehouse).filter(
        Warehouse.is_approved == True,
        Warehouse.space_type == normalize_space_type(space_type),
    )
    if district and district.strip():
        dist_matches = market_q.filter(Warehouse.district.ilike(f"%{district.strip()}%")).all()
    else:
        dist_matches = []

    sample_rows = dist_matches if len(dist_matches) >= 2 else market_q.all()
    if len(sample_rows) >= 2:
        rates = [float(w.monthly_rate_per_sqft or 0.0) for w in sample_rows if (w.monthly_rate_per_sqft or 0) > 0]
        if rates:
            min_r = round(min(rates), 1)
            max_r = round(max(rates), 1)
            if max_r <= min_r:
                max_r = round(min_r * 1.15, 1)
            source = "MARKET_DATA"
        else:
            min_r, max_r, source = cfg_band["min"], cfg_band["max"], "ADMIN_DEFAULT"
    else:
        min_r, max_r, source = cfg_band["min"], cfg_band["max"], "ADMIN_DEFAULT"

    # Slight bulk-area adjustment note (> 15,000 sq ft typically prices ~5% tighter)
    if total_sqft and float(total_sqft) >= 15000:
        min_r = round(max(5.0, min_r * 0.95), 1)
        max_r = round(max(min_r + 5.0, max_r * 0.95), 1)

    suggested = round((min_r + max_r) / 2.0, 1)
    return {
        "space_type": stype,
        "district": district,
        "min_rate": min_r,
        "max_rate": max_r,
        "suggested_rate": suggested,
        "discount_percent": price_plan.discount(db),      # off the 1-month rent, for the prices of 3, 6 and 12+ months
        "source": source,
        "hint": "Enter a reasonable rate for quicker approval by KTM-WDC.",
    }


@router.post("/list-space")
def list_warehouse_space(
    payload: WarehouseCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Property Owner registers empty space.
    - Accepts any unit (sqft, sqm, aana, ropani, bigha, kattha, cuft) and converts to sqft.
    - Initial state: PENDING APPROVAL (is_approved=False, is_available=False).
    - KWDC Holding liability = Rs. 0.
    """
    if current_user.role not in [UserRole.PROPERTY_OWNER, UserRole.SUPERADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Property Owners can list physical spaces."
        )

    if current_user.role == UserRole.PROPERTY_OWNER and current_user.kyc_status != KycStatus.VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your KYC & Bank details first before registering a storage space."
        )

    # Convert entered unit to standard sqft
    raw_val = payload.input_value if payload.input_value is not None else (payload.total_sqft if payload.total_sqft is not None else 1000.0)
    unit_str = payload.input_unit.value if hasattr(payload.input_unit, "value") else str(payload.input_unit or "sqft")
    normalized_sqft = to_sqft(raw_val, unit_str, payload.ceiling_height_ft)
    rate = payload.monthly_rate_per_sqft if payload.monthly_rate_per_sqft is not None else (payload.base_rate_per_sqft if payload.base_rate_per_sqft is not None else 45.0)
    road_width = payload.road_access_width_ft if payload.road_access_width_ft is not None else (payload.road_access_ft if payload.road_access_ft is not None else 20.0)
    stype = normalize_space_type(payload.space_type)
    ceiling_ht = 0.0 if stype == SpaceType.WALLED_LAND_PLOT else float(payload.ceiling_height_ft or 12.0)

    new_warehouse = Warehouse(
        owner_id=current_user.id,
        title=payload.title,
        space_type=stype,
        total_sqft=normalized_sqft,
        available_sqft=normalized_sqft,
        is_shared=payload.is_shared,
        clear_ceiling_height_ft=ceiling_ht,
        original_input_unit=normalize_area_unit(payload.input_unit),
        original_input_value=raw_val,
        monthly_rate_per_sqft=rate,
        min_lease_months=payload.min_lease_months,
        owner_rates_json=json.dumps(price_plan.clean(payload.owner_rates, price_plan.LONG)) if payload.owner_rates else None,
        province=payload.province or "Bagmati",
        district=payload.district or "Kathmandu",
        municipality=payload.municipality or "Kathmandu",
        ward_no=payload.ward_no or 1,
        neighborhood_landmark=payload.neighborhood_landmark or "Kathmandu Valley Hub",
        latitude=payload.latitude or 27.7172,
        longitude=payload.longitude or 85.3240,
        road_access_ft=road_width,
        has_three_phase_power=payload.has_three_phase_power,
        has_forklift_ramp=payload.has_forklift_ramp,
        has_cctv=payload.has_cctv,
        has_cold_storage=bool(payload.has_cold_storage or stype == SpaceType.COLD_STORAGE),
        temp_min_c=payload.temp_min_c,
        temp_max_c=payload.temp_max_c,
        amenities_json=_with_flags(payload.amenities or [], payload),
        is_approved=False, # Strictly pending admin audit
        is_available=False,
        is_on_maintenance_hold=False,
        property_doc_url=payload.property_doc_url.strip() if payload.property_doc_url else None,
        video_urls=",".join([v.strip() for v in (payload.video_urls or []) if v and v.strip()]) or None,
    )
    db.add(new_warehouse)
    db.commit()
    db.refresh(new_warehouse)

    # Save ordered property gallery photos + Cover Photo if provided
    if payload.photo_urls:
        cover_target = (payload.cover_photo_url or "").strip()
        cleaned_photos = [u.strip() for u in payload.photo_urls if u and u.strip()]
        for idx, clean_url in enumerate(cleaned_photos):
            is_cov = (clean_url == cover_target) if cover_target else (idx == 0)
            db.add(WarehousePhoto(
                warehouse_id=new_warehouse.id,
                photo_url=clean_url,
                caption="Cover Photo" if is_cov else f"Facility View #{idx + 1}",
                is_cover=is_cov,
                sort_order=idx,
            ))
        db.commit()

    notify_superadmins(
        db,
        event_type="ADMIN_STORAGE_SUBMITTED",
        title=f"New Storage Registration: {new_warehouse.title}",
        message=(
            f"{current_user.full_name} registered {new_warehouse.total_sqft:,.0f} sq ft "
            f"in {new_warehouse.district} at Rs. {new_warehouse.monthly_rate_per_sqft}/sq ft for audit."
        ),
        related_type="WAREHOUSE",
        related_id=new_warehouse.id,
        commit=True,
    )
    from backend.services import notification_emails
    notification_emails.warehouse_listed_admin(db, new_warehouse, current_user, payload.photo_urls or [])

    return {
        "message": "Property submitted for verification! Our team will audit the specs and dispatch your Master Commercial Agreement.",
        "warehouse_id": new_warehouse.id,
        "total_sqft": new_warehouse.total_sqft,
        "status": "PENDING_ADMIN_REVIEW",
        "holding_liability": "NPR 0.00 (Zero Holding Liability until rented)"
    }

@router.put("/{warehouse_id}/owner-edit")
def edit_warehouse_space(
    warehouse_id: int,
    payload: WarehouseCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Enforces Non-Negotiable Lockout Rule:
    Once approved by Admin, all operations like modifying warehouse features,
    assigning to client, and availability changes are strictly governed by Admin.
    """
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized access.")

    # Permanent Lockout Check
    if warehouse.is_approved and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "LOCKOUT ENFORCED: This facility has been audited and approved. "
                "To protect contracted commercial tenants, modifications to features, "
                "capacity, or tariffs are governed exclusively by KTM-WDC Admin."
            )
        )

    # If still pending review, allow edits
    sent = payload.model_fields_set
    size = payload.input_value if payload.input_value is not None else payload.total_sqft
    rate = payload.monthly_rate_per_sqft if payload.monthly_rate_per_sqft is not None else payload.base_rate_per_sqft
    if not size or size <= 0 or not rate or rate <= 0:
        raise HTTPException(status_code=400, detail="Fill in the size and the rent.")
    unit = normalize_area_unit(payload.input_unit)
    normalized_sqft = to_sqft(size, unit.value, payload.ceiling_height_ft)
    warehouse.title = payload.title
    warehouse.space_type = normalize_space_type(payload.space_type)
    warehouse.total_sqft = normalized_sqft
    warehouse.available_sqft = normalized_sqft
    warehouse.original_input_unit = unit
    warehouse.original_input_value = size
    warehouse.monthly_rate_per_sqft = rate
    if payload.owner_rates is not None:
        warehouse.owner_rates_json = json.dumps(price_plan.clean(payload.owner_rates, price_plan.LONG))
    # Only what the form sent is changed; anything it left out stays as it was.
    for field in ("district", "municipality", "ward_no", "neighborhood_landmark", "latitude", "longitude", "road_access_ft"):
        if field in sent and getattr(payload, field):
            setattr(warehouse, field, getattr(payload, field))
    if payload.road_access_width_ft:
        warehouse.road_access_ft = payload.road_access_width_ft
    if "ceiling_height_ft" in sent:
        warehouse.clear_ceiling_height_ft = payload.ceiling_height_ft
    for field in ("has_three_phase_power", "has_forklift_ramp", "has_cctv", "has_cold_storage", "is_shared"):
        if field in sent:
            setattr(warehouse, field, getattr(payload, field))
    if warehouse.space_type == SpaceType.COLD_STORAGE:
        warehouse.has_cold_storage = True
    warehouse.amenities_json = _with_flags(payload.amenities if payload.amenities is not None else _amenity_words(warehouse), payload)
    have = [p.photo_url for p in warehouse.photos]
    for url in [u.strip() for u in (payload.photo_urls or []) if u and u.strip()]:
        if url not in have:
            db.add(WarehousePhoto(warehouse_id=warehouse.id, photo_url=url, caption="Property Owner Photo", is_cover=not have, sort_order=_next_place(warehouse, have)))
            have.append(url)

    db.commit()
    return {"message": "Your changes are saved."}


def _next_place(warehouse: Warehouse, have: list) -> int:
    return max([int(p.sort_order or 0) for p in warehouse.photos] + [len(have) - 1], default=-1) + 1


def _my_warehouse(warehouse_id: int, user: User, db: Session) -> Warehouse:
    w = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if w.owner_id != user.id and user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="This is not your warehouse.")
    return w


def _my_photo(warehouse_id: int, photo_id: int, user: User, db: Session) -> tuple:
    w = _my_warehouse(warehouse_id, user, db)
    p = next((x for x in w.photos if x.id == photo_id), None)
    if not p:
        raise HTTPException(status_code=404, detail="This photo was already deleted.")
    return w, p


@router.post("/{warehouse_id}/photos/{photo_id}/cover")
def make_cover_photo(warehouse_id: int, photo_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The owner picks the photo clients see first."""
    w, photo = _my_photo(warehouse_id, photo_id, current_user, db)
    for p in w.photos:
        p.is_cover = p.id == photo.id
    db.commit()
    return {"message": "This is the cover photo now."}


@router.delete("/{warehouse_id}/photos/{photo_id}")
def delete_owner_photo(warehouse_id: int, photo_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    w, photo = _my_photo(warehouse_id, photo_id, current_user, db)
    left = [p for p in _sorted_warehouse_photos(w) if p.id != photo.id]
    if w.is_approved and not left:
        raise HTTPException(status_code=409, detail="Keep at least one photo: clients see this warehouse. Add another photo first.")
    if photo.is_cover and left:
        left[0].is_cover = True
    db.delete(photo)
    db.commit()
    return {"message": "Photo deleted."}


class VideoRemove(BaseModel):
    url: str


@router.post("/{warehouse_id}/videos/remove")
def delete_owner_video(warehouse_id: int, payload: VideoRemove, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    w = _my_warehouse(warehouse_id, current_user, db)
    w.video_urls = ",".join(v for v in (x.strip() for x in (w.video_urls or "").split(",")) if v and v != payload.url.strip()) or None
    db.commit()
    return {"message": "Video deleted."}


@router.post("/{warehouse_id}/media")
def add_owner_warehouse_media(
    warehouse_id: int,
    payload: WarehouseMediaDetailsUpdate,
    current_user: User = Depends(require_roles([UserRole.PROPERTY_OWNER, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Allows the Property Owner (or SuperAdmin) to append photos, walkthrough videos, and notes to an existing warehouse."""
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized to add media to another owner's warehouse.")

    if payload.replace_media:
        db.query(WarehousePhoto).filter(WarehousePhoto.warehouse_id == warehouse.id).delete()
        db.flush()
        cover_target = (payload.cover_photo_url or "").strip()
        cleaned_photos = [u.strip() for u in (payload.photo_urls or []) if u and u.strip()]
        photos_added = len(cleaned_photos)
        for idx, clean in enumerate(cleaned_photos):
            is_cov = (clean == cover_target) if cover_target else (idx == 0)
            db.add(WarehousePhoto(
                warehouse_id=warehouse.id,
                photo_url=clean,
                caption="Cover Photo" if is_cov else f"Facility View #{idx + 1}",
                is_cover=is_cov,
                sort_order=idx,
            ))
        existing_videos = [v.strip() for v in (payload.video_urls or []) if v and v.strip()]
        videos_added = len(existing_videos)
    else:
        existing_photos = {p.photo_url for p in (warehouse.photos or []) if p.photo_url}
        base_sort = len(existing_photos)
        photos_added = 0
        cover_target = (payload.cover_photo_url or "").strip()
        for idx, p_url in enumerate(payload.photo_urls or []):
            clean = (p_url or "").strip()
            if clean and clean not in existing_photos:
                db.add(WarehousePhoto(
                    warehouse_id=warehouse.id,
                    photo_url=clean,
                    caption=(payload.caption or "Property Owner Photo").strip()[:250],
                    is_cover=(clean == cover_target) if cover_target else (base_sort == 0 and idx == 0),
                    sort_order=base_sort + idx,
                ))
                existing_photos.add(clean)
                photos_added += 1
        if cover_target:
            for ph in (warehouse.photos or []):
                ph.is_cover = (ph.photo_url == cover_target)

        existing_videos = [v.strip() for v in (getattr(warehouse, "video_urls", None) or "").split(",") if v.strip()]
        videos_added = 0
        for v_url in (payload.video_urls or []):
            clean = (v_url or "").strip()
            if clean and clean not in existing_videos:
                existing_videos.append(clean)
                videos_added += 1

    warehouse.video_urls = ",".join(existing_videos) if existing_videos else None
    if payload.property_doc_url is not None:
        warehouse.property_doc_url = payload.property_doc_url.strip() or None

    if payload.audit_notes and payload.audit_notes.strip() and not warehouse.is_approved:
        warehouse.physical_audit_notes = payload.audit_notes.strip()

    db.commit()
    db.refresh(warehouse)
    all_photos = [p.photo_url for p in _sorted_warehouse_photos(warehouse)]
    return {
        "message": f"Updated gallery for '{warehouse.title}' ({photos_added} photo(s), {videos_added} video(s)).",
        "warehouse_id": warehouse.id,
        "photos_added": photos_added,
        "videos_added": videos_added,
        "photos": all_photos,
        "video_urls": existing_videos,
        "property_doc_url": getattr(warehouse, "property_doc_url", None),
    }

@router.post("/{warehouse_id}/request-maintenance-hold")
def request_maintenance_hold(
    warehouse_id: int,
    payload: MaintenanceHoldRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Rule 5: Maintenance Hold with Mandatory Reason Note.
    Owner notifies Admin to pause availability for necessary repairs.
    """
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")

    if not payload.hold_reason_note or len(payload.hold_reason_note.strip()) < 10:
        raise HTTPException(
            status_code=400,
            detail="A detailed Hold Reason Note (minimum 10 characters) is mandatory to alert Admin."
        )

    on_hold = bool(payload.is_on_hold if payload.is_on_hold is not None else payload.is_on_maintenance_hold)
    if on_hold and current_user.role != UserRole.SUPERADMIN and warehouse.id in leased_now(db, [warehouse.id]):
        raise HTTPException(status_code=409, detail=LEASED_LOCK.format("closed for repair"))
    warehouse.is_on_maintenance_hold = on_hold
    warehouse.hold_reason_note = payload.hold_reason_note
    # If on maintenance hold, remove from active public catalog
    if on_hold:
        warehouse.is_available = False
    elif warehouse.is_approved:
        warehouse.is_available = True

    notify_superadmins(db, "ADMIN_WAREHOUSE_HOLD", f"{warehouse.title}: " + ("closed for repair" if on_hold else "open again"),
                       f"By the owner. {payload.hold_reason_note.strip()}"[:500], "WAREHOUSE", warehouse.id)
    db.commit()
    return {
        "message": "Maintenance status updated and audit log transmitted to Admin.",
        "is_on_maintenance_hold": warehouse.is_on_maintenance_hold,
        "hold_reason_note": warehouse.hold_reason_note
    }

@router.get("/my-listings")
def get_my_listings(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    warehouses = (
        db.query(Warehouse)
        .options(
            joinedload(Warehouse.photos),
            joinedload(Warehouse.change_requests),
            joinedload(Warehouse.incharge_auditor),
        )
        .filter(Warehouse.owner_id == current_user.id)
        .all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, warehouses)
    racked_ids = [w.id for w in warehouses if w.uses_bays]
    place_counts = lease_units.counts(db, racked_ids)
    busy = leased_now(db, [w.id for w in warehouses])
    racked_rent = {i: 0.0 for i in racked_ids}      # leases by place or bay have no sq ft, so their real rent is added up
    for wid, rent in db.query(WarehouseRequest.warehouse_id, WarehouseRequest.monthly_base_rent).filter(
            WarehouseRequest.warehouse_id.in_(racked_ids or [-1]), WarehouseRequest.status == BookingStatus.ACTIVE_LEASED,
            WarehouseRequest.booking_duration_type == "MONTHLY").all():
        racked_rent[wid] += float(rent or 0)
    results = []
    for w in warehouses:
        units = from_sqft_to_all(w.total_sqft, w.clear_ceiling_height_ft)
        tot = float(w.total_sqft or 0.0)
        avail = float(w.available_sqft or 0.0)
        occupied = round(max(0.0, tot - avail), 2)
        occ_pct = round((occupied / tot) * 100.0, 1) if tot > 0 else 0.0
        rate = float(w.monthly_rate_per_sqft or 45.0)
        potential_yield = round(tot * rate * 0.90, 2)
        realized_yield = round((racked_rent[w.id] if w.uses_bays else occupied * rate) * 0.90, 2)

        photos_list = [
            {
                "id": p.id,
                "url": p.photo_url,
                "caption": p.caption or "Facility Photo",
                "is_cover": bool(getattr(p, "is_cover", False)),
                "sort_order": int(getattr(p, "sort_order", 0) or 0),
            }
            for p in _sorted_warehouse_photos(w)
        ]
        cr_list = [
            {
                "id": cr.id,
                "request_type": cr.request_type,
                "requested_rate_per_sqft": cr.requested_rate_per_sqft,
                "requested_rates": json.loads(cr.requested_rates_json or "{}"),
                "reason_note": cr.reason_note,
                "status": cr.status,
                "admin_notes": cr.admin_notes,
                "created_at": cr.created_at.strftime("%Y-%m-%d") if cr.created_at else ""
            }
            for cr in (w.change_requests or [])
        ]

        inc_info = incharge_map.get(w.id, {"id": None, "name": None, "phone": None})
        results.append({
            "id": w.id,
            "title": w.title,
            "space_type": w.space_type.value,
            "total_sqft": tot,
            "available_sqft": avail,
            "occupied_sqft": occupied,
            "occupancy_percent": occ_pct,
            "run_by_partner": bool(w.run_by_partner),
            "is_shared": w.shared,
            "places": place_counts.get(w.id),       # racked warehouse: places and bays, leased and free
            "unit_prices": [o for o in ({"unit": u, "price_text": lease_units.unit_price_text(u, lease_units.price(w, u))}
                                        for u in ("PLACE", "BAY", "BUILDING") if w.uses_bays and lease_units.price(w, u) > 0)],
            "potential_monthly_yield_npr": potential_yield,
            "realized_monthly_yield_npr": realized_yield,
            "monthly_rate_per_sqft": rate,
            "base_rate_per_sqft": rate,
            "owner_rates": price_plan.owner_plan(w),
            "is_leased": w.id in busy,
            "clear_ceiling_height_ft": w.clear_ceiling_height_ft,
            "road_access_width_ft": w.road_access_ft,
            "has_three_phase_power": bool(w.has_three_phase_power),
            "has_cctv": bool(w.has_cctv),
            "has_cold_storage": bool(w.has_cold_storage),
            "has_forklift_ramp": bool(w.has_forklift_ramp),
            **{flag: word in _amenity_words(w) for flag, word in _FLAG_WORDS.items()},
            "ward_no": w.ward_no,
            "municipality": w.municipality,
            "district": w.district,
            "is_approved": w.is_approved,
            "is_available": w.is_available,
            "is_on_maintenance_hold": w.is_on_maintenance_hold,
            "hold_reason_note": w.hold_reason_note,
            "neighborhood_landmark": w.neighborhood_landmark,
            "latitude": w.latitude,
            "longitude": w.longitude,
            "assigned_incharge_id": inc_info["id"],
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "units": units,
            "photos": photos_list,
            "cover_photo_url": photos_list[0]["url"] if photos_list else None,
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()],
            "property_doc_url": getattr(w, "property_doc_url", None),
            "change_requests": cr_list,
            "contract_executed": bool(w.lease_contract_url or w.is_approved),
            "terms_title": "KTM-WDC Property Owner Terms & Conditions",
            "terms_pdf_url": f"/api/warehouses/{w.id}/terms-pdf" if (w.lease_contract_url or w.is_approved) else None,
        })
    return results

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculates great-circle distance between two GPS coordinates in kilometers."""
    R = 6371.0 # Earth's radius in km
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0)**2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(R * c, 2)

NEPAL_AREA_COORDINATES = {
    "balaju": (27.7333, 85.3000),
    "kalanki": (27.6937, 85.2816),
    "koteshwor": (27.6766, 85.3475),
    "chobhar": (27.6603, 85.2872),
    "satungal": (27.6894, 85.2442),
    "teku": (27.7010, 85.3050),
    "thapathali": (27.6917, 85.3204),
    "gongabu": (27.7371, 85.3142),
    "bhaktapur": (27.6710, 85.4298),
    "thimi": (27.6823, 85.3854),
    "lalitpur": (27.6683, 85.3206),
    "patan": (27.6683, 85.3206),
    "saneba": (27.6840, 85.3080),
    "birgunj": (27.0137, 84.8770),
    "bhairahawa": (27.5050, 83.4500),
    "butwal": (27.7006, 83.4484),
    "pokhara": (28.2096, 83.9856),
    "biratnagar": (26.4525, 87.2718),
    "hetauda": (27.4287, 85.0322),
    "chitwan": (27.5291, 84.3542),
    "narayangarh": (27.6939, 84.4281),
    "dhading": (27.8631, 84.9015),
    "banepa": (27.6298, 85.5214),
    "dhulikhel": (27.6253, 85.5561),
}

@router.get("/places")
def search_places():
    """Place names and their map points, so the search box can also find warehouses near a place."""
    from backend.services.space_match import PLACES
    return PLACES


@router.get("/catalog")
def get_public_catalog(
    space_type: Optional[str] = None,
    min_sqft: Optional[float] = None,
    max_sqft: Optional[float] = None,
    max_price: Optional[float] = None,
    features: Optional[str] = None,
    cold_storage_only: Optional[bool] = None,
    area: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_km: Optional[float] = None,
    current_user: Optional[User] = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Public Catalog enforcing:
    1. Only approved, available spaces with remaining capacity (> 0 sq ft) shown.
    2. 2-Hour SLA Hold status: booking client sees 'In Your Leases'; other clients see 'Booking in Progress'.
    3. Multi-criteria Filter Bar: Location/Radius, Size, Max VAT-Inclusive Price, Type, Features.
    """
    sweep_expired_sla_and_gate_passes(db)

    saved = {s.warehouse_id: s for s in db.query(SavedWarehouse).filter(SavedWarehouse.client_id == current_user.id)} if current_user else {}
    query = db.query(Warehouse).filter(
        Warehouse.is_approved == True,
        Warehouse.is_available == True,
        Warehouse.is_on_maintenance_hold == False,
        or_(Warehouse.available_sqft > 0.0, Warehouse.id.in_(list(saved) or [-1]))   # a favourite stays in the list when it is full
    )

    if space_type and space_type.upper() != "ALL":
        stype = normalize_space_type(space_type)
        if stype == SpaceType.COLD_STORAGE:   # older cold stores were saved as a godown with a cold room
            query = query.filter((Warehouse.space_type == stype) | (Warehouse.has_cold_storage == True))
        else:
            query = query.filter(Warehouse.space_type == stype)
    if min_sqft:
        query = query.filter(Warehouse.available_sqft >= min_sqft)
    if max_sqft:
        query = query.filter(Warehouse.available_sqft <= max_sqft)
    if cold_storage_only:
        query = query.filter(Warehouse.has_cold_storage == True)

    # Determine reference coordinates for radius search
    ref_lat = lat
    ref_lng = lng
    clean_area = (area or "").strip().lower()

    if (ref_lat is None or ref_lng is None) and clean_area:
        for hub_name, coords in NEPAL_AREA_COORDINATES.items():
            if hub_name in clean_area or clean_area in hub_name:
                ref_lat, ref_lng = coords
                break

    warehouses = (
        query.options(
            joinedload(Warehouse.photos),
            joinedload(Warehouse.incharge_auditor),
        ).all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, warehouses)

    # Map active 2-hour SLA holds per warehouse
    active_holds = (
        db.query(WarehouseRequest)
        .filter(
            WarehouseRequest.status == BookingStatus.PENDING_REVIEW,
            WarehouseRequest.sla_status == "HOLD_ACTIVE",
        )
        .all()
    )
    offers_by_wh = lease_units.offers_for(db, warehouses)   # racked warehouses: places, bays, floor area, whole building
    hold_by_wh = {}
    for h in active_holds:
        ways = offers_by_wh.get(h.warehouse_id)
        if ways and h.lease_unit != "BUILDING" and any(o["unit"] in ("PLACE", "BAY") for o in ways):
            continue   # places are held one by one, so other clients can still book here
        hold_by_wh[h.warehouse_id] = h

    # The signed-in client's own confirmed leases, so the catalog can show
    # "Leased by you until <date>" instead of a second Contract Space button.
    my_lease_by_wh = {}
    if current_user:
        my_leases = (
            db.query(WarehouseRequest)
            .filter(
                WarehouseRequest.client_id == current_user.id,
                WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED]),
            )
            .order_by(WarehouseRequest.lease_end_date.desc())
            .all()
        )
        for ml in my_leases:
            prev = my_lease_by_wh.get(ml.warehouse_id)
            if prev is None:
                my_lease_by_wh[ml.warehouse_id] = {
                    "booking_id": ml.id,
                    "status": ml.status.value,
                    "sqft": float(ml.allocated_billed_sqft or ml.requested_sqft or 0),
                    "space_text": ml.space_text,
                    "lease_start_date": ml.lease_start_date.strftime("%Y-%m-%d") if ml.lease_start_date else None,
                    "lease_end_date": ml.lease_end_date.strftime("%Y-%m-%d") if ml.lease_end_date else None,
                    "lease_count": 1,
                }
            else:
                prev["sqft"] += float(ml.allocated_billed_sqft or ml.requested_sqft or 0)
                prev["space_text"] += f" + {ml.space_text}"
                prev["lease_count"] += 1

    req_features = [f.strip().lower() for f in (features or "").split(",") if f.strip()]
    results = []

    for w in warehouses:
        units = from_sqft_to_all(w.total_sqft, w.clear_ceiling_height_ft)
        w_lat = float(w.latitude or 27.7172)
        w_lng = float(w.longitude or 85.3240)

        distance_km = None
        if ref_lat is not None and ref_lng is not None:
            distance_km = haversine_km(ref_lat, ref_lng, w_lat, w_lng)
            if radius_km is not None and radius_km > 0 and distance_km > radius_km:
                continue
        elif clean_area:
            loc_str = f"{w.title} {w.municipality or ''} {w.district or ''} {w.neighborhood_landmark or ''}".lower()
            if clean_area not in loc_str:
                continue

        client_rate = get_client_rate(w)
        if max_price is not None and max_price > 0 and client_rate > max_price:
            continue

        wh_features = get_warehouse_features_list(w)
        if req_features:
            searchable = " ".join(wh_features + [w.physical_audit_notes or "", w.title or ""]).lower()
            if not all(rf in searchable for rf in req_features):
                continue

        ways = offers_by_wh.get(w.id, [])
        free_sqft = lease_units.area_free(w)
        if min_sqft and free_sqft < min_sqft and not any(o["unit"] == "BUILDING" for o in ways):
            continue

        active_hold = hold_by_wh.get(w.id)
        sla_hold_active = active_hold is not None
        sla_hold_by_me = bool(active_hold and current_user and active_hold.client_id == current_user.id)
        if sla_hold_by_me:
            sla_hold_label = "Booked by You (SLA Hold)"
        elif sla_hold_active:
            sla_hold_label = "Booking in Progress"
        else:
            sla_hold_label = "Available"

        inc_info = incharge_map.get(w.id, {"id": None, "name": None, "phone": None})
        if not current_user:
            # Visitors who are not signed in never see who runs the warehouse or their phone.
            inc_info = {"id": None, "name": None, "phone": None}
        results.append({
            "id": w.id,
            "title": w.title,
            "space_type": w.space_type.value,
            "total_sqft": w.total_sqft,
            "available_sqft": free_sqft,
            "uses_bays": w.uses_bays,
            "is_shared": w.shared,
            "is_full": not ways if w.uses_bays else free_sqft <= 0,
            "saved": w.id in saved,
            "saved_plan": json.loads(saved[w.id].plan_json) if w.id in saved and saved[w.id].plan_json else None,
            "offers": ways,
            "monthly_rate_per_sqft": client_rate,
            "base_rate_per_sqft": client_rate,
            "lease_options": price_plan.options(w),
            "vat_inclusive": True,
            "ceiling_height_ft": float(w.clear_ceiling_height_ft or 14.0),
            "district": w.district,
            "municipality": w.municipality,
            "neighborhood_landmark": w.neighborhood_landmark,
            "latitude": w.latitude,
            "longitude": w.longitude,
            "distance_km": distance_km,
            "road_access_ft": w.road_access_ft,
            "road_access_width_ft": w.road_access_ft,
            "has_three_phase_power": w.has_three_phase_power,
            "has_forklift_ramp": w.has_forklift_ramp,
            "has_cctv": w.has_cctv,
            "has_cold_storage": w.has_cold_storage,
            "features": wh_features,
            "audit_notes": w.physical_audit_notes,
            "assigned_incharge_id": inc_info["id"],
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "units": units,
            "photos": [p.photo_url for p in _sorted_warehouse_photos(w)],
            "cover_photo_url": (_sorted_warehouse_photos(w)[0].photo_url if _sorted_warehouse_photos(w) else None),
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()],
            "sla_hold_active": sla_hold_active,
            "sla_hold_by_me": sla_hold_by_me,
            "sla_hold_expires_at": active_hold.sla_expires_at.isoformat() if (active_hold and active_hold.sla_expires_at) else None,
            "sla_hold_status_label": sla_hold_label,
            "my_lease": my_lease_by_wh.get(w.id),
            "privacy_shield_note": "Direct owner contact is protected. KTM-WDC acts as your verified corporate counterparty."
        })

    if ref_lat is not None and ref_lng is not None:
        results.sort(key=lambda x: x["distance_km"] if x["distance_km"] is not None else 999999.0)

    return results

@router.get("/{warehouse_id}/capacity-breakdown")
def get_capacity_breakdown(warehouse_id: int, db: Session = Depends(get_db)):
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    return get_warehouse_usable_capacity(warehouse.total_sqft)

@router.get("/estimate-storage")
def estimate_storage_tariff(
    sqft: float = 2000.0,
    monthly_rate_per_sqft: float = 45.0,
    booking_duration_type: str = "MONTHLY",
    duration_value: int = 3
):
    """Calculates 3-tier storage pricing for DAILY (1-6 days), WEEKLY (1-3 weeks), or MONTHLY."""
    return calculate_flexible_storage_cost(
        allocated_sqft=sqft,
        monthly_rate_per_sqft=monthly_rate_per_sqft,
        booking_duration_type=booking_duration_type,
        duration_value=duration_value
    )

class SaveWarehouseRequest(BaseModel):
    warehouse_id: int
    saved: bool = True
    # What the client had chosen, when they put the booking off for later. Nothing is held for them.
    lease_unit: Optional[str] = Field(None, max_length=10)
    amount: Optional[float] = Field(None, ge=0, le=100000000)
    booking_duration_type: Optional[str] = Field(None, max_length=10)
    duration_value: Optional[int] = Field(None, ge=1, le=120)
    use: Optional[str] = Field(None, max_length=200)


@router.post("/saved")
def save_warehouse(payload: SaveWarehouseRequest, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Marks a warehouse as a favourite, or takes the mark off."""
    row = db.query(SavedWarehouse).filter(SavedWarehouse.client_id == current_user.id,
                                          SavedWarehouse.warehouse_id == payload.warehouse_id).first()
    if not payload.saved:
        if row:
            db.delete(row)
            db.commit()
        return {"message": "Removed from your favourites.", "saved": False}
    if not db.query(Warehouse.id).filter(Warehouse.id == payload.warehouse_id, Warehouse.is_approved == True).first():
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if not row:
        row = SavedWarehouse(client_id=current_user.id, warehouse_id=payload.warehouse_id)
        db.add(row)
    plan = payload.model_dump(exclude={"warehouse_id", "saved"}, exclude_none=True)
    if plan:
        row.plan_json = json.dumps(plan)
    db.commit()
    return {"message": "Saved in your favourites.", "saved": True}


LEASED_LOCK = "A client is leasing this warehouse now, so it cannot be {}. You can do it when the lease ends. For an urgent problem please call KTM-WDC."


def leased_now(db: Session, warehouse_ids) -> set:
    """Warehouses with a running lease. (A 2-hour hold is not a lease yet.)"""
    return {w for (w,) in db.query(WarehouseRequest.warehouse_id).filter(
        WarehouseRequest.warehouse_id.in_(list(warehouse_ids) or [-1]),
        WarehouseRequest.status.in_([BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED])).distinct()}


KYC_FIRST = "Your KYC must be approved before you can book. You can still look at all warehouses."


def _price_booking(db: Session, payload: BookingRequestCreate, warehouse: Warehouse, client_id: int):
    """(space, calc) for this booking. The payment page and the booking itself both use it, so they always agree."""
    space = lease_units.quote(db, warehouse, payload.lease_unit, payload.unit_count, payload.requested_sqft, client_id)
    calc = price_plan.cost(warehouse, space, payload.booking_duration_type,
                           payload.duration_value if payload.duration_value is not None else (payload.duration_months or 3))
    return space, calc


@router.post("/book/quote")
def quote_booking(payload: BookingRequestCreate, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Everything the client will pay, shown before they decide. Nothing is booked or held."""
    from backend.services.space_types import space_text, unit_price_text
    warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id, Warehouse.is_approved == True,
                                           Warehouse.is_available == True).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found or currently unavailable.")
    space, calc = _price_booking(db, payload, warehouse, current_user.id)
    monthly = calc["booking_duration_type"] == "MONTHLY"
    n = calc["duration_value"]
    per = {"MONTHLY": "month", "WEEKLY": "week", "DAILY": "day"}[calc["booking_duration_type"]]
    return {
        "warehouse_id": warehouse.id,
        "warehouse_title": warehouse.title,
        "is_shared": warehouse.shared,
        "space_text": space_text(space["unit"], space["count"], space["sqft"]),
        "price_text": unit_price_text(space["unit"], calc["unit_rate_per_sqft"]).replace("month", per),
        "duration_text": price_plan.length_text(calc["booking_duration_type"], n),
        "charged_days": n if per == "day" else None,
        "is_monthly": monthly,
        "rent_before_vat_npr": calc["base_rent"],
        "vat_13_percent_npr": calc["vat_13_percent"],
        "rent_npr": calc["total_bill"],                 # one month, or the whole short stay
        "security_deposit_npr": calc["security_deposit_npr"],
        "pay_now_npr": calc["initial_payable_npr"],
        "later_payments": n - 1 if monthly else 0,      # the first month is paid now
        "total_rent_npr": calc["total_contract_value"],
        "hold_hours": 2,
        "kyc_verified": current_user.kyc_status == KycStatus.VERIFIED,
    }


@router.post("/book")
def book_warehouse_space(
    payload: BookingRequestCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Client books commercial storage (DAILY 1-6 days, WEEKLY 1-3 weeks, or MONTHLY 1+ months):
    - Removes 10% platform margin; client tariff is VAT-inclusive (restaurant-bill style).
    - Monthly leases charge 1 month advance + 1 month refundable security deposit at booking.
    - Short-term Daily/Weekly tiers charge 100% upfront prior payment.
    - Locks warehouse under a 2-hour SLA hold requiring Client Payment + Admin Confirmation (Option A).
    """
    sweep_expired_sla_and_gate_passes(db)

    accepted = bool(payload.accepted_terms if payload.accepted_terms is not None else payload.terms_accepted)
    if not accepted:
        raise HTTPException(
            status_code=400,
            detail="You must agree to the KTM-WDC Storage Terms & 2-Hour SLA Policy before submitting."
        )
    if current_user.role != UserRole.SUPERADMIN and current_user.kyc_status != KycStatus.VERIFIED:
        raise HTTPException(status_code=403, detail=KYC_FIRST)

    warehouse = db.query(Warehouse).filter(
        Warehouse.id == payload.warehouse_id,
        Warehouse.is_approved == True,
        Warehouse.is_available == True
    ).first()

    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found or currently unavailable.")

    lease_units.lock(db, warehouse)
    unit = lease_units.clean_unit(warehouse, payload.lease_unit)
    if lease_units.blocking_hold(db, warehouse, unit):
        raise HTTPException(
            status_code=409,
            detail="Booking in progress: a 2-hour SLA hold is already active on this warehouse."
        )

    space, calc = _price_booking(db, payload, warehouse, current_user.id)
    allocated_sqft = space["sqft"]
    client_rate = calc["monthly_rate"]

    now_naive = datetime.utcnow()
    sla_expires = now_naive + timedelta(hours=2)

    booking = WarehouseRequest(
        client_id=current_user.id,
        warehouse_id=warehouse.id,
        requested_sqft=allocated_sqft,
        allocated_billed_sqft=allocated_sqft,
        lease_unit=unit,
        unit_count=space["count"],
        monthly_base_rent=calc["base_rent"],
        kwdc_margin_amount=0.0,
        vat_13_percent=calc["vat_13_percent"],
        total_monthly_bill=calc["total_bill"],
        booking_duration_type=calc["booking_duration_type"],
        duration_value=calc["duration_value"],
        duration_days=calc["duration_days"],
        client_intended_use=payload.client_intended_use or "Commercial Freight",
        security_deposit_npr=calc["security_deposit_npr"],
        deposit_status="DUE" if calc["security_deposit_npr"] > 0 else "NONE",
        vat_inclusive_rate=client_rate,
        terms_accepted=True,
        terms_accepted_at=now_naive,
        sla_expires_at=sla_expires,
        sla_status="HOLD_ACTIVE",
        sla_warning_sent=False,
        admin_confirmed=False,
        advance_payment_status="PAYMENT_DUE",
        status=BookingStatus.PENDING_REVIEW
    )
    db.add(booking)
    db.flush()
    lease_units.give_places(db, booking.id, space["place_ids"])
    db.commit()
    db.refresh(booking)

    # Create IRD Schedule 13 Invoice (VAT-inclusive, zero platform margin)
    inv_number = f"DRAFT-BK-{booking.id:05d}"  # official number is given when payment is confirmed
    pan_val = payload.buyer_pan or payload.client_pan_vat or current_user.kyc_pan_vat
    inv_data = generate_ird_tax_invoice(
        invoice_number=inv_number,
        buyer_name=current_user.full_name,
        buyer_pan=pan_val,
        service_type=f"STORAGE_{calc['booking_duration_type']}",
        base_tariff=calc["total_bill"],
        margin_percent=0.0,
        vat_inclusive=True
    )

    invoice = TaxInvoice(
        invoice_number=inv_number,
        storage_booking_id=booking.id,
        buyer_name=current_user.full_name,
        buyer_pan_vat=pan_val,
        taxable_base_amount=inv_data["taxable_amount"],
        kwdc_admin_margin=0.0,
        vat_13_percent=inv_data["vat_13_percent"],
        gross_total_npr=inv_data["gross_total_npr"],
        qr_payload=inv_data["qr_payload"],
        payment_status=PaymentStatus.UNPAID
    )
    db.add(invoice)

    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="CONTRACT_READY",
        title=f"2-Hour SLA Hold Started: {warehouse.title}",
        message=(
            f"Booking #{booking.id} ({booking.space_text}) is held for 2 hours. "
            f"Pay Rs. {calc['initial_payable_npr']:,.2f} and await SuperAdmin confirmation to activate."
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    notify_superadmins(
        db,
        event_type="CLIENT_SLA_BOOKING",
        title=f"Prior SLA Booking #{booking.id}: {warehouse.title}",
        message=(
            f"Client {current_user.full_name} booked {booking.space_text} at {warehouse.title}. "
            f"2-Hour SLA confirmation required."
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    from backend.services import notification_emails
    notification_emails.booking_received(db, booking, current_user, warehouse)

    contract = generate_client_storage_contract(booking, current_user, warehouse)

    return {
        "message": f"Storage booking ({calc['billing_label']}) placed on 2-Hour SLA hold! Total initial payable: Rs. {calc['initial_payable_npr']:,.2f}.",
        "booking_id": booking.id,
        "requested_sqft": allocated_sqft,
        "allocated_billed_sqft": allocated_sqft,
        "lease_unit": unit,
        "unit_count": space["count"],
        "space_text": booking.space_text,
        "place_codes": lease_units.place_codes(db, [booking]).get(booking.id, []),
        "booking_duration_type": calc["booking_duration_type"],
        "duration_value": calc["duration_value"],
        "duration_days": calc["duration_days"],
        "billing_label": calc["billing_label"],
        "monthly_base_rent_npr": calc["base_rent"],
        "kwdc_margin_npr": 0.0,
        "vat_13_percent_npr": calc["vat_13_percent"],
        "gross_monthly_total_npr": calc["total_bill"],
        "security_deposit_npr": calc["security_deposit_npr"],
        "initial_payable_npr": calc["initial_payable_npr"],
        "sla_expires_at": sla_expires.isoformat(),
        "sla_status": "HOLD_ACTIVE",
        "invoice_number": inv_number,
        "qr_data_uri": inv_data["qr_data_uri"],
        "contract_number": contract["contract_number"],
        "contract_text": contract["contract_text"],
        "status": "PENDING_REVIEW"
    }

@router.get("/my-bookings")
def get_client_bookings(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Returns all storage reservations and active leases for the authenticated commercial client,
    including 2-hour SLA hold state, refundable security deposit, and full warehouse features for expansion.
    """
    sweep_expired_sla_and_gate_passes(db)

    bookings = (
        db.query(WarehouseRequest)
        .options(
            joinedload(WarehouseRequest.warehouse).joinedload(Warehouse.incharge_auditor),
            joinedload(WarehouseRequest.warehouse).joinedload(Warehouse.photos),
            joinedload(WarehouseRequest.invoice),
            joinedload(WarehouseRequest.lien_notifications),
        )
        .filter(WarehouseRequest.client_id == current_user.id)
        .order_by(WarehouseRequest.created_at.desc())
        .all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, [b.warehouse for b in bookings if b.warehouse])
    codes_by_booking = lease_units.place_codes(db, bookings)
    now = datetime.now(timezone.utc)
    results = []
    for b in bookings:
        days_left = None
        if b.default_countdown_deadline:
            dl = b.default_countdown_deadline
            if dl.tzinfo is None:
                dl = dl.replace(tzinfo=timezone.utc)
            days_left = max(0, (dl - now).days)

        sla_seconds_remaining = None
        if getattr(b, "sla_expires_at", None) and getattr(b, "sla_status", "HOLD_ACTIVE") == "HOLD_ACTIVE" and b.status == BookingStatus.PENDING_REVIEW:
            exp = b.sla_expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            sla_seconds_remaining = max(0, int((exp - now).total_seconds()))

        notifications = [
            {
                "stage": n.stage,
                "message": n.message,
                "sent_at": n.sent_at.strftime("%Y-%m-%d %H:%M") if n.sent_at else ""
            }
            for n in (b.lien_notifications or [])
        ]

        w = b.warehouse
        inc_info = incharge_map.get(b.warehouse_id, {"id": None, "name": None, "phone": None})
        dep = float(getattr(b, "security_deposit_npr", 0.0) or 0.0)
        initial_payable = round(float(b.total_monthly_bill or 0.0) + dep, 2)

        results.append({
            "id": b.id,
            "warehouse_id": b.warehouse_id,
            "warehouse_title": w.title if w else "KTM Commercial Storage",
            "neighborhood_landmark": w.neighborhood_landmark if w else "Kathmandu",
            "municipality": w.municipality if w else "Kathmandu",
            "district": w.district if w else "Kathmandu",
            "space_type": w.space_type.value if (w and hasattr(w.space_type, "value")) else "COVERED_GODOWN",
            "warehouse_total_sqft": w.total_sqft if w else 0.0,
            "warehouse_available_sqft": w.available_sqft if w else 0.0,
            "ceiling_height_ft": float(w.clear_ceiling_height_ft or 14.0) if w else 14.0,
            "road_access_ft": float(w.road_access_ft or 20.0) if w else 20.0,
            "has_cctv": bool(w.has_cctv) if w else False,
            "has_cold_storage": bool(w.has_cold_storage) if w else False,
            "has_forklift_ramp": bool(w.has_forklift_ramp) if w else False,
            "has_three_phase_power": bool(w.has_three_phase_power) if w else False,
            "features": get_warehouse_features_list(w) if w else [],
            "audit_notes": w.physical_audit_notes if w else None,
            "photos": [p.photo_url for p in _sorted_warehouse_photos(w)] if w else [],
            "cover_photo_url": (_sorted_warehouse_photos(w)[0].photo_url if (w and _sorted_warehouse_photos(w)) else None),
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()] if w else [],
            "assigned_incharge_id": inc_info["id"],
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "monthly_rate_per_sqft": get_client_rate(w) if w else 45.0,
            "vat_inclusive": True,
            "requested_sqft": b.requested_sqft,
            "allocated_billed_sqft": b.allocated_billed_sqft,
            "lease_unit": b.lease_unit or "AREA",
            "can_change_size": b.lease_unit != "BUILDING" and not ((b.lease_unit or "AREA") == "AREA" and b.warehouse and not b.warehouse.shared),
            "unit_count": b.unit_count,
            "space_text": b.space_text,
            "price_text": b.price_text,
            "place_codes": codes_by_booking.get(b.id, []),
            "booking_duration_type": getattr(b, "booking_duration_type", "MONTHLY") or "MONTHLY",
            "duration_value": getattr(b, "duration_value", 3) or 3,
            "duration_days": getattr(b, "duration_days", 90) or 90,
            "client_intended_use": getattr(b, "client_intended_use", "Commercial Freight"),
            "monthly_base_rent": b.monthly_base_rent,
            "kwdc_margin_amount": 0.0,
            "vat_13_percent": b.vat_13_percent,
            "total_monthly_bill": b.total_monthly_bill,
            "security_deposit_npr": dep,
            "deposit_status": getattr(b, "deposit_status", "NONE") or "NONE",
            "initial_payable_npr": initial_payable,
            "status": b.status.value,
            "booking_stage": (
                "ACTIVE_LEASED" if b.status in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED)
                else ("CANCELLED" if b.status == BookingStatus.CANCELLED
                      else ("PAYMENT_VERIFIED" if (getattr(b, "advance_payment_status", "") or "").upper() in ("VERIFIED", "PAID")
                            else ("PAYMENT_SUBMITTED" if (getattr(b, "advance_payment_status", "") or "").upper() == "SUBMITTED"
                                  else "BOOKED")))
            ),
            "sla_status": getattr(b, "sla_status", "HOLD_ACTIVE") or "HOLD_ACTIVE",
            "sla_expires_at": b.sla_expires_at.isoformat() if getattr(b, "sla_expires_at", None) else None,
            "sla_seconds_remaining": sla_seconds_remaining,
            "admin_confirmed": bool(getattr(b, "admin_confirmed", False)),
            "advance_payment_status": getattr(b, "advance_payment_status", "PAYMENT_DUE") or "PAYMENT_DUE",
            "payment_reference": getattr(b, "payment_reference", None),
            "is_gate_frozen": bool(getattr(b, "is_gate_frozen", False)),
            "is_forfeited": bool(getattr(b, "is_forfeited", False)),
            "days_to_forfeiture": days_left,
            "last_reminder_stage": getattr(b, "last_reminder_stage", None),
            "lien_notifications": notifications,
            "lease_start_date": b.lease_start_date.strftime("%Y-%m-%d") if b.lease_start_date else None,
            "lease_end_date": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None,
            "invoice_number": b.invoice.invoice_number if b.invoice else f"KWDC-2083-{b.id:04d}",
            "payment_status": b.invoice.payment_status.value if b.invoice else "unpaid",
            "created_at": b.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results

@router.post("/bookings/{booking_id}/pay-advance")
def pay_booking_advance(
    booking_id: int,
    payment_method: Optional[str] = "CONNECT_IPS",
    payment_ref: Optional[str] = None,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Client submits advance rent + refundable security deposit payment (or clears overdue arrears).
    Lease Lifecycle Step: Booked -> Payment Submitted -> Admin Payment Verified -> Admin Assign Warehouse.
    """
    sweep_expired_sla_and_gate_passes(db)

    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.client_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    if getattr(booking, "is_forfeited", False):
        raise HTTPException(status_code=400, detail="This lease was forfeited after 60 days non-payment and moved to auction.")
    if booking.status == BookingStatus.CANCELLED or getattr(booking, "sla_status", "") == "EXPIRED":
        raise HTTPException(status_code=400, detail="2-Hour SLA hold expired for this booking. Please re-book from the catalog.")

    now_utc = datetime.now(timezone.utc)
    ref_code = (payment_ref or "").strip() or f"{(payment_method or 'PAY').upper()}-{booking.id}-{random.randint(1000, 9999)}"
    booking.payment_submitted_at = now_utc
    booking.payment_reference = ref_code
    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{booking.warehouse_id}"

    if booking.status == BookingStatus.PENDING_REVIEW:
        booking.advance_payment_status = "SUBMITTED"
        booking.is_gate_frozen = False
        create_client_notification(
            db,
            user_id=booking.client_id,
            event_type="PAYMENT_SUBMITTED",
            title=f"Payment Submitted: {wh_title}",
            message=(
                f"Payment proof ({ref_code}) submitted for booking #{booking.id}. "
                f"Awaiting SuperAdmin Payment Verification and Warehouse Assignment."
            ),
            related_type="BOOKING",
            related_id=booking.id,
        )
        notify_superadmins(
            db,
            event_type="ADMIN_PAYMENT_SUBMITTED",
            title=f"Payment Submitted: Booking #{booking.id}",
            message=f"{current_user.full_name} submitted payment ({ref_code}) for {wh_title}. Verify & Assign Warehouse.",
            related_type="BOOKING",
            related_id=booking.id,
        )
        db.commit()
        from backend.services import notification_emails
        notification_emails.payment_reference_submitted(db, booking, current_user, ref_code)
        return {
            "message": f"Payment submitted ({ref_code})! Awaiting SuperAdmin payment verification & warehouse assignment.",
            "booking_id": booking.id,
            "advance_payment_status": "SUBMITTED",
            "booking_stage": "PAYMENT_SUBMITTED",
            "payment_reference": ref_code,
            "deposit_status": getattr(booking, "deposit_status", "NONE"),
            "admin_confirmed": bool(getattr(booking, "admin_confirmed", False)),
            "awaiting_admin_confirmation": True,
            "is_gate_frozen": False,
            "status": booking.status.value,
        }

    # Active lease paying rent / arrears: never auto-clear. Mark the unpaid bills (or the arrears)
    # as SUBMITTED so SuperAdmin verifies the money before the lease is cleared.
    from backend.models import LeaseBill
    from backend.services import finance_service, notification_emails
    unpaid = (db.query(LeaseBill)
              .filter(LeaseBill.booking_id == booking.id, LeaseBill.status == "DUE")
              .order_by(LeaseBill.due_date.asc()).all())
    method = (payment_method or "BANK_TRANSFER").upper()
    if unpaid:
        for bill in unpaid:
            finance_service.submit_bill_payment(db, bill, method, ref_code)
        what = ", ".join(b.bill_number for b in unpaid)
    else:
        booking.advance_payment_status = "SUBMITTED"
        what = "overdue rent"
    notify_superadmins(
        db,
        event_type="ADMIN_PAYMENT_SUBMITTED",
        title=f"Rent Payment Submitted: Lease #{booking.id}",
        message=f"{current_user.full_name} submitted payment ({ref_code}) for {what} at {wh_title}. Verify in Finance.",
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    notification_emails.payment_reference_submitted(db, booking, current_user, ref_code)
    return {
        "message": f"Payment reference {ref_code} submitted for {what}. KTM-WDC will verify it and confirm by email.",
        "booking_id": booking.id,
        "advance_payment_status": booking.advance_payment_status,
        "booking_stage": "PAYMENT_SUBMITTED",
        "payment_reference": ref_code,
        "deposit_status": getattr(booking, "deposit_status", "NONE"),
        "admin_confirmed": bool(getattr(booking, "admin_confirmed", False)),
        "awaiting_admin_confirmation": True,
        "is_gate_frozen": bool(booking.is_gate_frozen),
        "status": booking.status.value,
    }

@router.get("/bookings/{booking_id}/contract")
def get_client_booking_contract(
    booking_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.client_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    return generate_client_storage_contract(booking, booking.client or current_user, booking.warehouse)

@router.post("/bookings/{booking_id}/modify")
def modify_booking_lifecycle(
    booking_id: int,
    payload: BookingModifyRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Continuous Sq Ft Lifecycle Management: EXPAND (+sqft), DOWNSIZE (-sqft), or RENEW (+duration).
    """
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.client_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    if getattr(booking, "is_forfeited", False):
        raise HTTPException(status_code=400, detail="Cannot modify a forfeited lease.")

    wh = booking.warehouse
    action = payload.action.upper()
    msg = ""
    unit = booking.lease_unit or "AREA"

    if action in ("EXPAND", "DOWNSIZE") and unit == "BUILDING":
        raise HTTPException(status_code=400, detail="This lease is for the whole building, so it can only be extended in time.")
    if action in ("EXPAND", "DOWNSIZE") and unit == "AREA" and wh and not wh.shared:
        raise HTTPException(status_code=400, detail="This warehouse is not shared: the lease is for all of it, so it can only be extended in time.")
    if action in ("EXPAND", "DOWNSIZE") and unit in ("PLACE", "BAY"):
        n = int(payload.delta_units or 0)
        if n < 1:
            raise HTTPException(status_code=400, detail=f"This lease is by {'pallet place' if unit == 'PLACE' else 'bay'}. Enter how many to add or give back.")
        lease_units.change_count(db, booking, n if action == "EXPAND" else -n)
        msg = f"{'Added' if action == 'EXPAND' else 'Given back'}: {n}. Your lease is now {booking.space_text}."
    elif action == "EXPAND":
        delta = float(payload.delta_sqft or 0.0)
        if delta <= 0:
            raise HTTPException(status_code=400, detail="Expansion sq ft must be positive.")
        if lease_units.area_free(wh) < delta:
            raise HTTPException(status_code=400, detail=f"Only {lease_units.area_free(wh):,.0f} sq ft available to expand.")
        wh.available_sqft = max(0.0, wh.available_sqft - delta)
        booking.requested_sqft += delta
        booking.allocated_billed_sqft += delta
        msg = f"Expanded continuous space by +{delta:,.0f} sq ft (Total: {booking.allocated_billed_sqft:,.0f} sq ft)."
    elif action == "DOWNSIZE":
        delta = float(payload.delta_sqft or 0.0)
        if delta <= 0 or (booking.allocated_billed_sqft - delta) < 100:
            raise HTTPException(status_code=400, detail="Must retain at least 100 sq ft minimum.")
        wh.available_sqft = min(wh.total_sqft, wh.available_sqft + delta)
        booking.requested_sqft -= delta
        booking.allocated_billed_sqft -= delta
        msg = f"Downsized continuous space by -{delta:,.0f} sq ft (Released back to catalog)."
    elif action == "RENEW":
        extra_val = max(1, int(payload.extra_duration_value or 1))
        dtype = (payload.duration_type or booking.booking_duration_type or "MONTHLY").upper()
        if dtype != "MONTHLY" and dtype != "YEARLY" and wh and not wh.shared:
            raise HTTPException(status_code=400, detail=price_plan.NOT_SHARED)
        extra_days = extra_val * {"DAILY": 1, "WEEKLY": 7, "YEARLY": 365}.get(dtype, 30)
        booking.duration_days = (booking.duration_days or 90) + extra_days
        if booking.lease_end_date:
            booking.lease_end_date = booking.lease_end_date + timedelta(days=extra_days)
        else:
            booking.lease_end_date = datetime.now(timezone.utc) + timedelta(days=extra_days)
        msg = f"Lease renewed for +{extra_days} days! New expiry: {booking.lease_end_date.strftime('%Y-%m-%d')}."
    else:
        raise HTTPException(status_code=400, detail="Action must be EXPAND, DOWNSIZE, or RENEW.")

    # Recalculate billing for the updated space
    dtype_now, value_now = (booking.booking_duration_type or "MONTHLY").upper(), int(booking.duration_value or 3)
    rate, short_rate = price_plan.rates_for(wh, lease_units.price(wh, unit), unit, dtype_now, value_now) if wh else (45.0, None)
    if unit != "AREA" and (action == "RENEW" or rate <= 0):
        rate = float(booking.vat_inclusive_rate or rate)    # extending a lease keeps its agreed price
    calc = calculate_flexible_storage_cost(
        unit_rate=short_rate,
        allocated_sqft=booking.allocated_billed_sqft if unit == "AREA" else (booking.unit_count or 1),
        monthly_rate_per_sqft=rate,
        booking_duration_type=dtype_now,
        duration_value=value_now
    )
    booking.monthly_base_rent = calc["base_rent"]
    booking.kwdc_margin_amount = calc["kwdc_margin_amount"]
    booking.vat_13_percent = calc["vat_13_percent"]
    booking.total_monthly_bill = calc["total_bill"]
    booking.vat_inclusive_rate = rate
    word = {"EXPAND": "more space", "DOWNSIZE": "less space", "RENEW": "a longer lease"}[action]
    told = f"Lease #KWDC-LEASE-{booking.id:04d}: now {booking.space_text}" + (f", until {booking.lease_end_date.strftime('%Y-%m-%d')}." if booking.lease_end_date else ".")
    if wh and wh.owner_id:
        create_client_notification(db, wh.owner_id, "OWNER_LEASE_CHANGED", f"A client took {word} at {wh.title}", told, "BOOKING", booking.id)
    notify_superadmins(db, "ADMIN_LEASE_CHANGED", f"Client took {word}: {wh.title if wh else 'warehouse'}", told, "BOOKING", booking.id)
    db.commit()

    return {
        "message": msg,
        "allocated_billed_sqft": booking.allocated_billed_sqft,
        "space_text": booking.space_text,
        "total_monthly_bill": booking.total_monthly_bill,
        "lease_end_date": booking.lease_end_date.strftime("%Y-%m-%d") if booking.lease_end_date else None
    }

@router.get("/my-inventory")
def get_client_stored_inventory(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Client Stored Inventory & Double-Entry Movement Ledger:
    - Links stock balances to active lease windows (`booking_id`, `lease_end_date`)
    - Surfaces allocation scope (`WHOLE_SPACE` vs `BAY_RACK`) and GatePass lock status
    - Tracks insurance coverage existence per warehouse for the Stock -> Insurance -> GatePass flow
    """
    from backend.models import StockInsurancePolicy
    sweep_expired_sla_and_gate_passes(db)

    items = db.query(StockItem).filter(StockItem.client_id == current_user.id).order_by(StockItem.updated_at.desc()).all()
    bookings = db.query(WarehouseRequest).filter(
        WarehouseRequest.client_id == current_user.id,
        WarehouseRequest.is_forfeited == False
    ).order_by(WarehouseRequest.id.desc()).all()

    insured_wh_ids = sorted({
        p.warehouse_id
        for p in db.query(StockInsurancePolicy).filter(
            StockInsurancePolicy.client_id == current_user.id,
            StockInsurancePolicy.status != "REJECTED"
        ).all()
    })

    now_naive = datetime.utcnow()
    leased_ids = {b.warehouse_id for b in bookings if b.status == BookingStatus.ACTIVE_LEASED}
    active_bookings = []
    for b in bookings:
        if b.status == BookingStatus.CANCELLED:      # no space there any more
            continue
        end_dt = b.lease_end_date.replace(tzinfo=None) if b.lease_end_date else None
        is_expired = bool(end_dt and end_dt < now_naive)
        days_left = (end_dt - now_naive).days if end_dt else None
        active_bookings.append({
            "booking_id": b.id,
            "warehouse_id": b.warehouse_id,
            "warehouse_title": b.warehouse.title if b.warehouse else f"Warehouse #{b.warehouse_id}",
            "allocated_billed_sqft": b.allocated_billed_sqft,
            "space_text": b.space_text,
            "status": b.status.value if hasattr(b.status, "value") else str(b.status),
            "lease_start_date": b.lease_start_date.strftime("%Y-%m-%d") if b.lease_start_date else None,
            "lease_end_date": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None,
            "days_remaining": days_left,
            "is_expired": is_expired,
            "is_gate_frozen": bool(b.is_gate_frozen),
            "uses_bays": bool(b.warehouse and b.warehouse.uses_bays),
        })

    total_leased_sqft = sum(b.allocated_billed_sqft for b in bookings
                            if b.status in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED))
    total_units = sum(int(i.total_quantity or 0) for i in items)
    total_reserved = sum(int(getattr(i, "reserved_quantity", 0) or 0) for i in items)
    total_dispatched = sum(int(getattr(i, "dispatched_quantity", 0) or 0) for i in items)

    ledger = []
    from backend.services.insurance_cover import item_cover
    from backend.routers.stock_flow import delete_check, registered_items
    waiting_ids = {s.id for s in registered_items(db, current_user.id)}
    covers = {}
    for item in items:
        key = (item.client_id, item.warehouse_id)
        if key not in covers:
            covers[key] = item_cover(db, *key)
    for item in items:
        lock_info = _get_stock_lock_info(db, item)
        cov = covers[(item.client_id, item.warehouse_id)]
        dchk = delete_check(db, item)
        n_units = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id).count()
        units_list = [
            {
                "id": u.id,
                "serial": u.serial_or_container_no,
                "qr_hash": u.qr_code_hash,
                "weight_kg": u.gross_weight_kg,
                "status": u.status,
                "bay_location": u.place
            }
            for u in db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id).order_by(InventoryUnit.id.asc()).limit(10).all()
        ]
        avail = int(item.total_quantity or 0)
        resv = int(getattr(item, "reserved_quantity", 0) or 0)
        disp = int(getattr(item, "dispatched_quantity", 0) or 0)
        alloc_scope = "BAY_RACK" if item.in_bays else "WHOLE_SPACE"
        ledger.append({
            "id": item.id,
            "booking_id": getattr(item, "booking_id", None),
            "sku_code": item.sku_code,
            "item_name": item.item_name,
            "category": item.category,
            "warehouse_id": item.warehouse_id,
            "warehouse_title": item.warehouse.title if item.warehouse else f"Warehouse #{item.warehouse_id}",
            "unit_type": item.unit_type.value if hasattr(item.unit_type, "value") else str(item.unit_type),
            "total_quantity": avail,
            "available_quantity": avail,
            "can_send_out": avail,
            "expected_quantity": int(getattr(item, "expected_quantity", 0) or 0),
            "in_storage_quantity": avail + resv,
            "reserved_quantity": resv,
            "dispatched_quantity": disp,
            "verification_status": getattr(item, "verification_status", "PENDING_DOCK_VERIFICATION"),
            "allocation_scope": alloc_scope,
            "uses_bays": item.in_bays,
            "bay_code": item.bay_code if item.in_bays else None,
            "rack_code": item.rack_code if item.in_bays else None,
            "bay_rack_location": item.place,
            "packing_list_doc_url": getattr(item, "packing_list_doc_url", None),
            "inward_date": item.inward_date.strftime("%Y-%m-%d") if item.inward_date else "Today",
            "is_locked": lock_info["is_locked"],
            "has_active_lock": lock_info["has_active_lock"],
            "locked_by_gate_pass_id": lock_info["gate_pass_id"],
            "locked_by_pass_token": lock_info["pass_token"],
            "locked_by_pass_status": lock_info["pass_status"],
            "units_count": n_units,
            "sticker_mode": "LOT" if (getattr(item, "qr_mode", None) or "BOX") == "LOT" else "PER_UNIT",
            "qr_mode": getattr(item, "qr_mode", None) or "BOX",
            "unit_value_npr": getattr(item, "unit_value_npr", None),
            "insurance": cov["items"].get(item.id),
            "warehouse_insurance": cov["summary"],
            "can_delete": dchk["can_delete"],
            "is_registered": item.id in waiting_ids,
            "delete_reason": dchk["reason"],
            "sample_units": units_list
        })

    recent_moves = db.query(StockMovementLog).filter(
        StockMovementLog.client_id == current_user.id
    ).order_by(StockMovementLog.id.desc()).limit(30).all()

    movements_out = []
    for m in recent_moves:
        st = db.query(StockItem).filter(StockItem.id == m.stock_item_id).first()
        movements_out.append({
            "id": m.id,
            "stock_item_id": m.stock_item_id,
            "sku_code": st.sku_code if st else f"#{m.stock_item_id}",
            "item_name": st.item_name if st else "Stock Batch",
            "movement_type": m.movement_type,
            "quantity_delta": m.quantity_delta,
            "balance_after": m.balance_after,
            "gate_pass_id": m.gate_pass_id,
            "dispatch_order_id": m.dispatch_order_id,
            "remarks": m.remarks,
            "created_at": m.created_at.strftime("%Y-%m-%d %H:%M") if m.created_at else ""
        })

    return {
        "summary": {
            "total_leased_sqft": total_leased_sqft,
            "total_skus": len(ledger),
            "total_stored_units": total_units,
            "total_reserved_units": total_reserved,
            "total_dispatched_units": total_dispatched,
            "total_expected_units": sum(int(getattr(i, "expected_quantity", 0) or 0) for i in items),
            "total_registered_units": sum(int(i.expected_quantity or 0) for i in items if i.id in waiting_ids),
        },
        "active_bookings": sorted(active_bookings, key=lambda b: b["warehouse_id"] not in leased_ids),   # leased places before unpaid bookings
        "insured_warehouse_ids": insured_wh_ids,
        "items": ledger,
        "movements": movements_out
    }

@router.post("/my-inventory")
def log_client_inventory_stock(
    payload: StockItemCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Registers stored SKUs/pallets/cartons with ISO/IEC 18004 QR hashes under client's ledger.
    Supports allocation_scope = 'WHOLE_SPACE' or 'BAY_RACK'.
    """
    now_naive = datetime.utcnow()
    linked_booking = None
    if payload.booking_id:
        linked_booking = db.query(WarehouseRequest).filter(
            WarehouseRequest.id == payload.booking_id,
            WarehouseRequest.client_id == current_user.id
        ).first()
        if not linked_booking:
            raise HTTPException(status_code=404, detail="Selected lease booking not found.")
    else:
        linked_booking = db.query(WarehouseRequest).filter(
            WarehouseRequest.client_id == current_user.id,
            WarehouseRequest.warehouse_id == payload.warehouse_id,
            WarehouseRequest.is_forfeited == False
        ).order_by((WarehouseRequest.status == BookingStatus.CANCELLED).asc(), WarehouseRequest.id.desc()).first()   # a live booking first

    if linked_booking:
        if linked_booking.status == BookingStatus.CANCELLED:
            raise HTTPException(status_code=400, detail="Your booking for this warehouse was cancelled. Book space there first.")
        if linked_booking.is_forfeited or linked_booking.is_gate_frozen:
            raise HTTPException(status_code=403, detail="Cannot add stock to a frozen or forfeited lease. Settle arrears first.")
        if linked_booking.lease_end_date and linked_booking.lease_end_date.replace(tzinfo=None) < now_naive:
            raise HTTPException(
                status_code=400,
                detail=f"Lease #{linked_booking.id} expired on {linked_booking.lease_end_date.strftime('%Y-%m-%d')}. Renew/extend your lease before adding new inward stock."
            )

    from backend.services.space_types import NOT_PLACED
    wh_row = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    scope = (payload.allocation_scope or "BAY_RACK").upper()
    if scope not in ("WHOLE_SPACE", "BAY_RACK"):
        scope = "BAY_RACK"
    if not (wh_row and wh_row.uses_bays):   # only a racked warehouse has bays and racks
        scope = "WHOLE_SPACE"
    from backend.services.layout import has_layout
    laid_out = scope == "BAY_RACK" and has_layout(db, payload.warehouse_id)   # numbered places: the in-charge puts goods away

    if laid_out:
        bay_c, rack_c, loc_str = None, None, NOT_PLACED
    elif scope == "WHOLE_SPACE":
        bay_c = None
        rack_c = None
        loc_str = "WHOLE_SPACE"
    else:
        bay_c = (payload.bay_code or "").strip() or None
        rack_c = (payload.rack_code or "").strip() or None
        if bay_c or rack_c:
            loc_str = " / ".join([p for p in [bay_c, rack_c] if p])
        else:
            loc_str = (payload.bay_rack_location or "").strip() or NOT_PLACED

    sku = (payload.sku_code or f"SKU-{random.randint(10000, 99999)}").strip().upper()
    existing = db.query(StockItem).filter(StockItem.sku_code == sku).first()
    if existing:
        if existing.client_id != current_user.id:
            sku = f"{sku}-{random.randint(100, 999)}"
            existing = None
        else:
            lock_info = _get_stock_lock_info(db, existing)
            if lock_info["is_locked"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"SKU {sku} is locked by Gate Pass {lock_info['pass_token']} ({lock_info['pass_status']}). Create a new batch or cancel the pending pass."
                )

    if existing:
        if linked_booking and not existing.booking_id:
            existing.booking_id = linked_booking.id
        if payload.packing_list_doc_url:
            existing.packing_list_doc_url = payload.packing_list_doc_url.strip()
        existing.allocation_scope = scope
        existing.bay_code = bay_c
        existing.rack_code = rack_c
        if not laid_out:
            existing.bay_rack_location = loc_str
        item = existing
    else:
        item = StockItem(
            client_id=current_user.id,
            warehouse_id=payload.warehouse_id,
            booking_id=linked_booking.id if linked_booking else None,
            sku_code=sku,
            item_name=payload.item_name.strip(),
            category=payload.category or "General Merchandise",
            unit_type=payload.unit_type,
            total_quantity=0,
            expected_quantity=0,
            reserved_quantity=0,
            dispatched_quantity=0,
            verification_status="PENDING_DOCK_VERIFICATION",
            allocation_scope=scope,
            bay_code=bay_c,
            rack_code=rack_c,
            bay_rack_location=loc_str,
            packing_list_doc_url=payload.packing_list_doc_url.strip() if payload.packing_list_doc_url else None,
            unit_value_npr=payload.unit_value_npr,
            qr_mode="LOT" if (getattr(payload, "qr_mode", None) or "").upper() == "LOT" else "BOX",
            units_version=1,
        )
        db.add(item)
        db.commit()
        db.refresh(item)
    if existing and payload.unit_value_npr is not None:
        item.unit_value_npr = payload.unit_value_npr

    from backend.services.stock_rules import add_expected, box_query
    add_expected(db, item, payload.quantity, payload.gross_weight_kg or 25.0)
    db.flush()
    units = box_query(db, item).filter(InventoryUnit.status == "EXPECTED").order_by(InventoryUnit.id.desc()).limit(1).all()
    n_boxes = int(payload.quantity)
    db.add(StockMovementLog(
        stock_item_id=item.id,
        booking_id=item.booking_id,
        warehouse_id=item.warehouse_id,
        client_id=current_user.id,
        actor_user_id=current_user.id,
        movement_type="INWARD_LOGGED",
        quantity_delta=0,
        balance_after=int(item.total_quantity or 0),
        remarks=f"Client declared {payload.quantity} {item.unit_type.value}(s) coming ({item.place}); {n_boxes} box QR sticker(s) made. Waiting to be checked in."
    ))
    db.commit()
    db.refresh(units[0])

    return {
        "message": (f"Added {payload.quantity} {item.unit_type.value.lower()}(s) of '{item.item_name}' as EXPECTED, with {n_boxes} box QR sticker(s). "
                    "Print the stickers and put one on each box. You can send these goods out after they are checked in at the warehouse."),
        "stock_item_id": item.id,
        "sku_code": item.sku_code,
        "qr_code_hash": units[0].qr_code_hash if units else None,
        "units_generated": n_boxes,
        "available_quantity": item.total_quantity,
        "expected_quantity": int(item.expected_quantity or 0),
        "allocation_scope": item.allocation_scope,
        "is_locked": False,
        "insurance_warning": _insurance_caution(db, current_user.id, item.warehouse_id),
    }


def _insurance_caution(db, client_id, warehouse_id):
    from backend.services.insurance_cover import cover_status
    try:
        return cover_status(db, client_id, warehouse_id)["warning"]
    except Exception:
        return None


@router.put("/my-inventory/{item_id}")
def update_client_inventory_stock(
    item_id: int,
    payload: StockItemUpdate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Edits a stored stock entry ONLY if no active/completed Gate Pass is assigned to it."""
    sweep_expired_sla_and_gate_passes(db)
    item = db.query(StockItem).filter(StockItem.id == item_id, StockItem.client_id == current_user.id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Stock entry not found.")

    lock_info = _get_stock_lock_info(db, item)
    if lock_info["is_locked"]:
        raise HTTPException(
            status_code=409,
            detail=f"Stock entry locked by Gate Pass {lock_info['pass_token']} ({lock_info['pass_status']}). Read-only."
        )

    old_qty = int(item.expected_quantity or 0)
    if payload.sku_code is not None and payload.sku_code.strip():
        new_sku = payload.sku_code.strip().upper()
        clash = db.query(StockItem).filter(StockItem.sku_code == new_sku, StockItem.id != item.id).first()
        if clash:
            raise HTTPException(status_code=400, detail=f"SKU '{new_sku}' already exists.")
        item.sku_code = new_sku
    if payload.item_name is not None and payload.item_name.strip():
        item.item_name = payload.item_name.strip()
    if payload.category is not None:
        item.category = payload.category.strip() or item.category
    if payload.unit_type is not None:
        item.unit_type = payload.unit_type
    if payload.packing_list_doc_url is not None:
        item.packing_list_doc_url = payload.packing_list_doc_url.strip() or None

    scope = (payload.allocation_scope or getattr(item, "allocation_scope", "BAY_RACK") or "BAY_RACK").upper()
    if scope not in ("WHOLE_SPACE", "BAY_RACK"):
        scope = "BAY_RACK"
    if not (item.warehouse and item.warehouse.uses_bays):
        scope = "WHOLE_SPACE"
    from backend.services.layout import has_layout
    laid_out = bool(item.warehouse and item.warehouse.uses_bays) and has_layout(db, item.warehouse_id)
    if laid_out:
        pass    # numbered places: only the in-charge says where goods are
    elif scope == "WHOLE_SPACE":
        item.allocation_scope = scope
        item.bay_code = None
        item.rack_code = None
        item.bay_rack_location = "WHOLE_SPACE"
    else:
        item.allocation_scope = scope
        if payload.bay_code is not None:
            item.bay_code = payload.bay_code.strip() or None
        if payload.rack_code is not None:
            item.rack_code = payload.rack_code.strip() or None
        if item.bay_code or item.rack_code:
            item.bay_rack_location = " / ".join([p for p in [item.bay_code, item.rack_code] if p])
        elif payload.bay_rack_location is not None:
            item.bay_rack_location = payload.bay_rack_location.strip() or "Not placed yet"

    from backend.services.stock_rules import set_expected
    if payload.quantity is not None:
        if int(item.total_quantity or 0) or int(item.reserved_quantity or 0):
            raise HTTPException(status_code=400, detail="Goods already checked in cannot be changed here. Ask the in-charge to correct the count.")
        set_expected(db, item, int(payload.quantity), payload.gross_weight_kg)
    for u in db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id).all():
        u.unit_type = item.unit_type
        if not laid_out:
            u.bay_rack_location = item.bay_rack_location or u.bay_rack_location
        if payload.gross_weight_kg is not None and not u.is_group:
            u.gross_weight_kg = float(payload.gross_weight_kg)

    new_qty = int(item.expected_quantity or 0)
    db.add(StockMovementLog(
        stock_item_id=item.id,
        booking_id=item.booking_id,
        warehouse_id=item.warehouse_id,
        client_id=current_user.id,
        actor_user_id=current_user.id,
        movement_type="STOCK_EDITED",
        quantity_delta=0,
        balance_after=new_qty,
        remarks=f"Client updated stock entry '{item.item_name}' ({item.place})."
    ))
    db.commit()
    return {"message": f"Stock entry {item.sku_code} updated.", "stock_item_id": item.id}


@router.get("/my-inventory/{item_id}/qr-labels")
def get_stock_qr_labels(
    item_id: int,
    request: Request,
    page: int = 1,
    per_page: int = 24,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Returns paginated scannable ISO/IEC 18004 QR stickers for every box/pallet in a stock batch."""
    item = db.query(StockItem).filter(StockItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Stock batch not found.")

    allowed = (
        item.client_id == current_user.id
        or current_user.role in (UserRole.SUPERADMIN, UserRole.WAREHOUSE_INCHARGE)
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Not authorized to view QR stickers for this stock batch.")

    from backend.services.stock_rules import LIVE, box_query, ensure_box_units
    if ensure_box_units(db, item):
        db.commit()
    units = (box_query(db, item).filter(InventoryUnit.status.in_(LIVE), ~InventoryUnit.serial_or_container_no.like("%/%"))
             .order_by(InventoryUnit.box_index.asc(), InventoryUnit.id.asc()).all())
    n_boxes_total = len(units)

    per_page = max(1, min(48, int(per_page or 24)))
    total_stickers = len(units)
    total_pages = max(1, math.ceil(total_stickers / per_page))
    page = max(1, min(total_pages, int(page or 1)))
    start = (page - 1) * per_page
    slice_units = units[start : start + per_page]

    wh = item.warehouse
    wh_title = wh.title if wh else f"Warehouse #{item.warehouse_id}"
    wh_loc = ", ".join([p for p in [getattr(wh, "municipality", None), getattr(wh, "district", None)] if p]) if wh else ""
    client_obj = db.query(User).filter(User.id == item.client_id).first()
    client_name = client_obj.full_name if client_obj else f"Client #{item.client_id}"
    ins_q = db.query(StockInsurancePolicy).filter(
        StockInsurancePolicy.client_id == item.client_id,
        StockInsurancePolicy.warehouse_id == item.warehouse_id,
    )
    if item.booking_id:
        ins_q = ins_q.filter(StockInsurancePolicy.booking_id == item.booking_id)
    ins = ins_q.order_by(StockInsurancePolicy.id.desc()).first()
    lock_info = _get_stock_lock_info(db, item)

    alloc_scope = "BAY_RACK" if item.in_bays else "WHOLE_SPACE"
    display_loc = item.place
    is_master_batch = False
    unit_total_display = max(1, n_boxes_total)
    base_url = str(request.base_url).rstrip("/")

    stickers = []
    for idx_offset, u in enumerate(slice_units):
        unit_idx = int(u.box_index or (start + idx_offset + 1))
        st_data = generate_unit_sticker_data(
            unit_type=u.unit_type.value if hasattr(u.unit_type, "value") else str(u.unit_type),
            serial_number=u.serial_or_container_no,
            qr_hash=u.qr_code_hash,
            sku_code=item.sku_code,
            item_name=item.item_name,
            gross_weight_kg=float(u.gross_weight_kg or 25.0),
            bay_location=display_loc,
            warehouse_title=wh_title,
            client_name=client_name,
            unit_index=unit_idx,
            unit_total=unit_total_display,
            is_master_batch=is_master_batch,
            scan_base_url=base_url,
        )
        st_data["unit_id"] = u.id
        st_data["status"] = u.status
        stickers.append(st_data)

    return {
        "batch": {
            "stock_item_id": item.id,
            "booking_id": item.booking_id,
            "sku_code": item.sku_code,
            "item_name": item.item_name,
            "category": item.category,
            "unit_type": item.unit_type.value if hasattr(item.unit_type, "value") else str(item.unit_type),
            "total_quantity": int(item.total_quantity or 0),
            "warehouse_id": item.warehouse_id,
            "warehouse_title": wh_title,
            "warehouse_location": wh_loc,
            "client_name": client_name,
            "allocation_scope": alloc_scope,
            "bay_rack_location": display_loc,
            "verification_status": item.verification_status,
            "insurance_status": ins.status if ins else "UNINSURED",
            "insurance_policy_no": ins.policy_number if ins else None,
            "locked_by_pass_token": lock_info["pass_token"],
            "sticker_mode": "MASTER_BATCH" if is_master_batch else "PER_UNIT",
        },
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total_stickers": total_stickers,
            "total_pages": total_pages,
        },
        "stickers": stickers,
    }


@router.get("/qr/inspect")
def inspect_stock_qr_unit(
    code: str,
    request: Request,
    current_user: Optional[User] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Decodes/looks up any physical box or pallet QR hash, scan URL, or unit serial number."""
    raw = (code or "").strip()
    if "/scan/stock/" in raw:
        raw = raw.split("/scan/stock/")[-1].split("?")[0].strip()
    if raw.startswith("KWDC:") and "HASH:" in raw:
        for seg in raw.split("|"):
            if seg.startswith("HASH:"):
                raw = seg.split("HASH:", 1)[1].strip()
                break

    if not raw:
        raise HTTPException(status_code=400, detail="Provide a valid QR hash, scan URL, or serial number.")

    # A serial number can be guessed, the code in the QR cannot: without signing in only the QR itself opens the page.
    unit = (
        db.query(InventoryUnit)
        .filter(
            (InventoryUnit.qr_code_hash == raw)
            | (InventoryUnit.qr_code_hash == raw.upper())
            | (InventoryUnit.serial_or_container_no == raw)
            | (InventoryUnit.serial_or_container_no == raw.upper())
        )
        .first()
    )
    if not unit:
        raise HTTPException(status_code=404, detail=f"No stored box/pallet QR matching '{raw}'.")

    item = unit.stock_item
    if not current_user and raw.upper() != (unit.qr_code_hash or "").upper():
        raise HTTPException(status_code=401, detail="Please sign in to search by box number, or scan the QR on the box.")
    from backend.routers.incharge import incharge_site_ids
    full = bool(current_user and item and (
        current_user.role == UserRole.SUPERADMIN or item.client_id == current_user.id
        or (item.warehouse and item.warehouse.owner_id == current_user.id and item.warehouse.run_by_partner)
        or (current_user.role == UserRole.WAREHOUSE_INCHARGE and item.warehouse_id in incharge_site_ids(db, current_user))))
    wh = item.warehouse if item else None
    client_obj = db.query(User).filter(User.id == item.client_id).first() if item else None
    all_units = (
        db.query(InventoryUnit)
        .filter(InventoryUnit.stock_item_id == item.id)
        .order_by(InventoryUnit.id.asc())
        .all()
        if item
        else [unit]
    )
    is_master = len(all_units) == 1 and "-MASTER-" in (unit.serial_or_container_no or "")
    unit_idx = 1 if is_master else next((i + 1 for i, u in enumerate(all_units) if u.id == unit.id), 1)
    unit_total = max(1, int(item.total_quantity or 1)) if (is_master and item) else len(all_units)

    ins = None
    if item:
        ins_q = db.query(StockInsurancePolicy).filter(
            StockInsurancePolicy.client_id == item.client_id,
            StockInsurancePolicy.warehouse_id == item.warehouse_id,
        )
        if item.booking_id:
            ins_q = ins_q.filter(StockInsurancePolicy.booking_id == item.booking_id)
        ins = ins_q.order_by(StockInsurancePolicy.id.desc()).first()

    lock_info = _get_stock_lock_info(db, item) if item else {"is_locked": False, "pass_token": None, "pass_status": None}
    alloc_scope = "BAY_RACK" if (item and item.in_bays) else "WHOLE_SPACE"
    display_loc = unit.place
    wh_title = wh.title if wh else (f"Warehouse #{item.warehouse_id}" if item else "KTM-WDC Facility")
    client_name = client_obj.full_name if (client_obj and full) else "KTM-WDC client"

    sticker = generate_unit_sticker_data(
        unit_type=unit.unit_type.value if hasattr(unit.unit_type, "value") else str(unit.unit_type),
        serial_number=unit.serial_or_container_no,
        qr_hash=unit.qr_code_hash,
        sku_code=item.sku_code if item else "-",
        item_name=item.item_name if item else "-",
        gross_weight_kg=float(unit.gross_weight_kg or 25.0),
        bay_location=display_loc,
        warehouse_title=wh_title,
        client_name=client_name,
        unit_index=unit_idx,
        unit_total=unit_total,
        is_master_batch=is_master,
        scan_base_url=str(request.base_url).rstrip("/"),
    )

    can_incharge_verify = bool(
        current_user and current_user.role in (UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN)
    )
    return {
        "unit_id": unit.id,
        "qr_hash": unit.qr_code_hash,
        "serial": unit.serial_or_container_no,
        "unit_status": unit.status,
        "unit_index": unit_idx,
        "unit_total": unit_total,
        "is_master_batch": is_master,
        "label_badge": sticker["label_badge"],
        "unit_type": sticker["unit_type"],
        "weight_kg": float(unit.gross_weight_kg or 25.0),
        "bay_location": display_loc,
        "allocation_scope": alloc_scope,
        "uses_bays": bool(item and item.warehouse and item.warehouse.uses_bays),
        "stock_item_id": item.id if item else None,
        "sku_code": item.sku_code if item else "-",
        "item_name": item.item_name if item else "-",
        "category": item.category if item else "-",
        "batch_available_qty": int(item.total_quantity or 0) if item else 0,
        "batch_reserved_qty": int(getattr(item, "reserved_quantity", 0) or 0) if item else 0,
        "batch_dispatched_qty": int(getattr(item, "dispatched_quantity", 0) or 0) if item else 0,
        "verification_status": item.verification_status if item else "PENDING",
        "packing_list_doc_url": item.packing_list_doc_url if full else None,
        "inward_date": item.inward_date.strftime("%Y-%m-%d %H:%M") if (item and item.inward_date) else "",
        "warehouse_id": item.warehouse_id if item else None,
        "warehouse_title": wh_title,
        "warehouse_location": ", ".join([p for p in [getattr(wh, "municipality", None), getattr(wh, "district", None)] if p]) if wh else "",
        "client_name": client_name,
        "insurance_status": ins.status if ins else "UNINSURED",
        "insurance_policy_no": ins.policy_number if (ins and full) else None,
        "locked_by_pass_token": lock_info["pass_token"] if full else None,
        "locked_by_pass_status": lock_info["pass_status"],
        "qr_data_uri": sticker["qr_data_uri"],
        "qr_payload": sticker["qr_payload"],
        "scan_url": sticker["scan_url"],
        "can_incharge_verify": can_incharge_verify,
    }


@router.delete("/my-inventory/{item_id}")
def delete_client_inventory_stock(
    item_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """The client deletes a wrong entry while nothing is checked in and its truck has not arrived.
    It comes off its pending inbound pass (an empty pass is cancelled); a record is kept. After that: Report a problem."""
    sweep_expired_sla_and_gate_passes(db)
    item = db.query(StockItem).filter(StockItem.id == item_id, StockItem.client_id == current_user.id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Stock entry not found.")
    from backend.routers.stock_flow import delete_stock_entry
    return delete_stock_entry(db, item, current_user)


@router.post("/my-inventory/dispatch")
def dispatch_or_clear_client_stock(
    payload: StockDispatchRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Supports Partial Stock Outward Dispatch OR Full Balance Clearance (Clear All Remaining Stock):
    - Enforces Lien Gate Freeze Lock (`is_gate_frozen == False`)
    - Deducts `total_quantity` into `reserved_quantity` so two trucks cannot double-book the same cartons
    - Issues an OUTWARD GatePass and optionally creates a Zero-VAT KTM-WDC Freight Pickup/Dispatch order
    """
    targets = []
    if payload.stock_item_id:
        item = db.query(StockItem).filter(
            StockItem.id == payload.stock_item_id,
            StockItem.client_id == current_user.id
        ).first()
        if not item:
            raise HTTPException(status_code=404, detail="Stock SKU not found.")
        from backend.services.stock_rules import assert_can_send_out
        req_qty = int(item.total_quantity or 0) if payload.dispatch_all else int(payload.quantity or 0)
        if payload.dispatch_all and req_qty <= 0:
            assert_can_send_out(item, max(1, int(item.expected_quantity or 0)))
        assert_can_send_out(item, req_qty)
        targets.append((item, req_qty))
    else:
        q = db.query(StockItem).filter(
            StockItem.client_id == current_user.id,
            StockItem.total_quantity > 0
        )
        if payload.booking_id:
            q = q.filter(StockItem.booking_id == payload.booking_id)
        if payload.warehouse_id:
            q = q.filter(StockItem.warehouse_id == payload.warehouse_id)
        all_items = q.all()
        if not all_items:
            raise HTTPException(status_code=400, detail="No checked-in stock to send out. Goods still waiting to be checked in at the warehouse cannot go out yet.")
        targets = [(i, int(i.total_quantity or 0)) for i in all_items]

    # Gate freeze check across all affected warehouses/bookings
    wh_ids = {i.warehouse_id for i, _ in targets}
    frozen = db.query(WarehouseRequest).filter(
        WarehouseRequest.client_id == current_user.id,
        WarehouseRequest.warehouse_id.in_(list(wh_ids)),
        WarehouseRequest.is_gate_frozen == True
    ).first()
    if frozen:
        raise HTTPException(
            status_code=403,
            detail=f"GATE FROZEN (LIEN LOCK): Outbound dispatch blocked for Lease #{frozen.id}. Clear overdue arrears first."
        )

    # One active lock check before reserving stock for dispatch
    for item, _ in targets:
        lock_info = _get_stock_lock_info(db, item)
        if lock_info["has_active_lock"]:
            raise HTTPException(
                status_code=409,
                detail=f"SKU {item.sku_code} already has an active Gate Pass ({lock_info['pass_token']}). Complete or cancel it first."
            )

    primary_wh_id = targets[0][0].warehouse_id
    primary_booking_id = targets[0][0].booking_id
    wh_obj = db.query(Warehouse).filter(Warehouse.id == primary_wh_id).first()

    total_moved = sum(q for _, q in targets)
    manifest_summary = ", ".join(f"{q}x {i.sku_code} ({i.item_name})" for i, q in targets[:5])
    if len(targets) > 5:
        manifest_summary += f" +{len(targets) - 5} more SKUs"

    mode = (payload.dispatch_mode or "SELF_PICKUP").upper()
    dispatch_order_id = None
    dispatch_order_num = None
    if mode == "KTM_FREIGHT":
        if not payload.destination_address:
            raise HTTPException(status_code=400, detail="Delivery destination address is required for KTM-WDC freight dispatch.")
        dist_km = max(float(payload.estimated_distance_km or 10.0), 1.0)
        bench = calculate_freight_benchmark(db, payload.required_vehicle_category or "mini_truck", dist_km, max(100.0, total_moved * 25.0))
        cfg = get_platform_config(db)
        v_map = {
            "two_wheeler": VehicleCategory.TWO_WHEELER,
            "three_wheeler": VehicleCategory.THREE_WHEELER,
            "mini_truck": VehicleCategory.MINI_TRUCK,
            "medium_pickup": VehicleCategory.MEDIUM_PICKUP,
            "six_wheeler": VehicleCategory.SIX_WHEELER,
            "ten_wheeler": VehicleCategory.TEN_WHEELER,
            "container_trailer": VehicleCategory.CONTAINER_TRAILER,
        }
        vcat = v_map.get((payload.required_vehicle_category or "mini_truck").lower(), VehicleCategory.MINI_TRUCK)
        from backend.routers import freight_rates as fr
        offered = fr.estimate_fare(db, vcat.value, dist_km)
        margin_amt = round(offered * ((cfg.platform_margin_percent or 10.0) / 100.0), 2)
        order = DispatchOrder(
            client_id=current_user.id,
            cargo_description=f"Warehouse Outward Stock: {manifest_summary}"[:250],
            required_vehicle_category=vcat,
            pickup_address=f"{wh_obj.title}, {wh_obj.municipality or 'Kathmandu'}" if wh_obj else "KTM-WDC Warehouse",
            pickup_lat=float(wh_obj.latitude or 27.7172) if wh_obj else 27.7172,
            pickup_lng=float(wh_obj.longitude or 85.3240) if wh_obj else 85.3240,
            total_distance_km=dist_km,
            benchmark_fare_npr=bench["benchmark_fare_npr"],
            client_offered_fare_npr=offered,
            cargo_weight_kg=max(250.0, float(total_moved * 25.0)),
            base_freight_tariff=offered,
            kwdc_margin_amount=margin_amt,
            vat_13_percent=0.0,
            total_fare_npr=offered,
            pricing_mode="OPEN_FARE",
            status=FreightStatus.REQUESTED
        )
        db.add(order)
        db.commit()
        db.refresh(order)
        db.add(DeliveryStop(
            dispatch_order_id=order.id,
            stop_sequence=1,
            consignee_name=payload.consignee_name or current_user.full_name,
            consignee_phone=payload.consignee_phone or current_user.phone_number,
            destination_address=payload.destination_address.strip(),
            dest_lat=27.7000,
            dest_lng=85.3000,
            is_completed=False
        ))
        dispatch_order_id = order.id
        dispatch_order_num = f"FRT-2083-{order.id:04d}"

    gate_pass = GatePass(
        warehouse_id=primary_wh_id,
        client_id=current_user.id,
        stock_item_id=targets[0][0].id if len(targets) == 1 else None,
        booking_id=primary_booking_id,
        pass_type="OUTWARD",
        vehicle_plate=(payload.vehicle_plate or ("KTM-FREIGHT" if mode == "KTM_FREIGHT" else "CLIENT-PICKUP")).strip(),
        driver_name=(payload.driver_name or ("Pending Driver" if mode == "KTM_FREIGHT" else "Client Authorized")).strip(),
        unit_type=targets[0][0].unit_type,
        scanned_units_count=total_moved,
        status="PENDING",
        dispatch_order_id=dispatch_order_id,
        expires_at=datetime.utcnow() + timedelta(hours=72 if dispatch_order_id else 24),
        remarks=f"{'FULL CLEARANCE' if payload.dispatch_all else 'PARTIAL OUTWARD'}: {manifest_summary}" + (f" | {payload.remarks}" if payload.remarks else "")
    )
    db.add(gate_pass)
    if dispatch_order_id:
        give_code(db, order)
    db.commit()
    db.refresh(gate_pass)

    mv_type = "FULL_CLEARANCE" if (payload.dispatch_all or all(q == i.total_quantity for i, q in targets)) else "OUTWARD_RESERVED"
    for item, qty in targets:
        item.total_quantity = max(0, int(item.total_quantity or 0) - qty)
        item.reserved_quantity = int(getattr(item, "reserved_quantity", 0) or 0) + qty
        db.add(GatePassStockLink(
            gate_pass_id=gate_pass.id,
            stock_item_id=item.id,
            direction="OUTWARD",
            linked_quantity=qty,
            lock_active=True
        ))
        db.add(StockMovementLog(
            stock_item_id=item.id,
            booking_id=item.booking_id,
            warehouse_id=item.warehouse_id,
            client_id=current_user.id,
            actor_user_id=current_user.id,
            movement_type=mv_type,
            quantity_delta=-qty,
            balance_after=item.total_quantity,
            gate_pass_id=gate_pass.id,
            dispatch_order_id=dispatch_order_id,
            remarks=f"Outward clearance ({mode}): {qty} reserved pending gate exit ({gate_pass.pass_type} GP-2083-{gate_pass.id:04d})."
        ))
    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="GATE_PASS_UPDATE",
        title=f"Outward Gate Pass Issued: GP-2083-{gate_pass.id:04d}",
        message=f"Outward gate pass for {total_moved} unit(s) ({gate_pass.vehicle_plate}) is pending dock clearance.",
        related_type="GATE_PASS",
        related_id=gate_pass.id,
    )
    from backend.services.tell import tell_truck_booked
    tell_truck_booked(db, [gate_pass], gate_pass.warehouse.title)
    db.commit()
    if dispatch_order_id:
        fr.tell_matching(db, order)

    return {
        "message": f"Reserved {total_moved} units for outward clearance (Gate Pass GP-2083-{gate_pass.id:04d})" + (f" & created Freight Order {dispatch_order_num}." if dispatch_order_num else "."),
        "gate_pass_id": gate_pass.id,
        "pass_token": f"GP-2083-{gate_pass.id:04d}",
        "dispatch_order_id": dispatch_order_id,
        "dispatch_order_number": dispatch_order_num,
        "delivery_code": order.delivery_otp if dispatch_order_id else None,
        "units_reserved": total_moved
    }

@router.get("/saved-addresses")
def list_saved_addresses(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    addrs = db.query(ClientSavedAddress).filter(ClientSavedAddress.client_id == current_user.id).order_by(ClientSavedAddress.id.desc()).all()
    return [
        {
            "id": a.id,
            "label": a.label,
            "address": a.address,
            "contact_name": a.contact_name,
            "contact_phone": a.contact_phone,
            "lat": a.lat,
            "lng": a.lng
        }
        for a in addrs
    ]

@router.post("/saved-addresses")
def create_saved_address(
    payload: SavedAddressCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    addr = ClientSavedAddress(
        client_id=current_user.id,
        label=payload.label.strip(),
        address=payload.address.strip(),
        contact_name=payload.contact_name.strip(),
        contact_phone=payload.contact_phone.strip(),
        lat=payload.lat or 27.7172,
        lng=payload.lng or 85.3240
    )
    db.add(addr)
    db.commit()
    db.refresh(addr)
    return {
        "message": f"Saved corridor address '{addr.label}' to your address book.",
        "id": addr.id
    }

@router.delete("/saved-addresses/{addr_id}")
def delete_saved_address(
    addr_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    addr = db.query(ClientSavedAddress).filter(
        ClientSavedAddress.id == addr_id,
        ClientSavedAddress.client_id == current_user.id
    ).first()
    if not addr:
        raise HTTPException(status_code=404, detail="Saved address not found.")
    db.delete(addr)
    db.commit()
    return {"message": "Saved address deleted."}

@router.get("/owner-leases")
def get_owner_active_leases(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Returns active tenant leases across all properties owned by the authenticated owner.
    Privacy Shield: Client personal details are never exposed to the Property Owner.
    """
    warehouses = db.query(Warehouse).filter(Warehouse.owner_id == current_user.id).all()
    warehouse_ids = [w.id for w in warehouses]
    if not warehouse_ids:
        return []
    
    leases = (
        db.query(WarehouseRequest)
        .options(joinedload(WarehouseRequest.warehouse).joinedload(Warehouse.incharge_auditor))
        .filter(WarehouseRequest.warehouse_id.in_(warehouse_ids))
        .order_by(WarehouseRequest.created_at.desc())
        .all()
    )
    incharge_map = resolve_warehouses_incharges_map(db, warehouses)
    
    results = []
    for l in leases:
        inc_info = incharge_map.get(l.warehouse_id, {"id": None, "name": None, "phone": None})
        results.append({
            "booking_id": l.id,
            "lease_ref": f"KWDC-LEASE-{l.id:04d}",
            "warehouse_title": l.warehouse.title if l.warehouse else "Storage Facility",
            "assigned_incharge_name": inc_info["name"],
            "assigned_incharge_phone": inc_info["phone"],
            "allocated_sqft": l.allocated_billed_sqft,
            "lease_unit": l.lease_unit or "AREA",
            "space_text": l.space_text,
            "price_text": l.price_text,
            "rate_per_sqft": l.warehouse.monthly_rate_per_sqft if l.warehouse else 45.0,
            "booking_duration_type": getattr(l, "booking_duration_type", "MONTHLY") or "MONTHLY",
            "duration_value": getattr(l, "duration_value", 3) or 3,
            "monthly_rent_disbursement": l.monthly_base_rent,
            "lease_start_date": l.lease_start_date.strftime("%Y-%m-%d") if l.lease_start_date else "Pending Activation",
            "lease_end_date": l.lease_end_date.strftime("%Y-%m-%d") if l.lease_end_date else "-",
            "status": l.status.value
        })
    return results

@router.get("/my-payouts")
def get_owner_payout_statements(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Returns rental payout statements for the authenticated property owner across DAILY, WEEKLY & MONTHLY leases:
    - Gross Base Rent
    - 10% KWDC Platform Commission
    - 10% Nepal House Rent TDS (Bahal Kar per Income Tax Act 2058)
    - Net Direct Bank Deposit
    """
    warehouses = db.query(Warehouse).filter(Warehouse.owner_id == current_user.id).all()
    warehouse_ids = [w.id for w in warehouses]
    if not warehouse_ids:
        return []

    leases = db.query(WarehouseRequest).filter(
        WarehouseRequest.warehouse_id.in_(warehouse_ids)
    ).order_by(WarehouseRequest.created_at.desc()).all()

    results = []
    for l in leases:
        gross_rent = round(float(l.monthly_base_rent or 0.0), 2)
        margin_fee = round(gross_rent * 0.10, 2)
        owner_share_90pct = round(gross_rent - margin_fee, 2)
        tds_10pct = round(gross_rent * 0.10, 2)
        net_bank_deposit = round(owner_share_90pct - tds_10pct, 2)
        is_paid = l.invoice and l.invoice.payment_status == PaymentStatus.PAID
        results.append({
            "lease_number": f"KWDC-LEASE-{l.id:04d}",
            "tds_certificate_number": f"TDS-2083-{l.id:04d}",
            "warehouse_title": l.warehouse.title if l.warehouse else "Storage Facility",
            "booking_duration_type": getattr(l, "booking_duration_type", "MONTHLY") or "MONTHLY",
            "allocated_sqft": l.allocated_billed_sqft,
            "lease_unit": l.lease_unit or "AREA",
            "space_text": l.space_text,
            "price_text": l.price_text,
            "monthly_gross_rent": gross_rent,
            "platform_fee_10pct": margin_fee,
            "net_payout_90pct": owner_share_90pct,
            "tds_10pct": tds_10pct,
            "net_bank_deposit_npr": net_bank_deposit,
            "payout_status": "DISBURSED" if is_paid else "SCHEDULED_EOM",
            "settlement_channel": "ConnectIPS / NCHL Bank Wire",
            "created_at": l.created_at.strftime("%Y-%m-%d")
        })
    return results


@router.get("/{warehouse_id}/owner-contract")
@router.get("/{warehouse_id}/terms-conditions")
def get_owner_executed_contract(
    warehouse_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Returns readable Property Owner Terms & Conditions (while preserving underlying Master Agreement record)."""
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    c_data = generate_master_lease_contract(warehouse=warehouse, owner=warehouse.owner or current_user)
    c_data["terms_title"] = f"KTM-WDC Property Owner Terms & Conditions ({warehouse.title})"
    c_data["has_pdf"] = bool(warehouse.lease_contract_url or warehouse.is_approved)
    c_data["pdf_download_url"] = f"/api/warehouses/{warehouse.id}/terms-pdf" if c_data["has_pdf"] else None
    return c_data


def _build_simple_pdf_bytes(lines: list[str]) -> bytes:
    """Zero-dependency valid single/multi-line PDF generator for Terms & Conditions download."""
    clean_lines = []
    for raw in lines:
        for part in str(raw or "").splitlines():
            clean_lines.append(part.encode("latin-1", "replace").decode("latin-1")[:95])
    text_ops = ["BT", "/F1 10 Tf", "50 760 Td", "14 TL"]
    for idx, line in enumerate(clean_lines[:48]):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            text_ops.append(f"({escaped}) Tj")
        else:
            text_ops.append(f"T* ({escaped}) Tj")
    text_ops.append("ET")
    stream_bytes = "\n".join(text_ops).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1") + stream_bytes + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


@router.get("/{warehouse_id}/terms-pdf")
def download_owner_terms_pdf(
    warehouse_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    if not (warehouse.lease_contract_url or warehouse.is_approved):
        raise HTTPException(status_code=404, detail="PDF Terms document is generated once the space is audited/approved.")
    c_data = generate_master_lease_contract(warehouse=warehouse, owner=warehouse.owner or current_user)
    pdf_bytes = _build_simple_pdf_bytes([
        "KTM-WDC PROPERTY OWNER TERMS & CONDITIONS",
        f"Reference: {c_data.get('contract_number', '')}",
        f"Facility: {warehouse.title} ({warehouse.district})",
        "",
        c_data.get("contract_text", ""),
    ])
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="KTM-WDC-Terms-{warehouse.id}.pdf"'},
    )


@router.post("/{warehouse_id}/change-request")
def submit_owner_change_request(
    warehouse_id: int,
    payload: OwnerChangeRequestCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Sanctioned workflow for approved properties locked by Admin Governance:
    - DELISTING_15_DAYS: Formal 15-day notice to delist unleased space.
    - RATE_REVISION: Request tariff adjustment for Admin review.
    """
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    if warehouse.owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")

    rtype = payload.request_type.upper()
    if rtype not in ("DELISTING_15_DAYS", "RATE_REVISION"):
        raise HTTPException(status_code=400, detail="request_type must be 'DELISTING_15_DAYS' or 'RATE_REVISION'.")
    if rtype == "RATE_REVISION":
        if current_user.role != UserRole.SUPERADMIN and warehouse.id in leased_now(db, [warehouse.id]):
            raise HTTPException(status_code=409, detail=LEASED_LOCK.format("given a new rent"))
        if not payload.requested_rate_per_sqft or payload.requested_rate_per_sqft < 5:
            raise HTTPException(status_code=400, detail="Enter the new rent per sq ft for 1 month (at least Rs. 5).")
    more = price_plan.clean(payload.requested_rates, price_plan.LONG)

    if rtype == "DELISTING_15_DAYS" and ((warehouse.total_sqft - warehouse.available_sqft) > 0
                                         or lease_units.busy_warehouses(db, [warehouse.id])):
        raise HTTPException(status_code=400, detail="Cannot delist facility while commercial tenant leases are active.")

    req = WarehouseChangeRequest(
        warehouse_id=warehouse.id,
        owner_id=current_user.id,
        request_type=rtype,
        requested_rate_per_sqft=payload.requested_rate_per_sqft,
        requested_rates_json=json.dumps(more) if more else None,
        reason_note=payload.reason_note.strip(),
        status="PENDING_REVIEW"
    )
    db.add(req)
    db.flush()
    notify_superadmins(db, "ADMIN_OWNER_REQUEST", f"Owner request: {warehouse.title}",
                       ("Take it off the list." if rtype == "DELISTING_15_DAYS" else
                        f"Change the rent from Rs. {warehouse.monthly_rate_per_sqft:g} to Rs. {req.requested_rate_per_sqft:g} per sq ft.")
                       + f" {req.reason_note}"[:400], "OWNER_REQUEST", req.id)
    db.commit()
    db.refresh(req)

    return {
        "message": f"Formal {rtype.replace('_', ' ')} request #{req.id} submitted to SuperAdmin for review.",
        "request_id": req.id,
        "status": req.status
    }


@router.get("/owner-facility-health")
def get_owner_facility_health_feed(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Anonymized Incharge Shift Logs & Incident Reports for the Property Owner's facilities.
    Privacy Shield: Exposes structural health & safety audits without leaking tenant identities.
    """
    warehouses = db.query(Warehouse).filter(Warehouse.owner_id == current_user.id).all()
    warehouse_ids = [w.id for w in warehouses]
    titles = {w.id: w.title for w in warehouses}
    if not warehouse_ids:
        return {"activity_logs": [], "incidents": []}

    logs = db.query(WarehouseActivityLog).filter(
        WarehouseActivityLog.warehouse_id.in_(warehouse_ids)
    ).order_by(WarehouseActivityLog.created_at.desc()).limit(30).all()

    incidents = db.query(IncidentReport).filter(
        IncidentReport.warehouse_id.in_(warehouse_ids)
    ).order_by(IncidentReport.created_at.desc()).limit(30).all()

    return {
        "activity_logs": [
            {
                "id": l.id,
                "warehouse_title": l.warehouse.title if l.warehouse else f"Warehouse #{l.warehouse_id}",
                "log_type": l.log_type,
                "summary": l.summary,
                "detailed_notes": l.detailed_notes,
                "created_at": l.created_at.strftime("%Y-%m-%d %H:%M") if l.created_at else ""
            }
            for l in logs
        ],
        "incidents": [
            {
                "id": i.id,
                "warehouse_title": titles.get(i.warehouse_id, f"Warehouse #{i.warehouse_id}"),
                "category": i.incident_category,
                "severity": i.severity.value if hasattr(i.severity, "value") else str(i.severity),
                "description": i.description,
                "action_taken": i.action_taken or "Audited by Facility Incharge",
                "created_at": i.created_at.strftime("%Y-%m-%d %H:%M") if i.created_at else ""
            }
            for i in incidents
        ]
    }


# ---------------------------------------------------------------------------
# Client Portal Operational Endpoints:
# Multi-Vehicle Gate Passes, Notifications, Scheduled Warehouse Requests, Additional Feature Requests, Invoices
# ---------------------------------------------------------------------------
@router.post("/gate-passes/multi-vehicle")
def create_multi_vehicle_gate_pass(
    payload: MultiVehicleGatePassCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Issues one or multiple Inward/Outward Gate Passes for a single delivery batch (multi-vehicle support).
    Rules enforced:
    - Links stock entries if selected; locks only those linked entries (unlinked stay editable).
    - Enforces One Active Lock per StockItem across active gate passes.
    - Blocks OUTWARD passes if the client's lease is gate-frozen.
    """
    sweep_expired_sla_and_gate_passes(db)
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    p_type = (payload.movement_type or "INWARD").upper()
    if p_type in ("INBOUND", "INWARD"):
        p_type = "INWARD"
    elif p_type in ("OUTBOUND", "OUTWARD"):
        p_type = "OUTWARD"
    else:
        raise HTTPException(status_code=400, detail="movement_type must be INWARD or OUTWARD.")
    from backend.routers.stock_flow import need_invoices
    invoices = need_invoices(payload.invoice_urls) if p_type == "INWARD" else None

    if p_type == "OUTWARD":
        frozen = db.query(WarehouseRequest).filter(
            WarehouseRequest.client_id == current_user.id,
            WarehouseRequest.warehouse_id == payload.warehouse_id,
            WarehouseRequest.is_gate_frozen == True
        ).first()
        if frozen:
            raise HTTPException(
                status_code=403,
                detail=f"GATE FROZEN (LIEN LOCK): Outbound pass blocked for Lease #{frozen.id}. Clear arrears first."
            )

    # Validate stock links across all vehicles in this batch first (including intra-batch uniqueness)
    seen_stock_ids = set()
    for veh in payload.vehicles:
        for lk in (veh.linked_stock_entries or []):
            if lk.stock_item_id in seen_stock_ids:
                # Allow multi-vehicle split of the SAME newly logged inward stock batch inside the same submission,
                # OR block across distinct active passes? User said:
                # "note there can be multiple vehicles when entering stock into warehouse" +
                # "One active lock: an entry can be linked to only one active gate pass at a time, which avoids double dispatch."
                # For OUTWARD, enforce strictly 1 pass per entry; for INWARD inside the same batch_group_id we allow split delivery OR track cleanly.
                if p_type == "OUTWARD":
                    raise HTTPException(
                        status_code=409,
                        detail=f"Stock entry #{lk.stock_item_id} can only be linked to one active outward gate pass at a time."
                    )
            item = db.query(StockItem).filter(
                StockItem.id == lk.stock_item_id,
                StockItem.client_id == current_user.id
            ).first()
            if not item:
                raise HTTPException(status_code=404, detail=f"Stock entry #{lk.stock_item_id} not found.")
            lock_info = _get_stock_lock_info(db, item)
            if lock_info["has_active_lock"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"Stock entry {item.sku_code} already has an active Gate Pass ({lock_info['pass_token']})."
                )
            if p_type == "OUTWARD":
                from backend.services.stock_rules import assert_can_send_out
                assert_can_send_out(item, int(lk.quantity or item.total_quantity or 0))
            seen_stock_ids.add(lk.stock_item_id)

    insurance_warning = None
    if p_type == "INWARD":
        from backend.services.insurance_cover import check_inbound
        unlogged = sum(int(v.pallet_count or 1) for v in payload.vehicles if not v.linked_stock_entries)
        insurance_warning = check_inbound(db, current_user.id, payload.warehouse_id, unlogged, payload.declared_value_npr or 0)

    batch_group_id = f"GPB-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{random.randint(100, 999)}"
    expires_at = datetime.utcnow() + timedelta(hours=max(1, int(payload.expires_hours or 24)))
    created_passes = []

    for veh in payload.vehicles:
        first_stock_id = veh.linked_stock_entries[0].stock_item_id if (veh.linked_stock_entries and len(veh.linked_stock_entries) > 0) else None
        gp = GatePass(
            warehouse_id=payload.warehouse_id,
            client_id=current_user.id,
            incharge_id=None,
            stock_item_id=first_stock_id,
            booking_id=payload.booking_id,
            pass_type=p_type,
            vehicle_plate=veh.vehicle_plate.strip().upper(),
            driver_name=veh.driver_name.strip(),
            unit_type=veh.unit_type,
            scanned_units_count=max(1, int(veh.pallet_count or 1)),
            status="PENDING",
            batch_group_id=batch_group_id,
            expires_at=expires_at,
            invoice_urls_json=json.dumps(invoices) if invoices else None,
            remarks=(veh.cargo_manifest or f"{p_type} dock clearance ({len(payload.vehicles)} vehicle convoy)").strip()
        )
        db.add(gp)
        db.commit()
        db.refresh(gp)

        for lk in (veh.linked_stock_entries or []):
            item = db.query(StockItem).filter(StockItem.id == lk.stock_item_id).first()
            qty = int(lk.quantity or (item.total_quantity if p_type == "OUTWARD" else item.expected_quantity) or 0)
            db.add(GatePassStockLink(
                gate_pass_id=gp.id,
                stock_item_id=item.id,
                direction=p_type,
                linked_quantity=qty,
                lock_active=True
            ))
            if p_type == "OUTWARD" and qty > 0:
                item.total_quantity = max(0, int(item.total_quantity or 0) - qty)
                item.reserved_quantity = int(getattr(item, "reserved_quantity", 0) or 0) + qty
                db.add(StockMovementLog(
                    stock_item_id=item.id,
                    booking_id=item.booking_id,
                    warehouse_id=item.warehouse_id,
                    client_id=current_user.id,
                    actor_user_id=current_user.id,
                    movement_type="OUTWARD_RESERVED",
                    quantity_delta=-qty,
                    balance_after=item.total_quantity,
                    gate_pass_id=gp.id,
                    remarks=f"Locked {qty} units on Outward Gate Pass GP-2083-{gp.id:04d} ({gp.vehicle_plate})."
                ))
        created_passes.append({
            "gate_pass_id": gp.id,
            "pass_token": f"GP-2083-{gp.id:04d}",
            "vehicle_plate": gp.vehicle_plate,
            "driver_name": gp.driver_name,
            "units": gp.scanned_units_count,
            "status": gp.status
        })

    tokens_str = ", ".join(p["pass_token"] for p in created_passes)
    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="GATE_PASS_UPDATE",
        title=f"{len(created_passes)} {p_type.title()} Gate Pass(es) Generated",
        message=f"Tokens issued for {wh.title}: {tokens_str}. Queued for Warehouse Incharge dock clearance.",
        related_type="GATE_PASS",
        related_id=created_passes[0]["gate_pass_id"],
    )
    from backend.services.tell import tell_truck_booked
    tell_truck_booked(db, db.query(GatePass).filter(GatePass.id.in_([p["gate_pass_id"] for p in created_passes])).order_by(GatePass.id).all(), wh.title)
    db.commit()

    return {
        "message": f"Issued {len(created_passes)} {p_type} gate pass(es): {tokens_str}",
        "batch_group_id": batch_group_id,
        "passes": created_passes,
        "insurance_warning": insurance_warning,
    }


V_CATEGORY_MAP = {
    "two_wheeler": VehicleCategory.TWO_WHEELER,
    "three_wheeler": VehicleCategory.THREE_WHEELER,
    "mini_truck": VehicleCategory.MINI_TRUCK,
    "medium_pickup": VehicleCategory.MEDIUM_PICKUP,
    "six_wheeler": VehicleCategory.SIX_WHEELER,
    "ten_wheeler": VehicleCategory.TEN_WHEELER,
    "container_trailer": VehicleCategory.CONTAINER_TRAILER,
}


@router.post("/inbound/ktm-truck")
def book_ktm_truck_for_inbound(
    payload: InboundKtmTruckRequest,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])),
    db: Session = Depends(get_db)
):
    """Client books a KTM-WDC truck to bring goods into the warehouse.
    Creates a freight order (pickup -> warehouse) and a linked INWARD gate pass. When a carrier accepts,
    the gate pass gets the truck plate and driver name automatically; the driver shows its QR at the gate."""
    from backend.services.insurance_cover import check_inbound
    from backend.services.maps_service import geocode_address
    sweep_expired_sla_and_gate_passes(db)
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    pickup = (payload.pickup_address or "").strip()
    if len(pickup) < 3:
        raise HTTPException(status_code=400, detail="Enter the pickup address (where the truck should collect your goods).")
    from backend.routers.stock_flow import need_invoices
    invoices = need_invoices(payload.invoice_urls)

    links = []
    for lk in (payload.linked_stock_entries or []):
        item = db.query(StockItem).filter(StockItem.id == lk.stock_item_id, StockItem.client_id == current_user.id).first()
        if not item or item.warehouse_id != wh.id:
            raise HTTPException(status_code=404, detail=f"Stock entry #{lk.stock_item_id} not found in this warehouse.")
        lock_info = _get_stock_lock_info(db, item)
        if lock_info["has_active_lock"]:
            raise HTTPException(status_code=409, detail=f"Stock entry {item.sku_code} already has an active Gate Pass ({lock_info['pass_token']}).")
        links.append((item, int(lk.quantity or item.expected_quantity or 0) or 1))

    insurance_warning = check_inbound(db, current_user.id, wh.id, 0 if links else payload.pallet_count,
                                      payload.declared_value_npr or 0)

    dist_km = max(float(payload.estimated_distance_km or 10.0), 1.0)
    weight = float(payload.cargo_weight_kg or max(100.0, payload.pallet_count * 25.0))
    cat_key = (payload.required_vehicle_category or "mini_truck").lower()
    bench = calculate_freight_benchmark(db, cat_key, dist_km, weight)
    from backend.routers import freight_rates as fr
    offered = fr.estimate_fare(db, V_CATEGORY_MAP.get(cat_key, VehicleCategory.MINI_TRUCK).value, dist_km)
    cfg = get_platform_config(db)
    margin_amt = round(offered * ((cfg.platform_margin_percent or 10.0) / 100.0), 2)
    geo = None
    try:
        geo = geocode_address(pickup)
    except Exception:
        geo = None
    order = DispatchOrder(
        client_id=current_user.id,
        cargo_description=f"Inbound to {wh.title}: {payload.cargo_description.strip()}"[:250],
        required_vehicle_category=V_CATEGORY_MAP.get(cat_key, VehicleCategory.MINI_TRUCK),
        pickup_address=pickup,
        pickup_lat=float((geo or {}).get("lat") or 27.7172),
        pickup_lng=float((geo or {}).get("lng") or 85.3240),
        total_distance_km=dist_km,
        benchmark_fare_npr=bench["benchmark_fare_npr"],
        client_offered_fare_npr=offered,
        cargo_weight_kg=weight,
        base_freight_tariff=offered,
        kwdc_margin_amount=margin_amt,
        vat_13_percent=0.0,
        total_fare_npr=offered,
        pricing_mode="OPEN_FARE",
        status=FreightStatus.REQUESTED
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    db.add(DeliveryStop(
        dispatch_order_id=order.id,
        stop_sequence=1,
        consignee_name=f"{wh.title} (warehouse gate)",
        consignee_phone=payload.pickup_contact_phone or current_user.phone_number,
        destination_address=f"{wh.title}, {wh.municipality or 'Kathmandu'}",
        dest_lat=float(wh.latitude or 27.7172),
        dest_lng=float(wh.longitude or 85.3240),
        is_completed=False
    ))
    gp = GatePass(
        warehouse_id=wh.id,
        client_id=current_user.id,
        stock_item_id=links[0][0].id if len(links) == 1 else None,
        booking_id=payload.booking_id,
        dispatch_order_id=order.id,
        pass_type="INWARD",
        vehicle_plate="KTM-FREIGHT",
        driver_name="Pending Driver",
        unit_type=payload.unit_type,
        scanned_units_count=max(1, int(payload.pallet_count or 1)),
        status="PENDING",
        expires_at=datetime.utcnow() + timedelta(hours=72),
        invoice_urls_json=json.dumps(invoices),
        remarks=f"INBOUND BY KTM TRUCK (FRT-2083-{order.id:04d}): {payload.cargo_description.strip()}"[:500]
    )
    db.add(gp)
    db.commit()
    db.refresh(gp)
    for item, qty in links:
        db.add(GatePassStockLink(gate_pass_id=gp.id, stock_item_id=item.id, direction="INWARD",
                                 linked_quantity=qty, lock_active=True))
    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="GATE_PASS_UPDATE",
        title=f"KTM truck booked: FRT-2083-{order.id:04d}",
        message=f"Inbound gate pass GP-2083-{gp.id:04d} for {wh.title} is ready. It will show the truck and driver once a carrier accepts.",
        related_type="GATE_PASS",
        related_id=gp.id,
    )
    from backend.services.tell import tell_truck_booked
    tell_truck_booked(db, [gp], wh.title)
    db.commit()
    fr.tell_matching(db, order)
    return {
        "message": f"KTM truck booked (FRT-2083-{order.id:04d}). Gate pass GP-2083-{gp.id:04d} is ready for the driver.",
        "dispatch_order_id": order.id,
        "dispatch_order_number": f"FRT-2083-{order.id:04d}",
        "gate_pass_id": gp.id,
        "pass_token": f"GP-2083-{gp.id:04d}",
        "estimated_fare_npr": offered,
        "insurance_warning": insurance_warning,
    }


@router.get("/notifications")
def get_client_notifications(
    unread_only: bool = False,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    sweep_expired_sla_and_gate_passes(db)
    q = db.query(ClientNotification).filter(ClientNotification.user_id == current_user.id)
    if unread_only:
        q = q.filter(ClientNotification.is_read == False)
    rows = q.order_by(ClientNotification.created_at.desc(), ClientNotification.id.desc()).limit(100).all()
    unread_count = db.query(ClientNotification).filter(
        ClientNotification.user_id == current_user.id,
        ClientNotification.is_read == False
    ).count()
    return {
        "unread_count": unread_count,
        "notifications": [
            {
                "id": n.id,
                "event_type": n.event_type,
                "title": n.title,
                "message": n.message,
                "related_type": n.related_type,
                "related_id": n.related_id,
                "is_read": bool(n.is_read),
                "read_at": n.read_at.strftime("%Y-%m-%d %H:%M") if n.read_at else None,
                "created_at": n.created_at.strftime("%Y-%m-%d %H:%M") if n.created_at else "",
            }
            for n in rows
        ]
    }


@router.post("/notifications/{notif_id}/read")
def mark_client_notification_read(
    notif_id: int,
    current_user: User = Depends(require_user),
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
    return {"message": "Marked as read.", "id": notif.id}


@router.post("/notifications/read-all")
def mark_all_client_notifications_read(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    now_naive = datetime.utcnow()
    unread = db.query(ClientNotification).filter(
        ClientNotification.user_id == current_user.id,
        ClientNotification.is_read == False
    ).all()
    for n in unread:
        n.is_read = True
        n.read_at = now_naive
    db.commit()
    return {"message": f"Marked {len(unread)} notification(s) as read.", "count": len(unread)}


@router.get("/schedule-requests")
def get_my_scheduled_space_requests(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    rows = (
        db.query(ScheduledSpaceRequest)
        .filter(ScheduledSpaceRequest.client_id == current_user.id)
        .order_by(ScheduledSpaceRequest.created_at.desc(), ScheduledSpaceRequest.id.desc())
        .all()
    )
    results = []
    for r in rows:
        needs = []
        if r.special_needs_json:
            try:
                needs = json.loads(r.special_needs_json)
            except Exception:
                needs = []
        results.append({
            "id": r.id,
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
            "processed_at": r.processed_at.strftime("%Y-%m-%d %H:%M") if r.processed_at else None,
        })
    return results


@router.post("/schedule-requests")
def submit_scheduled_space_request(
    payload: ScheduledSpaceRequestCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    if current_user.role not in (UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN):
        raise HTTPException(status_code=403, detail="Only Commercial Clients can submit warehouse schedule requests.")

    by_area = payload.lease_unit == "AREA"
    if by_area and payload.required_sqft <= 0:
        raise HTTPException(status_code=400, detail="Enter how many sq ft you need.")
    if not by_area and not payload.unit_count:
        raise HTTPException(status_code=400, detail="Enter how many you need.")

    req = ScheduledSpaceRequest(
        client_id=current_user.id,
        required_sqft=float(payload.required_sqft) if by_area else 0.0,
        lease_unit=payload.lease_unit,
        unit_count=None if by_area else payload.unit_count,
        location_preference=payload.location_preference.strip(),
        duration_type=(payload.duration_type or "MONTHLY").upper(),
        duration_value=max(1, int(payload.duration_value or 1)),
        preferred_start_date=payload.preferred_start_date,
        goods_type=payload.goods_type.strip(),
        special_needs_json=json.dumps(payload.special_needs or []),
        notes=payload.notes.strip() if payload.notes else None,
        status="NEW"
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="SCHEDULE_REQUEST_SUBMITTED",
        title=f"Warehouse Request #{req.id} Submitted",
        message=(
            f"Requested {req.space_text} in {req.location_preference} "
            f"({req.duration_value} {req.duration_type.lower()}). Sent to KTM-WDC Admin team."
        ),
        related_type="SCHEDULE_REQUEST",
        related_id=req.id,
        commit=True,
    )
    notify_superadmins(
        db,
        event_type="ADMIN_SCHEDULE_REQUEST",
        title=f"Prior Client Space Request #SR-{req.id}",
        message=(
            f"{current_user.full_name} requested {req.space_text} in {req.location_preference} "
            f"for {req.goods_type} ({req.duration_value} {req.duration_type.lower()})."
        ),
        related_type="SCHEDULE_REQUEST",
        related_id=req.id,
        commit=True,
    )
    return {
        "message": f"Schedule Warehouse Request #{req.id} submitted to SuperAdmin queue.",
        "request_id": req.id,
        "status": req.status
    }


@router.get("/feature-requests")
def get_my_feature_requests(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    rows = (
        db.query(ClientFeatureRequest)
        .filter(ClientFeatureRequest.client_id == current_user.id)
        .order_by(ClientFeatureRequest.created_at.desc(), ClientFeatureRequest.id.desc())
        .all()
    )
    out = []
    for r in rows:
        feats = []
        try:
            feats = json.loads(r.requested_features_json or "[]")
        except Exception:
            feats = []
        out.append({
            "id": r.id,
            "warehouse_id": r.warehouse_id,
            "warehouse_title": r.warehouse.title if r.warehouse else f"Warehouse #{r.warehouse_id}",
            "booking_id": r.booking_id,
            "requested_features": feats,
            "notes": r.notes,
            "status": r.status,
            "estimated_addon_charge_npr": r.estimated_addon_charge_npr,
            "admin_notes": r.admin_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
            "processed_at": r.processed_at.strftime("%Y-%m-%d %H:%M") if r.processed_at else None,
        })
    return out


@router.post("/feature-requests")
def submit_client_feature_request(
    payload: ClientFeatureRequestCreate,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Client submits an additional feature/facility request ONLY after a warehouse lease is assigned (ACTIVE_LEASED).
    Extra feature charges are billed separately by Admin/Accounts.
    """
    booking = db.query(WarehouseRequest).filter(
        WarehouseRequest.id == payload.booking_id,
        WarehouseRequest.warehouse_id == payload.warehouse_id,
        WarehouseRequest.client_id == current_user.id
    ).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Lease booking not found for this warehouse.")
    if booking.status not in (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED):
        raise HTTPException(
            status_code=400,
            detail="Additional features can only be requested after the warehouse lease is confirmed and assigned to you."
        )

    cleaned = [f.strip() for f in payload.requested_features if f and f.strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="Select at least one feature or facility to request.")

    # Skip features the warehouse already has, or that this lease already asked for
    # and that are still open (pending or approved).
    have = {f.lower() for f in get_warehouse_features_list(booking.warehouse)} if booking.warehouse else set()
    open_reqs = db.query(ClientFeatureRequest).filter(
        ClientFeatureRequest.booking_id == booking.id,
        ClientFeatureRequest.status.notin_(["REJECTED", "CANCELLED"]),
    ).all()
    already_asked = set()
    for r in open_reqs:
        try:
            already_asked.update(str(x).strip().lower() for x in json.loads(r.requested_features_json or "[]"))
        except Exception:
            pass
    skipped = [f for f in cleaned if f.lower() in have or f.lower() in already_asked]
    cleaned = [f for f in cleaned if f.lower() not in have and f.lower() not in already_asked]
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail=f"Nothing new to request: {', '.join(skipped)} already available or already requested for this lease.",
        )

    req = ClientFeatureRequest(
        client_id=current_user.id,
        warehouse_id=payload.warehouse_id,
        booking_id=payload.booking_id,
        requested_features_json=json.dumps(cleaned),
        notes=payload.notes.strip() if payload.notes else None,
        status="PENDING_REVIEW"
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{payload.warehouse_id}"
    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="FEATURE_UPDATE",
        title=f"Feature Request #{req.id} Sent: {wh_title}",
        message=(
            f"Requested: {', '.join(cleaned)}. Any applicable add-on charges will be billed separately by Admin/Accounts."
        ),
        related_type="FEATURE_REQUEST",
        related_id=req.id,
        commit=True,
    )
    notify_superadmins(
        db,
        event_type="ADMIN_FEATURE_REQUEST",
        title=f"Prior Facility Feature Request #FR-{req.id}: {wh_title}",
        message=(
            f"Client {current_user.full_name} requested additional facilities for Lease #{payload.booking_id}: "
            f"{', '.join(cleaned)}."
        ),
        related_type="FEATURE_REQUEST",
        related_id=req.id,
        commit=True,
    )
    return {
        "message": f"Additional feature request #{req.id} submitted to SuperAdmin. Add-on charges will be billed separately.",
        "request_id": req.id,
        "status": req.status
    }


@router.get("/my-invoices")
def get_my_tax_invoices(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Returns real IRD Schedule 13 Tax Invoices linked to the client's storage leases and freight orders."""
    from backend.models import EquipmentJob, LeaseBill
    invoices = (
        db.query(TaxInvoice)
        .outerjoin(WarehouseRequest, TaxInvoice.storage_booking_id == WarehouseRequest.id)
        .outerjoin(DispatchOrder, TaxInvoice.freight_order_id == DispatchOrder.id)
        .outerjoin(LeaseBill, TaxInvoice.lease_bill_id == LeaseBill.id)
        .outerjoin(EquipmentJob, TaxInvoice.equipment_job_id == EquipmentJob.id)
        .filter(
            (WarehouseRequest.client_id == current_user.id) |
            (DispatchOrder.client_id == current_user.id) |
            (LeaseBill.client_id == current_user.id) |
            (EquipmentJob.client_id == current_user.id)
        )
        .order_by(TaxInvoice.issued_at.desc(), TaxInvoice.id.desc())
        .all()
    )
    out = []
    for inv in invoices:
        booking = inv.storage_booking
        if not booking and inv.lease_bill_id:
            lb = db.query(LeaseBill).filter(LeaseBill.id == inv.lease_bill_id).first()
            booking = lb.booking if lb else None
        wh_title = booking.warehouse.title if (booking and booking.warehouse) else "KTM-WDC Commercial Service"
        out.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "service_title": wh_title,
            "allocated_sqft": booking.allocated_billed_sqft if booking else None,
            "space_text": booking.space_text if booking else None,
            "security_deposit_npr": float(getattr(booking, "security_deposit_npr", 0.0) or 0.0) if booking else 0.0,
            "buyer_name": inv.buyer_name,
            "buyer_pan_vat": inv.buyer_pan_vat or "N/A",
            "taxable_base_amount": inv.taxable_base_amount,
            "vat_13_percent": inv.vat_13_percent,
            "gross_total_npr": inv.gross_total_npr,
            "payment_status": inv.payment_status.value if hasattr(inv.payment_status, "value") else str(inv.payment_status),
            "issued_at": inv.issued_at.strftime("%Y-%m-%d %H:%M") if inv.issued_at else "",
            "is_provisional": bool(inv.is_provisional),
            "kind": ("Monthly rent" if inv.lease_bill_id else "Freight" if inv.freight_order_id
                     else "Machinery rental" if inv.equipment_job_id else "First payment"),
            "pdf_url": None if str(inv.invoice_number or "").startswith("DRAFT") else f"/api/finance/invoices/{inv.id}/pdf",
        })
    return out
