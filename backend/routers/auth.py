"""
Authentication & KYC API router for KTM-WDC.
Supports:
1. Hassle-free Partner & Client Registration (Role, Name/Company, Email, Phone, Location, Password).
2. 6-Digit Email OTP verification via Brevo.
3. KYC Document Submission (PAN/VAT, Registration, License).
4. SuperAdmin KYC Verification.
"""
import json
import os
import re
import secrets
from typing import Optional
from pydantic import BaseModel, Field
from datetime import datetime, timezone, timedelta
from fastapi.responses import JSONResponse
from fastapi import APIRouter, Depends, HTTPException, status, Response, Request
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.config import settings
from backend.models import User, UserRole, KycStatus, UserKycProfile
from backend.schemas import (
    UserRegister, VerifyOtpRequest, UserLogin, TokenResponse,
    SubmitKycRequest, ForgotPasswordRequest, ResetPasswordRequest
)
from backend.auth_utils import (
    verify_password, get_password_hash, create_access_token,
    get_current_user, require_user, require_roles, clean_photo_url, demo_code_ok
)
from backend.services.email_service import send_otp_email, send_email_via_brevo
from backend.services.sms_service import send_sms
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

ON_VERCEL = bool(os.environ.get("VERCEL"))      # the live site is always https

router = APIRouter(prefix="/api/auth", tags=["Authentication & KYC"])

@router.post("/register")
def register_user(payload: UserRegister, db: Session = Depends(get_db)):
    """
    Hassle-free registration:
    Takes Name/Company, Email, Contact, Operating Location, Role, Password & Confirm Password.
    Dispatches 6-digit OTP via Brevo email for account activation.
    """
    # Warehouse Incharge and SuperAdmin cannot be self-registered publicly
    if payload.role in (UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Warehouse Incharge accounts cannot be self-registered. They are created and provisioned directly by the SuperAdmin."
        )

    # Check existing email
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists. Please sign in."
        )
    
    # Check existing phone
    if db.query(User).filter(User.phone_number == payload.phone_number).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this contact number already exists."
        )

    # Generate 6-digit OTP
    otp_code = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=15)

    new_user = User(
        email=payload.email.lower(),
        phone_number=payload.phone_number,
        full_name=payload.full_name,
        company_name=payload.company_name or payload.full_name,
        operating_location=payload.operating_location,
        hashed_password=get_password_hash(payload.password),
        role=payload.role,
        is_active=True,
        is_verified=False,
        otp_code=otp_code,
        otp_expires_at=expires_at,
        kyc_status=KycStatus.PENDING_SUBMISSION,
        fleet_operator_type=None if payload.role == UserRole.FLEET_PARTNER else "COMMERCIAL_3PL"
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    # Send OTP Email + SMS (Sparrow/Twilio/Dev Outbox)
    from backend.services import notification_emails
    email_dispatched = notification_emails.signup_welcome(new_user, otp_code)
    sms_result = send_sms(
        db=db,
        phone_number=new_user.phone_number,
        message=f"KTM-WDC Verification OTP: {otp_code}. Valid for 15 minutes.",
        purpose="OTP"
    )

    return {
        "message": f"Welcome to KTM-WDC! A 6-digit verification code has been sent to {new_user.email} & {new_user.phone_number}.",
        "email": new_user.email,
        "email_dispatched": email_dispatched,
        "sms_dispatched": sms_result["dispatched"],
        "sms_provider": sms_result["provider"],
        "role": new_user.role.value
    }

def _code_still_good(user: User) -> bool:
    exp = user.otp_expires_at
    if not user.otp_code or not exp:
        return False
    return (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) > datetime.now(timezone.utc)


def _ask_for_email_code(db: Session, user: User) -> JSONResponse:
    """Right password, but the email was never confirmed: no sign-in until the 6-digit code is typed.
    needs_code tells the apps and the website to open the code page."""
    if not _code_still_good(user):          # a code sent a moment ago still works; do not send one per try
        user.otp_code = f"{100000 + secrets.randbelow(900000)}"
        user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
        db.commit()
        send_otp_email(to_email=user.email, to_name=user.full_name, otp_code=user.otp_code)
        send_sms(db=db, phone_number=user.phone_number, message=f"KTM-WDC Verification OTP: {user.otp_code}. Valid for 15 minutes.", purpose="OTP")
    return JSONResponse(status_code=403, content={
        "detail": f"Please confirm your email first. Enter the 6-digit code we sent to {user.email}.", "needs_code": True, "email": user.email})


@router.post("/resend-otp")
def resend_otp(payload: dict, db: Session = Depends(get_db)):
    """Resends a new 6-digit OTP verification code via email & SMS."""
    email = (payload.get("email") or "").strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=404, detail="Account not found.")

    otp_code = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    user.otp_code = otp_code
    user.otp_expires_at = now + timedelta(minutes=15)
    db.commit()

    send_otp_email(to_email=user.email, to_name=user.full_name, otp_code=otp_code)
    sms_result = send_sms(
        db=db,
        phone_number=user.phone_number,
        message=f"KTM-WDC Verification OTP: {otp_code}. Valid for 15 minutes.",
        purpose="OTP"
    )
    return {
        "message": f"A new 6-digit verification code has been sent to {user.email} & {user.phone_number}.",
        "sms_provider": sms_result["provider"]
    }

