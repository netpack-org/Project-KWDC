"""
Insurance agencies (client's own solution, KTMWDC System document, 2027-01-01).

1. The admin lists the agencies, gives each a rating and marks one as the default.
2. The client chooses one (the default is on top). The request goes straight to the agency by email.
3. The agency has no account. The email holds a secret link to a page for this one request: there it sends the price.
4. The client pays KTM-WDC. When the payment is verified the agency is told, and adds the policy papers on the same page.
5. The policy is active then, and the client gets the papers by email and in the app. The admin sees every step.

UNDER_REVIEW -> QUOTED -> (payment PAID) -> ACTIVE_INSURED. AGENCY_DECLINED: the client may choose another agency.
Without any agency on the list everything works as before: the admin handles the request.
"""
import json
import logging
import re
import secrets
from datetime import datetime
from html import escape
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import InsuranceAgency, MediaAsset, StockInsurancePolicy
from backend.services.notification_emails import _details_table, _layout, _send, site_url

log = logging.getLogger(__name__)
ACTIVE = ("ACTIVE_INSURED", "APPROVED_ACTIVE")


def listed(db: Session) -> list:
    return sorted(db.query(InsuranceAgency).filter(InsuranceAgency.is_active.is_(True)).all(),
                  key=lambda a: (not a.is_default, -(a.rating or 0), a.name.lower()))


def pick(db: Session, agency_id: Optional[int]) -> Optional[InsuranceAgency]:
    """The agency the client chose. An older app sends none: then the default one, or the best rated."""
    rows = listed(db)
    if agency_id:
        a = next((x for x in rows if x.id == agency_id), None)
        if not a:
            raise HTTPException(status_code=404, detail="This insurance agency is not available. Please choose another one.")
        return a
    return rows[0] if rows else None


def hand_over(policy: StockInsurancePolicy, agency: InsuranceAgency) -> None:
    """A new secret link for this agency. An older link stops working."""
    policy.agency_id = agency.id
    policy.agency_key = secrets.token_urlsafe(24)
    policy.agency_sent_at = datetime.utcnow()
    policy.agency_note = None
    policy.underwriter_name = agency.name


def link(policy: StockInsurancePolicy) -> Optional[str]:
    return site_url(f"/insurance/agency/{policy.agency_key}") if policy.agency_key else None


def is_active(p: StockInsurancePolicy) -> bool:
    """Cover is running: the policy is issued AND its payment is verified."""
    return (p.status or "") in ACTIVE and (p.payment_status or "").upper() == "PAID"


def why_no_claim(p: StockInsurancePolicy) -> Optional[str]:
    if (p.status or "") not in ACTIVE:
        return "You can claim when the policy is active."
    if (p.payment_status or "").upper() != "PAID":
        return "You can claim when your payment for this policy is verified."
    return None


def why_no_payment(p: StockInsurancePolicy) -> Optional[str]:
    if (p.payment_status or "").upper() in ("PAID", "PAYMENT_SUBMITTED"):
        return "This premium is already paid or waiting for verification."
    if (p.status or "") in ("REJECTED", "CANCELLED", "EXPIRED", "AGENCY_DECLINED"):
        return "This request is closed."
    if p.agency_id and p.status == "UNDER_REVIEW":
        return f"{p.underwriter_name} has not sent the price yet. We tell you when it is here."
    return None


def step(p: StockInsurancePolicy) -> dict:
    """One plain line for the client, the agency and the admin."""
    who, pay = p.underwriter_name or "The insurer", (p.payment_status or "UNPAID").upper()
    if p.status in ACTIVE:
        return {"key": "ACTIVE", "text": "Active" if pay == "PAID" else "Active after your payment is verified" if pay == "PAYMENT_SUBMITTED"
                else "Waiting for your payment"}
    if p.status == "AGENCY_DECLINED":
        return {"key": "DECLINED", "text": f"{who} cannot insure these goods. Please choose another agency."}
    if p.status == "REJECTED":
        return {"key": "REJECTED", "text": "Declined"}
    if p.status == "QUOTED":
        if pay == "PAID":
            return {"key": "ISSUING", "text": f"Paid. {who} is preparing the policy papers."}
        if pay == "PAYMENT_SUBMITTED":
            return {"key": "VERIFYING", "text": "KTM-WDC is checking the payment."}
        return {"key": "PAY", "text": "The price is here. Pay to start the cover."}
    return {"key": "PRICING", "text": f"{who} is working out the price." if p.agency_id else "KTM-WDC is checking the request."}


def documents(p: StockInsurancePolicy) -> list:
    try:
        return json.loads(p.document_urls_json or "[]")
    except ValueError:
        return []


def for_everyone(p: StockInsurancePolicy) -> dict:
    """Added to the policy on the client's and the admin's screens."""
    no_claim, no_pay = why_no_claim(p), why_no_payment(p)
    return {"agency_id": p.agency_id, "agency_note": p.agency_note, "step": step(p), "documents": documents(p),
            "can_claim": no_claim is None, "why_no_claim": no_claim,
            "can_pay": no_pay is None, "why_no_payment": no_pay,
            "can_change_agency": p.status == "AGENCY_DECLINED" or (p.status == "UNDER_REVIEW" and bool(p.agency_id)),
            "quoted_at": p.quoted_at.strftime("%Y-%m-%d %H:%M") if p.quoted_at else None}


def _wa_number(phone: Optional[str]) -> Optional[str]:
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 10 and d.startswith("9"):
        return "977" + d
    return d if len(d) >= 11 else None


