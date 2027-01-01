"""
Event emails for KTM-WDC (sent through Brevo, see email_service.py).

Every function here is "fire and forget": it never raises, so a mail problem can never block
the action that triggered it (approving KYC, activating a lease, ...). Without BREVO_API_KEY
the emails are only printed to the server log.

Event -> recipient map (keep in sync with the go-live guide):
  signup                    -> new user          welcome + activation code
  KYC submitted             -> admin
  KYC re-submission needed  -> user              with flagged documents + admin note
  KYC approved / rejected   -> user
  warehouse listed          -> admin             location, owner, photos
  warehouse approved        -> property owner    contract PDF + approval certificate PDF
  lease activated           -> client            lease details + contract PDF
  lease activated           -> property owner    NO client details; payout starts today
  insurance requested       -> admin
  insurance issued          -> client            cover note PDF (with QR)
"""
from __future__ import annotations

import logging
from datetime import datetime
from html import escape
from typing import Iterable, Optional

from backend.config import settings
from backend.services.email_service import send_email_via_brevo

log = logging.getLogger("kwdc.emails")

DEFAULT_SITE = "https://ktmwdc.vercel.app"

ROLE_HOME = {
    "superadmin": "/admin",
    "property_owner": "/owner",
    "commercial_client": "/marketplace",
    "fleet_partner": "/fleet",
    "warehouse_incharge": "/incharge",
    "equipment_owner": "/equipment",
    "security_agency": "/security",
}


def site_url(path: str = "") -> str:
    return (settings.PUBLIC_BASE_URL or DEFAULT_SITE).rstrip("/") + path


def _role(user) -> str:
    r = getattr(user, "role", "")
    return getattr(r, "value", str(r or ""))


def _portal_link(user) -> str:
    return site_url(ROLE_HOME.get(_role(user), "/login"))


def _layout(heading: str, body_html: str, button: Optional[tuple] = None, tone: str = "#0f172a") -> str:
    btn = ""
    if button:
        label, href = button
        btn = (f'<p style="text-align:center;margin:26px 0;"><a href="{escape(href)}" '
               f'style="background:#ea580c;color:#ffffff;text-decoration:none;padding:12px 22px;'
               f'border-radius:8px;font-weight:bold;display:inline-block;">{escape(label)}</a></p>')
    return f"""
<div style="font-family:Arial,Helvetica,sans-serif;max-width:620px;margin:auto;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;color:#1e293b;">
  <div style="background:{tone};padding:18px 22px;color:#ffffff;">
    <div style="font-size:12px;letter-spacing:1px;color:#fdba74;font-weight:bold;">KTM-WDC</div>
    <div style="font-size:19px;font-weight:bold;margin-top:4px;">{escape(heading)}</div>
  </div>
  <div style="padding:22px;font-size:14px;line-height:1.6;">
    {body_html}
    {btn}
    <p style="font-size:12px;color:#64748b;margin-top:26px;border-top:1px solid #e2e8f0;padding-top:12px;">
      Kathmandu Warehousing &amp; Distribution Center (KTM-WDC). This is an automated message; please do not reply directly.
    </p>
  </div>
</div>"""


def _details_table(rows: Iterable[tuple]) -> str:
    trs = "".join(
        f'<tr><td style="padding:7px 10px;background:#f8fafc;font-weight:bold;width:40%;border:1px solid #e2e8f0;">{escape(str(k))}</td>'
        f'<td style="padding:7px 10px;border:1px solid #e2e8f0;">{escape(str(v))}</td></tr>'
        for k, v in rows if v not in (None, "")
    )
    return f'<table style="border-collapse:collapse;width:100%;font-size:13px;margin:14px 0;">{trs}</table>'


def _send(to_email: Optional[str], to_name: str, subject: str, html: str, attachments=None) -> bool:
    if not to_email:
        return False
    try:
        return bool(send_email_via_brevo(to_email, to_name or to_email, subject, html, attachments=attachments))
    except Exception:
        log.exception("Email send failed: %s", subject)
        return False


def admin_recipients(db) -> list[tuple[str, str]]:
    if settings.ADMIN_NOTIFICATION_EMAIL:
        return [(e.strip(), "KTM-WDC Admin") for e in settings.ADMIN_NOTIFICATION_EMAIL.split(",") if e.strip()]
    try:
        from backend.models import User, UserRole
        admins = db.query(User).filter(User.role == UserRole.SUPERADMIN, User.is_active == True).all()  # noqa: E712
        return [(a.email, a.full_name or "Admin") for a in admins if a.email]
    except Exception:
        log.exception("Could not load admin recipients")
        return []


def _send_admins(db, subject: str, html: str) -> int:
    return sum(1 for email, name in admin_recipients(db) if _send(email, name, subject, html))


