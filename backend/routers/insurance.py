"""
Stock & Cargo Insurance Router for KTM-WDC
Connects Commercial Clients with Licensed Nepalese Insurance Underwriters:
- Shikhar Insurance Company Ltd.
- Siddhartha Premier Insurance Ltd.
- Himalayan Everest Insurance Ltd.
- Nepal Insurance Company Ltd.
- Neco Insurance Ltd.

Supports:
1. Client stock declaration & valuation submission
2. Standard coverage (Fire, Flood/Monsoon, Earthquake, Burglary, In-Transit)
3. Admin underwriter quotation, binding & digital Cover Note issuance
4. IRD 13% VAT calculation on insurance premiums
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import datetime, timezone, timedelta
from typing import List, Optional
import random

from backend.database import get_db
from backend.models import (
    StockInsurancePolicy, Warehouse, WarehouseRequest, User, UserRole, InsuranceClaim
)
from backend.schemas import (
    InsuranceRequestCreate, InsuranceProcessRequest,
    InsurancePayPremiumRequest, InsuranceClaimCreate, InsuranceClaimProcessRequest
)
from backend.auth_utils import require_user, require_roles
from backend.services import insurance_agency
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(prefix="/api/insurance", tags=["Cargo & Stock Insurance"])

@router.post("/request")
def request_stock_insurance(
    payload: InsuranceRequestCreate,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Commercial Client declares inventory valuation and requests insurance coverage."""
    warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse facility not found.")

    # Preliminary estimated premium calculation (standard 0.25% annual tariff)
    base_rate = 0.0025 # 0.25%
    est_premium = round(payload.declared_valuation_npr * base_rate, 2)
    vat_amt = round(est_premium * 0.13, 2)
    total_payable = round(est_premium + vat_amt, 2)

    agency = insurance_agency.pick(db, payload.agency_id)
    draft_policy_no = f"KWDC-INS-REQ-{datetime.now(timezone.utc).year}-{random.randint(1000, 9999)}"

    policy = StockInsurancePolicy(
        client_id=current_user.id,
        warehouse_id=warehouse.id,
        booking_id=payload.booking_id,
        policy_number=draft_policy_no,
        commodity_type=payload.commodity_type.strip(),
        declared_valuation_npr=payload.declared_valuation_npr,
        covered_quantity=payload.covered_quantity,
        coverage_scope=payload.coverage_scope or "Fire, Lightning, Earthquake, Monsoon Flood, Burglary",
        stock_manifest_summary=payload.stock_manifest_summary.strip(),
        invoice_document_ref=(payload.invoice_document_ref or "").strip() or None,
        packing_list_doc_url=(payload.packing_list_doc_url or "").strip() or None,
        underwriter_name="Shikhar Insurance Co. Ltd.",
        premium_rate_percent=0.25,
        premium_amount_npr=est_premium,
        vat_13_percent=vat_amt,
        total_payable_npr=total_payable,
        status="UNDER_REVIEW",
        admin_notes="Pending underwriter risk assessment and Cover Note execution."
    )
    if agency:
        insurance_agency.hand_over(policy, agency)
        policy.admin_notes = None
    db.add(policy)
    db.flush()
    notify_superadmins(db, "INSURANCE_REQUEST", f"Insurance request: {policy.policy_number}",
                       f"{current_user.company_name or current_user.full_name}, {warehouse.title}, goods worth Rs. {policy.declared_valuation_npr:,.0f}."
                       + (f" Sent to {agency.name}." if agency else " Please handle it: no insurance agency is listed."), "INSURANCE", policy.id)
    db.commit()
    db.refresh(policy)

    create_client_notification(
        db,
        user_id=current_user.id,
        event_type="INSURANCE_SUBMITTED",
        title=f"Stock Insurance Submitted: {policy.policy_number}",
        message=(f"Your request for {warehouse.title} was sent to {agency.name}. They send you the price." if agency else
                 f"Stock insurance application for {warehouse.title} ({policy.commodity_type}) is under underwriting review."),
        related_type="INSURANCE",
        related_id=policy.id,
        commit=True,
    )
    from backend.services import notification_emails
    notification_emails.insurance_requested_admin(db, policy, current_user, warehouse)
    if agency:
        insurance_agency.email_agency(policy, "NEW")

    return {
        "message": f"Your request was sent to {agency.name}. We tell you when the price is here." if agency else
                   "Your insurance request was sent. KTM-WDC arranges it with the insurance company.",
        "agency": agency.name if agency else None,
        "policy_id": policy.id,
        "policy_number": policy.policy_number,
        "declared_valuation_npr": policy.declared_valuation_npr,
        "estimated_annual_premium_npr": policy.premium_amount_npr,
        "estimated_vat_npr": policy.vat_13_percent,
        "total_estimated_payable_npr": policy.total_payable_npr,
        "status": policy.status
    }

