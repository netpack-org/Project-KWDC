"""
Warehouse Incharge Operations Router
Governs:
1. Daily Warehouse Activity Reports to SuperAdmin
2. Granular Incident Logging (Minor rat damage to major water seepage)
3. Gate Pass Inward/Outward Processing
4. Physical Stock Verification
"""
import json
from typing import Optional
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import datetime, timezone, timedelta
from backend.database import get_db
from backend.services.qr_inventory_service import make_qr_data_uri
from backend.models import (
    Warehouse, WarehouseInchargeAssignment, WarehouseActivityLog,
    IncidentReport, IncidentSeverity, GatePass, GatePassStockLink,
    User, UserRole, StockItem, StockMovementLog,
    InventoryUnit, WarehouseRequest, WarehousePhoto
)
from backend.schemas import (
    InchargeReportCreate, IncidentReportCreate, GatePassCreate,
    GatePassProcessRequest, InchargeStockVerifyRequest, WarehouseMediaDetailsUpdate
)
from backend.auth_utils import (
    require_user, require_roles, find_records_by_phone, verify_password,
    get_password_hash, create_access_token, validate_login_pin
)
from backend.services.notification_sla_service import (
    create_client_notification, sweep_expired_sla_and_gate_passes
)

router = APIRouter(prefix="/api/incharge", tags=["Warehouse Incharge"])


class InchargePinLoginRequest(BaseModel):
    phone_number: str
    pin: str


class InchargeSetPinRequest(BaseModel):
    current_password: str
    pin: str


@router.post("/pin-login")
def incharge_pin_login(payload: InchargePinLoginRequest, db: Session = Depends(get_db)):
    """KTM-WDC Ops app: warehouse in-charge signs in with mobile number + PIN (set by admin or by themself)."""
    # The same number may also be on a client or owner account: only in-charge accounts count here.
    mine = [u for u in find_records_by_phone(db, User, payload.phone_number) if u.role == UserRole.WAREHOUSE_INCHARGE and u.is_active and u.login_pin_hash]
    user = next((u for u in mine if verify_password((payload.pin or "").strip(), u.login_pin_hash)), None)
    if not user:
        raise HTTPException(status_code=401, detail="Wrong mobile number or PIN. Ask KTM-WDC admin to set your app PIN.")
    token = create_access_token(data={
        "sub": str(user.id),
        "email": user.email,
        "role": user.role.value,
        "full_name": user.full_name,
        "company_name": user.company_name or user.full_name,
        "phone_number": user.phone_number,
        "operating_location": user.operating_location or "Kathmandu Valley",
    })
    return {
        "access_token": token,
        "token_type": "bearer",
        "user_role": user.role.value,
        "user_id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "phone_number": user.phone_number,
        "profile_photo_url": getattr(user, "profile_photo_url", None),
    }


@router.post("/set-pin")
def incharge_set_own_pin(
    payload: InchargeSetPinRequest,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE])),
    db: Session = Depends(get_db)
):
    """In-charge sets their own app PIN (confirms with their portal password)."""
    if not verify_password(payload.current_password or "", current_user.hashed_password):
        raise HTTPException(status_code=401, detail="Current password is wrong.")
    keep = current_user.sign_in_valid_from
    current_user.login_pin_hash = get_password_hash(validate_login_pin(payload.pin))
    current_user.sign_in_valid_from = keep      # they are changing it themselves: this phone stays signed in
    db.commit()
    return {"message": "App PIN saved. Use your mobile number + this PIN in the KTM-WDC Ops app."}