def whatsapp_to_client(p: StockInsurancePolicy) -> Optional[str]:
    """Opens WhatsApp with a ready message and links to the papers (the links work for two days)."""
    n = _wa_number(p.client.phone_number if p.client else None)
    if not n or not documents(p):
        return None
    lines = [f"Namaste {p.client.full_name}, your stock insurance {p.policy_number} ({p.underwriter_name}) is ready."]
    lines += [f"{d['name']}: {_open_link(d['url'])}" for d in documents(p)]
    lines.append("You also find the papers in the KTM-WDC app under Insurance.")
    return f"https://wa.me/{n}?text={quote(chr(10).join(lines))}"


def _open_link(url: str) -> str:
    from backend.services.private_files import key_for
    m = re.search(r"/api/uploads/media/(\d+)", url)
    return site_url(f"/api/uploads/media/{m.group(1)}?k={key_for(int(m.group(1)))}") if m else url


def _file_bytes(db: Session, url: str) -> Optional[bytes]:
    import base64

    import requests

    from backend.services.cloud_storage import private_open_url
    m = re.search(r"/api/uploads/media/(\d+)", url)
    a = db.query(MediaAsset).filter(MediaAsset.id == int(m.group(1))).first() if m else None
    if not a:
        return None
    try:
        if a.data_base64:
            return base64.b64decode(a.data_base64)
        src = a.cloud_url or private_open_url(a.storage_path)
        r = requests.get(src, timeout=20) if src else None
        return r.content if r is not None and r.status_code == 200 else None
    except Exception:
        log.exception("Policy paper %s could not be read for the email", url)
        return None


def _rows(p: StockInsurancePolicy) -> list:
    c = p.client
    return [("Request", p.policy_number), ("Client", getattr(c, "company_name", None) or getattr(c, "full_name", "")),
            ("Goods", p.commodity_type), ("Value of the goods", f"Rs. {float(p.declared_valuation_npr or 0):,.0f}"),
            ("Quantity", p.covered_quantity), ("Cover asked", p.coverage_scope),
            ("Warehouse", p.warehouse.title if p.warehouse else "")]


def email_agency(p: StockInsurancePolicy, what: str) -> bool:
    """what: NEW (price needed), PAID (papers needed)."""
    a = p.agency
    if not a or not p.agency_key:
        return False
    head, text, button = {
        "NEW": ("New insurance request", "A KTM-WDC client asks you to insure goods in a warehouse. Open the request and send your price.", "Open the request"),
        "PAID": ("Payment received: please issue the policy", "The client has paid and KTM-WDC has verified it. Please add the policy papers. "
                 "The client gets them by email at once.", "Add the policy papers"),
    }[what]
    body = (f"<p>Namaste {escape(a.contact_person or a.name)},</p><p>{text}</p>" + _details_table(_rows(p))
            + "<p>This link is only for this request and needs no password. Please do not forward it to other people.</p>")
    return _send(a.email, a.name, f"KTM-WDC: {head} ({p.policy_number})", _layout(head, body, (button, link(p))))


def email_quote(p: StockInsurancePolicy) -> bool:
    c = p.client
    body = (f"<p>Namaste {escape(c.full_name or '')},</p><p>{escape(p.underwriter_name or '')} has sent the price for your stock insurance.</p>"
            + _details_table(_rows(p)[2:] + [("Premium", f"Rs. {float(p.premium_amount_npr or 0):,.2f}"), ("13% VAT", f"Rs. {float(p.vat_13_percent or 0):,.2f}"),
                                             ("To pay", f"Rs. {float(p.total_payable_npr or 0):,.2f}"), ("Note", p.agency_note)])
            + "<p>Pay in the app or on the website under Insurance. The cover starts after your payment is verified and the policy is issued.</p>")
    return _send(c.email, c.full_name, f"KTM-WDC: Price for your stock insurance ({p.policy_number})",
                 _layout("The price for your insurance is here", body, ("Open Insurance", site_url("/marketplace"))))


def email_papers(db: Session, p: StockInsurancePolicy) -> bool:
    files, left_out = [], []
    room = 8_000_000                      # larger emails are refused by many mailboxes
    for d in documents(p):
        raw = _file_bytes(db, d["url"])
        if raw and len(raw) <= room:
            files.append((d["name"], raw))
            room -= len(raw)
        else:
            left_out.append(d["name"])
    c = p.client
    day = lambda x: x.strftime("%d %b %Y") if x else ""  # noqa: E731
    body = (f"<p>Namaste {escape(c.full_name or '')},</p><p>Your stock insurance is <strong style='color:#16a34a;'>active</strong>. "
            + ("The policy papers from " + escape(p.underwriter_name or "") + " are attached." if files else "You find the policy papers in the app under Insurance.")
            + "</p>" + _details_table([("Policy No.", p.policy_number), ("Insurer", p.underwriter_name), ("Warehouse", p.warehouse.title if p.warehouse else ""),
                                       ("Value insured", f"Rs. {float(p.declared_valuation_npr or 0):,.0f}"),
                                       ("Valid", f"{day(p.coverage_start_date)} to {day(p.coverage_end_date)}")])
            + (f"<p>Too large for this email, please open in the app: {escape(', '.join(left_out))}</p>" if files and left_out else ""))
    return _send(c.email, c.full_name, f"KTM-WDC: Your insurance policy {p.policy_number}",
                 _layout("Your insurance policy is ready", body, ("Open Insurance", site_url("/marketplace")), tone="#166534"), attachments=files or None)


def payment_verified(policy: StockInsurancePolicy) -> None:
    """After the premium is verified (bank check or online payment) and saved."""
    if policy.agency_id and policy.status == "QUOTED":
        email_agency(policy, "PAID")
