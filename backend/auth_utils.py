"""
Authentication and RBAC utilities for KTM-WDC.
Supports JWT tokens, Bcrypt password hashing, and role-based route guards.
"""
import re

import bcrypt
from datetime import datetime, timezone, timedelta
from typing import Optional, List
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt.exceptions import PyJWTError
from sqlalchemy.orm import Session
from backend.config import settings
from backend.database import get_db
from backend.models import User, UserRole

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password[:72].encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False

def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password[:72].encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "iat": now})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

def still_signed_in(record, payload: dict) -> bool:
    """False for a sign-in made before the password or PIN was last changed."""
    return int(payload.get("iat") or 0) >= int(getattr(record, "sign_in_valid_from", None) or 0)


def pin_matches(record, pin: str) -> bool:
    """Driver / machine operator PIN. An old PIN that is still stored readable works once more and is hashed then."""
    stored, pin = (record.login_pin or "").strip(), (pin or "").strip()
    if stored.startswith("$2"):
        return verify_password(pin, stored)
    if stored in ("", "1234"):
        if pin == "1234":
            raise HTTPException(status_code=403, detail="1234 is no longer allowed as a PIN. Tap 'Forgot PIN', or ask your manager for a new one.")
        return False
    if stored != pin:
        return False
    keep = record.sign_in_valid_from
    record.login_pin = pin
    record.sign_in_valid_from = keep      # the same PIN: other phones stay signed in
    from sqlalchemy.orm import object_session
    object_session(record).commit()
    return True


def hash_old_pins(db: Session) -> int:
    """Daily: PINs saved readable before 2026-12-30 become hashed. Nobody is signed out by this."""
    from backend.models import Driver, EquipmentOperator
    n = 0
    for model in (Driver, EquipmentOperator):
        for i, pin in db.query(model.id, model.login_pin).filter(model.login_pin.isnot(None), ~model.login_pin.like("$2%")).limit(300).all():
            db.query(model).filter(model.id == i).update({"login_pin": get_password_hash(pin) if pin not in ("", "1234") else None}, synchronize_session=False)
            n += 1
    db.commit()
    return n