@router.get("/assigned-warehouses")
def get_assigned_warehouses(
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists warehouses assigned to this incharge along with inspection details, photos, and walkthrough videos."""
    assignments = db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.incharge_id == current_user.id,
        WarehouseInchargeAssignment.is_active == True
    ).all()
    audited_whs = db.query(Warehouse).filter(
        Warehouse.audited_by_incharge_id == current_user.id
    ).all()

    wh_by_id = {}
    for a in assignments:
        if a.warehouse:
            wh_by_id[a.warehouse.id] = a.warehouse
    for w in audited_whs:
        wh_by_id[w.id] = w

    results = []
    for w in wh_by_id.values():
        results.append({
            "id": w.id,
            "warehouse_id": w.id,
            "title": w.title,
            "space_type": w.space_type.value if hasattr(w.space_type, "value") else str(w.space_type),
            "total_sqft": w.total_sqft,
            "available_sqft": w.available_sqft,
            "municipality": w.municipality,
            "district": w.district,
            "is_on_maintenance_hold": bool(w.is_on_maintenance_hold),
            "hold_reason_note": w.hold_reason_note,
            "physical_audit_status": w.physical_audit_status.value if hasattr(w.physical_audit_status, "value") else str(w.physical_audit_status or "PENDING_INSPECTION"),
            "physical_audit_notes": w.physical_audit_notes,
            "clear_ceiling_height_ft": float(w.clear_ceiling_height_ft or 0.0),
            "road_access_ft": float(w.road_access_ft or 0.0),
            "has_three_phase_power": bool(w.has_three_phase_power),
            "has_forklift_ramp": bool(w.has_forklift_ramp),
            "has_cctv": bool(w.has_cctv),
            "has_cold_storage": bool(w.has_cold_storage),
            "temp_min_c": w.temp_min_c,
            "temp_max_c": w.temp_max_c,
            "latitude": w.latitude,
            "longitude": w.longitude,
            "owner_name": w.owner.full_name if w.owner else None,
            "owner_phone": w.owner.phone_number if w.owner else None,
            "owner_company": w.owner.company_name if w.owner else None,
            "owner_email": w.owner.email if w.owner else None,
            "photos": [p.photo_url for p in (w.photos or []) if p.photo_url],
            "video_urls": [v.strip() for v in (getattr(w, "video_urls", None) or "").split(",") if v.strip()],
            # Clients renting space here (for gate passes created at the gate)
            "tenants": _warehouse_tenants(db, w.id),
        })
    return results


def incharge_site_ids(db: Session, user) -> list:
    """Warehouses this in-charge works at (active assignments + sites they audit)."""
    ids = {a.warehouse_id for a in db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.incharge_id == user.id,
        WarehouseInchargeAssignment.is_active == True  # noqa: E712
    ).all()}
    ids |= {w.id for w in db.query(Warehouse).filter(Warehouse.audited_by_incharge_id == user.id).all()}
    return sorted(ids)


def _warehouse_tenants(db: Session, warehouse_id: int) -> list:
    seen, out = {}, []
    for b in db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id == warehouse_id).all():
        st = str(getattr(b.status, "value", b.status))
        if st not in ("ACTIVE_LEASED", "APPROVED_CONTRACT_DISPATCHED") or not b.client:
            continue
        lease = {"booking_id": b.id, "space": b.space_text, "goods": b.client_intended_use,
                 "until": b.lease_end_date.strftime("%Y-%m-%d") if b.lease_end_date else None}
        if b.client_id in seen:
            seen[b.client_id]["leases"].append(lease)
            continue
        seen[b.client_id] = {"client_id": b.client_id, "booking_id": b.id, "name": b.client.company_name or b.client.full_name,
                             "contact_person": b.client.full_name, "phone": b.client.phone_number, "email": b.client.email, "leases": [lease]}
        out.append(seen[b.client_id])
    return out


@router.post("/warehouses/{warehouse_id}/media-details")
def add_incharge_warehouse_media_and_details(
    warehouse_id: int,
    payload: WarehouseMediaDetailsUpdate,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """
    Allows an assigned Warehouse Incharge to upload on-site inspection photos, walkthrough videos,
    and update verified physical inspection details for their assigned warehouse.
    """
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found.")

    if current_user.role != UserRole.SUPERADMIN:
        has_assignment = db.query(WarehouseInchargeAssignment).filter(
            WarehouseInchargeAssignment.incharge_id == current_user.id,
            WarehouseInchargeAssignment.warehouse_id == warehouse_id,
            WarehouseInchargeAssignment.is_active == True
        ).first() is not None
        is_inspector = (warehouse.audited_by_incharge_id == current_user.id)
        if not has_assignment and not is_inspector:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You are not assigned to this warehouse facility."
            )

    existing_photos = {p.photo_url for p in (warehouse.photos or []) if p.photo_url}
    photos_added = 0
    for p_url in (payload.photo_urls or []):
        clean = (p_url or "").strip()
        if clean and clean not in existing_photos:
            db.add(WarehousePhoto(
                warehouse_id=warehouse.id,
                photo_url=clean,
                caption=(payload.caption or f"Incharge On-Site Inspection ({current_user.full_name})").strip()[:250]
            ))
            existing_photos.add(clean)
            photos_added += 1

    existing_videos = [v.strip() for v in (getattr(warehouse, "video_urls", None) or "").split(",") if v.strip()]
    videos_added = 0
    for v_url in (payload.video_urls or []):
        clean = (v_url or "").strip()
        if clean and clean not in existing_videos:
            existing_videos.append(clean)
            videos_added += 1
    warehouse.video_urls = ",".join(existing_videos) if existing_videos else None

    # A partner's staff may add photos and facts, but never the result of the KTM-WDC inspection of their own building
    inspects = not current_user.employer_id
    if inspects and payload.audit_notes is not None and payload.audit_notes.strip():
        warehouse.physical_audit_notes = payload.audit_notes.strip()
    if inspects and payload.physical_audit_status is not None:
        warehouse.physical_audit_status = payload.physical_audit_status
    if payload.clear_ceiling_height_ft is not None:
        warehouse.clear_ceiling_height_ft = float(payload.clear_ceiling_height_ft)
    if payload.road_access_ft is not None:
        warehouse.road_access_ft = float(payload.road_access_ft)
    if payload.has_three_phase_power is not None:
        warehouse.has_three_phase_power = bool(payload.has_three_phase_power)
    if payload.has_forklift_ramp is not None:
        warehouse.has_forklift_ramp = bool(payload.has_forklift_ramp)
    if payload.has_cctv is not None:
        warehouse.has_cctv = bool(payload.has_cctv)
    if payload.has_cold_storage is not None:
        warehouse.has_cold_storage = bool(payload.has_cold_storage)

    if inspects:
        warehouse.audited_by_incharge_id = warehouse.audited_by_incharge_id or current_user.id
        warehouse.audited_at = datetime.now(timezone.utc)

    db.add(WarehouseActivityLog(
        warehouse_id=warehouse.id,
        incharge_id=current_user.id,
        log_type="PHYSICAL_MEDIA_UPDATE",
        summary=f"Incharge added {photos_added} photo(s), {videos_added} video(s) & updated specs",
        detailed_notes=payload.audit_notes or payload.caption or "On-site physical inspection media and specifications uploaded."
    ))

    db.commit()
    db.refresh(warehouse)
    all_photos = [p.photo_url for p in (warehouse.photos or []) if p.photo_url]
    return {
        "message": f"Updated inspection media & details for '{warehouse.title}' ({photos_added} photo(s), {videos_added} video(s)).",
        "warehouse_id": warehouse.id,
        "photos_added": photos_added,
        "videos_added": videos_added,
        "photos": all_photos,
        "video_urls": existing_videos,
        "physical_audit_status": warehouse.physical_audit_status.value if hasattr(warehouse.physical_audit_status, "value") else str(warehouse.physical_audit_status),
        "physical_audit_notes": warehouse.physical_audit_notes,
        "clear_ceiling_height_ft": warehouse.clear_ceiling_height_ft,
        "road_access_ft": warehouse.road_access_ft,
    }

@router.post("/activity-log")
def create_activity_log(
    payload: InchargeReportCreate,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Submits direct activity report to SuperAdmin."""
    log = WarehouseActivityLog(
        warehouse_id=payload.warehouse_id,
        incharge_id=current_user.id,
        log_type=payload.log_type,
        summary=payload.summary,
        detailed_notes=payload.detailed_notes
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return {"message": "Activity report transmitted to SuperAdmin.", "log_id": log.id}

@router.post("/incident-report")
def log_incident(
    payload: IncidentReportCreate,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN, UserRole.SECURITY_AGENCY])),
    db: Session = Depends(get_db)
):
    """
    Logs minor or major incidents:
    - Minor rat/rodent damage on packaging
    - Water seepage / monsoon leak
    - Seal tampering
    - Fire or burglary (with immediate 1-click police alert)
    """
    # Map low/high to standard IncidentSeverity
    sev_str = str(payload.severity).lower()
    if "low" in sev_str:
        sev = IncidentSeverity.MINOR
    elif "med" in sev_str or "moderate" in sev_str:
        sev = IncidentSeverity.MODERATE
    elif "crit" in sev_str:
        sev = IncidentSeverity.CRITICAL
    else:
        sev = IncidentSeverity.MAJOR if "maj" in sev_str else IncidentSeverity.MINOR

    desc = payload.description or payload.observation_notes or payload.title or "General observation"
    cat = payload.incident_category or payload.title or "Structural Observation"

    report = IncidentReport(
        warehouse_id=payload.warehouse_id,
        incharge_id=current_user.id,
        incident_category=cat,
        severity=sev,
        description=desc,
        action_taken=payload.action_taken,
        police_alert_dispatched=payload.police_alert_dispatched,
        admin_notified=True
    )
    db.add(report)
    db.flush()
    site = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if site:
        from backend.services.notification_sla_service import notify_superadmins
        title, body = f"Problem at {site.title}: {cat}"[:200], f"{sev.value.title()}. {desc}"[:500]
        notify_superadmins(db, "INCIDENT", title, body, "INCIDENT", report.id)
        if site.owner_id and site.owner_id != current_user.id:
            create_client_notification(db, site.owner_id, "INCIDENT", title, body, "INCIDENT", report.id)
    db.commit()
    db.refresh(report)

    alert_msg = "Incident recorded and SuperAdmin notified."
    if payload.police_alert_dispatched:
        alert_msg += " URGENT: Dispatch alert transmitted to Nepal Police emergency response."

    return {"message": alert_msg, "report_id": report.id, "severity": report.severity.value}

