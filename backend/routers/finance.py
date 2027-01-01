"""
Finance API (Phase 2) — /api/finance

Admin (SuperAdmin):
  GET  /summary                 money in/out today & this month, what is waiting
  GET  /pending                 payments clients/partners reported, waiting for Admin to check the bank statement
  POST /verify                  {kind, id, approve, note} kinds: BOOKING, BILL, PREMIUM, COMMISSION
  GET  /payouts  POST /payouts/pay {payout_ids, method, reference}
  GET  /refunds  POST /refunds/{id}/pay {deduction_npr, deduction_reason, method, reference}
  POST /leases/{id}/close       end a lease, release space, open the deposit refund
  GET  /ledger                  every confirmed money movement
  GET  /export/{ledger|invoices|payouts}.csv
  POST /run-billing             create due rent bills now (also runs in the daily cron)
Client:
  GET  /my-bills   POST /bills/{id}/submit-payment {payment_method, payment_ref}
Shared:
  GET  /invoices/{id}/pdf   GET /bills/{id}/pdf
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, require_user
from backend.database import get_db
from backend.models import (
    BookingStatus, CommissionPayment, DispatchOrder, EquipmentJob, FinanceEntry, LeaseBill, OwnerPayout,
    PartnerDepositEntry, PartnerPayout, Refund, StockInsurancePolicy, TaxInvoice, User, UserRole, WarehouseRequest,
)
from backend.services import insurance_agency
from backend.services import finance_service, notification_emails
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(prefix="/api/finance", tags=["Finance"])
admin_only = require_roles([UserRole.SUPERADMIN])


class VerifyRequest(BaseModel):
    kind: str
    id: int
    approve: bool = True
    note: Optional[str] = ""


class PayoutPayRequest(BaseModel):
    payout_ids: List[int]
    method: str = "BANK_TRANSFER"
    reference: str


class RefundPayRequest(BaseModel):
    deduction_npr: float = 0.0
    deduction_reason: Optional[str] = ""
    method: str = "BANK_TRANSFER"
    reference: str = ""


class CloseLeaseRequest(BaseModel):
    note: Optional[str] = ""


class BillPaymentRequest(BaseModel):
    payment_method: str = "BANK_TRANSFER"
    payment_ref: str


def _d(dt) -> Optional[str]:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else None


def _name(db: Session, uid: Optional[int]) -> str:
    u = db.query(User).filter(User.id == uid).first() if uid else None
    return u.full_name if u else "-"


def _need_ref(ref: str) -> str:
    ref = (ref or "").strip()
    if len(ref) < 4:
        raise HTTPException(status_code=400, detail="Enter the bank / eSewa / Khalti / ConnectIPS transaction reference.")
    return ref[:120]


# ---------------------------------------------------------------------------
# Summary & pending
# ---------------------------------------------------------------------------

@router.get("/summary")
def finance_summary(current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month0 = day0.replace(day=1)

    def total(direction, since):
        return round(float(db.query(func.coalesce(func.sum(FinanceEntry.amount_npr), 0.0))
                           .filter(FinanceEntry.direction == direction, FinanceEntry.created_at >= since).scalar() or 0), 2)

    pend = _pending_items(db)
    payouts_due = db.query(OwnerPayout).filter(OwnerPayout.status == "DUE").all()
    partner_due = [p for p in db.query(PartnerPayout).filter(PartnerPayout.status == "DUE").all()
                   if finance_service.partner_payout_ready(db, p)]
    refunds_due = db.query(Refund).filter(Refund.status == "DUE").all()
    deposits_held = db.query(func.coalesce(func.sum(WarehouseRequest.security_deposit_npr), 0.0)).filter(
        WarehouseRequest.deposit_status.in_(["HELD", "REFUND_DUE"])).scalar() or 0
    bills_overdue = db.query(LeaseBill).filter(LeaseBill.status == "DUE", LeaseBill.due_date < now).all()
    bills_due = db.query(LeaseBill).filter(LeaseBill.status == "DUE", LeaseBill.due_date >= now).all()
    return {
        "company": finance_service.company_profile(),
        "fiscal_year": finance_service.fiscal_year_label(now),
        "collected_today_npr": total("IN", day0),
        "collected_month_npr": total("IN", month0),
        "paid_out_month_npr": total("OUT", month0),
        "pending_verification_count": len(pend),
        "pending_verification_npr": round(sum(p["amount_npr"] for p in pend), 2),
        "payouts_due_count": len(payouts_due) + len(partner_due),
        "payouts_due_npr": round(sum(float(p.amount_npr or 0) for p in payouts_due + partner_due), 2),
        "partner_payouts_due_count": len(partner_due),
        "refunds_due_count": len(refunds_due),
        "refunds_due_npr": round(sum(float(r.amount_due_npr or 0) - float(r.deduction_npr or 0) for r in refunds_due), 2),
        "deposits_held_npr": round(float(deposits_held), 2),
        "bills_due_count": len(bills_due),
        "bills_due_npr": round(sum(float(b.amount_npr or 0) for b in bills_due), 2),
        "bills_overdue_count": len(bills_overdue),
        "bills_overdue_npr": round(sum(float(b.amount_npr or 0) for b in bills_overdue), 2),
    }


def _pending_items(db: Session) -> list:
    items = []
    for b in db.query(WarehouseRequest).filter(WarehouseRequest.advance_payment_status == "SUBMITTED").all():
        if b.status in (BookingStatus.CANCELLED, BookingStatus.COMPLETED):
            continue
        first = b.status == BookingStatus.PENDING_REVIEW
        amt = float(b.total_monthly_bill or 0) + (float(b.security_deposit_npr or 0) if first else 0)
        items.append({"kind": "BOOKING", "id": b.id, "title": f"{'Booking' if first else 'Overdue rent'} #{b.id}",
                      "detail": getattr(b.warehouse, "title", ""), "party": _name(db, b.client_id),
                      "amount_npr": round(amt, 2), "reference": b.payment_reference,
                      "submitted_at": _d(b.payment_submitted_at)})
    for bill in db.query(LeaseBill).filter(LeaseBill.status == "SUBMITTED").all():
        items.append({"kind": "BILL", "id": bill.id, "title": f"Rent bill {bill.bill_number}",
                      "detail": f"Lease KWDC-LEASE-{bill.booking_id:04d}", "party": _name(db, bill.client_id),
                      "amount_npr": round(float(bill.amount_npr or 0), 2),
                      "reference": f"{bill.payment_method or ''}:{bill.payment_reference or ''}",
                      "submitted_at": _d(bill.submitted_at)})
    for p in db.query(StockInsurancePolicy).filter(StockInsurancePolicy.payment_status == "PAYMENT_SUBMITTED").all():
        items.append({"kind": "PREMIUM", "id": p.id, "title": f"Insurance premium {p.policy_number}",
                      "detail": "Stock insurance", "party": _name(db, p.client_id),
                      "amount_npr": round(float(p.total_payable_npr or 0), 2), "reference": p.payment_ref,
                      "submitted_at": None})
    for kind, model in (("FREIGHT", DispatchOrder), ("EQUIPMENT", EquipmentJob)):
        for it in db.query(model).filter(model.client_payment_status == "SUBMITTED").all():
            items.append({"kind": kind, "id": it.id, "title": notification_emails._service_label(kind, it.id),
                          "detail": "Freight fare (zero VAT)" if kind == "FREIGHT" else "Machinery rental (VAT incl.)",
                          "party": _name(db, it.client_id), "amount_npr": finance_service.service_amount(kind, it),
                          "reference": f"{it.client_payment_method or ''}:{it.client_payment_ref or ''}",
                          "submitted_at": None})
    for cp in db.query(CommissionPayment).filter(CommissionPayment.status == "SUBMITTED").all():
        n = len(json.loads(cp.item_ids_json or "[]"))
        items.append({"kind": "COMMISSION", "id": cp.id, "title": f"{cp.partner_type.title()} commission",
                      "detail": f"{n} job(s)", "party": _name(db, cp.partner_id),
                      "amount_npr": round(float(cp.amount_npr or 0), 2), "reference": f"{cp.method}:{cp.reference}",
                      "submitted_at": _d(cp.created_at)})
    for e in db.query(PartnerDepositEntry).filter(PartnerDepositEntry.status == "SUBMITTED").all():
        items.append({"kind": "DEPOSIT", "id": e.id, "title": "Deposit in advance", "detail": "Commission will be cut from it",
                      "party": _name(db, e.partner_id), "amount_npr": e.amount_npr, "reference": f"{e.method}:{e.reference}",
                      "submitted_at": _d(e.created_at)})
    return items


@router.get("/pending")
def pending_payments(current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    return _pending_items(db)


@router.post("/verify")
def verify_payment(payload: VerifyRequest, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    kind = payload.kind.upper()
    note = (payload.note or "").strip()

    if kind == "BOOKING":
        b = db.query(WarehouseRequest).filter(WarehouseRequest.id == payload.id).first()
        if not b:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if payload.approve:
            from backend.routers.admin import admin_verify_booking_payment
            return admin_verify_booking_payment(b.id, None, current_user, db)
        ref = b.payment_reference or ""
        finance_service.reject_booking_payment(db, b, note)
        create_client_notification(db, user_id=b.client_id, event_type="PAYMENT_REJECTED",
                                   title=f"Payment not confirmed: booking #{b.id}",
                                   message=f"We could not find payment ref {ref} in our bank statement. {note}".strip(),
                                   related_type="BOOKING", related_id=b.id)
        db.commit()
        c = db.query(User).filter(User.id == b.client_id).first()
        if c:
            notification_emails.payment_rejected(c, f"Booking #{b.id}", ref, note)
        return {"message": f"Payment for booking #{b.id} marked as not received. The client was told to submit again."}

    if kind == "BILL":
        bill = db.query(LeaseBill).filter(LeaseBill.id == payload.id).first()
        if not bill:
            raise HTTPException(status_code=404, detail="Bill not found.")
        c = db.query(User).filter(User.id == bill.client_id).first()
        if payload.approve:
            if bill.status == "CANCELLED":
                raise HTTPException(status_code=400, detail="This bill was cancelled.")
            inv = finance_service.confirm_bill_payment(db, bill, method=bill.payment_method or "BANK_TRANSFER",
                                                       reference=bill.payment_reference or "", verified_by=current_user)
            create_client_notification(db, user_id=bill.client_id, event_type="PAYMENT_VERIFIED",
                                       title=f"Rent payment confirmed: {bill.bill_number}",
                                       message=f"Invoice {inv.invoice_number if inv else ''} is ready to download.",
                                       related_type="BOOKING", related_id=bill.booking_id)
            db.commit()
            if c:
                notification_emails.bill_payment_confirmed(db, bill, c)
            return {"message": f"Rent bill {bill.bill_number} confirmed. Invoice {inv.invoice_number if inv else ''} issued."}
        if bill.status != "SUBMITTED":
            raise HTTPException(status_code=400, detail="This bill is not waiting for verification.")
        ref = bill.payment_reference or ""
        bill.status = "DUE"
        bill.payment_reference = None
        bill.submitted_at = None
        create_client_notification(db, user_id=bill.client_id, event_type="PAYMENT_REJECTED",
                                   title=f"Payment not confirmed: {bill.bill_number}",
                                   message=f"We could not find payment ref {ref}. Please submit again. {note}".strip(),
                                   related_type="BOOKING", related_id=bill.booking_id)
        db.commit()
        if c:
            notification_emails.payment_rejected(c, f"Rent bill {bill.bill_number}", ref, note)
        return {"message": f"Bill {bill.bill_number} set back to DUE. The client was told to submit again."}

    if kind == "PREMIUM":
        pol = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == payload.id).first()
        if not pol:
            raise HTTPException(status_code=404, detail="Policy not found.")
        c = db.query(User).filter(User.id == pol.client_id).first()
        if payload.approve:
            finance_service.confirm_premium(db, pol, method=(pol.payment_ref or "BANK").split(":")[0],
                                            reference=pol.payment_ref or "", verified_by=current_user)
            db.commit()
            if c:
                notification_emails.premium_confirmed(pol, c)
            insurance_agency.payment_verified(pol)
            return {"message": f"Premium for {pol.policy_number} confirmed."}
        ref = pol.payment_ref or ""
        pol.payment_status = "UNPAID"
        db.commit()
        if c:
            notification_emails.payment_rejected(c, f"Insurance premium {pol.policy_number}", ref, note)
        return {"message": f"Premium for {pol.policy_number} set back to UNPAID."}

    if kind == "DEPOSIT":
        from backend.services import partner_deposit
        partner_deposit.verify_topup(db, payload.id, payload.approve, current_user, note)
        return {"message": f"Deposit {'confirmed and added' if payload.approve else 'rejected'}."}

    if kind == "COMMISSION":
        cp = db.query(CommissionPayment).filter(CommissionPayment.id == payload.id).first()
        if not cp:
            raise HTTPException(status_code=404, detail="Commission payment not found.")
        if cp.status != "SUBMITTED":
            raise HTTPException(status_code=400, detail="Already processed.")
        finance_service.verify_commission(db, cp, payload.approve, current_user, note)
        create_client_notification(db, user_id=cp.partner_id, event_type="COMMISSION_UPDATE",
                                   title="Commission payment " + ("confirmed" if payload.approve else "not confirmed"),
                                   message=f"Rs. {cp.amount_npr:,.2f} ref {cp.reference}. {note}".strip(),
                                   related_type="COMMISSION", related_id=cp.id)
        db.commit()
        partner = db.query(User).filter(User.id == cp.partner_id).first()
        if partner:
            notification_emails.commission_verified(cp, partner, payload.approve)
        return {"message": f"Commission payment {'confirmed' if payload.approve else 'rejected'}."}

    if kind in ("FREIGHT", "EQUIPMENT"):
        model = DispatchOrder if kind == "FREIGHT" else EquipmentJob
        it = db.query(model).filter(model.id == payload.id).first()
        if not it:
            raise HTTPException(status_code=404, detail="Not found.")
        c = db.query(User).filter(User.id == it.client_id).first()
        label = notification_emails._service_label(kind, it.id)
        if payload.approve:
            inv = finance_service.confirm_service_payment(db, kind, it, method=it.client_payment_method or "BANK_TRANSFER",
                                                          reference=it.client_payment_ref or "", verified_by=current_user)
            create_client_notification(db, user_id=it.client_id, event_type="PAYMENT_VERIFIED",
                                       title=f"Payment confirmed: {label}",
                                       message=f"Invoice {inv.invoice_number if inv else ''} is ready to download.",
                                       related_type=kind, related_id=it.id)
            db.commit()
            if c:
                notification_emails.service_payment_confirmed(db, kind, it, c)
            return {"message": f"{label} payment confirmed. Invoice {inv.invoice_number if inv else ''} issued."}
        if it.client_payment_status != "SUBMITTED":
            raise HTTPException(status_code=400, detail="This payment is not waiting for verification.")
        ref = it.client_payment_ref or ""
        finance_service.reject_service_payment(it)
        create_client_notification(db, user_id=it.client_id, event_type="PAYMENT_REJECTED",
                                   title=f"Payment not confirmed: {label}",
                                   message=f"We could not find payment ref {ref}. {note}".strip(),
                                   related_type=kind, related_id=it.id)
        db.commit()
        if c:
            notification_emails.payment_rejected(c, label, ref, note)
        return {"message": f"{label} set back to unpaid. The client was told to submit again."}

    raise HTTPException(status_code=400, detail="Unknown kind. Use BOOKING, BILL, PREMIUM, COMMISSION, FREIGHT or EQUIPMENT.")


# ---------------------------------------------------------------------------
# Owner payouts
# ---------------------------------------------------------------------------

def _payout_row(db: Session, p: OwnerPayout) -> dict:
    b = db.query(WarehouseRequest).filter(WarehouseRequest.id == p.booking_id).first()
    owner = db.query(User).filter(User.id == p.owner_id).first()
    return {
        "id": p.id, "booking_id": p.booking_id, "lease_number": f"KWDC-LEASE-{p.booking_id:04d}",
        "warehouse_title": getattr(getattr(b, "warehouse", None), "title", ""), "period_label": p.period_label,
        "owner_name": getattr(owner, "full_name", "-"), "owner_phone": getattr(owner, "phone_number", None),
        "owner_bank": " / ".join(x for x in [getattr(owner, "bank_name", None), getattr(owner, "bank_account_name", None),
                                             getattr(owner, "bank_account_number", None)] if x),
        "gross_base_rent": p.gross_base_rent, "platform_fee": p.platform_fee, "amount_npr": p.amount_npr,
        "status": p.status, "method": p.method, "reference": p.reference, "paid_at": _d(p.paid_at),
        "created_at": _d(p.created_at),
    }


@router.get("/payouts")
def list_payouts(status: Optional[str] = None, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    q = db.query(OwnerPayout)
    if status:
        q = q.filter(OwnerPayout.status == status.upper())
    return [_payout_row(db, p) for p in q.order_by(OwnerPayout.status.asc(), OwnerPayout.created_at.desc()).all()]


@router.post("/payouts/pay")
def pay_payouts(payload: PayoutPayRequest, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    from backend.routers.admin import _pay_owner_payouts
    rows = db.query(OwnerPayout).filter(OwnerPayout.id.in_(payload.payout_ids or [-1]), OwnerPayout.status == "DUE").all()
    total = _pay_owner_payouts(db, rows, payload.method.upper(), payload.reference, current_user)
    return {"message": f"{len(rows)} payout(s), Rs. {total:,.2f}, recorded as sent.", "amount_npr": total}


class ServicePaymentRequest(BaseModel):
    payment_method: str = "BANK_TRANSFER"
    payment_ref: str


@router.get("/partner-payouts")
def list_partner_payouts(status: Optional[str] = None, current_user: User = Depends(admin_only),
                         db: Session = Depends(get_db)):
    q = db.query(PartnerPayout)
    if status:
        q = q.filter(PartnerPayout.status == status.upper())
    out = []
    for p in q.order_by(PartnerPayout.status.asc(), PartnerPayout.created_at.desc()).all():
        partner = db.query(User).filter(User.id == p.partner_id).first()
        out.append({
            "id": p.id, "partner_type": p.partner_type, "related_id": p.related_id,
            "job_label": notification_emails._service_label(p.partner_type, p.related_id),
            "partner_name": getattr(partner, "full_name", "-"),
            "partner_bank": " / ".join(x for x in [getattr(partner, "bank_name", None), getattr(partner, "bank_account_name", None),
                                                   getattr(partner, "bank_account_number", None)] if x),
            "gross_amount": p.gross_amount, "platform_fee": p.platform_fee, "amount_npr": p.amount_npr,
            "status": p.status, "ready": finance_service.partner_payout_ready(db, p),
            "method": p.method, "reference": p.reference, "paid_at": _d(p.paid_at),
        })
    return out


@router.post("/partner-payouts/pay")
def pay_partner_payouts(payload: PayoutPayRequest, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    ref = _need_ref(payload.reference)
    rows = db.query(PartnerPayout).filter(PartnerPayout.id.in_(payload.payout_ids or [-1]), PartnerPayout.status == "DUE").all()
    if not rows:
        raise HTTPException(status_code=400, detail="No payout is due.")
    not_ready = [p for p in rows if not finance_service.partner_payout_ready(db, p)]
    if not_ready:
        raise HTTPException(status_code=400, detail="Pay only after the trip is delivered / the rental is completed.")
    total = 0.0
    for p in rows:
        finance_service.pay_partner_payout(db, p, method=payload.method.upper(), reference=ref, paid_by=current_user)
        total += float(p.amount_npr or 0)
        create_client_notification(db, user_id=p.partner_id, event_type="PARTNER_PAYOUT",
                                   title=f"Payout sent: Rs. {float(p.amount_npr):,.2f}",
                                   message=f"{notification_emails._service_label(p.partner_type, p.related_id)} — ref {ref}.",
                                   related_type="PAYOUT", related_id=p.id)
    db.commit()
    for p in rows:
        partner = db.query(User).filter(User.id == p.partner_id).first()
        if partner:
            notification_emails.partner_payout_sent(p, partner)
    return {"message": f"{len(rows)} payout(s), Rs. {total:,.2f}, recorded as sent.", "amount_npr": round(total, 2)}


def _submit_service(db: Session, kind: str, item_id: int, payload: ServicePaymentRequest, user: User) -> dict:
    model = DispatchOrder if kind == "FREIGHT" else EquipmentJob
    it = db.query(model).filter(model.id == item_id).first()
    if not it or it.client_id != user.id:
        raise HTTPException(status_code=404, detail="Not found.")
    err = finance_service.freight_payable_error(it) if kind == "FREIGHT" else finance_service.equipment_payable_error(it)
    if err:
        raise HTTPException(status_code=400, detail=err)
    ref = _need_ref(payload.payment_ref)
    finance_service.submit_service_payment(it, payload.payment_method.upper(), ref)
    label = notification_emails._service_label(kind, it.id)
    amount = finance_service.service_amount(kind, it)
    notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title=f"Payment to verify: {label}",
                       message=f"{user.full_name} paid Rs. {amount:,.2f}, ref {ref}.", related_type=kind, related_id=it.id)
    db.commit()
    return {"message": f"Payment reference {ref} submitted for {label}. KTM-WDC will verify it and confirm by email.",
            "client_payment_status": it.client_payment_status}


@router.post("/freight/{order_id}/submit-payment")
def submit_freight_payment(order_id: int, payload: ServicePaymentRequest, current_user: User = Depends(require_user),
                           db: Session = Depends(get_db)):
    return _submit_service(db, "FREIGHT", order_id, payload, current_user)


@router.post("/equipment/{job_id}/submit-payment")
def submit_equipment_payment(job_id: int, payload: ServicePaymentRequest, current_user: User = Depends(require_user),
                             db: Session = Depends(get_db)):
    return _submit_service(db, "EQUIPMENT", job_id, payload, current_user)


# ---------------------------------------------------------------------------
# Refunds & lease close
# ---------------------------------------------------------------------------

@router.get("/refunds")
def list_refunds(status: Optional[str] = None, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    q = db.query(Refund)
    if status:
        q = q.filter(Refund.status == status.upper())
    out = []
    for r in q.order_by(Refund.status.asc(), Refund.created_at.desc()).all():
        out.append({
            "id": r.id, "kind": r.kind, "booking_id": r.booking_id, "client_name": _name(db, r.client_id),
            "amount_due_npr": r.amount_due_npr, "deduction_npr": r.deduction_npr, "deduction_reason": r.deduction_reason,
            "amount_paid_npr": r.amount_paid_npr, "status": r.status, "method": r.method, "reference": r.reference,
            "paid_at": _d(r.paid_at), "created_at": _d(r.created_at),
            "unpaid_bills_npr": finance_service.unpaid_bills_total(db, r.booking_id),
        })
    return out


@router.post("/refunds/{refund_id}/pay")
def pay_refund(refund_id: int, payload: RefundPayRequest, current_user: User = Depends(admin_only),
               db: Session = Depends(get_db)):
    r = db.query(Refund).filter(Refund.id == refund_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Refund not found.")
    if r.status != "DUE":
        raise HTTPException(status_code=400, detail="This refund is already completed.")
    deduction = float(payload.deduction_npr or 0)
    if deduction < 0:
        raise HTTPException(status_code=400, detail="Deduction cannot be negative.")
    if deduction > 0 and not (payload.deduction_reason or "").strip():
        raise HTTPException(status_code=400, detail="Please write the reason for the deduction (the client will see it).")
    if deduction < float(r.amount_due_npr or 0):
        ref = _need_ref(payload.reference)
    else:
        ref = (payload.reference or "").strip() or "FULL-DEDUCTION"
    finance_service.pay_refund(db, r, deduction=deduction, reason=payload.deduction_reason or "",
                               method=payload.method.upper(), reference=ref, paid_by=current_user)
    create_client_notification(db, user_id=r.client_id, event_type="REFUND_PAID",
                               title=f"Refund sent: Rs. {r.amount_paid_npr:,.2f}",
                               message=f"{'Security deposit' if r.kind == 'DEPOSIT' else 'Booking'} refund for #{r.booking_id} "
                                       f"sent via {r.method} (ref {r.reference}).",
                               related_type="BOOKING", related_id=r.booking_id)
    db.commit()
    c = db.query(User).filter(User.id == r.client_id).first()
    if c:
        notification_emails.refund_paid(r, c)
    return {"message": f"Refund of Rs. {r.amount_paid_npr:,.2f} recorded.", "amount_paid_npr": r.amount_paid_npr}


@router.post("/leases/{booking_id}/close")
def close_lease(booking_id: int, payload: Optional[CloseLeaseRequest] = None, current_user: User = Depends(admin_only),
                db: Session = Depends(get_db)):
    b = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="Lease not found.")
    try:
        refund = finance_service.close_lease(db, b, current_user, (payload.note if payload else "") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    create_client_notification(db, user_id=b.client_id, event_type="LEASE_CLOSED",
                               title=f"Lease closed: KWDC-LEASE-{b.id:04d}",
                               message="Your lease is closed." + (" Your deposit refund is being processed." if refund else ""),
                               related_type="BOOKING", related_id=b.id)
    if b.warehouse and b.warehouse.owner_id:
        create_client_notification(db, user_id=b.warehouse.owner_id, event_type="OWNER_LEASE_CLOSED",
                                   title=f"Lease ended at {b.warehouse.title}",
                                   message=f"{b.space_text} is available again.",
                                   related_type="BOOKING", related_id=b.id)
    if b.warehouse:
        from backend.services.tell import tell_incharges
        c0 = b.client
        tell_incharges(db, b.warehouse_id, "SITE_LEASE_ENDED", f"A client's lease ended at {b.warehouse.title}",
                       f"{(c0.company_name or c0.full_name) if c0 else 'The client'}: {b.space_text}. Check that the space is empty.", "BOOKING", b.id)
    db.commit()
    c = db.query(User).filter(User.id == b.client_id).first()
    if c:
        notification_emails.lease_closed(b, c, refund)
    return {"message": f"Lease KWDC-LEASE-{b.id:04d} closed and space released."
                       + (f" Deposit refund #{refund.id} is ready in Finance → Refunds." if refund else ""),
            "refund_id": refund.id if refund else None}


# ---------------------------------------------------------------------------
# Ledger & exports
# ---------------------------------------------------------------------------

def _ledger_query(db: Session, date_from: Optional[str], date_to: Optional[str]):
    q = db.query(FinanceEntry)
    try:
        if date_from:
            q = q.filter(FinanceEntry.created_at >= datetime.fromisoformat(date_from))
        if date_to:
            q = q.filter(FinanceEntry.created_at < datetime.fromisoformat(date_to) + timedelta(days=1))
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must look like 2026-12-31.")
    return q.order_by(FinanceEntry.created_at.desc(), FinanceEntry.id.desc())


@router.get("/ledger")
def ledger(date_from: Optional[str] = None, date_to: Optional[str] = None, limit: int = 500,
           current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    return [{
        "id": e.id, "date": _d(e.created_at), "direction": e.direction, "category": e.category,
        "amount_npr": e.amount_npr, "method": e.method, "reference": e.reference, "party": _name(db, e.party_user_id),
        "booking_id": e.booking_id, "invoice_number": e.invoice_number, "note": e.note,
    } for e in _ledger_query(db, date_from, date_to).limit(max(1, min(limit, 5000))).all()]


def _csv(name: str, header: list, rows: list) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    # BOM so Excel opens the Nepali/Unicode text correctly
    return Response(content="﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/export/{what}.csv")
def export_csv(what: str, date_from: Optional[str] = None, date_to: Optional[str] = None,
               current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    stamp = datetime.utcnow().strftime("%Y%m%d")
    if what == "ledger":
        rows = [[_d(e.created_at), e.direction, e.category, f"{e.amount_npr:.2f}", e.method or "", e.reference or "",
                 _name(db, e.party_user_id), e.booking_id or "", e.invoice_number or "", e.note or ""]
                for e in _ledger_query(db, date_from, date_to).all()]
        return _csv(f"ktmwdc-ledger-{stamp}.csv", ["Date (UTC)", "In/Out", "Category", "Amount NPR", "Method", "Reference",
                                                   "Party", "Booking", "Invoice", "Note"], rows)
    if what == "invoices":
        q = db.query(TaxInvoice).filter(TaxInvoice.fiscal_year.isnot(None)).order_by(TaxInvoice.issued_at.asc())
        rows = [[i.invoice_number, i.fiscal_year, _d(i.issued_at), "Provisional" if i.is_provisional else "Tax invoice",
                 i.buyer_name, i.buyer_pan_vat or "", f"{float(i.taxable_base_amount or 0):.2f}",
                 f"{float(i.vat_13_percent or 0):.2f}", f"{float(i.gross_total_npr or 0):.2f}"] for i in q.all()]
        return _csv(f"ktmwdc-invoices-{stamp}.csv", ["Invoice No.", "Fiscal Year", "Issued (UTC)", "Type", "Buyer",
                                                     "Buyer PAN", "Taxable", "VAT 13%", "Total"], rows)
    if what == "payouts":
        rows = [[r["lease_number"], r["owner_name"], r["owner_bank"], r["period_label"], f"{r['gross_base_rent']:.2f}",
                 f"{r['platform_fee']:.2f}", f"{r['amount_npr']:.2f}", r["status"], r["method"] or "", r["reference"] or "",
                 r["paid_at"] or ""]
                for r in [_payout_row(db, p) for p in db.query(OwnerPayout).order_by(OwnerPayout.created_at).all()]]
        for p in db.query(PartnerPayout).order_by(PartnerPayout.created_at).all():
            rows.append([notification_emails._service_label(p.partner_type, p.related_id), _name(db, p.partner_id), "",
                         "Prepaid job", f"{p.gross_amount:.2f}", f"{p.platform_fee:.2f}", f"{p.amount_npr:.2f}", p.status,
                         p.method or "", p.reference or "", _d(p.paid_at) or ""])
        return _csv(f"ktmwdc-payouts-{stamp}.csv", ["Lease", "Owner", "Owner bank", "Period", "Base rent", "KTM-WDC fee 10%",
                                                    "Owner payout 90%", "Status", "Method", "Reference", "Paid on"], rows)
    raise HTTPException(status_code=404, detail="Unknown export. Use ledger, invoices or payouts.")


@router.post("/run-billing")
def run_billing(current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    res = finance_service.run_daily_billing(db)
    return {"message": f"{res['bills_created']} new rent bill(s) created.", **res}


# ---------------------------------------------------------------------------
# Client bills & documents
# ---------------------------------------------------------------------------

def _bill_row(bill: LeaseBill) -> dict:
    b = bill.booking
    return {
        "id": bill.id, "bill_number": bill.bill_number, "booking_id": bill.booking_id,
        "lease_number": f"KWDC-LEASE-{bill.booking_id:04d}",
        "warehouse_title": getattr(getattr(b, "warehouse", None), "title", ""), "cycle_no": bill.cycle_no,
        "period_start": bill.period_start.strftime("%Y-%m-%d"), "period_end": bill.period_end.strftime("%Y-%m-%d"),
        "due_date": bill.due_date.strftime("%Y-%m-%d"), "amount_npr": bill.amount_npr, "status": bill.status,
        "is_overdue": bill.status == "DUE" and bill.due_date < datetime.utcnow(),
        "payment_reference": bill.payment_reference, "paid_at": _d(bill.paid_at),
        "pdf_url": f"/api/finance/bills/{bill.id}/pdf",
    }


@router.get("/my-bills")
def my_bills(current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    rows = (db.query(LeaseBill).filter(LeaseBill.client_id == current_user.id, LeaseBill.status != "CANCELLED")
            .order_by(LeaseBill.due_date.desc()).all())
    return {"bills": [_bill_row(b) for b in rows], "bank_details": finance_service.company_profile()["bank_details"]}


@router.post("/bills/{bill_id}/submit-payment")
def submit_bill_payment(bill_id: int, payload: BillPaymentRequest, current_user: User = Depends(require_user),
                        db: Session = Depends(get_db)):
    bill = db.query(LeaseBill).filter(LeaseBill.id == bill_id).first()
    if not bill or bill.client_id != current_user.id:
        raise HTTPException(status_code=404, detail="Bill not found.")
    if bill.status != "DUE":
        raise HTTPException(status_code=400, detail="This bill is already paid or waiting for verification.")
    ref = _need_ref(payload.payment_ref)
    finance_service.submit_bill_payment(db, bill, payload.payment_method.upper()[:30], ref)
    notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title=f"Rent payment to verify: {bill.bill_number}",
                       message=f"{current_user.full_name} paid Rs. {bill.amount_npr:,.2f}, ref {ref}.",
                       related_type="BOOKING", related_id=bill.booking_id)
    db.commit()
    notification_emails.payment_reference_submitted(db, bill.booking, current_user, ref, amount=float(bill.amount_npr),
                                                    what=f"Rent bill {bill.bill_number}")
    return {"message": f"Payment reference {ref} submitted for {bill.bill_number}. KTM-WDC will verify it and confirm by email.",
            "status": bill.status}


def _pdf(content: bytes, name: str) -> Response:
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"'})


@router.get("/bills/{bill_id}/pdf")
def bill_pdf(bill_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    bill = db.query(LeaseBill).filter(LeaseBill.id == bill_id).first()
    if not bill or (bill.client_id != current_user.id and current_user.role != UserRole.SUPERADMIN):
        raise HTTPException(status_code=404, detail="Bill not found.")
    client = db.query(User).filter(User.id == bill.client_id).first()
    return _pdf(finance_service.bill_pdf(bill, client), f"KTM-WDC-Rent-Bill-{bill.bill_number}.pdf")


@router.get("/invoices/{invoice_id}/pdf")
def invoice_pdf(invoice_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    inv = db.query(TaxInvoice).filter(TaxInvoice.id == invoice_id).first()
    if not inv or str(inv.invoice_number or "").startswith("DRAFT"):
        raise HTTPException(status_code=404, detail="Invoice not found (an invoice is issued once the payment is confirmed).")
    owner_id = None
    if inv.storage_booking_id and inv.storage_booking:
        owner_id = inv.storage_booking.client_id
    elif inv.lease_bill_id:
        lb = db.query(LeaseBill).filter(LeaseBill.id == inv.lease_bill_id).first()
        owner_id = lb.client_id if lb else None
    elif inv.freight_order_id:
        o = db.query(DispatchOrder).filter(DispatchOrder.id == inv.freight_order_id).first()
        owner_id = o.client_id if o else None
    elif inv.equipment_job_id:
        j = db.query(EquipmentJob).filter(EquipmentJob.id == inv.equipment_job_id).first()
        owner_id = j.client_id if j else None
    if owner_id != current_user.id and current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    kind = "Provisional-Invoice" if inv.is_provisional else "Tax-Invoice"
    return _pdf(finance_service.tax_invoice_pdf(db, inv), f"KTM-WDC-{kind}-{inv.invoice_number}.pdf")


# --------------------------------------------------------------------------- unpaid commission limit
class CommissionRules(BaseModel):
    limits: dict[str, float]               # rupees for each vehicle size, and MACHINE
    grace_days: int


class CommissionPartner(BaseModel):
    limit_npr: Optional[float] = None      # empty = the normal limit
    extra_days: int = 0                    # may work this many days from today even if over the limit; 0 = no


class DepositIn(BaseModel):
    amount_npr: float
    payment_ref: str
    payment_method: str = "BANK_TRANSFER"


@router.post("/deposit")
def add_deposit(payload: DepositIn, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """A truck or machine owner pays a deposit in advance; the commission is cut from it after each finished job."""
    from backend.services import commission_limit as cl, partner_deposit
    if current_user.role not in cl.KIND_OF_ROLE:
        raise HTTPException(status_code=403, detail="Deposits are for truck and machine owners.")
    partner_deposit.submit_topup(db, current_user, payload.amount_npr, payload.payment_ref, payload.payment_method)
    return {"message": "Sent. KTM-WDC will check your payment and add it to your deposit."}


@router.post("/deposits/{partner_id}/refund")
def refund_deposit(partner_id: int, payload: DepositIn, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Finance has sent unused deposit back to the partner."""
    from backend.services import partner_deposit
    u = db.query(User).filter(User.id == partner_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="Partner not found.")
    left = partner_deposit.refund(db, u, payload.amount_npr, payload.payment_ref, payload.payment_method, current_user)
    return {"message": f"Recorded. Rs. {left:,.0f} is left in the deposit."}


