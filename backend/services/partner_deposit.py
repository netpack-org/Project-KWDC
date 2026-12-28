"""
Deposit paid in advance by a truck owner, owner-driver or machine owner (agreed 2026-12-28).

The partner pays KTM-WDC, sends the reference, and Finance confirms it. After that the commission of each trip or job is
cut from the deposit by itself when the work is COMPLETED (not when accepted, so a cancelled trip needs no refund).
What the deposit cannot cover stays owed and follows the normal limit (services/commission_limit.py).

One row per money movement in partner_deposit_entries; the balance is the sum of the confirmed rows. `source_key` is
unique, so one trip can never be charged twice.
"""
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import DispatchOrder, EquipmentJob, PartnerDepositEntry as Entry, User

MIN_TOPUP, MAX_TOPUP = 100, 1_000_000
WORDS = {"TOPUP": "Deposit added", "COMMISSION": "Commission", "COMMISSION_BACK": "Commission given back", "REFUND": "Deposit returned to you"}


def balances(db: Session, partner_ids: List[int]) -> Dict[int, float]:
    rows = (db.query(Entry.partner_id, func.sum(Entry.amount_npr)).filter(Entry.status == "DONE", Entry.partner_id.in_(partner_ids))
            .group_by(Entry.partner_id).all()) if partner_ids else []
    return {pid: round(float(s or 0), 2) for pid, s in rows}


def summary(db: Session, partner_id: int) -> dict:
    """Balance, money being checked and the last movements, for the partner's own screen."""
    rows = db.query(Entry).filter(Entry.partner_id == partner_id, Entry.status != "REJECTED").order_by(Entry.id.desc()).limit(15).all()
    checking = db.query(func.sum(Entry.amount_npr)).filter(Entry.partner_id == partner_id, Entry.status == "SUBMITTED").scalar()
    return {"balance_npr": balances(db, [partner_id]).get(partner_id, 0.0), "checking_npr": round(float(checking or 0), 2),
            "history": [{"date": r.created_at.strftime("%Y-%m-%d"), "what": WORDS.get(r.kind, r.kind), "job": r.label,
                         "amount_npr": r.amount_npr, "checking": r.status == "SUBMITTED"} for r in rows]}


def _lock(db: Session, partner_id: int) -> None:
    """Two trips finishing in the same second must not both spend the last rupees."""
    db.query(User.id).filter(User.id == partner_id).with_for_update().first()


def submit_topup(db: Session, user: User, amount: float, reference: str, method: str) -> Entry:
    ref = (reference or "").strip()
    if not amount or not MIN_TOPUP <= float(amount) <= MAX_TOPUP:
        raise HTTPException(status_code=400, detail=f"Enter an amount from Rs. {MIN_TOPUP} to Rs. {MAX_TOPUP:,}.")
    if len(ref) < 4:
        raise HTTPException(status_code=400, detail="Enter the bank / eSewa / Khalti reference of your payment.")
    if db.query(Entry.id).filter(Entry.kind == "TOPUP", Entry.status != "REJECTED", func.lower(Entry.reference) == ref.lower()).first():
        raise HTTPException(status_code=409, detail="This payment reference was already sent.")
    from backend.services.notification_sla_service import notify_superadmins
    e = Entry(partner_id=user.id, kind="TOPUP", amount_npr=round(float(amount), 2), status="SUBMITTED",
              method=(method or "BANK_TRANSFER").upper()[:30], reference=ref[:120])
    db.add(e)
    notify_superadmins(db, event_type="ADMIN_PAYMENT_SUBMITTED", title="Deposit to verify",
                       message=f"{user.full_name} paid a deposit of Rs. {e.amount_npr:,.2f}, ref {ref}.", related_type="COMMISSION", related_id=None)
    db.commit()
    return e


def verify_topup(db: Session, entry_id: int, approve: bool, admin: User, note: str = "") -> Entry:
    from backend.services import commission_limit, finance_service
    from backend.services.notification_sla_service import create_client_notification
    e = db.query(Entry).filter(Entry.id == entry_id, Entry.kind == "TOPUP").with_for_update().first()
    if not e:
        raise HTTPException(status_code=404, detail="Deposit not found.")
    if e.status != "SUBMITTED":
        raise HTTPException(status_code=400, detail="Already processed.")
    e.status = "DONE" if approve else "REJECTED"
    e.verified_by_id, e.verified_at, e.note = admin.id, datetime.utcnow(), (note or "")[:255] or None
    if approve:
        finance_service.record_entry(db, "IN", "PARTNER_DEPOSIT", e.amount_npr, method=e.method, reference=e.reference,
                                     party_user_id=e.partner_id, related_type="DEPOSIT", related_id=e.id, recorded_by_id=admin.id)
    create_client_notification(db, user_id=e.partner_id, event_type="COMMISSION_DEPOSIT",
                               title="Deposit added" if approve else "Deposit not confirmed",
                               message=(f"Rs. {e.amount_npr:,.0f} is in your deposit. Commission is cut from it after each finished job." if approve
                                        else f"We could not find payment ref {e.reference}. {note}".strip()),
                               related_type="COMMISSION", related_id=None)
    db.commit()
    if approve:
        for kind in (commission_limit.FLEET, commission_limit.EQUIPMENT):
            use_deposit(db, kind, e.partner_id)     # what was already owed is paid first
    return e


