"""
One sign-in for the KTM-WDC Ops app: mobile number + PIN.

The app no longer asks "I am a driver / in-charge / guard / operator". The server tries each
kind of Ops account with the number and PIN and signs the person in as the one that fits.
If the same number and PIN fit more than one account, the app is told the choices and asks once.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Driver, EquipmentOperator, GuardPersonnel, User, UserRole
from backend.schemas import DriverLoginRequest, ForgotPinRequest, ResetPinOtpRequest

router = APIRouter(prefix="/api/ops", tags=["Ops app sign-in"])

LABELS = {"driver": "Driver / rider", "incharge": "Warehouse in-charge", "guard": "Security guard",
          "operator": "Machine operator"}


class OpsLoginIn(BaseModel):
    phone_number: str = Field(..., min_length=7)
    pin: str = Field(..., min_length=4, max_length=6)
    kind: Optional[str] = None  # only sent when the person picked from several matching accounts


def _try(kind: str, phone: str, pin: str, db: Session) -> dict:
    if kind == "driver":
        from backend.routers.fleet import driver_login
        return driver_login(DriverLoginRequest(phone_number=phone, pin=pin), db)
    if kind == "operator":
        from backend.routers.equipment import EquipmentOperatorLoginRequest, login_equipment_operator
        return login_equipment_operator(EquipmentOperatorLoginRequest(phone_number=phone, pin=pin), db)
    if kind == "incharge":
        from backend.routers.incharge import InchargePinLoginRequest, incharge_pin_login
        return incharge_pin_login(InchargePinLoginRequest(phone_number=phone, pin=pin), db)
    if kind == "guard":
        from backend.routers.guard import GuardLoginIn, guard_login
        return guard_login(GuardLoginIn(phone_number=phone, pin=pin), db)
    raise HTTPException(status_code=400, detail="Unknown account type.")


@router.post("/login")
def ops_login(payload: OpsLoginIn, db: Session = Depends(get_db)):
    phone, pin = payload.phone_number.strip(), payload.pin.strip()
    kinds = [payload.kind] if payload.kind in LABELS else list(LABELS)
    found, blocked = [], None
    for k in kinds:
        try:
            found.append((k, _try(k, phone, pin, db)))
        except HTTPException as e:
            if e.status_code == 403 and blocked is None:
                blocked = e  # right PIN, but the account cannot sign in yet (switched off / sign-up not finished)
    if len(found) == 1:
        k, d = found[0]
        return {"kind": k, **d}
    if len(found) > 1:
        return {"choices": [{"kind": k, "label": LABELS[k]} for k, _ in found]}
    if blocked is not None:
        raise blocked
    raise HTTPException(status_code=401, detail="Wrong mobile number or PIN.")


def _pin_kind(db: Session, phone: str) -> Optional[str]:
    from backend.auth_utils import find_record_by_phone
    if find_record_by_phone(db, Driver, phone):
        return "driver"
    if find_record_by_phone(db, EquipmentOperator, phone):
        return "operator"
    return None


@router.post("/forgot-pin")
def ops_forgot_pin(payload: ForgotPinRequest, db: Session = Depends(get_db)):
    phone = payload.phone_number.strip()
    k = _pin_kind(db, phone)
    if k == "driver":
        from backend.routers.fleet import driver_forgot_pin
        return {"kind": k, **driver_forgot_pin(ForgotPinRequest(phone_number=phone), db)}
    if k == "operator":
        from backend.routers.equipment import equipment_operator_forgot_pin
        return {"kind": k, **equipment_operator_forgot_pin(ForgotPinRequest(phone_number=phone), db)}
    from backend.auth_utils import find_records_by_phone
    if any(u.role == UserRole.WAREHOUSE_INCHARGE for u in find_records_by_phone(db, User, phone)):
        raise HTTPException(status_code=400, detail="Warehouse in-charge: ask the KTM-WDC admin to set a new PIN.")
    from backend.routers.guard import _phone_key
    if any(_phone_key(g.phone_number) == _phone_key(phone) for g in db.query(GuardPersonnel).all()):
        raise HTTPException(status_code=400, detail="Security guard: ask your supervisor or the warehouse in-charge to set a new PIN.")
    raise HTTPException(status_code=404, detail="No Ops app account uses this mobile number.")


class OpsResetIn(ResetPinOtpRequest):
    kind: Optional[str] = None


@router.post("/reset-pin")
def ops_reset_pin(payload: OpsResetIn, db: Session = Depends(get_db)):
    k = payload.kind if payload.kind in ("driver", "operator") else _pin_kind(db, payload.phone_number.strip())
    body = ResetPinOtpRequest(phone_number=payload.phone_number, otp_code=payload.otp_code,
                              new_pin=payload.new_pin, confirm_pin=payload.confirm_pin)
    if k == "driver":
        from backend.routers.fleet import driver_reset_pin_otp
        return driver_reset_pin_otp(body, db)
    if k == "operator":
        from backend.routers.equipment import equipment_operator_reset_pin_otp
        return equipment_operator_reset_pin_otp(body, db)
    raise HTTPException(status_code=404, detail="No account with a PIN reset uses this mobile number.")