def _active_lock_for_stock(db: Session, stock_item_id: int):
    links = (
        db.query(GatePassStockLink)
        .join(GatePass, GatePassStockLink.gate_pass_id == GatePass.id)
        .filter(GatePassStockLink.stock_item_id == stock_item_id)
        .all()
    )
    for lk in links:
        st = (getattr(lk.gate_pass, "status", "PENDING") or "PENDING").upper()
        if st in ("PENDING", "IN_PROGRESS", "APPROVED") and lk.lock_active:
            return lk.gate_pass
    return None


@router.post("/gate-pass")
def process_gate_pass(
    payload: GatePassCreate,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN, UserRole.COMMERCIAL_CLIENT, UserRole.SECURITY_AGENCY])),
    db: Session = Depends(get_db)
):
    """
    Creates or stamps a digital Inward or Outward Gate Pass.
    - Clients issue PENDING gate passes (optional linked_stock_entries lock only selected batches).
    - Incharge/Admin may clear immediately or stamp pending client passes via /gate-passes/{id}/process.
    """
    sweep_expired_sla_and_gate_passes(db)
    raw_type = (payload.movement_type or payload.pass_type or "INWARD").upper()
    p_type = "INWARD" if raw_type in ("INWARD", "INBOUND") else ("OUTWARD" if raw_type in ("OUTWARD", "OUTBOUND") else raw_type)
    c_id = payload.client_id or (current_user.id if current_user.role == UserRole.COMMERCIAL_CLIENT else None)
    if not c_id:
        c_id = current_user.id

    # Gate Freeze Enforcement: Block OUTWARD cargo exits if client's lease is frozen (55+ days overdue / forfeited)
    if p_type == "OUTWARD":
        frozen_booking = db.query(WarehouseRequest).filter(
            WarehouseRequest.client_id == c_id,
            WarehouseRequest.warehouse_id == payload.warehouse_id,
            WarehouseRequest.is_gate_frozen == True
        ).first()
        if frozen_booking:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"GATE FROZEN (LIEN LOCK): Outbound stock dispatch blocked for Booking #{frozen_booking.id} "
                    f"({frozen_booking.advance_payment_status}). Please settle overdue rent in full to unlock gate exit."
                )
            )

    # Normalize optional stock links (if empty, no entries are locked)
    link_inputs = list(payload.linked_stock_entries or [])
    if not link_inputs and payload.stock_item_id:
        from backend.schemas import GatePassStockLinkInput
        link_inputs = [GatePassStockLinkInput(stock_item_id=payload.stock_item_id, quantity=payload.pallet_count)]

    # Enforce One Active Lock per StockItem
    validated_links = []
    for lk_in in link_inputs:
        stock = db.query(StockItem).filter(StockItem.id == lk_in.stock_item_id).first()
        if not stock:
            raise HTTPException(status_code=404, detail=f"Stock entry #{lk_in.stock_item_id} not found.")
        if current_user.role == UserRole.COMMERCIAL_CLIENT and stock.client_id != current_user.id:
            raise HTTPException(status_code=403, detail="Unauthorized to link another client's stock entry.")
        existing_gp = _active_lock_for_stock(db, stock.id)
        if existing_gp:
            raise HTTPException(
                status_code=409,
                detail=f"Stock entry {stock.sku_code} is already locked by active Gate Pass GP-2083-{existing_gp.id:04d}."
            )
        from backend.services.stock_rules import assert_can_send_out
        if p_type == "OUTWARD":
            qty = int(lk_in.quantity if lk_in.quantity is not None else (stock.total_quantity or 0))
            assert_can_send_out(stock, qty)
        else:
            qty = int(lk_in.quantity if lk_in.quantity is not None else (stock.expected_quantity or payload.pallet_count or 1))
        validated_links.append((stock, qty))

    units = payload.pallet_count or payload.scanned_units_count or 1
    manifest = payload.cargo_manifest or payload.remarks or "Commercial Cargo"
    insurance_warning = None
    if p_type == "INWARD" and (current_user.role == UserRole.COMMERCIAL_CLIENT or payload.client_id):
        from backend.services.insurance_cover import check_inbound
        insurance_warning = check_inbound(db, c_id, payload.warehouse_id, 0 if validated_links else units, 0)
    is_client_request = current_user.role == UserRole.COMMERCIAL_CLIENT
    initial_status = "PENDING" if is_client_request else "COMPLETED"
    now_naive = datetime.utcnow()

    gate_pass = GatePass(
        warehouse_id=payload.warehouse_id,
        client_id=c_id,
        incharge_id=None if is_client_request else current_user.id,
        stock_item_id=validated_links[0][0].id if len(validated_links) == 1 else payload.stock_item_id,
        booking_id=payload.booking_id,
        pass_type=p_type,
        vehicle_plate=payload.vehicle_plate,
        driver_name=payload.driver_name,
        driver_phone=(payload.driver_phone or "").strip() or None,
        unit_type=payload.unit_type,
        scanned_units_count=units,
        status=initial_status,
        expires_at=(now_naive + timedelta(hours=max(1, int(payload.expires_hours or 24)))) if is_client_request else None,
        verified_at=None if is_client_request else now_naive,
        remarks=manifest
    )
    db.add(gate_pass)
    db.commit()
    db.refresh(gate_pass)

    from backend.services.stock_rules import finish_inward_link, finish_outward_link
    for stock, qty in validated_links:
        new_link = GatePassStockLink(
            gate_pass_id=gate_pass.id,
            stock_item_id=stock.id,
            stock_item=stock,
            direction=p_type,
            linked_quantity=qty,
            actual_verified_quantity=None if is_client_request else qty,
            lock_active=True
        )
        db.add(new_link)
        db.flush()
        if is_client_request:
            if p_type == "OUTWARD" and qty > 0:
                stock.total_quantity = max(0, int(stock.total_quantity or 0) - qty)
                stock.reserved_quantity = int(getattr(stock, "reserved_quantity", 0) or 0) + qty
                db.add(StockMovementLog(
                    stock_item_id=stock.id,
                    booking_id=stock.booking_id,
                    warehouse_id=stock.warehouse_id,
                    client_id=stock.client_id,
                    actor_user_id=current_user.id,
                    movement_type="OUTWARD_RESERVED",
                    quantity_delta=-qty,
                    balance_after=int(stock.total_quantity or 0),
                    gate_pass_id=gate_pass.id,
                    remarks=f"Outward Gate Pass GP-2083-{gate_pass.id:04d} queued ({payload.vehicle_plate})."
                ))
        elif p_type == "INWARD":
            # In-charge / admin stamped it on the spot: they counted `qty` in.
            finish_inward_link(db, gate_pass, new_link, current_user.id)
        elif p_type == "OUTWARD":
            finish_outward_link(db, gate_pass, new_link, current_user.id)

    create_client_notification(
        db,
        user_id=c_id,
        event_type="GATE_PASS_UPDATE",
        title=f"Gate Pass {initial_status}: GP-2083-{gate_pass.id:04d}",
        message=f"{p_type} gate pass for vehicle {payload.vehicle_plate} ({units} units) is {initial_status}.",
        related_type="GATE_PASS",
        related_id=gate_pass.id,
    )
    if is_client_request:
        from backend.services.tell import tell_truck_booked
        tell_truck_booked(db, [gate_pass], gate_pass.warehouse.title)
    db.commit()

    return {
        "message": (
            f"Gate pass request GP-2083-{gate_pass.id:04d} submitted for dock verification."
            if is_client_request
            else f"Gate pass {p_type} clearance stamped."
        ),
        "gate_pass_id": gate_pass.id,
        "pass_token": f"GP-2083-{gate_pass.id:04d}",
        "scanned_units": gate_pass.scanned_units_count,
        "status": "PENDING" if is_client_request else "CLEARED",
        "insurance_warning": insurance_warning,
    }


