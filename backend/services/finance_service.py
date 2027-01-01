"""
KTM-WDC finance core (Phase 2).

- Company profile: until COMPANY_VAT_REGISTERED + COMPANY_PAN + COMPANY_LEGAL_NAME are set, every
  invoice is PROVISIONAL (series PRV) and clearly says it is not an IRD tax invoice.
- Invoice numbers: KWDC-<PRV|INV>-<fiscal year>-<00001>, one running counter per series and
  Nepali fiscal year (starts 1 Shrawan, approx. 16/17 July). Numbers are given only when money is
  actually received, so cancelled bookings never leave gaps.
- Monthly bills: MONTHLY leases get a bill for every month after the first (month 1 is paid in
  advance). Bills appear 5 days before the due date. Unpaid bills past due feed the existing
  60-day lien engine through booking.overdue_since.
- Ledger: every confirmed receipt (IN) and payment made (OUT) is one FinanceEntry row.
- Owner payouts: 90% of the VAT-exclusive rent collected becomes an OwnerPayout (DUE -> PAID).
- Refunds: security deposit at lease close, or a paid booking that is rejected.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import (
    BookingStatus, CommissionPayment, FinanceEntry, InvoiceSequence, LeaseBill, OwnerPayout,
    PaymentStatus, Refund, StockInsurancePolicy, TaxInvoice, User, WarehouseRequest,
)

log = logging.getLogger("kwdc.finance")

PAID_ADVANCE = ("VERIFIED", "PAID")
BILL_LEAD_DAYS = 5


def _naive(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def utcnow() -> datetime:
    return datetime.utcnow()


# ---------------------------------------------------------------------------
# Company profile & invoice numbering
# ---------------------------------------------------------------------------

def company_profile() -> dict:
    registered = bool(settings.COMPANY_VAT_REGISTERED and settings.COMPANY_PAN and settings.COMPANY_LEGAL_NAME)
    return {
        "name": settings.COMPANY_LEGAL_NAME or "KTM-WDC (company registration in progress)",
        "pan": settings.COMPANY_PAN or "Registration pending",
        "address": settings.COMPANY_ADDRESS or "Kathmandu, Nepal",
        "phone": settings.COMPANY_PHONE,
        "bank_details": settings.COMPANY_BANK_DETAILS,
        "registered": registered,
        "series": "INV" if registered else "PRV",
    }


def fiscal_year_label(dt: Optional[datetime] = None) -> str:
    """Nepali fiscal year (1 Shrawan to end of Asar), e.g. 2083-84. Shrawan 1 is taken as 16 July."""
    dt = _naive(dt) or utcnow()
    start_bs = dt.year + 57 if (dt.month, dt.day) >= (7, 16) else dt.year + 56
    return f"{start_bs}-{(start_bs + 1) % 100:02d}"


def next_invoice_number(db: Session, when: Optional[datetime] = None) -> tuple[str, str]:
    profile = company_profile()
    fy = fiscal_year_label(when)
    for _ in range(5):
        row = (db.query(InvoiceSequence)
               .filter(InvoiceSequence.series == profile["series"], InvoiceSequence.fiscal_year == fy)
               .with_for_update().first())
        if not row:
            try:
                with db.begin_nested():
                    row = InvoiceSequence(series=profile["series"], fiscal_year=fy, last_number=0)
                    db.add(row)
            except IntegrityError:
                continue
        row.last_number = int(row.last_number or 0) + 1
        db.flush()
        return f"KWDC-{profile['series']}-{fy}-{row.last_number:05d}", fy
    raise RuntimeError("Could not allocate an invoice number")


def _qr_payload(number: str, buyer_pan: Optional[str], taxable: float, vat: float, total: float, when: datetime) -> str:
    p = company_profile()
    return (f"KTM-WDC|{'IRD_NEPAL:VAT' if p['registered'] else 'PROVISIONAL'}|INV:{number}|SELLER:{p['pan']}|"
            f"BUYER:{buyer_pan or 'UNREGISTERED'}|TAXABLE:{taxable:.2f}|VAT13:{vat:.2f}|TOTAL:{total:.2f}|"
            f"TS:{when.strftime('%Y%m%d%H%M%S')}")


def _stamp_invoice(db: Session, inv: TaxInvoice) -> TaxInvoice:
    """Give an invoice its official running number (once) and current company details."""
    now = utcnow()
    p = company_profile()
    if not inv.fiscal_year:
        number, fy = next_invoice_number(db, now)
        inv.invoice_number = number
        inv.fiscal_year = fy
        inv.issued_at = now
    inv.seller_name = p["name"]
    inv.seller_pan_vat = p["pan"]
    inv.is_provisional = not p["registered"]
    inv.payment_status = PaymentStatus.PAID
    inv.qr_payload = _qr_payload(inv.invoice_number, inv.buyer_pan_vat, float(inv.taxable_base_amount or 0),
                                 float(inv.vat_13_percent or 0), float(inv.gross_total_npr or 0), inv.issued_at or now)
    return inv


def finalize_booking_invoice(db: Session, booking: WarehouseRequest) -> Optional[TaxInvoice]:
    inv = booking.invoice
    if not inv:
        total = round(float(booking.total_monthly_bill or 0), 2)
        taxable = round(total / 1.13, 2)
        client = booking.client
        inv = TaxInvoice(
            invoice_number=f"DRAFT-BK-{booking.id:05d}", storage_booking_id=booking.id,
            buyer_name=getattr(client, "full_name", "Client"), buyer_pan_vat=getattr(client, "kyc_pan_vat", None),
            taxable_base_amount=taxable, kwdc_admin_margin=0.0, vat_13_percent=round(total - taxable, 2),
            gross_total_npr=total, qr_payload="-", payment_status=PaymentStatus.UNPAID,
        )
        db.add(inv)
        db.flush()
        booking.invoice = inv
    return _stamp_invoice(db, inv)


def tax_invoice_pdf(db: Session, inv: TaxInvoice) -> bytes:
    from backend.services.pdf_documents import invoice_pdf
    p = company_profile()
    provisional = inv.is_provisional if inv.is_provisional is not None else not p["registered"]
    paid = str(getattr(inv.payment_status, "value", inv.payment_status) or "").upper() == "PAID"
    desc = "KTM-WDC services"
    if inv.storage_booking_id and inv.storage_booking:
        b = inv.storage_booking
        desc = (f"Warehouse storage — {getattr(b.warehouse, 'title', 'KTM-WDC facility')} "
                f"({b.space_text}), lease KWDC-LEASE-{b.id:04d}, first payment")
    elif inv.lease_bill_id:
        bill = db.query(LeaseBill).filter(LeaseBill.id == inv.lease_bill_id).first()
        if bill:
            b = bill.booking
            desc = (f"Warehouse storage rent {bill.period_start.strftime('%d %b %Y')} – {bill.period_end.strftime('%d %b %Y')} "
                    f"— {getattr(getattr(b, 'warehouse', None), 'title', 'KTM-WDC facility')}, bill {bill.bill_number}")
    elif inv.freight_order_id:
        desc = f"Freight transport, order FRT-2083-{inv.freight_order_id:04d} (zero-VAT trip fare)"
    elif getattr(inv, "equipment_job_id", None):
        desc = f"Heavy equipment rental, job EQJOB-2083-{inv.equipment_job_id:04d}"
    title = "PROVISIONAL INVOICE" if provisional else "TAX INVOICE"
    note = ("KTM-WDC is completing company and VAT registration. This is a provisional invoice / payment receipt "
            "and NOT an IRD tax invoice. A tax invoice will be issued once registration is complete. "
            "Amounts are VAT-inclusive." if provisional else
            "Amounts are VAT-inclusive. The refundable security deposit is not part of this tax invoice.")
    return invoice_pdf(
        title, inv.invoice_number, inv.issued_at or utcnow(), inv.buyer_name, inv.buyer_pan_vat,
        [(desc, float(inv.gross_total_npr or 0))], float(inv.taxable_base_amount or 0),
        float(inv.vat_13_percent or 0), float(inv.gross_total_npr or 0), "PAID" if paid else "UNPAID",
        qr_payload=inv.qr_payload if inv.qr_payload and inv.qr_payload != "-" else None, note=note,
        seller_name=p["name"] if provisional or not inv.seller_name else inv.seller_name,
        seller_pan=p["pan"] if provisional or not inv.seller_pan_vat else inv.seller_pan_vat,
    )


def bill_pdf(bill: LeaseBill, client: User) -> bytes:
    from backend.services.pdf_documents import invoice_pdf
    p = company_profile()
    total = round(float(bill.amount_npr or 0), 2)
    taxable = round(total / 1.13, 2)
    wh = getattr(bill.booking, "warehouse", None)
    note = "This is a rent bill (payment request), not a tax invoice. A receipt invoice is emailed when payment is confirmed."
    if p["bank_details"]:
        note += f" Pay to: {p['bank_details']}. Use the bill number {bill.bill_number} as payment remark."
    return invoice_pdf(
        "RENT BILL", bill.bill_number, bill.created_at or utcnow(), client.full_name,
        getattr(client, "kyc_pan_vat", None),
        [(f"Storage rent {bill.period_start.strftime('%d %b %Y')} – {bill.period_end.strftime('%d %b %Y')} — "
          f"{getattr(wh, 'title', 'KTM-WDC facility')} ({getattr(bill.booking, 'space_text', '')})", total)],
        taxable, round(total - taxable, 2), total, f"DUE {bill.due_date.strftime('%d %b %Y')}", note=note,
        seller_name=p["name"], seller_pan=p["pan"],
    )


# ---------------------------------------------------------------------------
# Ledger, payouts
# ---------------------------------------------------------------------------

def record_entry(db: Session, direction: str, category: str, amount: float, *, method: str = None,
                 reference: str = None, party_user_id: int = None, booking_id: int = None,
                 related_type: str = None, related_id: int = None, invoice_number: str = None,
                 note: str = None, recorded_by_id: int = None) -> Optional[FinanceEntry]:
    if not amount or float(amount) <= 0:
        return None
    e = FinanceEntry(direction=direction, category=category, amount_npr=round(float(amount), 2), method=method,
                     reference=(reference or "")[:120] or None, party_user_id=party_user_id, booking_id=booking_id,
                     related_type=related_type, related_id=related_id, invoice_number=invoice_number,
                     note=(note or "")[:255] or None, recorded_by_id=recorded_by_id)
    db.add(e)
    return e


def create_owner_payout(db: Session, booking: WarehouseRequest, source_key: str, base_rent: float,
                        period_label: str, bill_id: Optional[int] = None) -> Optional[OwnerPayout]:
    wh = booking.warehouse
    if not wh or not wh.owner_id or not base_rent:
        return None
    if db.query(OwnerPayout.id).filter(OwnerPayout.source_key == source_key).first():
        return None
    fee = round(float(base_rent) * 0.10, 2)
    p = OwnerPayout(owner_id=wh.owner_id, booking_id=booking.id, lease_bill_id=bill_id, source_key=source_key,
                    period_label=period_label, gross_base_rent=round(float(base_rent), 2), platform_fee=fee,
                    amount_npr=round(float(base_rent) - fee, 2), status="DUE")
    db.add(p)
    return p


def advance_payout_on_activation(db: Session, booking: WarehouseRequest) -> None:
    """Called when a lease becomes active: the first period's rent is already collected."""
    start = _naive(booking.lease_start_date) or utcnow()
    dtype = (getattr(booking, "booking_duration_type", "MONTHLY") or "MONTHLY").upper()
    end = start + timedelta(days=30 if dtype == "MONTHLY" else int(getattr(booking, "duration_days", 30) or 30))
    create_owner_payout(db, booking, f"booking:{booking.id}:advance", float(booking.monthly_base_rent or 0),
                        f"{start.strftime('%d %b %Y')} – {end.strftime('%d %b %Y')}")