@router.get("/cover-status")
def get_insurance_cover_status(
    warehouse_id: int,
    extra_quantity: int = 0,
    extra_value_npr: float = 0.0,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])),
    db: Session = Depends(get_db)
):
    """Is the client's stock in this warehouse insured? Used before an inbound to show the
    'insurance needed' or 'extra stock not covered' message."""
    from backend.services.insurance_cover import cover_status
    return cover_status(db, current_user.id, warehouse_id, extra_quantity, extra_value_npr)


@router.get("/prefill")
def prefill_insurance_request(
    warehouse_id: int,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])),
    db: Session = Depends(get_db)
):
    """The insurance form filled in from the client's own stock: goods registered for this warehouse and goods stored in it."""
    from backend.models import StockItem
    from backend.routers.stock_flow import registered_items, registered_totals, suggested_cover
    from backend.services.insurance_cover import cover_status
    coming = {s.id: int(s.expected_quantity or 0) for s in registered_items(db, current_user.id, warehouse_id)}
    goods = []
    for s in db.query(StockItem).filter(StockItem.client_id == current_user.id, StockItem.warehouse_id == warehouse_id).order_by(StockItem.id):
        n = int(s.total_quantity or 0) + int(s.reserved_quantity or 0) + coming.get(s.id, 0)
        if n > 0:
            goods.append((s, n))
    reg = registered_totals(db, current_user.id, warehouse_id)
    cover = cover_status(db, current_user.id, warehouse_id, reg["registered_quantity"], reg["registered_value_npr"])
    ask = suggested_cover(cover, reg["registered_quantity"], reg["registered_value_npr"])
    kinds = list(dict.fromkeys(s.category for s, _ in goods if s.category and s.category != "General Merchandise"))
    names = list(dict.fromkeys(s.item_name for s, _ in goods))
    papers = [s.packing_list_doc_url for s, _ in goods if s.packing_list_doc_url]
    return {
        "has_goods": bool(goods),
        "needed": ask["needed"],
        "commodity_type": ", ".join(kinds or names)[:150],
        "value_npr": ask["value_npr"],
        "quantity": ask["quantity"],
        "summary": ", ".join(f"{n} {s.item_name}" for s, n in goods)[:500],
        "packing_list_doc_url": papers[-1] if papers else None,
        "covered_value_npr": cover["covered_value_npr"],
    }