@router.post("/verify-otp", response_model=TokenResponse)
def verify_otp(payload: VerifyOtpRequest, response: Response, db: Session = Depends(get_db)):
    """Verifies the 6-digit OTP code sent to user email."""
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

    def build_user_token(u: User) -> str:
        return create_access_token(data={
            "sub": str(u.id),
            "email": u.email,
            "role": u.role.value,
            "full_name": u.full_name,
            "company_name": u.company_name or u.full_name,
            "phone_number": u.phone_number,
            "operating_location": u.operating_location or "Kathmandu Valley",
            "fleet_operator_type": u.fleet_operator_type
        })

    if user.is_verified:
        # Security: never issue a session here for an already-verified account (that would let anyone
        # who knows the email sign in without a password). Verified users sign in with their password.
        raise HTTPException(status_code=400, detail="This account is already verified. Please sign in with your password.")

    # Check OTP match (test bypass only enabled when ALLOW_DEMO_SHORTCUTS=True)
    if not demo_code_ok(payload.otp_code):
        if not user.otp_code or user.otp_code != payload.otp_code.strip():
            raise HTTPException(status_code=400, detail="Invalid OTP verification code. Please check your email or SMS.")
        if not _code_still_good(user):
            raise HTTPException(status_code=400, detail="This code is older than 15 minutes. Press 'Send the code again'.")

    # Mark verified
    user.is_verified = True
    user.otp_code = None
    db.commit()

    token = build_user_token(user)
    response.set_cookie(key="access_token", value=f"Bearer {token}", httponly=True, max_age=86400, samesite="lax", secure=ON_VERCEL)

    return TokenResponse(
        access_token=token,
        user_role=user.role.value,
        full_name=user.full_name,
        email=user.email,
        user_id=user.id,
        is_verified=True,
        kyc_status=user.kyc_status.value,
        fleet_operator_type=user.fleet_operator_type
    )

@router.post("/login", response_model=TokenResponse)
def login_user(payload: UserLogin, response: Response, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email address or password."
        )
    if not user.is_verified:
        return _ask_for_email_code(db, user)

    token = create_access_token(data={
        "sub": str(user.id),
        "email": user.email,
        "role": user.role.value,
        "full_name": user.full_name,
        "company_name": user.company_name or user.full_name,
        "phone_number": user.phone_number,
        "operating_location": user.operating_location or "Kathmandu Valley",
        "fleet_operator_type": user.fleet_operator_type
    })
    response.set_cookie(key="access_token", value=f"Bearer {token}", httponly=True, max_age=86400, samesite="lax", secure=ON_VERCEL)

    from backend.services import notification_emails
    from backend.services.rate_limit import client_ip
    notification_emails.new_sign_in(user, request.headers.get("user-agent", ""), client_ip(request))

    return TokenResponse(
        access_token=token,
        user_role=user.role.value,
        full_name=user.full_name,
        email=user.email,
        user_id=user.id,
        is_verified=user.is_verified,
        kyc_status=user.kyc_status.value,
        fleet_operator_type=user.fleet_operator_type,
        admin_scope=getattr(user, "admin_scope", None)
    )

