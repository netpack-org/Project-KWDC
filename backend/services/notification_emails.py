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
        ("Leased Area", f"{float(booking.allocated_billed_sqft or 0):,.0f} sq ft"),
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
    sqft = float(booking.allocated_billed_sqft or 0)
    owner_rate = float(getattr(warehouse, "monthly_rate_per_sqft", 0) or 0)
    est_monthly = round(sqft * owner_rate * 0.90, 2)
    body = (
        f"<p>Namaste <strong>{escape(owner.full_name or '')}</strong>,</p>"
        f"<p>Good news! <strong>{sqft:,.0f} sq ft</strong> of your property <strong>“{escape(warehouse.title)}”</strong> "
        f"has been leased by <strong>KTM-WDC</strong> for <strong>{escape(_duration(booking))}</strong>.</p>"
        + _details_table([
            ("Lease Reference", f"KWDC-LEASE-{booking.id:04d}"),
            ("Leased Area", f"{sqft:,.0f} sq ft"),
            ("Lease Period", f"{_d(booking.lease_start_date)} to {_d(booking.lease_end_date)}"),
            ("Payout Starts", _d(booking.lease_start_date) + " (today)"),
            ("Estimated Monthly Payout", f"Rs. {est_monthly:,.2f} (your 90% share at Rs. {owner_rate:,.2f}/sq ft)" if owner_rate else ""),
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
