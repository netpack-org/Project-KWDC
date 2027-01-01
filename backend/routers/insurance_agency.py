"""Insurance agencies: the admin's list, the client's choice, and the page an agency opens with its secret link."""
import json
import re
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles
from backend.database import get_db
from backend.models import InsuranceAgency, StockInsurancePolicy, UserRole, User
from backend.services import insurance_agency as ia
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(prefix="/api/insurance", tags=["Insurance agencies"])
ADMIN = require_roles([UserRole.SUPERADMIN])
MAX_FILES, MAX_BYTES = 10, 4 * 1024 * 1024


# ---------------------------------------------------------------- client
@router.get("/agencies")
def agencies_for_client(current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT, UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    return {"agencies": [{"id": a.id, "name": a.name, "rating": a.rating, "about": a.about, "is_default": bool(a.is_default)} for a in ia.listed(db)]}


class ChooseIn(BaseModel):
    agency_id: int


@router.post("/{policy_id}/agency")
def choose_another_agency(policy_id: int, payload: ChooseIn, current_user: User = Depends(require_roles([UserRole.COMMERCIAL_CLIENT])),
                          db: Session = Depends(get_db)):
    p = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id, StockInsurancePolicy.client_id == current_user.id).with_for_update().first()
    if not p:
        raise HTTPException(status_code=404, detail="Insurance request not found.")
    if p.status not in ("UNDER_REVIEW", "AGENCY_DECLINED"):
        raise HTTPException(status_code=409, detail="The price is here already, so the agency cannot be changed. Make a new request instead.")
    a = ia.pick(db, payload.agency_id)
    if p.agency_id == a.id:
        raise HTTPException(status_code=400, detail="Please choose a different agency.")
    ia.hand_over(p, a)
    p.status = "UNDER_REVIEW"
    notify_superadmins(db, "INSURANCE_AGENCY", f"Insurance request moved: {p.policy_number}", f"{current_user.full_name} now asks {a.name}.", "INSURANCE", p.id)
    db.commit()
    ia.email_agency(p, "NEW")
    return {"message": f"Your request was sent to {a.name}.", "step": ia.step(p)}


# ---------------------------------------------------------------- admin
class AgencyIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    email: EmailStr
    contact_person: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    about: Optional[str] = Field(None, max_length=500)
    rating: float = Field(4.0, ge=1, le=5)
    is_default: bool = False
    is_active: bool = True


def _agency_json(a: InsuranceAgency, n: int = 0) -> dict:
    return {"id": a.id, "name": a.name, "email": a.email, "contact_person": a.contact_person, "phone": a.phone, "about": a.about,
            "rating": a.rating, "is_default": bool(a.is_default), "is_active": bool(a.is_active), "requests": n}


@router.get("/admin/agencies")
def admin_agencies(current_user: User = Depends(ADMIN), db: Session = Depends(get_db)):
    used = [i for (i,) in db.query(StockInsurancePolicy.agency_id).filter(StockInsurancePolicy.agency_id.isnot(None))]
    rows = db.query(InsuranceAgency).order_by(InsuranceAgency.is_active.desc(), InsuranceAgency.is_default.desc(), InsuranceAgency.name).all()
    return {"agencies": [_agency_json(a, used.count(a.id)) for a in rows]}


@router.post("/admin/agencies")
@router.post("/admin/agencies/{agency_id}")
def save_agency(payload: AgencyIn, agency_id: Optional[int] = None, current_user: User = Depends(ADMIN), db: Session = Depends(get_db)):
    a = db.query(InsuranceAgency).filter(InsuranceAgency.id == agency_id).first() if agency_id else InsuranceAgency()
    if not a:
        raise HTTPException(status_code=404, detail="Agency not found.")
    same = [x for x in db.query(InsuranceAgency).all() if x.name.strip().lower() == payload.name.strip().lower() and x.id != agency_id]
    if same:
        raise HTTPException(status_code=409, detail=f"{same[0].name} is already in the list. Change that one.")
    for k, v in payload.model_dump().items():
        setattr(a, k, (v.strip() or None) if isinstance(v, str) else v)
    a.rating = round(a.rating, 1)
    if not a.is_active:
        a.is_default = False
    db.add(a)
    db.flush()
    if a.is_default:
        db.query(InsuranceAgency).filter(InsuranceAgency.id != a.id).update({"is_default": False}, synchronize_session=False)
    db.commit()
    return {"message": f"{a.name} saved.", "agency": _agency_json(a)}