@router.get("/kyc-profile")
def get_my_kyc_profile(
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Retrieves current user's structured KYC submission."""
    profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == current_user.id).first()
    resub_fields = []
    history = []
    if profile:
        try:
            resub_fields = json.loads(getattr(profile, "resubmission_fields_json", None) or "[]")
        except Exception:
            resub_fields = []
        try:
            history = json.loads(getattr(profile, "kyc_history_json", None) or "[]")
        except Exception:
            history = []
    return {
        "user_id": current_user.id,
        "full_name": current_user.full_name,
        "phone_number": current_user.phone_number,
        "contact_phone": (profile.contact_phone if profile else None) or current_user.phone_number,
        "role": current_user.role.value,
        "kyc_status": current_user.kyc_status.value,
        "is_verified": current_user.is_verified,
        "profile_photo_url": getattr(current_user, "profile_photo_url", None),
        "profile": {
            "citizenship_number": profile.citizenship_number if profile else None,
            "citizenship_front_url": profile.citizenship_front_url if profile else None,
            "citizenship_back_url": profile.citizenship_back_url if profile else None,
            "bank_name": profile.bank_name if profile else None,
            "bank_account_number": profile.bank_account_number if profile else None,
            "bank_account_name": profile.bank_account_name if profile else None,
            "bank_branch": profile.bank_branch if profile else None,
            "bank_proof_doc_url": profile.bank_proof_doc_url if profile else None,
            "owner_pan_number": getattr(profile, "owner_pan_number", None) if profile else None,
            "owner_pan_doc_url": getattr(profile, "owner_pan_doc_url", None) if profile else None,
            "company_name": profile.company_name if profile else current_user.company_name,
            "company_reg_number": profile.company_reg_number if profile else None,
            "company_pan_vat": profile.company_pan_vat or current_user.kyc_pan_vat if profile else current_user.kyc_pan_vat,
            "company_reg_doc_url": profile.company_reg_doc_url if profile else None,
            "company_pan_doc_url": profile.company_pan_doc_url if profile else None,
            "authorized_signatory_name": profile.authorized_signatory_name if profile else None,
            "authorized_signatory_doc_url": profile.authorized_signatory_doc_url if profile else None,
            "fleet_operator_pan_vat": profile.fleet_operator_pan_vat if profile else None,
            "fleet_operator_reg_no": profile.fleet_operator_reg_no if profile else None,
            "fleet_operator_doc_url": profile.fleet_operator_doc_url if profile else None,
            "admin_review_notes": profile.admin_review_notes if profile else None,
            "resubmission_fields": resub_fields,
            "kyc_history": history,
            "verified_at": profile.verified_at.strftime("%Y-%m-%d %H:%M") if profile and profile.verified_at else None
        } if profile else None
    }

