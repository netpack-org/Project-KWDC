"""
Online payment endpoints (eSewa / Khalti / ConnectIPS). All optional.

GET  /api/payments/methods                      → which payment options the client may see
POST /api/payments/booking/{id}/initiate         → start an online payment for a booking
GET  /api/payments/esewa/success/{txn}           → eSewa success redirect (verified server-side)
GET  /api/payments/esewa/failure/{txn}           → eSewa failure/cancel redirect
GET  /api/payments/khalti/return                 → Khalti return URL (verified via lookup)
GET  /api/payments/connectips/return             → ConnectIPS success/failure URL (verified via validatetxn)
GET  /api/payments/booking/{id}/transactions     → payment attempts for a booking (client / admin)
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.auth_utils import require_user
from backend.config import settings
from backend.database import get_db
from backend.models import (
    BookingStatus,
    PaymentStatus,
    PaymentTransaction,
    User,
    UserRole,
    WarehouseRequest,
)
from backend.services import insurance_agency
from backend.services import payment_gateways as gw
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

log = logging.getLogger("kwdc.payments")

router = APIRouter(prefix="/api/payments", tags=["Payments"])

PAID_STATES = ("VERIFIED", "PAID")


class InitiatePaymentRequest(BaseModel):
    gateway: str


def _public_base_url(request: Request) -> str:
    if settings.PUBLIC_BASE_URL:
        return settings.PUBLIC_BASE_URL
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto.split(',')[0].strip()}://{host.split(',')[0].strip()}"


def _booking_amount_due(booking: WarehouseRequest) -> float:
    """Server-side amount. Never trust an amount sent by the browser."""
    rent = float(booking.total_monthly_bill or 0.0)
    if booking.status == BookingStatus.PENDING_REVIEW:
        return round(rent + float(getattr(booking, "security_deposit_npr", 0.0) or 0.0), 2)
    return round(rent, 2)


def _client_redirect(result: str, gateway: str, booking_id: Optional[int], message: str = "") -> RedirectResponse:
    from urllib.parse import urlencode
    params = {"payment": result, "gateway": gateway.lower()}
    if booking_id:
        params["booking"] = booking_id
    if message:
        params["msg"] = message[:160]
    return RedirectResponse(url=f"/marketplace?{urlencode(params)}", status_code=303)


def _mark_failed(db: Session, txn: PaymentTransaction, status: str, raw: object = None) -> None:
    if txn.status == "COMPLETE":
        return
    txn.status = status
    if raw is not None:
        txn.raw_response = json.dumps(raw, default=str)[:4000]
    db.commit()


def _apply_successful_payment(db: Session, txn: PaymentTransaction, gateway_ref: str, raw: object) -> None:
    """Mark the transaction complete and apply it to what was paid for (idempotent)."""
    if txn.status == "COMPLETE":
        return
    from backend.services import finance_service, notification_emails
    now_utc = datetime.now(timezone.utc)
    txn.status = "COMPLETE"
    txn.gateway_reference = (gateway_ref or "")[:120]
    txn.completed_at = now_utc.replace(tzinfo=None)
    txn.raw_response = json.dumps(raw, default=str)[:4000]
    label = gw.GATEWAY_LABELS.get(txn.gateway, txn.gateway)
    ref_text = f"{txn.gateway}-{gateway_ref or txn.transaction_uuid}"[:120]
    payer = db.query(User).filter(User.id == txn.user_id).first()

    if txn.purpose == "LEASE_BILL":
        from backend.models import LeaseBill
        bill = db.query(LeaseBill).filter(LeaseBill.id == txn.reference_id).first()
        if bill:
            finance_service.confirm_bill_payment(db, bill, method=txn.gateway, reference=ref_text)
            notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title=f"Online Rent Payment: {bill.bill_number}",
                               message=f"Rs. {txn.amount_npr:,.2f} received via {label} ({ref_text}).",
                               related_type="BOOKING", related_id=bill.booking_id)
        db.commit()
        if bill and payer:
            notification_emails.bill_payment_confirmed(db, bill, payer, label)
            notification_emails.payment_received_admin(db, bill.booking, payer, label, txn.amount_npr, ref_text)
        return

    if txn.purpose in ("FREIGHT_FARE", "EQUIPMENT_RENTAL"):
        from backend.models import DispatchOrder, EquipmentJob
        kind = "FREIGHT" if txn.purpose == "FREIGHT_FARE" else "EQUIPMENT"
        model = DispatchOrder if kind == "FREIGHT" else EquipmentJob
        item = db.query(model).filter(model.id == txn.reference_id).first()
        if item:
            finance_service.confirm_service_payment(db, kind, item, method=txn.gateway, reference=ref_text)
            notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED",
                               title=f"Online payment: {notification_emails._service_label(kind, item.id)}",
                               message=f"Rs. {txn.amount_npr:,.2f} received via {label} ({ref_text}).",
                               related_type=kind, related_id=item.id)
        db.commit()
        if item and payer:
            notification_emails.service_payment_confirmed(db, kind, item, payer, label)
        return

    if txn.purpose == "INSURANCE_PREMIUM":
        from backend.models import StockInsurancePolicy
        policy = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == txn.reference_id).first()
        if policy:
            finance_service.confirm_premium(db, policy, method=txn.gateway, reference=ref_text)
        db.commit()
        if policy and payer:
            notification_emails.premium_confirmed(policy, payer)
        if policy:
            insurance_agency.payment_verified(policy)
        return

    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == txn.booking_id).first()
    if not booking:
        db.commit()
        return

    was_new_booking = booking.status == BookingStatus.PENDING_REVIEW
    booking.payment_submitted_at = now_utc
    booking.is_gate_frozen = False
    finance_service.confirm_booking_payment(db, booking, method=txn.gateway, reference=ref_text)
    if not was_new_booking:
        finance_service.refresh_overdue_state(db, booking)

    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{booking.warehouse_id}"
    create_client_notification(
        db,
        user_id=booking.client_id,
        event_type="PAYMENT_VERIFIED",
        title=f"Payment Received via {label}: {wh_title}",
        message=(
            f"Rs. {txn.amount_npr:,.2f} received via {label} (ref {ref_text}) for booking #{booking.id}. "
            + ("KTM-WDC Admin will assign your warehouse next." if was_new_booking else "Your lease stays active.")
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    notify_superadmins(
        db,
        event_type="ADMIN_PAYMENT_SUBMITTED",
        title=f"Online Payment Received: Booking #{booking.id}",
        message=(
            f"Rs. {txn.amount_npr:,.2f} paid via {label} ({ref_text}) for {wh_title}. "
            + ("Payment is already verified by the gateway — Assign Warehouse next." if was_new_booking else "Arrears cleared.")
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    db.commit()
    pay_client = booking.client or db.query(User).filter(User.id == booking.client_id).first()
    if pay_client:
        notification_emails.payment_confirmed_client(booking, pay_client, label)
        notification_emails.payment_received_admin(db, booking, pay_client, label, txn.amount_npr, ref_text)


# ---------------------------------------------------------------------------
# Public info
# ---------------------------------------------------------------------------

@router.get("/methods")
def list_payment_methods():
    """Payment options for the client UI. Manual bank transfer is always available."""
    online = [
        {"gateway": g["gateway"], "label": g["label"], "mode": g["mode"]}
        for g in gw.gateway_status() if g["enabled"]
    ]
    return {
        "manual": {"gateway": "BANK_TRANSFER", "label": "Bank Transfer / Deposit Slip", "enabled": True},
        "online": online,
        "online_enabled": bool(online),
    }


# ---------------------------------------------------------------------------
# Start a payment
# ---------------------------------------------------------------------------

def _start_checkout(db: Session, request: Request, current_user: User, cfg: dict, *, purpose: str, amount: float,
                    booking_id: Optional[int], reference_id: Optional[int], order_name: str, id_prefix: str) -> dict:
    gateway = cfg["gateway"]
    # eSewa allows letters, numbers and hyphen; ConnectIPS TXNID max 20 chars.
    txn_uuid = f"{id_prefix}-{uuid.uuid4().hex[:10].upper()}"[:20]
    txn = PaymentTransaction(gateway=gateway, purpose=purpose, booking_id=booking_id, reference_id=reference_id,
                             user_id=current_user.id, amount_npr=amount, transaction_uuid=txn_uuid,
                             status="INITIATED", gateway_mode=cfg["mode"])
    db.add(txn)
    db.commit()
    base = _public_base_url(request)
    try:
        if gateway == "ESEWA":
            checkout = gw.esewa_build_form(
                cfg, amount, txn_uuid,
                success_url=f"{base}/api/payments/esewa/success/{txn_uuid}",
                failure_url=f"{base}/api/payments/esewa/failure/{txn_uuid}",
            )
        elif gateway == "KHALTI":
            data = gw.khalti_initiate(
                cfg, amount, txn_uuid, order_name=order_name,
                return_url=f"{base}/api/payments/khalti/return", website_url=base,
                customer={"name": current_user.full_name, "email": current_user.email,
                          "phone": getattr(current_user, "phone_number", None)},
            )
            txn.gateway_reference = data.get("pidx")
            db.commit()
            checkout = {"type": "redirect", "url": data["payment_url"]}
        else:
            checkout = gw.connectips_build_form(cfg, amount, txn_uuid, remarks=order_name[:50], particulars=order_name)
    except gw.GatewayError as exc:
        _mark_failed(db, txn, "FAILED", {"error": str(exc)})
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # network errors etc.
        log.exception("Payment initiate failed")
        _mark_failed(db, txn, "FAILED", {"error": str(exc)})
        raise HTTPException(status_code=502, detail="Payment gateway is not reachable right now. Please try again or use bank transfer.")
    return {"transaction_uuid": txn_uuid, "gateway": gateway, "mode": cfg["mode"], "amount_npr": amount, "checkout": checkout}


def _enabled_cfg(gateway: str) -> dict:
    try:
        return gw.get_enabled_config(gateway)
    except gw.GatewayError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/booking/{booking_id}/initiate")
def initiate_booking_payment(
    booking_id: int,
    payload: InitiatePaymentRequest,
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    cfg = _enabled_cfg(payload.gateway)
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the client who made this booking can pay for it online.")
    if getattr(booking, "is_forfeited", False):
        raise HTTPException(status_code=400, detail="This lease was forfeited and moved to auction.")
    if booking.status == BookingStatus.CANCELLED or getattr(booking, "sla_status", "") == "EXPIRED":
        raise HTTPException(status_code=400, detail="This booking hold has expired. Please book again from the catalog.")
    adv = (getattr(booking, "advance_payment_status", "") or "").upper()
    if adv in PAID_STATES:
        raise HTTPException(status_code=400, detail="This booking is already paid.")
    if adv == "SUBMITTED":
        raise HTTPException(status_code=400, detail="A bank-transfer payment is already waiting for Admin verification.")
    if booking.status != BookingStatus.PENDING_REVIEW:
        raise HTTPException(status_code=400, detail="For an active lease, please pay the monthly bill instead.")
    amount = _booking_amount_due(booking)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Nothing to pay for this booking.")
    wh_title = booking.warehouse.title if booking.warehouse else f"Warehouse #{booking.warehouse_id}"
    return _start_checkout(db, request, current_user, cfg, purpose="BOOKING_ADVANCE", amount=amount,
                           booking_id=booking.id, reference_id=None,
                           order_name=f"KTM-WDC Booking #{booking.id} - {wh_title}", id_prefix=f"KW{booking.id}")


@router.post("/bill/{bill_id}/initiate")
def initiate_bill_payment(
    bill_id: int,
    payload: InitiatePaymentRequest,
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from backend.models import LeaseBill
    cfg = _enabled_cfg(payload.gateway)
    bill = db.query(LeaseBill).filter(LeaseBill.id == bill_id).first()
    if not bill:
        raise HTTPException(status_code=404, detail="Bill not found.")
    if bill.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="This is not your bill.")
    if bill.status != "DUE":
        raise HTTPException(status_code=400, detail="This bill is already paid or waiting for verification.")
    return _start_checkout(db, request, current_user, cfg, purpose="LEASE_BILL", amount=float(bill.amount_npr),
                           booking_id=bill.booking_id, reference_id=bill.id,
                           order_name=f"KTM-WDC Rent {bill.bill_number}", id_prefix=f"KB{bill.id}")


@router.post("/freight/{order_id}/initiate")
def initiate_freight_payment(
    order_id: int,
    payload: InitiatePaymentRequest,
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from backend.models import DispatchOrder
    from backend.services import finance_service
    cfg = _enabled_cfg(payload.gateway)
    order = db.query(DispatchOrder).filter(DispatchOrder.id == order_id).first()
    if not order or order.client_id != current_user.id:
        raise HTTPException(status_code=404, detail="Freight order not found.")
    err = finance_service.freight_payable_error(order)
    if err:
        raise HTTPException(status_code=400, detail=err)
    return _start_checkout(db, request, current_user, cfg, purpose="FREIGHT_FARE",
                           amount=finance_service.service_amount("FREIGHT", order), booking_id=None,
                           reference_id=order.id, order_name=f"KTM-WDC Freight FRT-2083-{order.id:04d}",
                           id_prefix=f"KF{order.id}")


@router.post("/equipment/{job_id}/initiate")
def initiate_equipment_payment(
    job_id: int,
    payload: InitiatePaymentRequest,
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from backend.models import EquipmentJob
    from backend.services import finance_service
    cfg = _enabled_cfg(payload.gateway)
    job = db.query(EquipmentJob).filter(EquipmentJob.id == job_id).first()
    if not job or job.client_id != current_user.id:
        raise HTTPException(status_code=404, detail="Rental not found.")
    err = finance_service.equipment_payable_error(job)
    if err:
        raise HTTPException(status_code=400, detail=err)
    return _start_checkout(db, request, current_user, cfg, purpose="EQUIPMENT_RENTAL",
                           amount=finance_service.service_amount("EQUIPMENT", job), booking_id=None,
                           reference_id=job.id, order_name=f"KTM-WDC Machinery EQJOB-2083-{job.id:04d}",
                           id_prefix=f"KE{job.id}")


@router.post("/insurance/{policy_id}/initiate")
def initiate_premium_payment(
    policy_id: int,
    payload: InitiatePaymentRequest,
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from backend.models import StockInsurancePolicy
    cfg = _enabled_cfg(payload.gateway)
    policy = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id).first()
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found.")
    if policy.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="This is not your policy.")
    if (policy.status or "").upper() not in ("ACTIVE_INSURED", "QUOTED"):
        raise HTTPException(status_code=400, detail="The policy must be issued before the premium can be paid.")
    if (policy.payment_status or "").upper() in ("PAID", "PAYMENT_SUBMITTED"):
        raise HTTPException(status_code=400, detail="This premium is already paid or waiting for verification.")
    return _start_checkout(db, request, current_user, cfg, purpose="INSURANCE_PREMIUM",
                           amount=float(policy.total_payable_npr or 0), booking_id=policy.booking_id,
                           reference_id=policy.id, order_name=f"KTM-WDC Insurance {policy.policy_number}",
                           id_prefix=f"KI{policy.id}")


# ---------------------------------------------------------------------------
# eSewa callbacks
# ---------------------------------------------------------------------------

def _get_txn(db: Session, txn_uuid: str, gateway: str) -> Optional[PaymentTransaction]:
    return db.query(PaymentTransaction).filter(
        PaymentTransaction.transaction_uuid == txn_uuid,
        PaymentTransaction.gateway == gateway,
    ).first()


@router.get("/esewa/success/{txn_uuid}")
def esewa_success(txn_uuid: str, data: str = "", db: Session = Depends(get_db)):
    txn = _get_txn(db, txn_uuid, "ESEWA")
    if not txn:
        return _client_redirect("failed", "esewa", None, "Payment record not found.")
    if txn.status == "COMPLETE":
        return _client_redirect("success", "esewa", txn.booking_id)
    try:
        cfg = gw.esewa_config()
        if cfg["mode"] == "off":
            raise gw.GatewayError("eSewa is not active.")
        if data:
            payload = gw.esewa_decode_and_verify(data, cfg)
            if payload.get("transaction_uuid") != txn.transaction_uuid:
                raise gw.GatewayError("eSewa response does not match this payment.")
        # Always confirm server-to-server before trusting the redirect.
        status = gw.esewa_status(cfg, txn.transaction_uuid, txn.amount_npr)
        state = str(status.get("status", "")).upper()
        if state == "COMPLETE" and abs(gw.parse_amount(status.get("total_amount")) - round(txn.amount_npr, 2)) < 0.01:
            _apply_successful_payment(db, txn, str(status.get("ref_id") or ""), status)
            return _client_redirect("success", "esewa", txn.booking_id)
        if state == "PENDING" or state == "AMBIGUOUS":
            return _client_redirect("pending", "esewa", txn.booking_id, "eSewa has not confirmed the payment yet.")
        _mark_failed(db, txn, "FAILED", status)
        return _client_redirect("failed", "esewa", txn.booking_id, "eSewa did not confirm the payment.")
    except gw.GatewayError as exc:
        _mark_failed(db, txn, "FAILED", {"error": str(exc)})
        return _client_redirect("failed", "esewa", txn.booking_id, str(exc))
    except Exception:
        log.exception("eSewa verification error")
        return _client_redirect("pending", "esewa", txn.booking_id, "Could not reach eSewa to confirm. Please check again shortly.")


@router.get("/esewa/failure/{txn_uuid}")
def esewa_failure(txn_uuid: str, db: Session = Depends(get_db)):
    txn = _get_txn(db, txn_uuid, "ESEWA")
    if txn:
        _mark_failed(db, txn, "CANCELLED")
    return _client_redirect("cancelled", "esewa", txn.booking_id if txn else None)


# ---------------------------------------------------------------------------
# Khalti callback
# ---------------------------------------------------------------------------

@router.get("/khalti/return")
def khalti_return(pidx: str = "", purchase_order_id: str = "", db: Session = Depends(get_db)):
    txn = _get_txn(db, purchase_order_id, "KHALTI") if purchase_order_id else None
    if not txn and pidx:
        txn = db.query(PaymentTransaction).filter(
            PaymentTransaction.gateway == "KHALTI", PaymentTransaction.gateway_reference == pidx
        ).first()
    if not txn or not pidx:
        return _client_redirect("failed", "khalti", None, "Payment record not found.")
    if txn.status == "COMPLETE":
        return _client_redirect("success", "khalti", txn.booking_id)
    if txn.gateway_reference and txn.gateway_reference != pidx:
        return _client_redirect("failed", "khalti", txn.booking_id, "Khalti response does not match this payment.")
    try:
        cfg = gw.khalti_config()
        if not cfg["enabled"]:
            raise gw.GatewayError("Khalti is not active.")
        result = gw.khalti_lookup(cfg, pidx)
        state = str(result.get("status", ""))
        expected_paisa = int(round(txn.amount_npr * 100))
        if state == "Completed" and int(result.get("total_amount") or 0) == expected_paisa:
            _apply_successful_payment(db, txn, str(result.get("transaction_id") or pidx), result)
            return _client_redirect("success", "khalti", txn.booking_id)
        if state in ("Pending", "Initiated"):
            return _client_redirect("pending", "khalti", txn.booking_id, "Khalti has not confirmed the payment yet.")
        _mark_failed(db, txn, "CANCELLED" if state in ("User canceled", "Expired") else "FAILED", result)
        return _client_redirect("cancelled" if state == "User canceled" else "failed", "khalti", txn.booking_id)
    except gw.GatewayError as exc:
        _mark_failed(db, txn, "FAILED", {"error": str(exc)})
        return _client_redirect("failed", "khalti", txn.booking_id, str(exc))
    except Exception:
        log.exception("Khalti verification error")
        return _client_redirect("pending", "khalti", txn.booking_id, "Could not reach Khalti to confirm. Please check again shortly.")


# ---------------------------------------------------------------------------
# ConnectIPS callback (success and failure URLs are registered with NCHL)
# ---------------------------------------------------------------------------

@router.get("/connectips/return")
def connectips_return(TXNID: str = "", db: Session = Depends(get_db)):
    txn = _get_txn(db, TXNID, "CONNECT_IPS") if TXNID else None
    if not txn:
        return _client_redirect("failed", "connectips", None, "Payment record not found.")
    if txn.status == "COMPLETE":
        return _client_redirect("success", "connectips", txn.booking_id)
    try:
        cfg = gw.connectips_config()
        if not cfg["enabled"]:
            raise gw.GatewayError("ConnectIPS is not active.")
        result = gw.connectips_validate(cfg, txn.transaction_uuid, txn.amount_npr)
        state = str(result.get("status", "")).upper()
        if state == "SUCCESS":
            _apply_successful_payment(db, txn, str(result.get("referenceId") or txn.transaction_uuid), result)
            return _client_redirect("success", "connectips", txn.booking_id)
        _mark_failed(db, txn, "FAILED", result)
        return _client_redirect("failed", "connectips", txn.booking_id, "ConnectIPS did not confirm the payment.")
    except gw.GatewayError as exc:
        _mark_failed(db, txn, "FAILED", {"error": str(exc)})
        return _client_redirect("failed", "connectips", txn.booking_id, str(exc))
    except Exception:
        log.exception("ConnectIPS verification error")
        return _client_redirect("pending", "connectips", txn.booking_id, "Could not reach ConnectIPS to confirm.")


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

@router.get("/booking/{booking_id}/transactions")
def booking_transactions(
    booking_id: int,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if booking.client_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Unauthorized.")
    rows = db.query(PaymentTransaction).filter(PaymentTransaction.booking_id == booking_id) \
        .order_by(PaymentTransaction.created_at.desc()).all()
    return [
        {
            "id": t.id,
            "gateway": t.gateway,
            "mode": t.gateway_mode,
            "amount_npr": t.amount_npr,
            "transaction_uuid": t.transaction_uuid,
            "gateway_reference": t.gateway_reference,
            "status": t.status,
            "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else None,
            "completed_at": t.completed_at.strftime("%Y-%m-%d %H:%M") if t.completed_at else None,
        }
        for t in rows
    ]