# ---------------------------------------------------------------------------
# Booking advance payment
# ---------------------------------------------------------------------------

def confirm_booking_payment(db: Session, booking: WarehouseRequest, *, method: str, reference: str,
                            verified_by: Optional[User] = None) -> None:
    """Admin verification or gateway success for the booking's first payment (rent + deposit)."""
    now = datetime.now(timezone.utc)
    already = db.query(FinanceEntry.id).filter(FinanceEntry.category == "BOOKING_ADVANCE",
                                               FinanceEntry.booking_id == booking.id).first()
    booking.advance_payment_status = "VERIFIED"
    booking.payment_verified_at = now
    if verified_by:
        booking.payment_verified_by_id = verified_by.id
    if reference:
        booking.payment_reference = reference[:120]
    if float(getattr(booking, "security_deposit_npr", 0.0) or 0.0) > 0 and booking.deposit_status in (None, "NONE", "DUE"):
        booking.deposit_status = "HELD"
    if already:
        return
    inv = finalize_booking_invoice(db, booking)
    record_entry(db, "IN", "BOOKING_ADVANCE", float(booking.total_monthly_bill or 0), method=method, reference=reference,
                 party_user_id=booking.client_id, booking_id=booking.id, related_type="BOOKING", related_id=booking.id,
                 invoice_number=inv.invoice_number if inv else None, recorded_by_id=getattr(verified_by, "id", None))
    record_entry(db, "IN", "DEPOSIT_RECEIVED", float(getattr(booking, "security_deposit_npr", 0) or 0), method=method,
                 reference=reference, party_user_id=booking.client_id, booking_id=booking.id, related_type="BOOKING",
                 related_id=booking.id, note="Refundable security deposit (held, not revenue)",
                 recorded_by_id=getattr(verified_by, "id", None))