@router.post("/admin/{policy_id}/resend")
def resend_to_agency(policy_id: int, current_user: User = Depends(ADMIN), db: Session = Depends(get_db)):
    """Sends the agency's link again. The link stays the same, so one that was copied by hand keeps working."""
    p = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.id == policy_id).first()
    if not p or not p.agency_id or not p.agency_key:
        raise HTTPException(status_code=404, detail="This request has no agency.")
    if p.status not in ("UNDER_REVIEW", "QUOTED"):
        raise HTTPException(status_code=409, detail="This request is finished.")
    sent = ia.email_agency(p, "PAID" if (p.payment_status or "") == "PAID" else "NEW")
    return {"message": f"Sent to {p.agency.email}." if sent else "The email could not be sent. Copy the link and send it yourself.", "sent": sent, "link": ia.link(p)}


# ---------------------------------------------------------------- the agency's page (no account, secret link)
def _by_key(db: Session, key: str, lock: bool = False) -> StockInsurancePolicy:
    q = db.query(StockInsurancePolicy).filter(StockInsurancePolicy.agency_key == key) if len(key) >= 30 else None
    p = (q.with_for_update() if lock else q).first() if q is not None else None
    if not p:
        raise HTTPException(status_code=404, detail="This link does not work any more. Please use the newest email from KTM-WDC or call us.")
    return p


def _page(p: StockInsurancePolicy) -> dict:
    c, pay = p.client, (p.payment_status or "UNPAID").upper()
    stage = ("DONE" if p.status in ia.ACTIVE else "CLOSED" if p.status not in ("UNDER_REVIEW", "QUOTED") else
             "PAPERS" if p.status == "QUOTED" and pay == "PAID" else "CHECKING" if pay == "PAYMENT_SUBMITTED" else
             "WAITING" if p.status == "QUOTED" else "PRICE")
    return {
        "stage": stage, "agency": p.underwriter_name, "number": p.policy_number,
        "client": {"name": c.full_name, "company": c.company_name, "phone": c.phone_number, "email": c.email} if c else {},
        "warehouse": {"name": p.warehouse.title, "place": ", ".join(x for x in (p.warehouse.municipality, p.warehouse.district) if x)} if p.warehouse else {},
        "goods": p.commodity_type, "value_npr": p.declared_valuation_npr, "quantity": p.covered_quantity, "cover": p.coverage_scope,
        "list": p.stock_manifest_summary, "invoice": p.invoice_document_ref, "packing_list": p.packing_list_doc_url,
        "premium_npr": p.premium_amount_npr if p.status != "UNDER_REVIEW" else None, "vat_npr": p.vat_13_percent, "total_npr": p.total_payable_npr,
        "note": p.agency_note, "documents": ia.documents(p),
        "start": p.coverage_start_date.strftime("%Y-%m-%d") if p.coverage_start_date else None,
        "end": p.coverage_end_date.strftime("%Y-%m-%d") if p.coverage_end_date else None,
        "whatsapp": ia.whatsapp_to_client(p) if stage == "DONE" else None,
    }


@router.get("/agency/{key}")
def agency_page_data(key: str, db: Session = Depends(get_db)):
    return _page(_by_key(db, key))


class PriceIn(BaseModel):
    premium_npr: float = Field(..., gt=0, le=1_000_000_000)     # without VAT
    note: Optional[str] = Field(None, max_length=1000)


@router.post("/agency/{key}/price")
def agency_price(key: str, payload: PriceIn, db: Session = Depends(get_db)):
    p = _by_key(db, key, lock=True)
    if _page(p)["stage"] not in ("PRICE", "WAITING"):
        raise HTTPException(status_code=409, detail="The price cannot be changed any more.")
    p.premium_amount_npr = round(payload.premium_npr, 2)
    p.vat_13_percent = round(p.premium_amount_npr * 0.13, 2)
    p.total_payable_npr = round(p.premium_amount_npr + p.vat_13_percent, 2)
    p.premium_rate_percent = round(p.premium_amount_npr / float(p.declared_valuation_npr or 1) * 100, 4)
    p.agency_note = (payload.note or "").strip() or None
    p.status, p.quoted_at = "QUOTED", datetime.utcnow()
    text = f"{p.underwriter_name}: Rs. {p.total_payable_npr:,.2f} with VAT."
    create_client_notification(db, p.client_id, "INSURANCE_PRICE", "The price for your insurance is here", f"{text} Pay to start the cover.", "INSURANCE", p.id)
    notify_superadmins(db, "INSURANCE_AGENCY", f"Insurance price sent: {p.policy_number}", text, "INSURANCE", p.id)
    db.commit()
    ia.email_quote(p)
    return {"message": "Your price was sent to the client.", **_page(p)}


class DeclineIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