def use_deposit(db: Session, kind: str, partner_id: Optional[int]) -> float:
    """Cuts the commission of finished work from the deposit, oldest first. Returns what was cut. Never raises."""
    from backend.services import commission_limit
    from backend.services.finance_service import pending_commission_item_ids
    if not partner_id:
        return 0.0
    try:
        if balances(db, [partner_id]).get(partner_id, 0.0) <= 0:
            return 0.0
        _lock(db, partner_id)
        left = balances(db, [partner_id]).get(partner_id, 0.0)
        items = commission_limit.due_items(db, kind, [partner_id]).get(partner_id, [])
        reported = pending_commission_item_ids(db, kind, partner_id)      # paid another way, being checked
        model, cut = (DispatchOrder if kind == commission_limit.FLEET else EquipmentJob), 0.0
        for i in sorted(items, key=lambda x: (x["since"] or datetime.min, x["id"])):
            if i["id"] in reported or i["fee"] > left:
                continue
            db.add(Entry(partner_id=partner_id, kind="COMMISSION", amount_npr=-i["fee"], status="DONE", source_key=f"{kind}:{i['id']}",
                         label=f"{'FRT' if kind == commission_limit.FLEET else 'EQJOB'}-2083-{i['id']:04d}"))
            job = db.get(model, i["id"])
            job.commission_settled = True
            if hasattr(job, "commission_settled_at"):
                job.commission_settled_at = datetime.now(timezone.utc)
            left, cut = round(left - i["fee"], 2), round(cut + i["fee"], 2)
        db.commit()
        return cut
    except Exception:
        db.rollback()
        return 0.0


def give_back_commission(db: Session, kind: str, item_id: int) -> None:
    """The client paid KTM-WDC after the job, so the commission is kept from that money: undo the cut. Caller commits."""
    e = db.query(Entry).filter(Entry.source_key == f"{kind}:{item_id}").first()
    if e and not db.query(Entry.id).filter(Entry.source_key == f"{kind}:{item_id}:BACK").first():
        db.add(Entry(partner_id=e.partner_id, kind="COMMISSION_BACK", amount_npr=-e.amount_npr, status="DONE",
                     source_key=f"{kind}:{item_id}:BACK", label=e.label))


def refund(db: Session, user: User, amount: float, reference: str, method: str, admin: User) -> float:
    """Finance sent unused deposit back to the partner's bank. Returns what is left."""
    from backend.services import finance_service
    from backend.services.notification_sla_service import create_client_notification
    ref = (reference or "").strip()
    _lock(db, user.id)
    have = balances(db, [user.id]).get(user.id, 0.0)
    if not amount or not 0 < float(amount) <= have:
        raise HTTPException(status_code=400, detail=f"The deposit has Rs. {have:,.2f}. Enter that much or less.")
    if len(ref) < 4:
        raise HTTPException(status_code=400, detail="Enter the bank reference of the money you sent back.")
    e = Entry(partner_id=user.id, kind="REFUND", amount_npr=-round(float(amount), 2), status="DONE", reference=ref[:120],
              method=(method or "BANK_TRANSFER").upper()[:30], verified_by_id=admin.id, verified_at=datetime.utcnow())
    db.add(e)
    db.flush()
    finance_service.record_entry(db, "OUT", "PARTNER_DEPOSIT_REFUND", -e.amount_npr, method=e.method, reference=ref, party_user_id=user.id,
                                 related_type="DEPOSIT", related_id=e.id, recorded_by_id=admin.id)
    create_client_notification(db, user_id=user.id, event_type="COMMISSION_DEPOSIT", title="Deposit returned to you",
                               message=f"Rs. {-e.amount_npr:,.0f} was sent to your bank, ref {ref}.", related_type="COMMISSION", related_id=None)
    db.commit()
    return round(have + e.amount_npr, 2)