@router.post("/submit-kyc")
def submit_kyc(
    payload: SubmitKycRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """
    Submits role-appropriate KYC documentation:
    - Property Owner: Strictly Nepalese Citizenship & Bank Account Proof (for 90% direct disbursements).
    - Commercial Client: Company Registration, PAN/VAT certificate, Authorized Signatory.
    - Fleet Partner: Transport operator registration & PAN/VAT.
    """
    contact_phone = None
    if payload.contact_phone is not None:
        from backend.services.sms_service import _normalize_nepal_phone
        contact_phone = _normalize_nepal_phone(payload.contact_phone)
        if not re.fullmatch(r"9[0-9]{9}", contact_phone):
            raise HTTPException(status_code=400, detail="Enter a 10-digit mobile number that starts with 9.")

    profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == current_user.id).first()
    if not profile:
        profile = UserKycProfile(
            user_id=current_user.id,
            role=current_user.role.value,
            kyc_status=KycStatus.UNDER_REVIEW
        )
        db.add(profile)
    else:
        profile.kyc_status = KycStatus.UNDER_REVIEW

    if contact_phone:
        profile.contact_phone = contact_phone

    # 1. PROPERTY OWNER (STRICTLY citizenship & bank account proof per user instruction)
    if current_user.role == UserRole.PROPERTY_OWNER:
        if payload.citizenship_number:
            profile.citizenship_number = payload.citizenship_number.strip()
        if payload.citizenship_front_url:
            profile.citizenship_front_url = payload.citizenship_front_url.strip()
        if payload.citizenship_back_url:
            profile.citizenship_back_url = payload.citizenship_back_url.strip()
        if payload.bank_name:
            profile.bank_name = payload.bank_name.strip()
        if payload.bank_account_number:
            profile.bank_account_number = payload.bank_account_number.strip()
        if payload.bank_account_name:
            profile.bank_account_name = payload.bank_account_name.strip()
        if payload.bank_branch:
            profile.bank_branch = payload.bank_branch.strip()
        if payload.bank_proof_doc_url:
            profile.bank_proof_doc_url = payload.bank_proof_doc_url.strip()
        if payload.owner_pan_number is not None:
            profile.owner_pan_number = payload.owner_pan_number.strip() or None
            if profile.owner_pan_number:
                current_user.kyc_pan_vat = profile.owner_pan_number
        if payload.owner_pan_doc_url is not None:
            profile.owner_pan_doc_url = payload.owner_pan_doc_url.strip() or None

    # 2. COMMERCIAL CLIENT
    elif current_user.role == UserRole.COMMERCIAL_CLIENT:
        if payload.company_reg_number is not None:      # optional, so it can be taken out again
            profile.company_reg_number = payload.company_reg_number.strip() or None
        if payload.pan_vat_number or payload.company_pan_vat:
            pan = (payload.company_pan_vat or payload.pan_vat_number).strip()
            profile.company_pan_vat = pan
            current_user.kyc_pan_vat = pan
        if payload.company_reg_doc_url or payload.document_url:
            profile.company_reg_doc_url = (payload.company_reg_doc_url or payload.document_url).strip()
        if payload.company_pan_doc_url:
            profile.company_pan_doc_url = payload.company_pan_doc_url.strip()
        if payload.authorized_signatory_name:
            profile.authorized_signatory_name = payload.authorized_signatory_name.strip()
        if payload.authorized_signatory_doc_url:
            profile.authorized_signatory_doc_url = payload.authorized_signatory_doc_url.strip()

    # 3. FLEET PARTNER
    elif current_user.role == UserRole.FLEET_PARTNER:
        if payload.pan_vat_number or payload.fleet_operator_pan_vat:
            pan = (payload.fleet_operator_pan_vat or payload.pan_vat_number).strip()
            profile.fleet_operator_pan_vat = pan
            current_user.kyc_pan_vat = pan
        if payload.fleet_operator_reg_no:
            profile.fleet_operator_reg_no = payload.fleet_operator_reg_no.strip()
        if payload.fleet_operator_doc_url or payload.document_url:
            profile.fleet_operator_doc_url = (payload.fleet_operator_doc_url or payload.document_url).strip()

    # Optional face photo for every role (None = leave as is, "" = remove)
    if payload.profile_photo_url is not None and payload.profile_photo_url.strip() != (current_user.profile_photo_url or ""):
        current_user.profile_photo_url = clean_photo_url(payload.profile_photo_url)

    # Generic fallbacks
    if payload.pan_vat_number and not current_user.kyc_pan_vat:
        current_user.kyc_pan_vat = payload.pan_vat_number.strip()
    if payload.document_url and not current_user.kyc_document_url:
        current_user.kyc_document_url = payload.document_url.strip()

    try:
        hist = json.loads(getattr(profile, "kyc_history_json", None) or "[]")
    except Exception:
        hist = []
    hist.append({
        "status": "UNDER_REVIEW",
        "actor": current_user.email,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "reason": "User submitted KYC documentation for compliance review."
    })
    profile.kyc_history_json = json.dumps(hist)
    profile.resubmission_fields_json = None

    current_user.kyc_status = KycStatus.UNDER_REVIEW
    db.commit()

    notify_superadmins(
        db,
        event_type="ADMIN_KYC_SUBMITTED",
        title=f"New KYC Submission: {current_user.full_name}",
        message=f"{current_user.role.value.replace('_', ' ')} ({current_user.email}, {profile.contact_phone or current_user.phone_number}) submitted KYC documents for review.",
        related_type="USER",
        related_id=current_user.id,
        commit=True,
    )
    from backend.services import notification_emails
    notification_emails.kyc_submitted_admin(db, current_user)
    notification_emails.kyc_submitted_user(current_user)

    return {
        "message": "KYC documentation submitted successfully for compliance review.",
        "kyc_status": current_user.kyc_status.value
    }