def _safe(fn):
    """Decorator: never let an email problem break the caller."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            log.exception("Email event %s failed", fn.__name__)
            return False
    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------------------
# Accounts & KYC
# ---------------------------------------------------------------------------

@_safe
def signup_welcome(user, otp_code: str) -> bool:
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>Welcome to <strong>KTM-WDC</strong> — Nepal's warehousing, freight and equipment network. "
        "We're glad to have you with us.</p>"
        "<p>Please activate your account with this code:</p>"
        f'<p style="text-align:center;margin:22px 0;"><span style="font-size:30px;font-weight:bold;letter-spacing:6px;'
        f'color:#2563eb;background:#eff6ff;padding:10px 24px;border-radius:6px;border:1px dashed #93c5fd;">{escape(otp_code)}</span></p>'
        "<p style='font-size:13px;color:#64748b;'>The code is valid for 15 minutes. If you did not create this account, you can ignore this email.</p>"
        "<p><strong>Next step after activation:</strong> sign in and submit your KYC documents so we can verify your account.</p>"
    )
    return _send(user.email, user.full_name, f"Welcome to KTM-WDC — your activation code is {otp_code}",
                 _layout("Welcome to KTM-WDC", body, ("Open KTM-WDC", site_url("/login"))))


@_safe
def kyc_submitted_admin(db, user) -> int:
    body = (
        "<p>A user has submitted KYC documents for review.</p>"
        + _details_table([
            ("Name", user.full_name), ("Company", getattr(user, "company_name", "")),
            ("Role", _role(user).replace("_", " ").title()), ("Email", user.email),
            ("Phone", getattr(user, "phone_number", "")),
            ("Submitted", datetime.now().strftime("%d %b %Y %H:%M")),
        ])
    )
    return _send_admins(db, f"[KYC] New submission — {user.full_name}",
                        _layout("New KYC submission to review", body, ("Review in Admin", site_url("/admin"))))


@_safe
def kyc_submitted_user(user) -> bool:
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>We have received your KYC documents. They are now <strong>under review</strong>. "
        "We will email you as soon as the review is complete (usually within 1 working day).</p>"
    )
    return _send(user.email, user.full_name, "KTM-WDC: KYC received — under review",
                 _layout("KYC received", body, ("Open my account", _portal_link(user))))


@_safe
def kyc_resubmission(user, flagged: list, notes: str = "") -> bool:
    items = "".join(f"<li>{escape(str(f).replace('_', ' '))}</li>" for f in (flagged or []))
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>Thank you for submitting your KYC. We need you to <strong>re-submit</strong> some details before we can approve it.</p>"
        + (f"<p><strong>Please check these documents:</strong></p><ul>{items}</ul>" if items else "")
        + (f'<p style="background:#fff7ed;border-left:4px solid #ea580c;padding:10px 12px;"><strong>Reason:</strong> {escape(notes)}</p>' if notes else "")
        + "<p>Sign in, open <strong>KYC</strong>, update the highlighted items and submit again.</p>"
    )
    return _send(user.email, user.full_name, "KTM-WDC: Please re-submit your KYC",
                 _layout("KYC re-submission needed", body, ("Update my KYC", _portal_link(user)), tone="#9a3412"))


@_safe
def kyc_approved(user, notes: str = "") -> bool:
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>Congratulations! Your KYC has been <strong style='color:#16a34a;'>approved</strong>. "
        "Your KTM-WDC account is now fully verified and all features are unlocked.</p>"
        + (f"<p><em>{escape(notes)}</em></p>" if notes else "")
    )
    return _send(user.email, user.full_name, "KTM-WDC: Your KYC is approved",
                 _layout("KYC approved", body, ("Go to my dashboard", _portal_link(user)), tone="#166534"))


@_safe
def kyc_rejected(user, notes: str = "") -> bool:
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>We're sorry, but your KYC application could not be approved.</p>"
        + (f'<p style="background:#fef2f2;border-left:4px solid #dc2626;padding:10px 12px;"><strong>Reason:</strong> {escape(notes)}</p>' if notes else "")
        + "<p>If you believe this is a mistake, please contact KTM-WDC support with your registered email address.</p>"
    )
    return _send(user.email, user.full_name, "KTM-WDC: KYC application not approved",
                 _layout("KYC not approved", body, tone="#991b1b"))


# ---------------------------------------------------------------------------
# Warehouses
# ---------------------------------------------------------------------------

def _location(w) -> str:
    parts = [getattr(w, "neighborhood_landmark", ""), f"Ward {getattr(w, 'ward_no', '')}" if getattr(w, "ward_no", None) else "",
             getattr(w, "municipality", ""), getattr(w, "district", "")]
    return ", ".join(p for p in parts if p)


def _space_type(w) -> str:
    st = getattr(w, "space_type", "")
    return str(getattr(st, "value", st) or "").replace("_", " ").title()


@_safe
def warehouse_listed_admin(db, warehouse, owner, photo_urls: Optional[list] = None) -> int:
    photos = [u for u in (photo_urls or []) if u][:4]
    imgs = "".join(
        f'<img src="{escape(u)}" alt="Warehouse photo" style="width:48%;max-width:270px;height:150px;object-fit:cover;'
        f'border-radius:6px;margin:3px;border:1px solid #e2e8f0;">' for u in photos if u.startswith("http")
    )
    maps = ""
    if getattr(warehouse, "latitude", None) and getattr(warehouse, "longitude", None):
        maps = f"https://www.google.com/maps?q={warehouse.latitude},{warehouse.longitude}"
    body = (
        "<p>A new warehouse has been listed and is waiting for audit.</p>"
        + _details_table([
            ("Facility", warehouse.title),
            ("Location", _location(warehouse)),
            ("Map", maps),
            ("Type", _space_type(warehouse)),
            ("Total Area", f"{float(warehouse.total_sqft or 0):,.0f} sq ft"),
            ("Owner Rate", f"Rs. {float(warehouse.monthly_rate_per_sqft or 0):,.2f} / sq ft / month"),
            ("Owner", getattr(owner, "full_name", "")),
            ("Owner Phone", getattr(owner, "phone_number", "")),
            ("Owner Email", getattr(owner, "email", "")),
            ("Photos", f"{len(photo_urls or [])} uploaded" if photo_urls else "None provided"),
        ])
        + (f"<div>{imgs}</div>" if imgs else "")
    )
    return _send_admins(db, f"[New Listing] {warehouse.title} — {getattr(warehouse, 'district', '')}",
                        _layout("New warehouse listed", body, ("Open Property Audits", site_url("/admin"))))


@_safe
def warehouse_approved_owner(warehouse, owner, contract_data: dict) -> bool:
    from backend.services.pdf_documents import facility_certificate_pdf, text_document_pdf
    contract_no = contract_data.get("contract_number") or f"KWDC-MLA-{warehouse.id:04d}"
    cert_no = f"KWDC-CERT-{datetime.now().year}-{warehouse.id:04d}"
    attachments = [
        (f"KTM-WDC-Agreement-{contract_no}.pdf", text_document_pdf(
            "Master Commercial Storage Agreement", f"Reference: {contract_no}",
            contract_data.get("contract_text", ""),
            details=[("Facility", warehouse.title), ("Owner", owner.full_name),
                     ("Location", _location(warehouse)), ("Total Area", f"{float(warehouse.total_sqft or 0):,.0f} sq ft")],
        )),
        (f"KTM-WDC-Certificate-{cert_no}.pdf", facility_certificate_pdf(
            cert_no, owner.full_name, warehouse.title, _location(warehouse),
            float(warehouse.total_sqft or 0), _space_type(warehouse),
        )),
    ]
    body = (
        f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
        f"<p>Great news! Your property <strong>“{escape(warehouse.title)}”</strong> has passed our audit and is "
        "<strong style='color:#16a34a;'>approved</strong>. It is now listed on KTM-WDC and clients can book it.</p>"
        + _details_table([("Agreement No.", contract_no), ("Certificate No.", cert_no),
                          ("Total Area", f"{float(warehouse.total_sqft or 0):,.0f} sq ft"), ("Location", _location(warehouse))])
        + "<p>Attached: <strong>your signed Master Storage Agreement</strong> and your <strong>Certificate of Approval</strong>. "
          "Please keep them for your records.</p>"
          "<p style='font-size:13px;color:#475569;'>Rent is paid to you only for space that is actually leased "
          "(KTM-WDC has zero holding liability for empty space). We will email you each time your space is leased.</p>"
    )
    return _send(owner.email, owner.full_name, f"KTM-WDC: “{warehouse.title}” is approved — agreement & certificate",
                 _layout("Your warehouse is approved", body, ("Open Owner Portal", site_url("/owner")), tone="#166534"),
                 attachments=attachments)


# ---------------------------------------------------------------------------
# Leases
# ---------------------------------------------------------------------------

def _owner_payout_amount(booking) -> float:
    """Same 90% formula the admin payout ledger uses."""
    return round(float(getattr(booking, "monthly_base_rent", 0) or 0) * 0.90, 2)


def _d(dt) -> str:
    return dt.strftime("%d %b %Y") if dt else "-"


def _duration(booking) -> str:
    dtype = (getattr(booking, "booking_duration_type", "MONTHLY") or "MONTHLY").upper()
    val = getattr(booking, "duration_value", None) or 1
    unit = {"DAILY": "day", "WEEKLY": "week"}.get(dtype, "month")
    return f"{val} {unit}{'s' if val != 1 else ''} ({getattr(booking, 'duration_days', '') or '-'} days)"


@_safe
def lease_activated_client(booking, client, warehouse) -> bool:
    from backend.services.contract_service import generate_client_storage_contract
    from backend.services.pdf_documents import text_document_pdf
    contract = generate_client_storage_contract(booking, client, warehouse)
    details = [
        ("Lease Reference", f"KWDC-LEASE-{booking.id:04d}"),
        ("Contract No.", contract.get("contract_number")),
        ("Facility", warehouse.title if warehouse else "-"),
        ("Location", _location(warehouse) if warehouse else "-"),
        ("Leased Area", f"{booking.space_text}"),
        ("Duration", _duration(booking)),
        ("Start Date", _d(booking.lease_start_date)),
        ("End Date", _d(booking.lease_end_date)),
        ("Rent (VAT incl.)", f"Rs. {float(booking.total_monthly_bill or 0):,.2f}"),
        ("Security Deposit", f"Rs. {float(getattr(booking, 'security_deposit_npr', 0) or 0):,.2f} (refundable)"),
        ("Payment Ref.", getattr(booking, "payment_reference", "")),
    ]
    pdf = text_document_pdf("Client Storage Agreement", f"Contract {contract.get('contract_number')}",
                            contract.get("contract_text", ""), details=details)
    body = (
        f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
        "<p>Your warehouse lease is now <strong style='color:#16a34a;'>active</strong>. Your space is ready for use.</p>"
        + _details_table(details)
        + "<p>Your storage agreement is attached as a PDF. Gate passes and stock records are available in your Client Hub.</p>"
    )
    return _send(client.email, client.full_name, f"KTM-WDC: Lease active — {warehouse.title if warehouse else 'your warehouse'}",
                 _layout("Your lease is active", body, ("Open My Active Leases", site_url("/marketplace")), tone="#166534"),
                 attachments=[(f"KTM-WDC-Contract-{contract.get('contract_number')}.pdf", pdf)])


@_safe
def lease_activated_owner(booking, owner, warehouse) -> bool:
    """Owner notice. Deliberately contains NO client name, company, phone or goods details."""
    owner_rate = float(getattr(warehouse, "monthly_rate_per_sqft", 0) or 0)
    est_monthly = _owner_payout_amount(booking)
    is_monthly = (getattr(booking, "booking_duration_type", "MONTHLY") or "MONTHLY").upper() == "MONTHLY"
    body = (
        f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
        f"<p>Good news! <strong>{escape(booking.space_text)}</strong> of your property <strong>“{escape(warehouse.title)}”</strong> "
        f"has been leased by <strong>KTM-WDC</strong> for <strong>{escape(_duration(booking))}</strong>.</p>"
        + _details_table([
            ("Lease Reference", f"KWDC-LEASE-{booking.id:04d}"),
            ("Leased Area", booking.space_text),
            ("Lease Period", f"{_d(booking.lease_start_date)} to {_d(booking.lease_end_date)}"),
            ("Payout Starts", _d(booking.lease_start_date) + " (today)"),
            ("Estimated Payout" + (" per Month" if is_monthly else " for the Period"),
             f"Rs. {est_monthly:,.2f} (your 90% share)" if est_monthly else ""),
        ])
        + "<p><strong>Your payout will be accounted from today.</strong> You can follow it in the Owner Portal under Payouts.</p>"
    )
    return _send(owner.email, owner.full_name, f"KTM-WDC: Your warehouse “{warehouse.title}” is now on lease",
                 _layout("Your space is on lease", body, ("View payouts", site_url("/owner")), tone="#166534"))


# ---------------------------------------------------------------------------
# Insurance
# ---------------------------------------------------------------------------

@_safe
def insurance_requested_admin(db, policy, client, warehouse) -> int:
    body = (
        "<p>A client has requested stock insurance.</p>"
        + _details_table([
            ("Request No.", policy.policy_number),
            ("Client", getattr(client, "full_name", "")),
            ("Company", getattr(client, "company_name", "")),
            ("Client Phone", getattr(client, "phone_number", "")),
            ("Warehouse", getattr(warehouse, "title", "")),
            ("Commodity", policy.commodity_type),
            ("Declared Value", f"Rs. {float(policy.declared_valuation_npr or 0):,.2f}"),
            ("Coverage Asked", policy.coverage_scope),
            ("Estimated Premium", f"Rs. {float(policy.total_payable_npr or 0):,.2f} incl. VAT"),
            ("Stock Summary", (policy.stock_manifest_summary or "")[:400]),
            ("Invoice Ref.", policy.invoice_document_ref),
            ("Packing List", policy.packing_list_doc_url),
        ])
    )
    return _send_admins(db, f"[Insurance] New request — {getattr(client, 'full_name', '')}",
                        _layout("New insurance request", body, ("Review in Admin", site_url("/admin"))))


@_safe
def insurance_issued_client(policy, client, warehouse) -> bool:
    from backend.services.pdf_documents import insurance_cover_note_pdf
    wh_title = getattr(warehouse, "title", "KTM-WDC warehouse")
    pdf = insurance_cover_note_pdf(policy, client.full_name, wh_title)
    body = (
        f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
        "<p>Your stock insurance is now <strong style='color:#16a34a;'>active</strong>. Your cover note is attached.</p>"
        + _details_table([
            ("Policy No.", policy.policy_number),
            ("Underwriter", policy.underwriter_name),
            ("Warehouse", wh_title),
            ("Commodity", policy.commodity_type),
            ("Declared Value", f"Rs. {float(policy.declared_valuation_npr or 0):,.2f}"),
            ("Covered Perils", policy.coverage_scope),
            ("Valid", f"{_d(policy.coverage_start_date)} to {_d(policy.coverage_end_date)}"),
            ("Premium Payable", f"Rs. {float(policy.total_payable_npr or 0):,.2f} incl. 13% VAT"),
        ])
        + ("<p><strong>Next step:</strong> pay the premium from the Insurance section of your Client Hub.</p>"
           if (getattr(policy, "payment_status", "") or "").upper() != "PAID" else "")
    )
    return _send(client.email, client.full_name, f"KTM-WDC: Insurance active — policy {policy.policy_number}",
                 _layout("Your stock insurance is active", body, ("Open Client Hub", site_url("/marketplace")), tone="#166534"),
                 attachments=[(f"KTM-WDC-Insurance-{policy.policy_number}.pdf", pdf)])


# ---------------------------------------------------------------------------
# Send-once guard (cron reminders, sign-in devices)
# ---------------------------------------------------------------------------

def claim_once(event_key: str) -> bool:
    """True the first time a key is seen; False afterwards. Uses its own DB session."""
    from sqlalchemy.exc import IntegrityError
    from backend.database import SessionLocal
    from backend.models import EmailEventLog
    s = SessionLocal()
    try:
        s.add(EmailEventLog(event_key=event_key[:160]))
        s.commit()
        return True
    except IntegrityError:
        s.rollback()
        return False
    except Exception:
        s.rollback()
        log.exception("claim_once failed for %s", event_key)
        return False
    finally:
        s.close()


def _key_exists_with_prefix(prefix: str) -> bool:
    from backend.database import SessionLocal
    from backend.models import EmailEventLog
    s = SessionLocal()
    try:
        return s.query(EmailEventLog.id).filter(EmailEventLog.event_key.like(prefix + "%")).first() is not None
    except Exception:
        return True  # if unsure, behave as "known user" (may email) rather than crash
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Invoices
# ---------------------------------------------------------------------------

def _invoice_attachment(db, inv) -> Optional[tuple]:
    if not inv or str(inv.invoice_number or "").startswith("DRAFT"):
        return None
    from backend.services import finance_service
    kind = "Provisional-Invoice" if inv.is_provisional else "Tax-Invoice"
    return (f"KTM-WDC-{kind}-{inv.invoice_number}.pdf", finance_service.tax_invoice_pdf(db, inv))


def _tax_invoice_attachment(booking, client) -> Optional[tuple]:
    inv = getattr(booking, "invoice", None)
    if not inv:
        return None
    from sqlalchemy.orm import object_session
    return _invoice_attachment(object_session(booking), inv)


# ---------------------------------------------------------------------------
# 1. Payments
# ---------------------------------------------------------------------------

@_safe
def payment_reference_submitted(db, booking, client, reference: str, amount: Optional[float] = None,
                                what: str = "") -> bool:
    wh = getattr(booking, "warehouse", None)
    if amount is None:
        amount = round(float(booking.total_monthly_bill or 0) + float(getattr(booking, "security_deposit_npr", 0) or 0), 2)
    rows = [("Booking", f"#{booking.id}"), ("For", what), ("Warehouse", getattr(wh, "title", "")),
            ("Amount", f"Rs. {amount:,.2f}"), ("Your Reference", reference)]
    _send_admins(db, f"[Payment] Verify bank payment — booking #{booking.id}",
                 _layout("Payment reference to verify",
                         f"<p><strong>{escape(client.full_name or '')}</strong> submitted a bank payment reference. "
                         "Please check your bank statement and verify it in <strong>Finance → Payments to verify</strong>.</p>" + _details_table(rows),
                         ("Open Finance", site_url("/admin"))))
    return _send(client.email, client.full_name, f"KTM-WDC: Payment reference received — booking #{booking.id}",
                 _layout("We received your payment details",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Thank you. Our team will match your payment with our bank statement and confirm it, "
                         "usually within a few working hours.</p>" + _details_table(rows)))


@_safe
def payment_confirmed_client(booking, client, method: str = "") -> bool:
    wh = getattr(booking, "warehouse", None)
    dep = float(getattr(booking, "security_deposit_npr", 0) or 0)
    rows = [("Booking", f"#{booking.id}"), ("Warehouse", getattr(wh, "title", "")),
            ("Rent (VAT incl.)", f"Rs. {float(booking.total_monthly_bill or 0):,.2f}"),
            ("Security Deposit", f"Rs. {dep:,.2f} (refundable)" if dep else ""),
            ("Payment Method", method), ("Reference", getattr(booking, "payment_reference", ""))]
    att = _tax_invoice_attachment(booking, client)
    next_step = ("Your lease is active." if str(getattr(booking.status, "value", booking.status)) == "ACTIVE_LEASED"
                 else "Next, KTM-WDC will assign your warehouse and you'll get your lease contract by email.")
    return _send(client.email, client.full_name, f"KTM-WDC: Payment confirmed — booking #{booking.id}",
                 _layout("Payment confirmed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         f"<p>Your payment has been <strong style='color:#16a34a;'>confirmed</strong>. {next_step}</p>"
                         + _details_table(rows)
                         + ("<p>Your tax invoice is attached.</p>" if att else ""),
                         ("Open Client Hub", site_url("/marketplace")), tone="#166534"),
                 attachments=[att] if att else None)


@_safe
def payment_received_admin(db, booking, client, method: str, amount: float, reference: str) -> int:
    rows = [("Booking", f"#{booking.id}"), ("Client", client.full_name), ("Method", method),
            ("Amount", f"Rs. {float(amount or 0):,.2f}"), ("Reference", reference)]
    return _send_admins(db, f"[Payment] Online payment received — booking #{booking.id}",
                        _layout("Online payment received",
                                "<p>This payment was confirmed automatically by the payment gateway.</p>" + _details_table(rows),
                                ("Open Client Leases", site_url("/admin"))))


# ---------------------------------------------------------------------------
# 4. Owner payout
# ---------------------------------------------------------------------------

@_safe
def owner_payout_sent(booking, owner, warehouse, amount: float, method: str, reference: str) -> bool:
    body = (
        f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
        "<p>We have sent your rental payout.</p>"
        + _details_table([("Lease", f"KWDC-LEASE-{booking.id:04d}"), ("Warehouse", getattr(warehouse, "title", "")),
                          ("Amount (90% share)", f"Rs. {float(amount or 0):,.2f}"), ("Method", method),
                          ("Transaction Ref.", reference), ("Date", datetime.now().strftime("%d %b %Y"))])
        + "<p>It may take 1–2 working days to appear in your bank account. You can see all payouts in the Owner Portal.</p>"
    )
    return _send(owner.email, owner.full_name, f"KTM-WDC: Payout of Rs. {float(amount or 0):,.0f} sent",
                 _layout("Your payout has been sent", body, ("View payouts", site_url("/owner")), tone="#166534"))


# ---------------------------------------------------------------------------
# 5. Insurance premium paid
# ---------------------------------------------------------------------------

@_safe
def insurance_premium_paid(db, policy, client) -> bool:
    rows = [("Policy No.", policy.policy_number), ("Amount", f"Rs. {float(policy.total_payable_npr or 0):,.2f}"),
            ("Payment Ref.", policy.payment_ref)]
    _send_admins(db, f"[Insurance] Premium paid — {policy.policy_number}",
                 _layout("Insurance premium payment recorded",
                         f"<p>{escape(client.full_name or '')} submitted a premium payment. Please check it against the bank "
                         "statement and verify it in Finance → Payments to verify.</p>"
                         + _details_table(rows), ("Open Finance", site_url("/admin"))))
    return _send(client.email, client.full_name, f"KTM-WDC: Premium payment received — {policy.policy_number}",
                 _layout("Premium payment received",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Thank you. We will match your premium payment with our bank statement and confirm it by email.</p>"
                         + _details_table(rows)))


# ---------------------------------------------------------------------------
# Phase 2: monthly bills, verification results, refunds, commissions, lease close
# ---------------------------------------------------------------------------

def _bank_html() -> str:
    from backend.config import settings
    if not settings.COMPANY_BANK_DETAILS:
        return ""
    return f"<p><strong>Bank details:</strong> {escape(settings.COMPANY_BANK_DETAILS)}</p>"


@_safe
def bill_notice(bill, client, days_left: int) -> bool:
    """Rent bill issued (5 days before) / due tomorrow / due today — with the bill PDF."""
    from backend.services import finance_service
    b = bill.booking
    wh = getattr(b, "warehouse", None)
    amount = float(bill.amount_npr or 0)
    when = "today" if days_left <= 0 else ("tomorrow" if days_left == 1 else f"in {days_left} days")
    att = (f"KTM-WDC-Rent-Bill-{bill.bill_number}.pdf", finance_service.bill_pdf(bill, client))
    body = (
        f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
        f"<p>Your monthly rent bill is due <strong>{when}</strong> (<strong>{_d(bill.due_date)}</strong>).</p>"
        + _details_table([("Bill No.", bill.bill_number), ("Lease", f"KWDC-LEASE-{bill.booking_id:04d}"),
                          ("Warehouse", getattr(wh, "title", "")),
                          ("Period", f"{_d(bill.period_start)} – {_d(bill.period_end)}"),
                          ("Amount Due", f"Rs. {amount:,.2f} (VAT incl.)"), ("Due Date", _d(bill.due_date))])
        + _bank_html()
        + "<p>Pay by bank transfer and enter the transaction reference under <strong>My Bills</strong> in your "
          "Client Hub (or pay online, if available). Paying on time keeps your gate passes active.</p>"
          "<p>The bill is attached. Your invoice is emailed once the payment is confirmed.</p>"
    )
    return _send(client.email, client.full_name, f"KTM-WDC: Rent of Rs. {amount:,.0f} due {when} ({_d(bill.due_date)})",
                 _layout("Rent due " + when, body, ("Pay now", site_url("/marketplace")), tone="#9a3412"),
                 attachments=[att])


@_safe
def bill_payment_confirmed(db, bill, client, method: str = "") -> bool:
    from backend.models import TaxInvoice
    inv = db.query(TaxInvoice).filter(TaxInvoice.lease_bill_id == bill.id).first()
    att = _invoice_attachment(db, inv)
    rows = [("Bill No.", bill.bill_number), ("Amount", f"Rs. {float(bill.amount_npr or 0):,.2f}"),
            ("Method", method or bill.payment_method), ("Reference", bill.payment_reference),
            ("Invoice No.", getattr(inv, "invoice_number", ""))]
    return _send(client.email, client.full_name, f"KTM-WDC: Rent payment confirmed — {bill.bill_number}",
                 _layout("Rent payment confirmed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Thank you. Your rent payment is <strong style='color:#16a34a;'>confirmed</strong>.</p>"
                         + _details_table(rows) + ("<p>Your invoice is attached.</p>" if att else ""),
                         ("Open Client Hub", site_url("/marketplace")), tone="#166534"),
                 attachments=[att] if att else None)


@_safe
def payment_rejected(client, what: str, reference: str, note: str = "") -> bool:
    rows = [("Payment for", what), ("Reference you gave", reference), ("Reason", note)]
    return _send(client.email, client.full_name, f"KTM-WDC: We could not confirm your payment — {what}",
                 _layout("Payment not confirmed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>We could not find this payment in our bank statement. Please check the reference and "
                         "submit it again from your portal, or reply to this email with your bank receipt.</p>"
                         + _details_table(rows), ("Open portal", site_url("/login")), tone="#9a3412"))


@_safe
def premium_confirmed(policy, client) -> bool:
    rows = [("Policy No.", policy.policy_number), ("Amount", f"Rs. {float(policy.total_payable_npr or 0):,.2f}"),
            ("Payment Ref.", policy.payment_ref)]
    return _send(client.email, client.full_name, f"KTM-WDC: Premium payment confirmed — {policy.policy_number}",
                 _layout("Premium payment confirmed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Your insurance premium payment is confirmed. "
                         + ("Your stock cover is active." if policy.status == "ACTIVE_INSURED" else "The insurance company now prepares your policy papers. The cover starts when they are issued.") + "</p>"
                         + _details_table(rows), ("Open Client Hub", site_url("/marketplace")), tone="#166534"))


@_safe
def refund_paid(refund, client) -> bool:
    kind = "security deposit" if refund.kind == "DEPOSIT" else "booking payment"
    rows = [("Lease / Booking", f"#{refund.booking_id}"), ("Refund of", kind),
            ("Amount held", f"Rs. {float(refund.amount_due_npr or 0):,.2f}"),
            ("Deduction", f"Rs. {float(refund.deduction_npr or 0):,.2f}" if refund.deduction_npr else ""),
            ("Deduction reason", refund.deduction_reason if refund.deduction_npr else ""),
            ("Amount refunded", f"Rs. {float(refund.amount_paid_npr or 0):,.2f}"),
            ("Method", refund.method), ("Transaction Ref.", refund.reference)]
    return _send(client.email, client.full_name, f"KTM-WDC: Your {kind} refund has been sent",
                 _layout("Refund sent",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         f"<p>We have sent your {kind} refund. It may take 1–2 working days to reach your account.</p>"
                         + _details_table(rows), tone="#166534"))


@_safe
def commission_verified(cp, partner, approved: bool) -> bool:
    rows = [("Commission type", cp.partner_type.title()), ("Amount", f"Rs. {float(cp.amount_npr or 0):,.2f}"),
            ("Your Reference", cp.reference), ("Note", cp.admin_note)]
    if approved:
        return _send(partner.email, partner.full_name, "KTM-WDC: Commission payment confirmed",
                     _layout("Commission payment confirmed",
                             f"<p>Namaste <strong>{escape(partner.full_name or '')}</strong>,</p>"
                             "<p>Your commission payment is confirmed and the jobs are marked settled.</p>"
                             + _details_table(rows), tone="#166534"))
    return _send(partner.email, partner.full_name, "KTM-WDC: Commission payment not confirmed",
                 _layout("Commission payment not confirmed",
                         f"<p>Namaste <strong>{escape(partner.full_name or '')}</strong>,</p>"
                         "<p>We could not match this payment with our bank statement. Please check the reference and "
                         "submit again from your portal.</p>" + _details_table(rows), tone="#9a3412"))


def _service_label(kind: str, item_id: int) -> str:
    return f"Freight order FRT-2083-{item_id:04d}" if kind == "FREIGHT" else f"Machinery rental EQJOB-2083-{item_id:04d}"


@_safe
def service_payment_confirmed(db, kind: str, item, client, method: str = "") -> bool:
    from backend.models import TaxInvoice
    inv = (db.query(TaxInvoice).filter(TaxInvoice.freight_order_id == item.id).first() if kind == "FREIGHT"
           else db.query(TaxInvoice).filter(TaxInvoice.equipment_job_id == item.id).first())
    att = _invoice_attachment(db, inv)
    from backend.services.finance_service import service_amount
    rows = [("For", _service_label(kind, item.id)), ("Amount", f"Rs. {service_amount(kind, item):,.2f}"),
            ("Method", method or item.client_payment_method), ("Reference", item.client_payment_ref),
            ("Invoice No.", getattr(inv, "invoice_number", ""))]
    extra = ("<p>The driver will <strong>not</strong> ask you for cash for this trip.</p>" if kind == "FREIGHT" else "")
    return _send(client.email, client.full_name, f"KTM-WDC: Payment confirmed — {_service_label(kind, item.id)}",
                 _layout("Payment confirmed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Your payment is <strong style='color:#16a34a;'>confirmed</strong>. Thank you.</p>" + extra
                         + _details_table(rows) + ("<p>Your invoice is attached.</p>" if att else ""),
                         ("Open Client Hub", site_url("/marketplace")), tone="#166534"),
                 attachments=[att] if att else None)


@_safe
def partner_payout_sent(payout, partner) -> bool:
    rows = [("For", _service_label(payout.partner_type, payout.related_id)),
            ("Job value", f"Rs. {float(payout.gross_amount or 0):,.2f}"),
            ("KTM-WDC commission", f"Rs. {float(payout.platform_fee or 0):,.2f}"),
            ("Paid to you", f"Rs. {float(payout.amount_npr or 0):,.2f}"), ("Method", payout.method),
            ("Transaction Ref.", payout.reference)]
    return _send(partner.email, partner.full_name, f"KTM-WDC: Payout of Rs. {float(payout.amount_npr or 0):,.0f} sent",
                 _layout("Your payout has been sent",
                         f"<p>Namaste <strong>{escape(partner.full_name or '')}</strong>,</p>"
                         "<p>The client prepaid this job to KTM-WDC. We have sent you your share "
                         "(our commission is already deducted, so nothing is due from you).</p>"
                         + _details_table(rows), tone="#166534"))


@_safe
def lease_closed(booking, client, refund=None) -> bool:
    wh = getattr(booking, "warehouse", None)
    rows = [("Lease", f"KWDC-LEASE-{booking.id:04d}"), ("Warehouse", getattr(wh, "title", "")),
            ("Closed on", _d(booking.lease_end_date))]
    if refund:
        rows += [("Deposit held", f"Rs. {float(refund.amount_due_npr or 0):,.2f}"),
                 ("Proposed deduction", f"Rs. {float(refund.deduction_npr or 0):,.2f}" if refund.deduction_npr else "None")]
    return _send(client.email, client.full_name, f"KTM-WDC: Lease KWDC-LEASE-{booking.id:04d} closed",
                 _layout("Your lease is closed",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Your lease has been closed. Thank you for storing with KTM-WDC.</p>"
                         + _details_table(rows)
                         + ("<p>Your security deposit refund is being processed. You will get an email when it is sent.</p>"
                            if refund else "")))


# ---------------------------------------------------------------------------
# 6 + 7. Booking received / expired / rejected
# ---------------------------------------------------------------------------

@_safe
def booking_received(db, booking, client, warehouse) -> bool:
    dep = float(getattr(booking, "security_deposit_npr", 0) or 0)
    total = round(float(booking.total_monthly_bill or 0) + dep, 2)
    rows = [("Booking", f"#{booking.id}"), ("Warehouse", warehouse.title), ("Location", _location(warehouse)),
            ("Area", f"{booking.space_text}"), ("Duration", _duration(booking)),
            ("Rent (VAT incl.)", f"Rs. {float(booking.total_monthly_bill or 0):,.2f}"),
            ("Refundable Deposit", f"Rs. {dep:,.2f}" if dep else ""),
            ("Total to Pay Now", f"Rs. {total:,.2f}"),
            ("Hold Expires", booking.sla_expires_at.strftime("%d %b %Y %H:%M UTC") if booking.sla_expires_at else "in 2 hours")]
    _send_admins(db, f"[Booking] New booking #{booking.id} — {warehouse.title}",
                 _layout("New booking to confirm",
                         f"<p><strong>{escape(client.full_name or '')}</strong> booked space. The hold lasts 2 hours.</p>"
                         + _details_table(rows), ("Open Client Leases", site_url("/admin"))))
    return _send(client.email, client.full_name, f"KTM-WDC: Booking #{booking.id} received — please pay within 2 hours",
                 _layout("Booking received",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         "<p>Thank you for your booking. We are <strong>holding this space for 2 hours</strong>. "
                         "Please complete payment within that time, otherwise the space is released.</p>"
                         + _details_table(rows), ("Pay now", site_url("/marketplace"))))


@_safe
def booking_expired(booking, client) -> bool:
    wh = getattr(booking, "warehouse", None)
    return _send(client.email, client.full_name, f"KTM-WDC: Booking #{booking.id} expired",
                 _layout("Your booking hold expired",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         f"<p>Booking #{booking.id} at <strong>{escape(getattr(wh, 'title', ''))}</strong> was not completed within "
                         "2 hours, so the space was released. If you still need it, you can book again — "
                         "if it's still available.</p>",
                         ("Browse storage", site_url("/marketplace")), tone="#475569"))


@_safe
def booking_rejected(booking, client, reason: str = "") -> bool:
    wh = getattr(booking, "warehouse", None)
    return _send(client.email, client.full_name, f"KTM-WDC: Booking #{booking.id} could not be accepted",
                 _layout("Booking not accepted",
                         f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                         f"<p>We're sorry — booking #{booking.id} at <strong>{escape(getattr(wh, 'title', ''))}</strong> "
                         "could not be accepted.</p>"
                         + (f'<p style="background:#fef2f2;border-left:4px solid #dc2626;padding:10px 12px;"><strong>Reason:</strong> {escape(reason)}</p>' if reason else "")
                         + "<p>If you already paid, our team will contact you about the refund.</p>",
                         ("Browse other storage", site_url("/marketplace")), tone="#991b1b"))


# ---------------------------------------------------------------------------
# 8 + 9. Lease ending / ended
# ---------------------------------------------------------------------------

@_safe
def lease_ending_soon(booking, client, owner, warehouse, days_left: int) -> int:
    sent = 0
    if client:
        sent += _send(client.email, client.full_name, f"KTM-WDC: Your lease ends in {days_left} days ({_d(booking.lease_end_date)})",
                      _layout(f"Lease ends in {days_left} days",
                              f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                              f"<p>Your lease at <strong>{escape(warehouse.title)}</strong> ends on <strong>{_d(booking.lease_end_date)}</strong>.</p>"
                              "<p>Want to stay? Click <strong>Renew</strong> in My Active Leases. "
                              "If you're leaving, please plan to move all goods out before the end date "
                              "(goods left after the end date are charged extra).</p>",
                              ("Renew my lease", site_url("/marketplace")), tone="#9a3412"))
    if owner:
        sent += _send(owner.email, owner.full_name, f"KTM-WDC: A lease at “{warehouse.title}” ends in {days_left} days",
                      _layout("Lease ending soon",
                              f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
                              f"<p>Lease KWDC-LEASE-{booking.id:04d} ({booking.space_text}) at "
                              f"<strong>{escape(warehouse.title)}</strong> ends on <strong>{_d(booking.lease_end_date)}</strong>. "
                              "If it is not renewed, the space will become available for new bookings.</p>",
                              ("Open Owner Portal", site_url("/owner"))))
    return sent


@_safe
def lease_ended(booking, client, owner, warehouse) -> int:
    dep = float(getattr(booking, "security_deposit_npr", 0) or 0)
    sent = 0
    if client:
        sent += _send(client.email, client.full_name, f"KTM-WDC: Your lease at {warehouse.title} has ended",
                      _layout("Your lease has ended",
                              f"<p>Namaste <strong>{escape(client.full_name or '')}</strong>,</p>"
                              f"<p>Your lease KWDC-LEASE-{booking.id:04d} at <strong>{escape(warehouse.title)}</strong> "
                              f"ended on <strong>{_d(booking.lease_end_date)}</strong>. Thank you for storing with KTM-WDC.</p>"
                              + (f"<p><strong>Security deposit:</strong> your refundable deposit of <strong>Rs. {dep:,.2f}</strong> "
                                 "will be returned after all goods are moved out and the space is checked. "
                                 "Any unpaid rent or damage is deducted first.</p>" if dep else "")
                              + "<p>If goods are still in the warehouse, please collect them or renew the lease.</p>",
                              ("Open Client Hub", site_url("/marketplace")), tone="#475569"))
    if owner:
        sent += _send(owner.email, owner.full_name, f"KTM-WDC: Lease at “{warehouse.title}” has ended",
                      _layout("Lease ended",
                              f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
                              f"<p>Lease KWDC-LEASE-{booking.id:04d} ({booking.space_text}) at "
                              f"<strong>{escape(warehouse.title)}</strong> ended on {_d(booking.lease_end_date)}. "
                              "Payout for this lease stops from this date.</p>",
                              ("Open Owner Portal", site_url("/owner"))))
    return sent


# ---------------------------------------------------------------------------
# 11 + 12. Account security
# ---------------------------------------------------------------------------

def _device_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    os_name = next((n for k, n in (("android", "Android"), ("iphone", "iPhone"), ("ipad", "iPad"), ("windows", "Windows"),
                                   ("mac os", "Mac"), ("linux", "Linux")) if k in ua), "Unknown device")
    browser = next((n for k, n in (("edg/", "Edge"), ("chrome/", "Chrome"), ("firefox/", "Firefox"), ("safari/", "Safari"),
                                   ("okhttp", "Mobile app"), ("expo", "Mobile app")) if k in ua), "Browser")
    return f"{browser} on {os_name}"


@_safe
def new_sign_in(user, user_agent: str, ip: str) -> bool:
    """Email only when the account signs in from a browser/device it has never used before.
    The very first device of an account is recorded silently."""
    import hashlib
    device = _device_label(user_agent)
    fp = hashlib.sha256(f"{device}|{(user_agent or '')[:200]}".encode()).hexdigest()[:20]
    prefix = f"login:{user.id}:"
    had_devices = _key_exists_with_prefix(prefix)
    if not claim_once(prefix + fp) or not had_devices:
        return False
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        "<p>Your KTM-WDC account was just signed in from a <strong>new device or browser</strong>.</p>"
        + _details_table([("Device", device), ("IP Address", ip),
                          ("Time", datetime.utcnow().strftime("%d %b %Y %H:%M UTC"))])
        + "<p><strong>Was this you?</strong> Then you don't need to do anything.</p>"
          "<p style='color:#991b1b;'><strong>Not you?</strong> Change your password immediately "
          "(profile menu → Change Password) and contact KTM-WDC.</p>"
    )
    return _send(user.email, user.full_name, "KTM-WDC: New sign-in to your account",
                 _layout("New sign-in detected", body, ("Change my password", _portal_link(user)), tone="#9a3412"))


@_safe
def password_changed(user, how: str = "changed") -> bool:
    body = (
        f"<p>Namaste <strong>{escape(user.full_name or '')}</strong>,</p>"
        f"<p>The password for your KTM-WDC account was <strong>{escape(how)}</strong> on "
        f"{datetime.utcnow().strftime('%d %b %Y at %H:%M UTC')}.</p>"
        "<p>If you did this, no action is needed.</p>"
        "<p style='color:#991b1b;'><strong>If you did NOT do this</strong>, use “Forgot password” on the sign-in page "
        "right away and contact KTM-WDC — someone may have access to your email or account.</p>"
    )
    return _send(user.email, user.full_name, "KTM-WDC: Your password was changed",
                 _layout("Password changed", body, ("Sign in", site_url("/login")), tone="#9a3412"))


# ---------------------------------------------------------------------------
# Daily cron: rent reminders, lease ending, lease ended
# ---------------------------------------------------------------------------

def run_daily_email_reminders(db, today: Optional[datetime] = None) -> dict:
    from datetime import timedelta
    from backend.models import BookingStatus, User, WarehouseRequest
    from backend.services.notification_sla_service import create_client_notification
    now = (today or datetime.utcnow()).replace(tzinfo=None)
    today_d = now.date()

    def ring(uid, event, title, text, rid):         # the same reminder on the phone and under the bell
        if uid:
            create_client_notification(db, uid, event, title, text, "BOOKING", rid, commit=True)
    counts = {"rent_due": 0, "lease_ending": 0, "lease_ended": 0}
    try:
        leases = db.query(WarehouseRequest).filter(
            WarehouseRequest.status == BookingStatus.ACTIVE_LEASED,
            WarehouseRequest.lease_start_date.isnot(None),
            WarehouseRequest.lease_end_date.isnot(None),
        ).all()
    except Exception:
        log.exception("Reminder query failed")
        return counts

    # Rent bills: make sure bills exist (idempotent), then email "bill issued" once and "due tomorrow/today" once.
    try:
        from backend.models import LeaseBill
        from backend.services import finance_service
        finance_service.ensure_due_bills(db, now)
        db.commit()
        for bill in db.query(LeaseBill).filter(LeaseBill.status == "DUE").all():
            try:
                bk = bill.booking
                if not bk or bk.status != BookingStatus.ACTIVE_LEASED or getattr(bk, "is_forfeited", False):
                    continue
                client = bk.client or db.query(User).filter(User.id == bill.client_id).first()
                if not client:
                    continue
                days_left = (bill.due_date.date() - today_d).days
                if 0 <= days_left <= 1:
                    claim_once(f"bill-issued:{bill.id}")
                    if claim_once(f"bill-due1:{bill.id}"):
                        ring(client.id, "RENT_PAYMENT_DUE", "Rent is due today" if days_left == 0 else "Rent is due tomorrow",
                             f"{bill.bill_number}: Rs. {bill.amount_npr:,.0f}. Please pay it in the app.", bk.id)
                        counts["rent_due"] += bool(bill_notice(bill, client, days_left))
                elif days_left >= 2 and claim_once(f"bill-issued:{bill.id}"):
                    ring(client.id, "RENT_PAYMENT_DUE", f"New rent bill: Rs. {bill.amount_npr:,.0f}",
                         f"{bill.bill_number}. Pay before {bill.due_date.strftime('%Y-%m-%d')}.", bk.id)
                    counts["rent_due"] += bool(bill_notice(bill, client, days_left))
            except Exception:
                log.exception("Bill email failed for bill %s", getattr(bill, "id", "?"))
    except Exception:
        log.exception("Bill emails failed")

    for b in leases:
        try:
            if getattr(b, "is_forfeited", False):
                continue
            client = b.client or db.query(User).filter(User.id == b.client_id).first()
            wh = b.warehouse
            owner = (wh.owner if wh else None)
            start = b.lease_start_date.replace(tzinfo=None)
            end = b.lease_end_date.replace(tzinfo=None)
            dtype = (getattr(b, "booking_duration_type", "MONTHLY") or "MONTHLY").upper()

            # Lease ending in 30 / 7 days
            days_to_end = (end.date() - today_d).days
            if days_to_end in (30, 7) and wh and claim_once(f"leaseend-soon:{b.id}:{days_to_end}"):
                ring(b.client_id, "LEASE_ENDING", f"Your lease ends in {days_to_end} days", f"{wh.title}. Extend it in the app, or plan to move your goods.", b.id)
                ring(wh.owner_id, "LEASE_ENDING", f"A lease ends in {days_to_end} days", f"{wh.title}: {b.space_text}.", b.id)
                counts["lease_ending"] += 1 if lease_ending_soon(b, client, owner, wh, days_to_end) else 0

            # Lease ended (look back 3 days so a missed cron run still sends it once)
            if -3 <= days_to_end <= 0 and end <= now and wh and claim_once(f"leaseended:{b.id}"):
                ring(b.client_id, "LEASE_ENDING", "Your lease has ended", f"{wh.title}. Extend it, or take your goods out.", b.id)
                ring(wh.owner_id, "LEASE_ENDING", "A lease has ended", f"{wh.title}: {b.space_text}.", b.id)
                counts["lease_ended"] += 1 if lease_ended(b, client, owner, wh) else 0
        except Exception:
            log.exception("Reminder failed for booking %s", getattr(b, "id", "?"))
    return counts


# ---------------------------------------------------------------------------
# Warehouse in-charge alerts (Ops app)
# ---------------------------------------------------------------------------

@_safe
def site_alert(db, warehouse, subject: str, heading: str, intro: str, rows: list,
               to_owner: bool = True, to_admins: bool = True, extra_user=None, tone: str = "#0f172a") -> int:
    """One email to the warehouse owner and/or admins (and optionally a client) about something at the site."""
    body = f"<p>{escape(intro)}</p>" + _details_table([("Warehouse", getattr(warehouse, "title", ""))] + list(rows))
    sent = 0
    if to_admins:
        sent += _send_admins(db, subject, _layout(heading, body, ("Open admin", site_url("/admin")), tone=tone))
    owner = getattr(warehouse, "owner", None)
    if to_owner and owner is not None and getattr(owner, "email", None):
        sent += 1 if _send(owner.email, owner.full_name or "", subject, _layout(heading, body, ("Open dashboard", _portal_link(owner)), tone=tone)) else 0
    if extra_user is not None and getattr(extra_user, "email", None):
        sent += 1 if _send(extra_user.email, extra_user.full_name or "", subject, _layout(heading, body, ("Open dashboard", _portal_link(extra_user)), tone=tone)) else 0
    return sent