@router.get("/my-policies")
def get_my_insurance_policies(
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Retrieves all insurance policies and active cover notes for the logged-in client."""
    policies = db.query(StockInsurancePolicy).filter(
        StockInsurancePolicy.client_id == current_user.id
    ).order_by(StockInsurancePolicy.created_at.desc()).all()

    results = []
    for p in policies:
        results.append({
            "id": p.id,
            "policy_number": p.policy_number or f"PENDING-REV-{p.id}",
            "warehouse_id": p.warehouse_id,
            "warehouse_title": p.warehouse.title if p.warehouse else f"Warehouse #{p.warehouse_id}",
            "commodity_type": p.commodity_type,
            "declared_valuation_npr": p.declared_valuation_npr,
            "covered_quantity": getattr(p, "covered_quantity", None),
            "coverage_scope": p.coverage_scope,
            "stock_manifest_summary": p.stock_manifest_summary,
            "invoice_document_ref": p.invoice_document_ref,
            "packing_list_doc_url": p.packing_list_doc_url,
            "underwriter_name": p.underwriter_name,
            "premium_amount_npr": p.premium_amount_npr,
            "vat_13_percent": p.vat_13_percent,
            "total_payable_npr": p.total_payable_npr,
            "status": p.status,
            "payment_status": getattr(p, "payment_status", None) or "UNPAID",
            "payment_ref": getattr(p, "payment_ref", None),
            "coverage_start_date": p.coverage_start_date.strftime("%Y-%m-%d") if p.coverage_start_date else None,
            "coverage_end_date": p.coverage_end_date.strftime("%Y-%m-%d") if p.coverage_end_date else None,
            "certificate_qr_payload": p.certificate_qr_payload,
            **insurance_agency.for_everyone(p),
            "created_at": p.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results

@router.get("/admin/requests")
def get_admin_insurance_requests(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """SuperAdmin review queue of all client inventory insurance requests."""
    policies = db.query(StockInsurancePolicy).order_by(StockInsurancePolicy.created_at.desc()).all()
    results = []
    for p in policies:
        results.append({
            "id": p.id,
            "client_name": p.client.full_name if p.client else "Client",
            "client_email": p.client.email if p.client else "-",
            "client_phone": p.client.phone_number if p.client else "-",
            "warehouse_title": p.warehouse.title if p.warehouse else f"Warehouse #{p.warehouse_id}",
            "policy_number": p.policy_number,
            "commodity_type": p.commodity_type,
            "declared_valuation_npr": p.declared_valuation_npr,
            "coverage_scope": p.coverage_scope,
            "stock_manifest_summary": p.stock_manifest_summary,
            "invoice_document_ref": p.invoice_document_ref,
            "packing_list_doc_url": p.packing_list_doc_url,
            "underwriter_name": p.underwriter_name,
            "premium_rate_percent": p.premium_rate_percent,
            "premium_amount_npr": p.premium_amount_npr,
            "vat_13_percent": p.vat_13_percent,
            "total_payable_npr": p.total_payable_npr,
            "status": p.status,
            "payment_status": getattr(p, "payment_status", None) or "UNPAID",
            "payment_ref": getattr(p, "payment_ref", None),
            "coverage_start_date": p.coverage_start_date.strftime("%Y-%m-%d") if p.coverage_start_date else None,
            "coverage_end_date": p.coverage_end_date.strftime("%Y-%m-%d") if p.coverage_end_date else None,
            "admin_notes": p.admin_notes,
            "agency_email": p.agency.email if p.agency else None,
            "agency_phone": p.agency.phone if p.agency else None,
            "agency_link": insurance_agency.link(p) if p.status in ("UNDER_REVIEW", "QUOTED") else None,
            "whatsapp": insurance_agency.whatsapp_to_client(p) if p.status in insurance_agency.ACTIVE else None,
            **insurance_agency.for_everyone(p),
            "created_at": p.created_at.strftime("%Y-%m-%d %H:%M")
        })
    return results

@router.post("/admin/{policy_id}/process")
def process_insurance_policy(
    policy_id: int,
    payload: InsuranceProcessRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """SuperAdmin binds policy with underwriter, issues Cover Note, and activates insurance."""
    policy = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id).first()
    if not policy:
        raise HTTPException(status_code=404, detail="Insurance policy request not found.")

    if payload.status.upper() == "REJECTED":
        policy.status = "REJECTED"
        policy.admin_notes = payload.admin_notes or "Underwriting declined based on commodity risk."
        create_client_notification(
            db,
            user_id=policy.client_id,
            event_type="REQUEST_REJECTED",
            title=f"Insurance Declined: {policy.policy_number}",
            message=policy.admin_notes,
            related_type="INSURANCE",
            related_id=policy.id,
        )
        db.commit()
        return {"message": "Insurance request declined.", "status": "REJECTED"}

    # Calculate bound premium
    rate_factor = payload.premium_rate_percent / 100.0
    premium = round(policy.declared_valuation_npr * rate_factor, 2)
    vat = round(premium * 0.13, 2)
    total = round(premium + vat, 2)

    now = datetime.now(timezone.utc)
    start_date = now
    end_date = now + timedelta(days=payload.duration_months * 30)

    policy_no = payload.policy_number or f"KWDC-INS-{payload.underwriter_name[:3].upper()}-{now.year}-{policy.id:04d}"

    # Build QR payload for verification
    qr_str = (
        f"KTM-WDC-INSURANCE|POLICY:{policy_no}|UNDERWRITER:{payload.underwriter_name}|"
        f"CLIENT_ID:{policy.client_id}|VALUATION_NPR:{policy.declared_valuation_npr}|"
        f"PREMIUM_NPR:{total}|VALID_UNTIL:{end_date.strftime('%Y-%m-%d')}"
    )

    policy.underwriter_name = payload.underwriter_name
    policy.policy_number = policy_no
    policy.premium_rate_percent = payload.premium_rate_percent
    policy.premium_amount_npr = premium
    policy.vat_13_percent = vat
    policy.total_payable_npr = total
    policy.status = "ACTIVE_INSURED"
    policy.coverage_start_date = start_date
    policy.coverage_end_date = end_date
    policy.admin_notes = payload.admin_notes or f"Cover Note executed under master commercial agreement with {payload.underwriter_name}."
    policy.certificate_qr_payload = qr_str

    create_client_notification(
        db,
        user_id=policy.client_id,
        event_type="REQUEST_APPROVED",
        title=f"Insurance Active: {policy_no}",
        message=f"Stock insurance policy {policy_no} bound with {payload.underwriter_name}. Valid until {end_date.strftime('%Y-%m-%d')}.",
        related_type="INSURANCE",
        related_id=policy.id,
    )

    db.commit()
    db.refresh(policy)
    from backend.services import notification_emails
    ins_client = db.query(User).filter(User.id == policy.client_id).first()
    ins_wh = db.query(Warehouse).filter(Warehouse.id == policy.warehouse_id).first()
    if ins_client:
        notification_emails.insurance_issued_client(policy, ins_client, ins_wh)

    return {
        "message": f"Insurance Cover Note issued! Policy {policy_no} is now ACTIVE.",
        "policy_number": policy.policy_number,
        "underwriter": policy.underwriter_name,
        "underwriter_name": policy.underwriter_name,
        "total_payable_npr": policy.total_payable_npr,
        "status": policy.status,
        "valid_until": policy.coverage_end_date.strftime("%Y-%m-%d")
    }


@router.post("/{policy_id}/pay-premium")
def pay_insurance_premium(
    policy_id: int,
    payload: InsurancePayPremiumRequest,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Records client insurance premium payment proof / transaction reference."""
    policy = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id).first()
    if not policy:
        raise HTTPException(status_code=404, detail="Insurance policy not found.")
    if current_user.role == UserRole.COMMERCIAL_CLIENT and policy.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="Unauthorized to update another client's policy.")

    why = insurance_agency.why_no_payment(policy)
    if why and (policy.payment_status or "").upper() != "PAYMENT_SUBMITTED":      # the reference may still be corrected
        raise HTTPException(status_code=400, detail=why)
    policy.payment_status = "PAYMENT_SUBMITTED"
    policy.payment_ref = f"{payload.payment_method.upper()}:{payload.payment_ref.strip()}"
    notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title=f"Insurance premium to verify: {policy.policy_number}",
                       message=f"Rs. {float(policy.total_payable_npr or 0):,.2f} — ref {policy.payment_ref}.",
                       related_type="INSURANCE", related_id=policy.id)
    db.commit()
    from backend.services import notification_emails
    prem_client = db.query(User).filter(User.id == policy.client_id).first()
    if prem_client:
        notification_emails.insurance_premium_paid(db, policy, prem_client)
    return {
        "message": f"Premium payment reference {policy.payment_ref} submitted. KTM-WDC will verify it and confirm by email.",
        "policy_id": policy.id,
        "payment_status": policy.payment_status,
        "payment_ref": policy.payment_ref,
    }