@router.get("/commission-limits")
def commission_limits(current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Everyone who owes commission or has their own limit, stopped ones first."""
    from backend.services import commission_limit as cl
    from backend.routers.freight_rates import SIZE_LABEL
    cfg = cl.rules(db)
    from backend.services import partner_deposit
    with_deposit = db.query(PartnerDepositEntry.partner_id).distinct()
    special = db.query(User.id, User.role).filter(
        User.role.in_(list(cl.KIND_OF_ROLE)), (User.commission_limit_npr.isnot(None)) | (User.commission_pass_until.isnot(None))
        | User.id.in_(with_deposit)).all()
    deposits = partner_deposit.balances(db, [i for i, _ in special])
    rows = []
    for role, kind in cl.KIND_OF_ROLE.items():
        ids = set(cl.due_items(db, kind)) | {i for i, r in special if r == role}
        users = {u.id: u for u in db.query(User).filter(User.id.in_(ids)).all()} if ids else {}
        for pid, s in (cl.statuses(db, kind, list(ids)) if ids else {}).items():
            u = users.get(pid)
            if not u or (not s["due_npr"] and not s["own_limit"] and not s["pass_until"] and not deposits.get(pid)):
                continue
            s.pop("_oldest_id")
            rows.append({"partner_id": pid, "name": u.company_name or u.full_name, "phone": u.phone_number,
                         "kind": "Trucks" if kind == cl.FLEET else "Machines",
                         "deposit_npr": deposits.get(pid, 0.0), **s})
    rows.sort(key=lambda r: ({"BLOCKED": 0, "NEAR": 1}.get(r["state"], 2), -r["due_npr"]))
    return {"limits": [{"key": k, "label": SIZE_LABEL.get(k, "Machine (forklift, crane…)"), "npr": cfg["limits"][k]} for k in cl.DEFAULT_LIMITS],
            "grace_days": cfg["grace_days"],
            "deposits_npr": round(sum(deposits.values()), 2), "total_due_npr": round(sum(r["due_npr"] for r in rows), 2), "blocked": sum(1 for r in rows if r["blocked"]), "partners": rows}


@router.put("/commission-limits/rules")
def set_commission_rules(payload: CommissionRules, current_user: User = Depends(admin_only), db: Session = Depends(get_db)):
    from backend.services.fare_service import get_platform_config
    from backend.services import commission_limit as cl
    if (set(payload.limits) != set(cl.DEFAULT_LIMITS) or not all(0 <= v <= 10_000_000 for v in payload.limits.values())
            or not 0 <= payload.grace_days <= 365):
        raise HTTPException(status_code=400, detail="Enter an amount of 0 or more, and 0 to 365 days.")
    cfg = get_platform_config(db)
    cfg.commission_limits_json = json.dumps({k: round(v, 2) for k, v in payload.limits.items()})
    cfg.commission_grace_days = payload.grace_days
    db.commit()
    return {"message": "Saved for everyone."}


@router.put("/commission-limits/partners/{partner_id}")
def set_partner_commission_limit(partner_id: int, payload: CommissionPartner, current_user: User = Depends(admin_only),
                                 db: Session = Depends(get_db)):
    from datetime import datetime, timedelta
    from backend.services import commission_limit as cl
    u = db.query(User).filter(User.id == partner_id).first()
    if not u or u.role not in cl.KIND_OF_ROLE:
        raise HTTPException(status_code=404, detail="Truck or machine owner not found.")
    if (payload.limit_npr is not None and not 0 <= payload.limit_npr <= 10_000_000) or not 0 <= payload.extra_days <= 90:
        raise HTTPException(status_code=400, detail="Enter an amount of 0 or more, and 0 to 90 extra days.")
    u.commission_limit_npr = payload.limit_npr
    u.commission_pass_until = datetime.utcnow() + timedelta(days=payload.extra_days) if payload.extra_days else None
    told = ([f"Your limit is now Rs. {payload.limit_npr:,.0f}."] if payload.limit_npr is not None else []) + (
        [f"You have {payload.extra_days} extra day{'' if payload.extra_days == 1 else 's'} to pay."] if payload.extra_days else [])
    create_client_notification(db, u.id, "COMMISSION_LIMIT", "Your commission limit was changed", " ".join(told) or "The normal limit applies again.")
    db.commit()
    s = cl.status_for(db, cl.KIND_OF_ROLE[u.role], u.id)
    return {"message": f"Saved for {u.company_name or u.full_name}.", "status": s}