@router.post("/agency/{key}/decline")
def agency_decline(key: str, payload: DeclineIn, db: Session = Depends(get_db)):
    p = _by_key(db, key, lock=True)
    if _page(p)["stage"] not in ("PRICE", "WAITING"):
        raise HTTPException(status_code=409, detail="This request cannot be declined any more. Please call KTM-WDC.")
    p.status, p.agency_note = "AGENCY_DECLINED", payload.reason.strip()
    create_client_notification(db, p.client_id, "INSURANCE_DECLINED", f"{p.underwriter_name} cannot insure these goods",
                               f"{p.agency_note} Please choose another agency under Insurance.", "INSURANCE", p.id)
    notify_superadmins(db, "INSURANCE_AGENCY", f"Agency declined: {p.policy_number}", f"{p.underwriter_name}: {p.agency_note}", "INSURANCE", p.id)
    db.commit()
    return {"message": "We told the client.", **_page(p)}


@router.post("/agency/{key}/file")
def agency_file(key: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    from backend.routers.uploads import _persist_asset
    from backend.services.cloud_storage import safe_type
    p = _by_key(db, key, lock=True)
    if _page(p)["stage"] != "PAPERS":
        raise HTTPException(status_code=409, detail="Papers can be added after the client's payment is verified.")
    docs = ia.documents(p)
    if len(docs) >= MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Not more than {MAX_FILES} files.")
    name = re.sub(r"[^\w .()-]", "_", (file.filename or "policy.pdf").replace("\\", "/").rsplit("/", 1)[-1])[-120:]
    ctype = safe_type(file.content_type, name) or ""
    if not (ctype == "application/pdf" or ctype.startswith("image/")):
        raise HTTPException(status_code=400, detail="Please choose a PDF or a photo.")
    raw = file.file.read(MAX_BYTES + 1)
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="The file is empty or larger than 4 MB.")
    a = _persist_asset(db, None, name, ctype, "INSURANCE_POLICY", raw)
    p = _by_key(db, key, lock=True)
    docs = ia.documents(p) + [{"name": name, "url": f"/api/uploads/media/{a.id}"}]
    p.document_urls_json = json.dumps(docs)
    db.commit()
    return _page(p)


@router.post("/agency/{key}/file/{index}/remove")
def agency_file_remove(key: str, index: int, db: Session = Depends(get_db)):
    p = _by_key(db, key, lock=True)
    docs = ia.documents(p)
    if _page(p)["stage"] != "PAPERS" or not 0 <= index < len(docs):
        raise HTTPException(status_code=409, detail="This file cannot be removed.")
    docs.pop(index)
    p.document_urls_json = json.dumps(docs)
    db.commit()
    return _page(p)


class IssueIn(BaseModel):
    policy_number: str = Field(..., min_length=3, max_length=100)
    start: date
    end: date


@router.post("/agency/{key}/issue")
def agency_issue(key: str, payload: IssueIn, db: Session = Depends(get_db)):
    p = _by_key(db, key, lock=True)
    if _page(p)["stage"] != "PAPERS":
        raise HTTPException(status_code=409, detail="The policy can be issued after the client's payment is verified.")
    if not ia.documents(p):
        raise HTTPException(status_code=400, detail="Add the policy paper first (PDF or photo).")
    if payload.end <= payload.start or payload.end <= datetime.utcnow().date() or payload.end > payload.start + timedelta(days=366 * 5):
        raise HTTPException(status_code=400, detail="Please check the dates of the cover.")
    number = payload.policy_number.strip()
    if db.query(StockInsurancePolicy.id).filter(StockInsurancePolicy.policy_number == number, StockInsurancePolicy.id != p.id).first():
        raise HTTPException(status_code=409, detail="This policy number is already used for another request.")
    p.policy_number = number
    p.coverage_start_date = datetime.combine(payload.start, datetime.min.time())
    p.coverage_end_date = datetime.combine(payload.end, datetime.min.time())
    p.status, p.documents_sent_at = "ACTIVE_INSURED", datetime.utcnow()
    p.certificate_qr_payload = (f"KTM-WDC-INSURANCE|POLICY:{number}|UNDERWRITER:{p.underwriter_name}|CLIENT_ID:{p.client_id}|"
                                f"VALUATION_NPR:{p.declared_valuation_npr}|PREMIUM_NPR:{p.total_payable_npr}|VALID_UNTIL:{payload.end}")
    create_client_notification(db, p.client_id, "INSURANCE_ACTIVE", "Your stock insurance is active",
                               f"{p.underwriter_name}, policy {number}, until {payload.end}. The papers are in the app and in your email.", "INSURANCE", p.id)
    notify_superadmins(db, "INSURANCE_AGENCY", f"Insurance issued: {number}", f"{p.underwriter_name} sent the papers to {p.client.full_name if p.client else 'the client'}.",
                       "INSURANCE", p.id)
    db.commit()
    sent = ia.email_papers(db, p)
    return {"message": "The policy is active. " + ("The client has the papers by email." if sent else "The client finds the papers in the app."), **_page(p)}