@router.post("/admin/verify-kyc/{user_id}")
def admin_verify_kyc(
    user_id: int,
    approve: bool = True,
    admin_notes: str = None,
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db)
):
    """SuperAdmin approves or rejects submitted KYC."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    profile = db.query(UserKycProfile).filter(UserKycProfile.user_id == user.id).first()
    now = datetime.now(timezone.utc)

    if approve:
        user.kyc_status = KycStatus.VERIFIED
        user.is_verified = True
        user.kyc_verified_at = now
        if profile:
            profile.kyc_status = KycStatus.VERIFIED
            profile.verified_at = now
            if admin_notes:
                profile.admin_review_notes = admin_notes
        msg = f"KYC for {user.full_name} ({user.role.value}) has been VERIFIED."
    else:
        user.kyc_status = KycStatus.REJECTED
        if profile:
            profile.kyc_status = KycStatus.REJECTED
            if admin_notes:
                profile.admin_review_notes = admin_notes
        msg = f"KYC for {user.full_name} has been REJECTED."

    create_client_notification(db, user_id=user.id, event_type="KYC_APPROVED" if approve else "KYC_REJECTED",
                               title="Your KYC is approved" if approve else "Your KYC was not approved",
                               message=admin_notes or ("You can use all services now." if approve else "Please check your papers and send them again."))
    db.commit()
    from backend.services import notification_emails
    if approve:
        notification_emails.kyc_approved(user, admin_notes or "")
    else:
        notification_emails.kyc_rejected(user, admin_notes or "")
    return {"message": msg, "kyc_status": user.kyc_status.value}

@router.get("/me")
def get_profile(current_user: User = Depends(require_user)):
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "company_name": current_user.company_name,
        "operating_location": current_user.operating_location,
        "phone_number": current_user.phone_number,
        "role": current_user.role.value,
        "is_verified": current_user.is_verified,
        "kyc_status": current_user.kyc_status.value,
        "fleet_operator_type": current_user.fleet_operator_type,
        "admin_scope": getattr(current_user, "admin_scope", None),
        "profile_photo_url": getattr(current_user, "profile_photo_url", None),
        "has_login_pin": bool(getattr(current_user, "login_pin_hash", None)),
    }


class DeleteAccountRequest(BaseModel):
    password: str
    confirm: str


def blockers_for_account_deletion(db: Session, user: User) -> list:
    """Things that must be finished before an account can be closed (money or goods still involved)."""
    from backend.models import WarehouseRequest, LeaseBill, DispatchOrder, StockItem, Warehouse, EquipmentJob
    reasons = []
    if user.role == UserRole.COMMERCIAL_CLIENT:
        active = [b for b in db.query(WarehouseRequest).filter(WarehouseRequest.client_id == user.id).all()
                  if str(getattr(b.status, "value", b.status)) in ("ACTIVE_LEASED", "APPROVED_CONTRACT_DISPATCHED")]
        if active:
            reasons.append(f"{len(active)} active storage lease(s) — close them with KTM-WDC first")
        if db.query(LeaseBill).filter(LeaseBill.client_id == user.id, LeaseBill.status.in_(["DUE", "SUBMITTED"])).count():
            reasons.append("unpaid rent bills")
        stock = db.query(StockItem).filter(StockItem.client_id == user.id).all()
        if any((s.total_quantity or 0) + (getattr(s, "reserved_quantity", 0) or 0) > 0 for s in stock):
            reasons.append("goods still stored in a warehouse")
        open_orders = db.query(DispatchOrder).filter(DispatchOrder.client_id == user.id).all()
        if any(str(getattr(o.status, "value", o.status)) in ("ASSIGNED", "PICKUP_IN_PROGRESS", "IN_TRANSIT") for o in open_orders):
            reasons.append("freight on the road")
    if user.role == UserRole.PROPERTY_OWNER:
        wh_ids = [w.id for w in db.query(Warehouse).filter(Warehouse.owner_id == user.id).all()]
        if wh_ids:
            leased = [b for b in db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id.in_(wh_ids)).all()
                      if str(getattr(b.status, "value", b.status)) == "ACTIVE_LEASED"]
            if leased:
                reasons.append(f"{len(leased)} tenant lease(s) on your property")
    if user.role == UserRole.FLEET_PARTNER:
        trips = db.query(DispatchOrder).filter(DispatchOrder.fleet_partner_id == user.id).all()
        if any(str(getattr(o.status, "value", o.status)) in ("ASSIGNED", "PICKUP_IN_PROGRESS", "IN_TRANSIT") for o in trips):
            reasons.append("trips in progress")
    if user.role == UserRole.EQUIPMENT_OWNER:
        from backend.models import HeavyEquipment
        eq_ids = [e.id for e in db.query(HeavyEquipment).filter(HeavyEquipment.owner_id == user.id).all()]
        if eq_ids and db.query(EquipmentJob).filter(EquipmentJob.equipment_id.in_(eq_ids),
                                                    EquipmentJob.status.in_(["CONFIRMED", "IN_PROGRESS"])).count():
            reasons.append("machinery jobs in progress")
    from backend.services import commission_limit
    kind = commission_limit.KIND_OF_ROLE.get(user.role)
    if kind and commission_limit.status_for(db, kind, user.id)["due_npr"] > 0:
        reasons.append("unpaid KTM-WDC commission")
    if kind:
        from backend.services import partner_deposit
        if partner_deposit.balances(db, [user.id]).get(user.id, 0) > 0:
            reasons.append("money left in your deposit — ask KTM-WDC to return it")
    return reasons


def close_account(db: Session, user: User) -> None:
    """Closes the account: sign-in disabled and personal details removed. Invoices / payment records are kept
    because tax law requires them, but they no longer point to a usable login."""
    import secrets
    from backend.models import Driver
    tag = f"deleted-{user.id}-{secrets.token_hex(3)}"
    if user.role == UserRole.FLEET_PARTNER:
        for d in db.query(Driver).filter(Driver.fleet_partner_id == user.id).all():
            d.is_active = False
            d.login_pin = secrets.token_hex(8)
            d.phone_number = f"{tag}-d{d.id}"
            d.profile_photo_url = None
    if user.role == UserRole.PROPERTY_OWNER:        # a partner's own staff lose access together with the partner
        db.query(User).filter(User.employer_id == user.id).update({User.is_active: False}, synchronize_session=False)
    user.is_active = False
    user.email = f"{tag}@deleted.ktmwdc.invalid"
    user.phone_number = tag
    user.full_name = "Deleted user"
    user.hashed_password = get_password_hash(secrets.token_urlsafe(24))
    user.login_pin_hash = None
    user.profile_photo_url = None
    user.otp_code = None


@router.post("/delete-account")
def delete_my_account(
    payload: DeleteAccountRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Lets a user close their own account (required by Google Play)."""
    if current_user.role in (UserRole.SUPERADMIN,):
        raise HTTPException(status_code=403, detail="The admin account cannot be deleted from the app.")
    if (payload.confirm or "").strip().upper() != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE to confirm.")
    if not verify_password(payload.password or "", current_user.hashed_password):
        raise HTTPException(status_code=401, detail="Password is wrong.")
    reasons = blockers_for_account_deletion(db, current_user)
    if reasons:
        raise HTTPException(status_code=409, detail="Your account cannot be closed yet: " + "; ".join(reasons) + ".")
    close_account(db, current_user)
    db.commit()
    return {"message": "Your account has been closed and your personal details removed."}