@router.post("/gate-passes/{pass_id}/process")
def process_existing_gate_pass(
    pass_id: int,
    payload: GatePassProcessRequest,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN, UserRole.COMMERCIAL_CLIENT, UserRole.SECURITY_AGENCY])),
    db: Session = Depends(get_db)
):
    """
    Completes, rejects, or cancels an existing GatePass.
    - COMPLETED: optionally links verified stock entries on dock, adjusts quantities without double-counting, and locks entries read-only.
    - REJECTED / CANCELLED: unlocks any linked stock entries so the client can edit or delete them again.
    """
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp:
        raise HTTPException(status_code=404, detail="Gate pass not found.")

    decision = (payload.status or "").upper()
    if decision not in ("COMPLETED", "REJECTED", "CANCELLED"):
        raise HTTPException(status_code=400, detail="status must be COMPLETED, REJECTED, or CANCELLED.")

    if current_user.role == UserRole.COMMERCIAL_CLIENT:
        if gp.client_id != current_user.id:
            raise HTTPException(status_code=403, detail="Unauthorized.")
        if decision != "CANCELLED":
            raise HTTPException(status_code=403, detail="Clients may only cancel pending gate passes.")

    if gp.status in ("COMPLETED", "REJECTED", "CANCELLED", "EXPIRED"):
        raise HTTPException(status_code=400, detail=f"Gate pass is already {gp.status}.")

    links = db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all()

    if decision in ("REJECTED", "CANCELLED"):
        from backend.services.stock_rules import unload_pass
        unload_pass(db, gp)
        from backend.services.handling import pass_closed
        pass_closed(db, gp)
        gp.status = decision
        if payload.remarks:
            gp.remarks = f"{gp.remarks or ''} | {decision}: {payload.remarks}".strip(" |")
        for lk in links:
            lk.lock_active = False
            st = lk.stock_item
            if st and gp.pass_type == "OUTWARD" and int(lk.linked_quantity or 0) > 0:
                restore = min(int(lk.linked_quantity or 0), int(getattr(st, "reserved_quantity", 0) or 0))
                if restore > 0:
                    st.reserved_quantity = max(0, int(st.reserved_quantity or 0) - restore)
                    st.total_quantity = int(st.total_quantity or 0) + restore
                    db.add(StockMovementLog(
                        stock_item_id=st.id,
                        booking_id=st.booking_id,
                        warehouse_id=st.warehouse_id,
                        client_id=st.client_id,
                        actor_user_id=current_user.id,
                        movement_type="OUTWARD_CANCELLED",
                        quantity_delta=restore,
                        balance_after=st.total_quantity,
                        gate_pass_id=gp.id,
                        remarks=f"Gate Pass GP-2083-{gp.id:04d} {decision.lower()}; unlocked and restored {restore} reserved units."
                    ))
        create_client_notification(
            db,
            user_id=gp.client_id,
            event_type="GATE_PASS_UPDATE",
            title=f"Gate Pass {decision}: GP-2083-{gp.id:04d}",
            message=f"Gate pass GP-2083-{gp.id:04d} ({gp.vehicle_plate}) was {decision.lower()}. Linked stock entries are now unlocked.",
            related_type="GATE_PASS",
            related_id=gp.id,
        )
        db.commit()
        return {"message": f"Gate pass GP-2083-{gp.id:04d} marked {decision} and stock unlocked.", "status": gp.status}

    # COMPLETED flow: allow Incharge to link/verify entries at dock cleanly without double-counting
    if payload.verified_links:
        existing_by_stock = {lk.stock_item_id: lk for lk in links}
        for vlk in payload.verified_links:
            stock = db.query(StockItem).filter(StockItem.id == vlk.stock_item_id).first()
            if not stock:
                raise HTTPException(status_code=404, detail=f"Stock entry #{vlk.stock_item_id} not found.")
            other_active = _active_lock_for_stock(db, stock.id)
            if other_active and other_active.id != gp.id:
                raise HTTPException(
                    status_code=409,
                    detail=f"Stock entry {stock.sku_code} is locked by active Gate Pass GP-2083-{other_active.id:04d}."
                )
            if stock.id in existing_by_stock:
                existing_by_stock[stock.id].actual_verified_quantity = vlk.quantity
            else:
                new_lk = GatePassStockLink(
                    gate_pass_id=gp.id,
                    stock_item_id=stock.id,
                    stock_item=stock,
                    direction=gp.pass_type,
                    linked_quantity=int(vlk.quantity or (stock.expected_quantity if gp.pass_type == "INWARD" else stock.total_quantity) or 0),
                    actual_verified_quantity=vlk.quantity,
                    lock_active=True
                )
                db.add(new_lk)
                links.append(new_lk)

    if (gp.pass_type or "").upper() == "OUTWARD":
        from backend.services.stock_rules import ready_to_leave
        why = ready_to_leave(db, gp)
        if why:
            raise HTTPException(status_code=400, detail=why + " Load the goods, then tap Finish loading.")
        from backend.services import handling
        handling.ensure_charge(db, gp)
        why = handling.unpaid_reason(db, gp)
        if why:
            raise HTTPException(status_code=400, detail=why)
    now_naive = datetime.utcnow()
    gp.status = "COMPLETED"
    gp.incharge_id = current_user.id
    gp.verified_at = now_naive

    from backend.services.stock_rules import finish_inward_link, finish_outward_link
    db.flush()
    for lk in links:
        lk.lock_active = True  # Read-only permanently once completed
        if not lk.stock_item:
            continue
        if gp.pass_type == "INWARD":
            finish_inward_link(db, gp, lk, current_user.id)
        elif gp.pass_type == "OUTWARD":
            finish_outward_link(db, gp, lk, current_user.id)
    charge = None
    if gp.pass_type == "INWARD":
        from backend.services import handling
        charge = handling.ensure_charge(db, gp, payload.handling_by, current_user)

    create_client_notification(
        db,
        user_id=gp.client_id,
        event_type="GATE_PASS_UPDATE",
        title=f"Gate Pass Completed: GP-2083-{gp.id:04d}",
        message=f"Gate pass GP-2083-{gp.id:04d} ({gp.vehicle_plate}) completed dock verification.",
        related_type="GATE_PASS",
        related_id=gp.id,
    )
    db.commit()
    from backend.services.stock_rules import stock_now
    return {"message": f"Gate pass GP-2083-{gp.id:04d} marked COMPLETED. {stock_now(db, gp)}".strip()
            + (f" Take Rs. {charge.amount_npr:,.0f} for unloading before the truck leaves." if charge and charge.status == "DUE" else ""),
            "status": gp.status, "handling_due_npr": charge.amount_npr if charge and charge.status == "DUE" else 0}