@router.post("/{policy_id}/claim")
def submit_insurance_claim(
    policy_id: int,
    payload: InsuranceClaimCreate,
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """Files a damage or loss insurance claim against an active bound policy."""
    policy = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id).first()
    if not policy:
        raise HTTPException(status_code=404, detail="Insurance policy not found.")
    if current_user.role == UserRole.COMMERCIAL_CLIENT and policy.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="Unauthorized to claim under another client's policy.")
    if insurance_agency.why_no_claim(policy):
        raise HTTPException(status_code=400, detail=insurance_agency.why_no_claim(policy))
    if payload.claim_amount_npr > float(policy.declared_valuation_npr or 0):
        raise HTTPException(status_code=400, detail="Claim amount exceeds declared policy valuation.")

    claim_no = f"CLM-{datetime.now(timezone.utc).year}-{random.randint(10000, 99999)}"
    claim = InsuranceClaim(
        policy_id=policy.id,
        client_id=policy.client_id,
        warehouse_id=policy.warehouse_id,
        claim_number=claim_no,
        incident_type=payload.incident_type.upper(),
        incident_date=payload.incident_date.strip(),
        claim_amount_npr=float(payload.claim_amount_npr),
        description=payload.description.strip(),
        evidence_photo_url=payload.evidence_photo_url,
        status="SUBMITTED",
    )
    db.add(claim)
    db.flush()
    notify_superadmins(db, "ADMIN_INSURANCE_CLAIM", f"New insurance claim: {claim.claim_number}",
                       f"{current_user.company_name or current_user.full_name} claims Rs. {claim.claim_amount_npr:,.0f} ({claim.incident_type.replace('_', ' ').lower()}).",
                       "INSURANCE", claim.id)
    db.commit()
    db.refresh(claim)
    return {
        "message": f"Insurance claim {claim.claim_number} submitted for surveyor inspection.",
        "claim_id": claim.id,
        "claim_number": claim.claim_number,
        "status": claim.status,
    }