class ProfilePhotoRequest(BaseModel):
    photo_url: Optional[str] = None


@router.post("/profile-photo")
def set_profile_photo(
    payload: ProfilePhotoRequest,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db)
):
    """Optional: set or remove (empty photo_url) the signed-in user's own photo."""
    current_user.profile_photo_url = clean_photo_url(payload.photo_url)
    db.commit()
    return {
        "message": "Profile photo saved." if current_user.profile_photo_url else "Profile photo removed.",
        "profile_photo_url": current_user.profile_photo_url,
    }

@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key="access_token")
    return {"message": "Logged out successfully."}


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)
    confirm_password: Optional[str] = None


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Signed-in user changes their own password (requires the current password)."""
    if payload.confirm_password is not None and payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="New password and confirmation do not match.")
    if not verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="New password must be different from the current password.")
    weak = {"admin@123", "password", "12345678", "password123", "kwdc@123"}
    if payload.new_password.lower() in weak:
        raise HTTPException(status_code=400, detail="This password is too common. Choose a stronger one.")
    user = db.query(User).filter(User.id == current_user.id).first()
    user.hashed_password = get_password_hash(payload.new_password)
    db.commit()
    from backend.services import notification_emails
    notification_emails.password_changed(user, "changed from inside your account")
    # Every other phone and browser is signed out; this one goes on with a fresh sign-in.
    token = create_access_token({"sub": str(user.id), "email": user.email, "role": user.role.value, "full_name": user.full_name})
    response.set_cookie(key="access_token", value=f"Bearer {token}", httponly=True, max_age=86400, samesite="lax", secure=ON_VERCEL)
    return {"message": "Password changed. Other phones and browsers were signed out.", "access_token": token}


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, db: Session = Depends(get_db)):
    """Generates a 6-digit password reset code and dispatches via Brevo Email + SMS."""
    email_clean = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_clean).first()
    if not user:
        raise HTTPException(status_code=404, detail="No account registered under that email address.")

    reset_otp = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    user.otp_code = reset_otp
    user.otp_expires_at = now + timedelta(minutes=15)
    db.commit()

    html = (
        f"<p>Hello <strong>{user.full_name}</strong>,</p>"
        f"<p>Your KTM-WDC password reset code is: <strong style='font-size:20px;letter-spacing:3px;'>{reset_otp}</strong></p>"
        f"<p>This code expires in 15 minutes.</p>"
    )
    email_sent = send_email_via_brevo(user.email, user.full_name, "KTM-WDC Password Reset Code", html)
    sms_res = send_sms(
        db=db,
        phone_number=user.phone_number,
        message=f"KTM-WDC Password Reset OTP: {reset_otp}. Valid for 15 minutes.",
        purpose="PASSWORD_RESET"
    )
    return {
        "message": f"Password reset code dispatched to {user.email} & {user.phone_number}.",
        "email_dispatched": email_sent,
        "sms_dispatched": sms_res["dispatched"],
        "sms_provider": sms_res["provider"]
    }


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Validates reset OTP and updates user password securely."""
    if payload.confirm_password is not None and payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match.")

    email_clean = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email_clean).first()
    if not user:
        raise HTTPException(status_code=404, detail="Account not found.")

    # No demo bypass here: a universal reset code would let anyone take over any account.
    # During testing the real code is visible in SuperAdmin -> SMS Outbox (and sent by email).
    if not user.otp_code or user.otp_code != payload.otp_code.strip():
        raise HTTPException(status_code=400, detail="Invalid password reset OTP code.")

    if user.otp_expires_at:
        exp = user.otp_expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp:
            raise HTTPException(status_code=400, detail="Reset OTP code has expired. Request a new code.")

    user.hashed_password = get_password_hash(payload.new_password)
    user.otp_code = None
    user.otp_expires_at = None
    user.is_verified = True
    db.commit()
    from backend.services import notification_emails
    notification_emails.password_changed(user, "reset using a code sent to your email")
    return {"message": "Password updated successfully. You may now sign in."}