@router.get("/my-logs")
def get_incharge_own_logs(
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Returns shift activity logs visible to the Warehouse Incharge without requiring SuperAdmin role."""
    q = db.query(WarehouseActivityLog).order_by(WarehouseActivityLog.created_at.desc())
    if current_user.role != UserRole.SUPERADMIN:
        assigned_wh_ids = [
            a.warehouse_id
            for a in db.query(WarehouseInchargeAssignment).filter(
                WarehouseInchargeAssignment.incharge_id == current_user.id,
                WarehouseInchargeAssignment.is_active == True
            ).all()
        ]
        if assigned_wh_ids:
            q = q.filter(
                (WarehouseActivityLog.incharge_id == current_user.id) |
                (WarehouseActivityLog.warehouse_id.in_(assigned_wh_ids))
            )
        else:
            q = q.filter(WarehouseActivityLog.incharge_id == current_user.id)
    logs = q.limit(50).all()
    return [
        {
            "id": l.id,
            "warehouse_id": l.warehouse_id,
            "log_type": l.log_type,
            "summary": l.summary,
            "detailed_notes": l.detailed_notes,
            "admin_reviewed": bool(l.admin_reviewed),
            "admin_feedback": l.admin_feedback,
            "timestamp": l.created_at.strftime("%Y-%m-%d %H:%M") if l.created_at else "",
            "created_at": l.created_at.strftime("%Y-%m-%d %H:%M") if l.created_at else ""
        }
        for l in logs
    ]


@router.get("/stock-queue")
def get_incharge_stock_queue(
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Lists client stock batches across assigned warehouses for Incharge physical dock verification & outward confirmation."""
    q = db.query(StockItem).order_by(StockItem.updated_at.desc())
    if current_user.role != UserRole.SUPERADMIN:
        assigned_wh_ids = [
            a.warehouse_id
            for a in db.query(WarehouseInchargeAssignment).filter(
                WarehouseInchargeAssignment.incharge_id == current_user.id,
                WarehouseInchargeAssignment.is_active == True
            ).all()
        ]
        if assigned_wh_ids:
            q = q.filter(StockItem.warehouse_id.in_(assigned_wh_ids))
        else:
            return []
    items = q.limit(100).all()
    return [
        {
            "id": s.id,
            "sku_code": s.sku_code,
            "item_name": s.item_name,
            "warehouse_id": s.warehouse_id,
            "warehouse_title": s.warehouse.title if s.warehouse else f"Warehouse #{s.warehouse_id}",
            "client_id": s.client_id,
            "unit_type": s.unit_type.value if hasattr(s.unit_type, "value") else str(s.unit_type),
            "total_quantity": int(s.total_quantity or 0),
            "expected_quantity": int(getattr(s, "expected_quantity", 0) or 0),
            "in_storage_quantity": int(s.total_quantity or 0) + int(getattr(s, "reserved_quantity", 0) or 0),
            "reserved_quantity": int(getattr(s, "reserved_quantity", 0) or 0),
            "dispatched_quantity": int(getattr(s, "dispatched_quantity", 0) or 0),
            "verification_status": getattr(s, "verification_status", "PENDING_DOCK_VERIFICATION"),
            "bay_rack_location": s.place, "uses_bays": bool(s.warehouse and s.warehouse.uses_bays),
            "units_count": len(s.units or []),
            "sample_qr_hash": s.units[0].qr_code_hash if s.units else None,
            "sticker_mode": "PER_UNIT",
        }
        for s in items
    ]


class InchargeUnitVerifyRequest(BaseModel):
    status: str = "VERIFIED_IN_STORAGE"
    bay_rack_location: Optional[str] = None
    remarks: Optional[str] = None


@router.post("/units/{qr_hash}/verify")
def incharge_verify_scanned_unit(
    qr_hash: str,
    payload: InchargeUnitVerifyRequest,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Updates an individual box/pallet unit scanned via QR sticker (dock verification, dispatch, or damage check)."""
    raw = (qr_hash or "").strip()
    if "/scan/stock/" in raw:
        raw = raw.split("/scan/stock/")[-1].split("?")[0].strip()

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
        raise HTTPException(status_code=404, detail=f"Box/Pallet QR '{raw}' not found.")

    item = unit.stock_item
    new_status = (payload.status or "VERIFIED_IN_STORAGE").strip().upper()
    if new_status == "DISPATCHED":
        raise HTTPException(status_code=400, detail="Goods leave only on a going-out gate pass: load them on the pass, then the guard lets the truck out.")
    if new_status == "DAMAGED":
        # No shortcut: a damaged box is a problem report; stock changes only when admin approves.
        from backend.routers.stock_flow import ProblemIn, report_problem
        res = report_problem(ProblemIn(code=unit.qr_code_hash, kind="DAMAGED", quantity=1, note=payload.remarks),
                             current_user=current_user, db=db)
        return {"message": res["message"], "qr_hash": unit.qr_code_hash, "unit_status": unit.status,
                "bay_rack_location": unit.place, "problem": res["problem"]}
    if new_status not in ("IN_STORAGE", "VERIFIED_IN_STORAGE"):
        raise HTTPException(status_code=400, detail="Status must be IN_STORAGE or VERIFIED_IN_STORAGE.")

    from backend.services.stock_rules import IN_STORE, check_in
    boxes = db.query(InventoryUnit).filter(InventoryUnit.parent_unit_id == unit.id).all() if unit.is_group else [unit]
    expected_boxes = [b for b in boxes if b.status == "EXPECTED"]
    if item and new_status in IN_STORE and expected_boxes:
        # Scanning a box that was only expected checks it in (+1 free to send out).
        for b in expected_boxes:
            b.status = "IN_STORAGE"
            b.checked_in_at = datetime.utcnow()
        n = sum(int(b.quantity if b.quantity is not None else 1) for b in expected_boxes)
        part = min(n, int(item.expected_quantity or 0))
        item.expected_quantity = int(item.expected_quantity or 0) - part
        item.total_quantity = int(item.total_quantity or 0) + n
        from backend.services.stock_rules import refresh_status
        refresh_status(item)
        db.add(StockMovementLog(
            stock_item_id=item.id, booking_id=item.booking_id, warehouse_id=item.warehouse_id, client_id=item.client_id,
            actor_user_id=current_user.id, movement_type="UNIT_CHECKED_IN", quantity_delta=n,
            balance_after=int(item.total_quantity or 0),
            remarks=f"{unit.serial_or_container_no} scanned in by the in-charge ({n} box{'es' if n > 1 else ''})."))
        db.commit()
        return {"message": f"{n} box{'es' if n > 1 else ''} checked in. {item.item_name}: {item.total_quantity} free to send out.",
                "qr_hash": unit.qr_code_hash, "unit_status": "IN_STORAGE", "bay_rack_location": unit.place,
                "batch_verification_status": item.verification_status, "checked_in": n}

    if unit.is_group:
        raise HTTPException(status_code=400, detail="This is a pallet QR and its boxes are already checked in.")
    unit.status = new_status
    if item:
        from backend.services.layout import check_location
        item.put_in_bay(check_location(db, item, payload.bay_rack_location), unit)

    if item:
        db.add(StockMovementLog(
            stock_item_id=item.id,
            booking_id=item.booking_id,
            warehouse_id=item.warehouse_id,
            client_id=item.client_id,
            actor_user_id=current_user.id,
            movement_type="UNIT_QR_SCANNED",
            quantity_delta=0,
            balance_after=int(item.total_quantity or 0),
            remarks=payload.remarks or f"Incharge scanned {unit.serial_or_container_no} ({unit.qr_code_hash}) -> {new_status}",
        ))
    db.commit()
    return {
        "message": f"Unit {unit.serial_or_container_no} updated to {new_status}.",
        "qr_hash": unit.qr_code_hash,
        "unit_status": unit.status,
        "bay_rack_location": unit.place,
        "batch_verification_status": item.verification_status if item else None,
    }


@router.post("/stock/{stock_item_id}/verify")
def incharge_verify_stock_batch(
    stock_item_id: int,
    payload: InchargeStockVerifyRequest,
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Incharge physically verifies an inward SKU batch, assigns Bay/Rack zone, or clears reserved outward dispatch."""
    s = db.query(StockItem).filter(StockItem.id == stock_item_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Stock item not found.")

    from backend.services.layout import check_location
    s.put_in_bay(check_location(db, s, payload.bay_rack_location))   # other warehouse types have no bays

    if int(s.expected_quantity or 0) > 0 and (payload.verified_quantity is None or payload.verified_quantity >= 0):
        # The in-charge confirms the goods: their count, or (no count typed) the client's declared number.
        from backend.services.stock_rules import check_in
        counted = int(payload.verified_quantity) if payload.verified_quantity is not None else int(s.expected_quantity or 0)
        n = check_in(db, s, counted, int(s.expected_quantity or 0), current_user.id, None,
                     payload.notes or "Counted in by the in-charge (no gate pass scan).")
        db.commit()
        return {"message": f"{n} {s.item_name} checked in. The client can now send them out.",
                "verification_status": s.verification_status, "bay_rack_location": s.place,
                "expected_quantity": int(s.expected_quantity or 0), "total_quantity": int(s.total_quantity or 0)}
    # No shortcuts: a different count is a problem report (admin approves), and goods leave only on a gate pass.
    if payload.verified_quantity is not None and payload.verified_quantity >= 0:
        on_hand = int(s.total_quantity or 0) + int(s.reserved_quantity or 0)
        diff = int(payload.verified_quantity) - on_hand
        if diff:
            from backend.routers.stock_flow import ProblemIn, report_problem
            res = report_problem(ProblemIn(stock_item_id=s.id, kind="EXTRA" if diff > 0 else "MISSING", quantity=abs(diff),
                                           note=payload.notes or f"Counted {payload.verified_quantity}, records say {on_hand}."),
                                 current_user=current_user, db=db)
            return {"message": f"Counted {payload.verified_quantity}, records say {on_hand}. " + res["message"],
                    "verification_status": s.verification_status, "bay_rack_location": s.place, "problem": res["problem"]}
    if (s.verification_status or "") != "VERIFIED_IN_STORAGE" and int(s.total_quantity or 0) + int(s.reserved_quantity or 0) > 0:
        s.verification_status = "VERIFIED_IN_STORAGE"
    mv_type = "INWARD_VERIFIED"
    delta = 0
    msg = f"Checked {s.sku_code} at {s.place}."

    db.add(StockMovementLog(
        stock_item_id=s.id,
        booking_id=s.booking_id,
        warehouse_id=s.warehouse_id,
        client_id=s.client_id,
        actor_user_id=current_user.id,
        movement_type=mv_type,
        quantity_delta=delta,
        balance_after=int(s.total_quantity or 0),
        remarks=payload.notes or msg
    ))
    db.commit()
    return {"message": msg, "verification_status": s.verification_status, "bay_rack_location": s.place}

@router.get("/my-gate-passes")
def get_my_gate_passes(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Returns digital gate passes issued for the authenticated client with linked stock entries & status."""
    sweep_expired_sla_and_gate_passes(db)
    passes = db.query(GatePass).filter(GatePass.client_id == current_user.id).order_by(GatePass.created_at.desc()).limit(50).all()
    from backend.services.handling import charges_for
    charges = charges_for(db, passes)
    results = []
    for g in passes:
        linked = [
            {
                "stock_item_id": lk.stock_item_id,
                "sku_code": lk.stock_item.sku_code if lk.stock_item else f"#{lk.stock_item_id}",
                "item_name": lk.stock_item.item_name if lk.stock_item else "Stock Batch",
                "linked_quantity": lk.linked_quantity,
                "actual_verified_quantity": lk.actual_verified_quantity,
                "lock_active": bool(lk.lock_active),
            }
            for lk in (g.stock_links or [])
        ]
        results.append({
            "id": g.id,
            "pass_token": f"GP-2083-{g.id:04d}",
            "warehouse_id": g.warehouse_id,
            "warehouse_title": g.warehouse.title if getattr(g, 'warehouse', None) else f"Warehouse #{g.warehouse_id}",
            "pass_type": g.pass_type,
            "status": (getattr(g, "status", "PENDING") or "PENDING").upper(),
            "arrived_at": g.arrived_at.strftime("%Y-%m-%d %H:%M") if getattr(g, "arrived_at", None) else None, "loaded": bool(getattr(g, "loaded_at", None)),
            "handling_by": g.handling_by, "handling": charges.get(g.id),
            "batch_group_id": getattr(g, "batch_group_id", None),
            "vehicle_plate": g.vehicle_plate,
            "driver_name": g.driver_name,
            "unit_type": g.unit_type.value if hasattr(g.unit_type, 'value') else str(g.unit_type),
            "scanned_units_count": g.scanned_units_count,
            "remarks": g.remarks,
            "linked_stock_entries": linked,
            "expires_at": g.expires_at.strftime("%Y-%m-%d %H:%M") if getattr(g, "expires_at", None) else None,
            "created_at": g.created_at.strftime("%Y-%m-%d %H:%M") if g.created_at else "",
            "dispatch_order_id": getattr(g, "dispatch_order_id", None),
            # QR the driver shows at the gate (only while the pass is still open)
            "qr_image": make_qr_data_uri(f"GP-2083-{g.id:04d}", box_size=6) if (g.status or "PENDING").upper() == "PENDING" else None,
        })
    return results

@router.get("/gate-passes")
def get_gate_passes(
    current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Gate passes for the in-charge's own warehouses (admin sees all), newest first."""
    sweep_expired_sla_and_gate_passes(db)
    q = db.query(GatePass)
    if current_user.role != UserRole.SUPERADMIN:
        q = q.filter(GatePass.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    passes = q.order_by(GatePass.created_at.desc()).limit(80).all()
    from backend.models import ArrivalDiscrepancy, DispatchOrder
    from backend.services.handling import charges_for
    charges = charges_for(db, passes)
    results = []
    for g in passes:
        wh_title = g.warehouse.title if getattr(g, 'warehouse', None) else f"Warehouse #{g.warehouse_id}"
        linked = [
            {
                "stock_item_id": lk.stock_item_id,
                "sku_code": lk.stock_item.sku_code if lk.stock_item else f"#{lk.stock_item_id}",
                "item_name": lk.stock_item.item_name if lk.stock_item else "Stock Batch",
                "linked_quantity": lk.linked_quantity,
                "actual_verified_quantity": lk.actual_verified_quantity,
            }
            for lk in (g.stock_links or [])
        ]
        driver_phone = getattr(g, "driver_phone", None)
        if getattr(g, "dispatch_order_id", None):
            order = db.query(DispatchOrder).filter(DispatchOrder.id == g.dispatch_order_id).first()
            if order and order.driver:
                driver_phone = order.driver.phone_number
        disc = db.query(ArrivalDiscrepancy).filter(ArrivalDiscrepancy.gate_pass_id == g.id).order_by(ArrivalDiscrepancy.id.desc()).first()
        first = linked[0] if linked else {}
        results.append({
            "id": g.id,
            "pass_token": f"GP-2083-{g.id:04d}",
            "warehouse_id": g.warehouse_id,
            "client_id": g.client_id,
            "client_name": (g.client.company_name or g.client.full_name) if g.client else None,
            "client_phone": g.client.phone_number if g.client else None,
            "driver_phone": driver_phone,
            "invoice_urls": json.loads(g.invoice_urls_json or "[]"),
            "dispatch_order_id": getattr(g, "dispatch_order_id", None),
            "item_name": first.get("item_name") or None,
            "sku_code": first.get("sku_code") or None,
            "linked_quantity": sum(int(x.get("linked_quantity") or 0) for x in linked) or None,
            "expected_quantity": sum(int(x.get("linked_quantity") or 0) for x in linked) or int(g.scanned_units_count or 0),
            "discrepancy": {"id": disc.id, "kind": disc.kind, "status": disc.status, "received_qty": disc.received_qty,
                            "damaged_qty": disc.damaged_qty, "client_note": disc.client_note} if disc else None,
            "warehouse_title": wh_title,
            "pass_type": g.pass_type,
            "status": (getattr(g, "status", "PENDING") or "PENDING").upper(),
            "arrived_at": g.arrived_at.strftime("%Y-%m-%d %H:%M") if getattr(g, "arrived_at", None) else None, "loaded": bool(getattr(g, "loaded_at", None)),
            "handling_by": g.handling_by, "handling": charges.get(g.id),
            "batch_group_id": getattr(g, "batch_group_id", None),
            "vehicle_plate": g.vehicle_plate,
            "driver_name": g.driver_name,
            "unit_type": g.unit_type.value if hasattr(g.unit_type, 'value') else str(g.unit_type),
            "scanned_units_count": g.scanned_units_count,
            "remarks": g.remarks,
            "linked_stock_entries": linked,
            "issued_at": g.created_at.strftime("%Y-%m-%d %H:%M") if g.created_at else "",
            "created_at": g.created_at.strftime("%Y-%m-%d %H:%M") if g.created_at else ""
        })
    return results


# ---------------------------------------------------------------------------------------------
# Check goods in / out box by box (agreed 2026-12-08): goods may leave only after they are checked in.
# ---------------------------------------------------------------------------------------------
def _site_pass(db: Session, user, pass_id: int) -> GatePass:
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp or (user.role != UserRole.SUPERADMIN and gp.warehouse_id not in incharge_site_ids(db, user)):
        raise HTTPException(status_code=404, detail="Gate pass not found at your warehouses.")
    return gp


@router.post("/gate-passes/{pass_id}/arrived")
def incharge_truck_arrived(pass_id: int, current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
                           db: Session = Depends(get_db)):
    """Inbound truck let in. The goods still have to be scanned or counted in before the client can send them out."""
    gp = _site_pass(db, current_user, pass_id)
    if (gp.pass_type or "").upper() != "INWARD":
        raise HTTPException(status_code=400, detail="Only inbound passes are let in this way.")
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"Gate pass is already {str(gp.status).lower()}.")
    if not gp.arrived_at:
        gp.arrived_at = datetime.utcnow()
        gp.remarks = f"{gp.remarks or ''} | Truck let in by {current_user.full_name}".strip(" |")[:1000]
        from backend.services.tell import tell_truck_arrived
        tell_truck_arrived(db, gp)
    db.commit()
    from backend.services.stock_rules import pass_progress
    return {"message": "Truck let in. Now count the goods and approve them.", "progress": pass_progress(db, gp)}


@router.get("/gate-passes/{pass_id}/boxes")
def incharge_pass_boxes(pass_id: int, current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
                        db: Session = Depends(get_db)):
    from backend.services.stock_rules import pass_progress
    return pass_progress(db, _site_pass(db, current_user, pass_id))


class BoxScanIn(BaseModel):
    code: str


@router.post("/gate-passes/{pass_id}/scan-box")
def incharge_scan_box(pass_id: int, payload: BoxScanIn,
                      current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
                      db: Session = Depends(get_db)):
    from backend.services.stock_rules import scan_box_for_pass
    gp = _site_pass(db, current_user, pass_id)
    if (gp.pass_type or "").upper() == "INWARD" and not gp.arrived_at:
        gp.arrived_at = datetime.utcnow()
    res = scan_box_for_pass(db, gp, payload.code, current_user.id, current_user.full_name)
    db.commit()
    return res


@router.get("/stock-to-check")
def incharge_stock_to_check(current_user: User = Depends(require_roles([UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN])),
                            db: Session = Depends(get_db)):
    """Goods the client declared that nobody has checked in yet (including old stock from before the rule)."""
    q = db.query(StockItem).filter(StockItem.expected_quantity > 0)
    if current_user.role != UserRole.SUPERADMIN:
        q = q.filter(StockItem.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    out = []
    for s in q.order_by(StockItem.inward_date.asc()).limit(200).all():
        gp = _active_lock_for_stock(db, s.id)
        owner = db.query(User).filter(User.id == s.client_id).first()
        out.append({
            "id": s.id, "sku_code": s.sku_code, "item_name": s.item_name, "warehouse_id": s.warehouse_id,
            "warehouse_title": s.warehouse.title if s.warehouse else "", "bay_rack_location": s.place,
            "uses_bays": bool(s.warehouse and s.warehouse.uses_bays), "client_name": (owner.company_name or owner.full_name) if owner else "",
            "expected_quantity": int(s.expected_quantity or 0), "in_storage_quantity": int(s.total_quantity or 0) + int(s.reserved_quantity or 0),
            "unit_type": s.unit_type.value if hasattr(s.unit_type, "value") else str(s.unit_type),
            "inward_date": s.inward_date.strftime("%Y-%m-%d") if s.inward_date else None,
            "open_pass": f"GP-2083-{gp.id:04d}" if gp else None, "open_pass_id": gp.id if gp else None,
        })
    return out