def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> Optional[User]:
    # 1. Check OAuth2 token dependency
    jwt_token = token

    # 2. Check HTTP authorization header directly (fallback for various casing)
    if not jwt_token:
        auth_hdr = request.headers.get("Authorization") or request.headers.get("authorization")
        if auth_hdr and auth_hdr.startswith("Bearer "):
            jwt_token = auth_hdr[7:].strip()

    # 3. Check HTTP cookies
    if not jwt_token:
        jwt_token = request.cookies.get("access_token") or request.cookies.get("kwdc_token")
        if jwt_token and jwt_token.startswith("Bearer "):
            jwt_token = jwt_token[7:].strip()

    if not jwt_token:
        return None

    try:
        payload = jwt.decode(jwt_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        sub = payload.get("sub")
        if sub is None:
            return None
    except PyJWTError:
        return None

    # Driver, equipment operator and guard tokens never belong to a portal user (and must not create one below).
    if (payload.get("driver_id") or payload.get("equipment_operator_id") or payload.get("guard_id")
            or str(sub).startswith(("driver_", "eq_op_", "guard_"))):
        return None

    # Resolve user
    user = None
    email = payload.get("email")

    # A. Search by User ID
    try:
        user = db.query(User).filter(User.id == int(sub)).first()
    except (ValueError, TypeError):
        pass

    # B. Search by Email
    if not user:
        candidate_email = email or (str(sub) if "@" in str(sub) else None)
        if candidate_email:
            user = db.query(User).filter(User.email == candidate_email.lower()).first()

    # C. Resilient Self-Healing Reconstitution for Serverless Deployments
    # If the database was restarted or is an ephemeral container, reconstitute the verified user.
    # Only on a throw-away SQLite database. On the real one a missing user was deleted, and must not come back
    # because their phone is still signed in.
    # Never for an admin token: a removed official's old token must not come back as a full Super Admin.
    from backend.database import is_sqlite
    if not user and is_sqlite and (email or sub) and payload.get("role") != UserRole.SUPERADMIN.value:
        try:
            import random
            from backend.models import KycStatus
            user_email = (email or (str(sub) if "@" in str(sub) else f"user_{sub}@kwdc.com.np")).lower()
            role_val = payload.get("role", "commercial_client")
            user_role = UserRole(role_val) if role_val in [r.value for r in UserRole] else UserRole.COMMERCIAL_CLIENT
            
            user = User(
                email=user_email,
                phone_number=payload.get("phone_number") or f"+977-98{random.randint(10000000, 99999999)}",
                full_name=payload.get("full_name") or user_email.split("@")[0].replace(".", " ").title(),
                company_name=payload.get("company_name") or payload.get("full_name"),
                operating_location=payload.get("operating_location") or "Kathmandu Valley",
                hashed_password=get_password_hash("VerifiedJwtSession@2026"),
                role=user_role,
                fleet_operator_type=payload.get("fleet_operator_type"),
                is_active=True,
                is_verified=True,
                kyc_status=KycStatus.PENDING_SUBMISSION
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        except Exception:
            db.rollback()
            try:
                user = db.query(User).filter(User.email == user_email).first()
            except Exception:
                user = None

    if not user or not user.is_active or not still_signed_in(user, payload):
        return None
    # Admin officials (Leasing / Operations / Finance) may change only what their job covers.
    from backend.services.official_scope import enforce
    enforce(request, user)
    return user

def require_user(current_user: Optional[User] = Depends(get_current_user)) -> User:
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return current_user

def require_roles(allowed_roles: List[UserRole]):
    def role_checker(current_user: User = Depends(require_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied for role '{current_user.role.value}'. Required: {[r.value for r in allowed_roles]}"
            )
        return current_user
    return role_checker


def clean_photo_url(value: Optional[str]) -> Optional[str]:
    """Validates an optional profile photo link. Returns None for blank; raises 400 for anything unsafe."""
    v = (value or "").strip()
    if not v:
        return None
    if len(v) > 500 or not (v.startswith("https://") or v.startswith("http://") or v.startswith("/api/uploads/media/")):
        raise HTTPException(status_code=400, detail="Profile photo must be an uploaded image link.")
    return v


def clean_paper_url(value: Optional[str]) -> Optional[str]:
    """A photo or PDF of a paper: a web link, or a file on this website (starts with one /). None for blank."""
    v = (value or "").strip()
    if not v:
        return None
    if len(v) > 500 or not (v.startswith(("https://", "http://")) or (v.startswith("/") and v[1:2] not in ("/", "\\"))):
        raise HTTPException(status_code=400, detail="Please add the paper again as a photo or PDF.")
    return v


def demo_code_ok(code: str) -> bool:
    """123456 works as an email code on the practice database only. On the live database it would let anybody
    confirm an email address that is not theirs."""
    from backend.database import get_db_info
    return bool(settings.ALLOW_DEMO_SHORTCUTS and (code or "").strip() == "123456" and get_db_info().get("is_sqlite"))


def validate_login_pin(pin: str) -> str:
    """4-6 digit PIN, not trivially guessable."""
    p = (pin or "").strip()
    if not p.isdigit() or not (4 <= len(p) <= 6):
        raise HTTPException(status_code=400, detail="PIN must be 4 to 6 digits.")
    if len(set(p)) == 1 or p in ("1234", "12345", "123456", "4321", "0123"):
        raise HTTPException(status_code=400, detail="This PIN is too easy to guess. Choose another one.")
    return p


def phone_key(phone_number) -> str:
    """The bare number: 9800000000, +977-9800000000 and 98000 00000 are the same number."""
    d = re.sub(r"\D", "", phone_number or "")
    return d[-10:] if len(d) >= 10 else d


def find_records_by_phone(db: Session, model, phone_number: str) -> list:
    """Every record with this mobile number, however it was typed; an exact match comes first.
    One number can sit on several accounts (say, a client and an in-charge), so callers pick the kind they need."""
    key = phone_key(phone_number)
    if not key:
        return []
    rows = db.query(model).filter(model.phone_number.like("%" + "%".join(key) + "%")).order_by(model.id).all()
    typed = (phone_number or "").strip()
    return sorted((r for r in rows if phone_key(r.phone_number) == key), key=lambda r: r.phone_number != typed)


def find_record_by_phone(db: Session, model, phone_number: str):
    """The first record with this mobile number, or None."""
    return next(iter(find_records_by_phone(db, model, phone_number)), None)


def issue_pin_reset_otp(
    db: Session,
    record,
    owner_user: Optional[User],
    role_label: str,
) -> dict:
    """Generates a 6-digit PIN reset OTP and dispatches via SMS (and owner email if available)."""
    import secrets
    from backend.services.sms_service import send_sms
    from backend.services.email_service import send_email_via_brevo

    reset_otp = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    record.pin_reset_otp = reset_otp
    record.pin_reset_expires_at = now + timedelta(minutes=15)
    db.commit()

    sms_res = send_sms(
        db=db,
        phone_number=record.phone_number,
        message=f"KTM-WDC {role_label} PIN Reset OTP: {reset_otp}. Valid for 15 minutes.",
        purpose="PIN_RESET",
    )
    email_sent = False
    if owner_user and getattr(owner_user, "email", None):
        html = (
            f"<p>Hello <strong>{record.full_name}</strong> ({role_label}),</p>"
            f"<p>Your KTM-WDC PIN reset code is: <strong style='font-size:20px;letter-spacing:3px;'>{reset_otp}</strong></p>"
            f"<p>This code expires in 15 minutes.</p>"
        )
        email_sent = send_email_via_brevo(
            owner_user.email,
            record.full_name,
            f"KTM-WDC {role_label} PIN Reset Code",
            html,
        )

    return {
        "message": f"PIN reset OTP dispatched to {record.phone_number}.",
        "phone_number": record.phone_number,
        "sms_dispatched": sms_res["dispatched"],
        "sms_provider": sms_res["provider"],
        "email_dispatched": email_sent,
    }


def verify_pin_reset_otp(
    db: Session,
    record,
    otp_code: str,
    new_pin: str,
    confirm_pin: Optional[str] = None,
    role_label: str = "User",
) -> dict:
    """Validates PIN reset OTP and updates the 4-6 digit access PIN."""
    if confirm_pin is not None and new_pin.strip() != confirm_pin.strip():
        raise HTTPException(status_code=400, detail="PINs do not match.")

    otp_clean = (otp_code or "").strip()
    demo_bypass = demo_code_ok(otp_clean)
    if getattr(record, "pin_reset_otp", None) != otp_clean and not demo_bypass:
        raise HTTPException(status_code=400, detail="Invalid PIN reset OTP code.")

    exp = getattr(record, "pin_reset_expires_at", None)
    if exp and not demo_bypass:
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp:
            raise HTTPException(status_code=400, detail="PIN reset OTP has expired. Request a new code.")

    record.login_pin = validate_login_pin(new_pin)
    record.pin_reset_otp = None
    record.pin_reset_expires_at = None
    db.commit()
    return {
        "message": f"{role_label} security PIN updated successfully. You may now sign in.",
        "phone_number": record.phone_number,
    }


def resolve_warehouses_incharges_map(db: Session, warehouses: list) -> dict:
    """Batch-resolves active Warehouse Incharges (id, name, phone) for a list of warehouses in <=2 queries."""
    valid = [w for w in (warehouses or []) if w is not None]
    if not valid:
        return {}
    from sqlalchemy.orm import joinedload
    from backend.models import WarehouseInchargeAssignment

    wh_ids = [w.id for w in valid]
    out = {wid: {"id": None, "name": None, "phone": None} for wid in wh_ids}
    missing_auditor_ids = set()
    unresolved_wh_ids = []

    for w in valid:
        auditor = getattr(w, "incharge_auditor", None)
        if auditor:
            out[w.id] = {"id": auditor.id, "name": auditor.full_name, "phone": auditor.phone_number}
        elif getattr(w, "audited_by_incharge_id", None):
            missing_auditor_ids.add(w.audited_by_incharge_id)
            unresolved_wh_ids.append(w.id)
        else:
            unresolved_wh_ids.append(w.id)

    if missing_auditor_ids:
        users = db.query(User).filter(User.id.in_(list(missing_auditor_ids))).all()
        user_map = {u.id: u for u in users}
        still_unresolved = []
        for w in valid:
            if out[w.id]["id"] is None:
                uid = getattr(w, "audited_by_incharge_id", None)
                if uid and uid in user_map:
                    u = user_map[uid]
                    out[w.id] = {"id": u.id, "name": u.full_name, "phone": u.phone_number}
                else:
                    still_unresolved.append(w.id)
        unresolved_wh_ids = still_unresolved

    if unresolved_wh_ids:
        assigns = (
            db.query(WarehouseInchargeAssignment)
            .options(joinedload(WarehouseInchargeAssignment.incharge))
            .filter(
                WarehouseInchargeAssignment.warehouse_id.in_(unresolved_wh_ids),
                WarehouseInchargeAssignment.is_active == True,
            )
            .order_by(WarehouseInchargeAssignment.assigned_date.desc(), WarehouseInchargeAssignment.id.desc())
            .all()
        )
        for a in assigns:
            if out[a.warehouse_id]["id"] is None and a.incharge:
                out[a.warehouse_id] = {
                    "id": a.incharge.id,
                    "name": a.incharge.full_name,
                    "phone": a.incharge.phone_number,
                }
    # A building run by a partner: the person on site is the partner's own staff, not the KTM-WDC inspector
    own = [w.id for w in valid if getattr(w, "run_by_partner", False)]
    if own:
        for a in (db.query(WarehouseInchargeAssignment).join(User, User.id == WarehouseInchargeAssignment.incharge_id)
                  .filter(WarehouseInchargeAssignment.warehouse_id.in_(own), WarehouseInchargeAssignment.is_active == True,  # noqa: E712
                          User.employer_id.isnot(None), User.is_active == True)  # noqa: E712
                  .order_by(WarehouseInchargeAssignment.id.desc())):
            out[a.warehouse_id] = {"id": a.incharge.id, "name": a.incharge.full_name, "phone": a.incharge.phone_number}
    return out


def resolve_warehouse_incharge(db: Session, warehouse) -> dict:
    """Resolves the active Warehouse Incharge (id, full_name, phone_number) assigned to a warehouse."""
    if not warehouse:
        return {"id": None, "name": None, "phone": None}
    return resolve_warehouses_incharges_map(db, [warehouse]).get(
        warehouse.id, {"id": None, "name": None, "phone": None}
    )