@router.get("/my-claims")
def get_my_insurance_claims(
    current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    claims = db.query(InsuranceClaim).filter(
        InsuranceClaim.client_id == current_user.id
    ).order_by(InsuranceClaim.created_at.desc()).all()
    return [
        {
            "id": c.id,
            "claim_number": c.claim_number,
            "policy_id": c.policy_id,
            "policy_number": c.policy.policy_number if c.policy else f"POL-{c.policy_id}",
            "warehouse_title": c.warehouse.title if c.warehouse else f"Warehouse #{c.warehouse_id}",
            "incident_type": c.incident_type,
            "incident_date": c.incident_date,
            "claim_amount_npr": c.claim_amount_npr,
            "approved_payout_npr": c.approved_payout_npr,
            "status": c.status,
            "description": c.description,
            "admin_notes": c.admin_notes,
            "created_at": c.created_at.strftime("%Y-%m-%d %H:%M") if c.created_at else "",
        }
        for c in claims
    ]


@router.get("/admin/claims")
def get_admin_insurance_claims(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    claims = db.query(InsuranceClaim).order_by(InsuranceClaim.created_at.desc()).all()
    return [
        {
            "id": c.id,
            "claim_number": c.claim_number,
            "policy_id": c.policy_id,
            "policy_number": c.policy.policy_number if c.policy else f"POL-{c.policy_id}",
            "client_name": c.client.full_name if c.client else "Client",
            "warehouse_title": c.warehouse.title if c.warehouse else f"Warehouse #{c.warehouse_id}",
            "incident_type": c.incident_type,
            "incident_date": c.incident_date,
            "claim_amount_npr": c.claim_amount_npr,
            "approved_payout_npr": c.approved_payout_npr,
            "status": c.status,
            "description": c.description,
            "evidence_photo_url": c.evidence_photo_url,
            "admin_notes": c.admin_notes,
            "created_at": c.created_at.strftime("%Y-%m-%d %H:%M") if c.created_at else "",
        }
        for c in claims
    ]


@router.post("/admin/claims/{claim_id}/process")
def process_insurance_claim(
    claim_id: int,
    payload: InsuranceClaimProcessRequest,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    claim = db.query(InsuranceClaim).filter(InsuranceClaim.id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail="Insurance claim not found.")

    decision = payload.status.upper()
    if decision not in ("SURVEYING", "APPROVED", "REJECTED", "SETTLED"):
        raise HTTPException(status_code=400, detail="Invalid claim status.")

    claim.status = decision
    if payload.approved_payout_npr > 0 or decision == "REJECTED":
        claim.approved_payout_npr = 0.0 if decision == "REJECTED" else float(payload.approved_payout_npr)
    claim.admin_notes = payload.admin_notes
    claim.processed_at = datetime.now(timezone.utc)
    head = {"SURVEYING": "is being checked", "APPROVED": "is approved", "REJECTED": "was refused", "SETTLED": "is paid"}[decision]
    money = f"Amount: Rs. {claim.approved_payout_npr:,.0f}. " if decision in ("APPROVED", "SETTLED") and claim.approved_payout_npr else ""
    create_client_notification(db, claim.client_id, "INSURANCE_CLAIM", f"Your claim {claim.claim_number} {head}",
                               f"{money}{payload.admin_notes or ''}".strip() or "Open the app to see it.", "INSURANCE", claim.id)
    db.commit()
    return {
        "message": f"Claim {claim.claim_number} updated to {decision}.",
        "status": claim.status,
        "approved_payout_npr": claim.approved_payout_npr,
    }