def reject_booking_payment(db: Session, booking: WarehouseRequest, note: str = "") -> None:
    booking.advance_payment_status = "PAYMENT_DUE"
    booking.payment_submitted_at = None


# ---------------------------------------------------------------------------
# Monthly bills
# ---------------------------------------------------------------------------

def ensure_due_bills(db: Session, now: Optional[datetime] = None) -> list[LeaseBill]:
    """Create bills that are due within BILL_LEAD_DAYS (or already overdue) for active MONTHLY leases."""
    now = _naive(now) or utcnow()
    created = []
    leases = db.query(WarehouseRequest).filter(
        WarehouseRequest.status == BookingStatus.ACTIVE_LEASED,
        WarehouseRequest.lease_start_date.isnot(None), WarehouseRequest.lease_end_date.isnot(None),
    ).all()
    for b in leases:
        if (getattr(b, "booking_duration_type", "MONTHLY") or "MONTHLY").upper() != "MONTHLY" or b.is_forfeited:
            continue
        start, end = _naive(b.lease_start_date), _naive(b.lease_end_date)
        existing = {c for (c,) in db.query(LeaseBill.cycle_no).filter(LeaseBill.booking_id == b.id).all()}
        cycle = 1
        while True:
            due = start + timedelta(days=30 * cycle)
            if end - due <= timedelta(days=5 * (int(b.duration_value or 0) // 12)):
                break                                   # the last 5 days of a year are not billed
            if due >= end or due - now > timedelta(days=BILL_LEAD_DAYS):
                break
            if cycle not in existing:
                bill = LeaseBill(bill_number=f"BILL-{b.id:04d}-{cycle:02d}", booking_id=b.id, client_id=b.client_id,
                                 cycle_no=cycle, period_start=due, period_end=min(due + timedelta(days=30), end),
                                 due_date=due, amount_npr=round(float(b.total_monthly_bill or 0), 2), status="DUE")
                db.add(bill)
                created.append(bill)
            cycle += 1
    if created:
        db.flush()
    return created


def refresh_overdue_state(db: Session, booking: WarehouseRequest, now: Optional[datetime] = None) -> None:
    """Point booking.overdue_since at the oldest unpaid past-due bill (lien engine input), or clear it."""
    now = _naive(now) or utcnow()
    oldest = (db.query(LeaseBill).filter(LeaseBill.booking_id == booking.id, LeaseBill.status.in_(["DUE", "SUBMITTED"]),
                                         LeaseBill.due_date < now)
              .order_by(LeaseBill.due_date.asc()).first())
    if oldest:
        if not booking.overdue_since or _naive(booking.overdue_since) > oldest.due_date:
            booking.overdue_since = oldest.due_date
            booking.default_countdown_deadline = oldest.due_date + timedelta(days=60)
    elif booking.overdue_since and not booking.is_forfeited:
        booking.overdue_since = None
        booking.default_countdown_deadline = None
        booking.last_reminder_stage = None
        booking.is_gate_frozen = False
        booking.advance_payment_status = "VERIFIED"


def mark_overdue_bills(db: Session, now: Optional[datetime] = None) -> int:
    now = _naive(now) or utcnow()
    ids = {bid for (bid,) in db.query(LeaseBill.booking_id).filter(LeaseBill.status == "DUE", LeaseBill.due_date < now).distinct()}
    for b in db.query(WarehouseRequest).filter(WarehouseRequest.id.in_(ids)).all() if ids else []:
        refresh_overdue_state(db, b, now)
    return len(ids)


def submit_bill_payment(db: Session, bill: LeaseBill, method: str, reference: str) -> None:
    bill.status = "SUBMITTED"
    bill.payment_method = method
    bill.payment_reference = reference[:120]
    bill.submitted_at = utcnow()


def confirm_bill_payment(db: Session, bill: LeaseBill, *, method: str, reference: str,
                         verified_by: Optional[User] = None) -> Optional[TaxInvoice]:
    if bill.status == "PAID":
        return db.query(TaxInvoice).filter(TaxInvoice.lease_bill_id == bill.id).first()
    booking = bill.booking
    client = db.query(User).filter(User.id == bill.client_id).first()
    bill.status = "PAID"
    bill.payment_method = method
    bill.payment_reference = (reference or bill.payment_reference or "")[:120]
    bill.paid_at = utcnow()
    bill.verified_by_id = getattr(verified_by, "id", None)
    total = round(float(bill.amount_npr or 0), 2)
    taxable = round(total / 1.13, 2)
    inv = TaxInvoice(invoice_number=f"DRAFT-BILL-{bill.id:05d}", lease_bill_id=bill.id,
                     buyer_name=getattr(client, "full_name", "Client"), buyer_pan_vat=getattr(client, "kyc_pan_vat", None),
                     taxable_base_amount=taxable, kwdc_admin_margin=0.0, vat_13_percent=round(total - taxable, 2),
                     gross_total_npr=total, qr_payload="-", payment_status=PaymentStatus.UNPAID)
    db.add(inv)
    db.flush()
    _stamp_invoice(db, inv)
    record_entry(db, "IN", "LEASE_BILL", total, method=method, reference=bill.payment_reference,
                 party_user_id=bill.client_id, booking_id=bill.booking_id, related_type="LEASE_BILL", related_id=bill.id,
                 invoice_number=inv.invoice_number, recorded_by_id=getattr(verified_by, "id", None))
    if booking:
        create_owner_payout(db, booking, f"bill:{bill.id}", taxable,  # 90% of what this bill collected, excl. VAT
                            f"{bill.period_start.strftime('%d %b %Y')} – {bill.period_end.strftime('%d %b %Y')}", bill.id)
        refresh_overdue_state(db, booking)
    return inv


# ---------------------------------------------------------------------------
# Lease close, refunds
# ---------------------------------------------------------------------------

def unpaid_bills_total(db: Session, booking_id: int) -> float:
    rows = db.query(LeaseBill).filter(LeaseBill.booking_id == booking_id, LeaseBill.status.in_(["DUE", "SUBMITTED"])).all()
    return round(sum(float(r.amount_npr or 0) for r in rows), 2)


def close_lease(db: Session, booking: WarehouseRequest, closed_by: User, note: str = "") -> Optional[Refund]:
    now = utcnow()
    if booking.status != BookingStatus.ACTIVE_LEASED:
        raise ValueError("Only an active lease can be closed.")
    booking.status = BookingStatus.COMPLETED
    if not booking.lease_end_date or _naive(booking.lease_end_date) > now:
        booking.lease_end_date = now
    wh = booking.warehouse
    if wh:
        wh.available_sqft = min(float(wh.total_sqft or 0), float(wh.available_sqft or 0) + float(booking.allocated_billed_sqft or 0))
    for bill in db.query(LeaseBill).filter(LeaseBill.booking_id == booking.id, LeaseBill.status == "DUE",
                                           LeaseBill.due_date > now).all():
        bill.status = "CANCELLED"
    dep = float(getattr(booking, "security_deposit_npr", 0) or 0)
    refund = None
    if dep > 0 and booking.deposit_status in ("HELD", "DUE", None):
        if not db.query(Refund.id).filter(Refund.booking_id == booking.id, Refund.kind == "DEPOSIT").first():
            owed = unpaid_bills_total(db, booking.id)
            refund = Refund(kind="DEPOSIT", booking_id=booking.id, client_id=booking.client_id, amount_due_npr=dep,
                            deduction_npr=min(dep, owed),
                            deduction_reason=f"Unpaid rent bills Rs. {owed:,.2f}" if owed else None, status="DUE")
            db.add(refund)
        booking.deposit_status = "REFUND_DUE"
    return refund


def create_booking_refund(db: Session, booking: WarehouseRequest, reason: str = "") -> Optional[Refund]:
    if (booking.advance_payment_status or "").upper() not in PAID_ADVANCE:
        return None
    if db.query(Refund.id).filter(Refund.booking_id == booking.id, Refund.kind == "BOOKING").first():
        return None
    amount = round(float(booking.total_monthly_bill or 0) + float(getattr(booking, "security_deposit_npr", 0) or 0), 2)
    r = Refund(kind="BOOKING", booking_id=booking.id, client_id=booking.client_id, amount_due_npr=amount,
               deduction_npr=0.0, deduction_reason=reason or None, status="DUE")
    db.add(r)
    if float(getattr(booking, "security_deposit_npr", 0) or 0) > 0:
        booking.deposit_status = "REFUND_DUE"
    return r


def pay_refund(db: Session, refund: Refund, *, deduction: float, reason: str, method: str, reference: str,
               paid_by: User) -> Refund:
    deduction = max(0.0, min(float(deduction or 0), float(refund.amount_due_npr)))
    refund.deduction_npr = round(deduction, 2)
    refund.deduction_reason = (reason or refund.deduction_reason or "")[:255] or None
    refund.amount_paid_npr = round(float(refund.amount_due_npr) - deduction, 2)
    refund.status = "PAID"
    refund.method = method
    refund.reference = (reference or "")[:120]
    refund.paid_at = utcnow()
    refund.paid_by_id = paid_by.id
    booking = db.query(WarehouseRequest).filter(WarehouseRequest.id == refund.booking_id).first()
    record_entry(db, "OUT", "DEPOSIT_REFUND" if refund.kind == "DEPOSIT" else "BOOKING_REFUND", refund.amount_paid_npr,
                 method=method, reference=reference, party_user_id=refund.client_id, booking_id=refund.booking_id,
                 related_type="REFUND", related_id=refund.id,
                 note=f"Deduction Rs. {deduction:,.2f}: {reason}" if deduction else None, recorded_by_id=paid_by.id)
    if booking and float(getattr(booking, "security_deposit_npr", 0) or 0) > 0:
        if refund.amount_paid_npr <= 0:
            booking.deposit_status = "FORFEITED"
        elif deduction > 0:
            booking.deposit_status = "PARTIALLY_REFUNDED"
        else:
            booking.deposit_status = "REFUNDED"
    return refund


def pay_owner_payout(db: Session, payout: OwnerPayout, *, method: str, reference: str, paid_by: User) -> OwnerPayout:
    if payout.status == "PAID":
        return payout
    payout.status = "PAID"
    payout.method = method
    payout.reference = (reference or "")[:120]
    payout.paid_at = utcnow()
    payout.paid_by_id = paid_by.id
    record_entry(db, "OUT", "OWNER_PAYOUT", payout.amount_npr, method=method, reference=reference,
                 party_user_id=payout.owner_id, booking_id=payout.booking_id, related_type="OWNER_PAYOUT",
                 related_id=payout.id, note=payout.period_label, recorded_by_id=paid_by.id)
    return payout


# ---------------------------------------------------------------------------
# Insurance premium & partner commission
# ---------------------------------------------------------------------------

def confirm_premium(db: Session, policy: StockInsurancePolicy, *, method: str, reference: str,
                    verified_by: Optional[User] = None) -> None:
    if (policy.payment_status or "").upper() == "PAID" and db.query(FinanceEntry.id).filter(
            FinanceEntry.category == "INSURANCE_PREMIUM", FinanceEntry.related_id == policy.id).first():
        return
    policy.payment_status = "PAID"
    if reference:
        policy.payment_ref = reference[:120]
    record_entry(db, "IN", "INSURANCE_PREMIUM", float(policy.total_payable_npr or 0), method=method,
                 reference=policy.payment_ref, party_user_id=policy.client_id, booking_id=policy.booking_id,
                 related_type="INSURANCE", related_id=policy.id, recorded_by_id=getattr(verified_by, "id", None))


def verify_commission(db: Session, cp: CommissionPayment, approve: bool, admin: User, note: str = "") -> None:
    from backend.models import DispatchOrder, EquipmentJob
    cp.status = "VERIFIED" if approve else "REJECTED"
    cp.admin_note = (note or "")[:255] or None
    cp.verified_at = utcnow()
    cp.verified_by_id = admin.id
    if not approve:
        return
    ids = json.loads(cp.item_ids_json or "[]")
    model = DispatchOrder if cp.partner_type == "FLEET" else EquipmentJob
    now = datetime.now(timezone.utc)
    for item in db.query(model).filter(model.id.in_(ids)).all() if ids else []:
        item.commission_settled = True
        if hasattr(item, "commission_settled_at"):
            item.commission_settled_at = now
    record_entry(db, "IN", f"{cp.partner_type}_COMMISSION", cp.amount_npr, method=cp.method, reference=cp.reference,
                 party_user_id=cp.partner_id, related_type="COMMISSION", related_id=cp.id, recorded_by_id=admin.id)


def pending_commission_item_ids(db: Session, partner_type: str, partner_id: int) -> set:
    ids = set()
    for cp in db.query(CommissionPayment).filter(CommissionPayment.partner_type == partner_type,
                                                 CommissionPayment.partner_id == partner_id,
                                                 CommissionPayment.status == "SUBMITTED").all():
        ids.update(json.loads(cp.item_ids_json or "[]"))
    return ids


# ---------------------------------------------------------------------------
# Freight fare & machinery rental prepaid to KTM-WDC
# ---------------------------------------------------------------------------

def service_amount(kind: str, item) -> float:
    if kind == "FREIGHT":
        return round(float(item.base_freight_tariff or item.client_offered_fare_npr or item.total_fare_npr or 0), 2)
    return round(float(item.total_cost_npr or 0), 2)


def freight_payable_error(order) -> Optional[str]:
    st = str(getattr(order.status, "value", order.status))
    if st == "CANCELLED":
        return "This freight order was cancelled."
    if not order.fleet_partner_id or st == "REQUESTED":
        return "The fare can be paid once a carrier has accepted the order."
    if (order.client_payment_status or "UNPAID") == "PAID":
        return "This fare is already paid."
    if order.client_payment_status == "CASH_COLLECTED":
        return "The driver already collected this fare in cash."
    if order.client_payment_status == "SUBMITTED":
        return "A payment for this order is already waiting for verification."
    return None


def mark_cash_collected(order) -> None:
    """COD: the driver/rider took the fare in cash. KTM-WDC received nothing, so the partner still owes the commission."""
    st = order.client_payment_status or "UNPAID"
    if st == "PAID":
        raise ValueError("This trip is PREPAID to KTM-WDC. Do not collect cash.")
    if st == "SUBMITTED":
        raise ValueError("The client has paid online / by bank and it is being verified. Do not collect cash.")
    if st == "CASH_COLLECTED":
        return
    if str(getattr(order.status, "value", order.status)) in ("REQUESTED", "CANCELLED"):
        raise ValueError("This trip is not active.")
    order.client_payment_status = "CASH_COLLECTED"
    order.client_payment_method = "CASH"
    order.client_paid_at = utcnow()


def equipment_payable_error(job) -> Optional[str]:
    if (job.status or "").upper() == "CANCELLED":
        return "This rental was cancelled."
    if (job.client_payment_status or "UNPAID") == "PAID":
        return "This rental is already paid."
    if job.client_payment_status == "SUBMITTED":
        return "A payment for this rental is already waiting for verification."
    return None


def submit_service_payment(item, method: str, reference: str) -> None:
    item.client_payment_status = "SUBMITTED"
    item.client_payment_method = (method or "BANK_TRANSFER")[:30]
    item.client_payment_ref = (reference or "")[:120]


def reject_service_payment(item) -> None:
    item.client_payment_status = "UNPAID"
    item.client_payment_ref = None


def _service_invoice(db: Session, kind: str, item, client: Optional[User]) -> TaxInvoice:
    if kind == "FREIGHT":
        inv = db.query(TaxInvoice).filter(TaxInvoice.freight_order_id == item.id).first()
        total = service_amount("FREIGHT", item)
        taxable, vat = total, 0.0                     # freight fare is zero-VAT on this platform
        draft = f"DRAFT-FR-{item.id:05d}"
    else:
        inv = db.query(TaxInvoice).filter(TaxInvoice.equipment_job_id == item.id).first()
        total = service_amount("EQUIPMENT", item)
        vat = round(float(item.vat_13_percent or 0), 2)
        taxable = round(total - vat, 2)
        draft = f"DRAFT-EQ-{item.id:05d}"
    if not inv:
        inv = TaxInvoice(invoice_number=draft, buyer_name=getattr(client, "company_name", None) or getattr(client, "full_name", "Client"),
                         buyer_pan_vat=getattr(client, "kyc_pan_vat", None), taxable_base_amount=taxable,
                         kwdc_admin_margin=0.0, vat_13_percent=vat, gross_total_npr=total, qr_payload="-",
                         payment_status=PaymentStatus.UNPAID)
        if kind == "FREIGHT":
            inv.freight_order_id = item.id
        else:
            inv.equipment_job_id = item.id
        db.add(inv)
        db.flush()
    return _stamp_invoice(db, inv)


def confirm_service_payment(db: Session, kind: str, item, *, method: str, reference: str,
                            verified_by: Optional[User] = None) -> Optional[TaxInvoice]:
    """kind FREIGHT (DispatchOrder) or EQUIPMENT (EquipmentJob). Idempotent."""
    from backend.models import PartnerPayout
    category = "FREIGHT_FARE" if kind == "FREIGHT" else "EQUIPMENT_RENTAL"
    if db.query(FinanceEntry.id).filter(FinanceEntry.category == category, FinanceEntry.related_id == item.id).first():
        item.client_payment_status = "PAID"
        return (db.query(TaxInvoice).filter(TaxInvoice.freight_order_id == item.id).first() if kind == "FREIGHT"
                else db.query(TaxInvoice).filter(TaxInvoice.equipment_job_id == item.id).first())
    client = db.query(User).filter(User.id == item.client_id).first()
    item.client_payment_status = "PAID"
    item.client_payment_method = (method or "BANK_TRANSFER")[:30]
    if reference:
        item.client_payment_ref = reference[:120]
    item.client_paid_at = utcnow()
    inv = _service_invoice(db, kind, item, client)
    total = service_amount(kind, item)
    record_entry(db, "IN", category, total, method=method, reference=item.client_payment_ref, party_user_id=item.client_id,
                 related_type=kind, related_id=item.id, invoice_number=inv.invoice_number,
                 recorded_by_id=getattr(verified_by, "id", None))
    # KTM-WDC now holds the money: its commission is settled, and the partner's share becomes a payout.
    from backend.services import partner_deposit
    partner_deposit.give_back_commission(db, "FLEET" if kind == "FREIGHT" else "EQUIPMENT", item.id)
    if kind == "FREIGHT":
        partner_id = item.fleet_partner_id
        fee = round(float(item.kwdc_margin_amount or 0), 2)
        gross = total
    else:
        eq = item.equipment
        partner_id = eq.owner_id if eq else None
        fee = round(float(item.platform_fee_npr or 0), 2)
        gross = round(float(item.base_cost_npr or 0), 2)
    item.commission_settled = True
    if hasattr(item, "commission_settled_at"):
        item.commission_settled_at = datetime.now(timezone.utc)
    key = f"{kind.lower()}:{item.id}"
    if partner_id and not db.query(PartnerPayout.id).filter(PartnerPayout.source_key == key).first():
        db.add(PartnerPayout(partner_type=kind, partner_id=partner_id, related_id=item.id, source_key=key,
                             gross_amount=gross, platform_fee=fee, amount_npr=round(max(0.0, gross - fee), 2), status="DUE"))
    return inv


def partner_payout_ready(db: Session, p) -> bool:
    """A prepaid job's payout can be paid once the work is done."""
    from backend.models import DispatchOrder, EquipmentJob
    if p.partner_type == "FREIGHT":
        o = db.query(DispatchOrder).filter(DispatchOrder.id == p.related_id).first()
        return bool(o and str(getattr(o.status, "value", o.status)) == "DELIVERED")
    j = db.query(EquipmentJob).filter(EquipmentJob.id == p.related_id).first()
    return bool(j and (j.status or "").upper() == "COMPLETED")


def pay_partner_payout(db: Session, p, *, method: str, reference: str, paid_by: User):
    if p.status == "PAID":
        return p
    p.status = "PAID"
    p.method = method
    p.reference = (reference or "")[:120]
    p.paid_at = utcnow()
    p.paid_by_id = paid_by.id
    record_entry(db, "OUT", f"{p.partner_type}_PARTNER_PAYOUT", p.amount_npr, method=method, reference=reference,
                 party_user_id=p.partner_id, related_type="PARTNER_PAYOUT", related_id=p.id,
                 note=f"{'Trip FRT-2083-' if p.partner_type == 'FREIGHT' else 'Rental EQJOB-2083-'}{p.related_id:04d}",
                 recorded_by_id=paid_by.id)
    return p


# ---------------------------------------------------------------------------
# Daily job
# ---------------------------------------------------------------------------

def run_daily_billing(db: Session, now: Optional[datetime] = None) -> dict:
    created = ensure_due_bills(db, now)
    overdue = mark_overdue_bills(db, now)
    db.commit()
    return {"bills_created": len(created), "leases_overdue": overdue, "new_bill_ids": [b.id for b in created]}
