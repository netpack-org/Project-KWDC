"""
Commission limit: a truck owner, owner-driver or machine owner who does not pay KTM-WDC's commission cannot take new
work (agreed 2026-12-28).

Commission counts from the day a trip is delivered or a machine job is completed, unless the client prepaid KTM-WDC
(then it was already kept). New work stops when either
  * the unpaid commission is MORE than the money limit (an amount for each approved vehicle, by its size, added up:
    a bike earns little per trip and a trailer a lot, and a company with ten trucks does ten times the work), or
  * the oldest unpaid commission is older than the allowed days.
Work already accepted can always be finished, so a client is never left with goods on the road.

A payment the partner has reported lifts the block while KTM-WDC checks it. If their last payment was not found in the
bank, the next report has to be confirmed first, so a made-up reference works only once.

Limits: PlatformConfig (everyone), users.commission_limit_npr (one partner), users.commission_pass_until (extra days).
"""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import CommissionPayment, DispatchOrder, EquipmentJob, FreightStatus, HeavyEquipment, User, UserRole, Vehicle

# Rupees of unpaid commission per vehicle, about three to five usual trips. The Super Admin can change them.
DEFAULT_LIMITS = {"TWO_WHEELER": 500, "THREE_WHEELER": 1500, "MINI_TRUCK": 3000, "MEDIUM_PICKUP": 4000, "SIX_WHEELER": 8000,
                  "TEN_WHEELER": 15000, "CONTAINER_TRAILER": 25000, "MACHINE": 10000}
NEAR_PERCENT = 80      # warn from here
NEAR_DAYS = 3          # or when this few days are left
FLEET, EQUIPMENT = "FLEET", "EQUIPMENT"
KIND_OF_ROLE = {UserRole.FLEET_PARTNER: FLEET, UserRole.EQUIPMENT_OWNER: EQUIPMENT}
_CLIENT_PAID_US = ("PAID", "SUBMITTED")   # prepaid to KTM-WDC, or the client says so and we are checking


def _naive(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.replace(tzinfo=None) if dt is not None and dt.tzinfo else dt


def due_items(db: Session, kind: str, partner_ids: Optional[List[int]] = None) -> Dict[int, List[dict]]:
    """Unpaid commission per partner: finished work only. The one place that decides what is owed."""
    out = defaultdict(list)
    if kind == FLEET:
        q = db.query(DispatchOrder.fleet_partner_id, DispatchOrder.id, DispatchOrder.kwdc_margin_amount,
                     DispatchOrder.delivered_at, DispatchOrder.created_at, DispatchOrder.client_payment_status).filter(
            DispatchOrder.status == FreightStatus.DELIVERED, DispatchOrder.fleet_partner_id.isnot(None),
            DispatchOrder.commission_settled.isnot(True), DispatchOrder.kwdc_margin_amount > 0)
        if partner_ids is not None:
            q = q.filter(DispatchOrder.fleet_partner_id.in_(partner_ids))
    else:
        q = db.query(HeavyEquipment.owner_id, EquipmentJob.id, EquipmentJob.platform_fee_npr, EquipmentJob.completed_at,
                     EquipmentJob.start_date, EquipmentJob.client_payment_status).join(
            HeavyEquipment, EquipmentJob.equipment_id == HeavyEquipment.id).filter(
            EquipmentJob.status == "COMPLETED", EquipmentJob.commission_settled.isnot(True), EquipmentJob.platform_fee_npr > 0)
        if partner_ids is not None:
            q = q.filter(HeavyEquipment.owner_id.in_(partner_ids))
    for pid, item_id, fee, done_at, created_at, paid in q.all():
        if (paid or "UNPAID") not in _CLIENT_PAID_US:
            out[pid].append({"id": item_id, "fee": round(float(fee), 2), "since": _naive(done_at or created_at)})
    return out


def rules(db: Session) -> dict:
    from backend.services.fare_service import get_platform_config
    c = get_platform_config(db)
    days = c.commission_grace_days
    return {"limits": {**DEFAULT_LIMITS, **json.loads(c.commission_limits_json or "{}")}, "grace_days": 15 if days is None else int(days),
            "rule_from": _naive(c.commission_rule_from) or datetime.utcnow()}


def _limits_of(db: Session, kind: str, ids: List[int], limits: dict) -> Dict[int, float]:
    """Each partner's money limit: the amounts of their approved vehicles or machines added up. With none approved yet,
    the amount of their smallest one."""
    ok, waiting = defaultdict(float), {}
    if kind == FLEET:
        rows = db.query(Vehicle.fleet_partner_id, Vehicle.category, Vehicle.is_verified).filter(Vehicle.fleet_partner_id.in_(ids)).all()
        rows = [(pid, limits.get(getattr(cat, "value", cat), limits["MINI_TRUCK"]), good) for pid, cat, good in rows]
    else:
        rows = db.query(HeavyEquipment.owner_id, HeavyEquipment.is_approved).filter(HeavyEquipment.owner_id.in_(ids)).all()
        rows = [(pid, limits["MACHINE"], good) for pid, good in rows]
    for pid, amount, good in rows:
        if good:
            ok[pid] += float(amount)
        waiting[pid] = min(float(amount), waiting.get(pid, float(amount)))
    return {i: ok[i] if i in ok else waiting.get(i, float(limits["TWO_WHEELER"])) for i in ids}


def _work_out(cfg: dict, normal: float, user, items: List[dict], payments: list) -> dict:
    now = datetime.utcnow()
    checking_ids, last_answer = set(), None
    for p in payments:                       # oldest first
        if p.status == "SUBMITTED":
            checking_ids.update(json.loads(p.item_ids_json or "[]"))
        else:
            last_answer = p.status
    trusted = last_answer != "REJECTED"
    due = round(sum(i["fee"] for i in items), 2)
    checking = round(sum(i["fee"] for i in items if i["id"] in checking_ids), 2)
    counted = [i for i in items if not (trusted and i["id"] in checking_ids)]
    owed = round(sum(i["fee"] for i in counted), 2)

    own = getattr(user, "commission_limit_npr", None)
    limit = normal if own is None else float(own)
    until = _naive(getattr(user, "commission_pass_until", None))
    has_pass = bool(until and until > now)
    # Commission from before this rule began gets the full number of days from the start of the rule.
    oldest = min((max(i["since"] or now, cfg["rule_from"]) for i in counted), default=None)
    pay_by = oldest + timedelta(days=cfg["grace_days"]) if oldest else None
    over_money, over_days = owed > limit, bool(pay_by and now > pay_by)
    days_left = max(0, (pay_by - now).days) if pay_by else None
    used = 0 if not owed else (100 if owed >= limit else int(owed * 100 / limit))
    if owed and (over_money or over_days) and not has_pass:
        state = "BLOCKED"
    elif owed and not has_pass and (used >= NEAR_PERCENT or days_left <= NEAR_DAYS):
        state = "NEAR"
    else:
        state = "OK"
    return {
        "state": state, "blocked": state == "BLOCKED", "reason": ("MONEY" if over_money else "DAYS") if state == "BLOCKED" else None,
        "due_npr": due, "checking_npr": checking, "to_pay_npr": round(due - checking, 2), "limit_npr": limit, "normal_limit_npr": normal,
        "own_limit": own is not None, "grace_days": cfg["grace_days"], "days_left": days_left, "used_percent": used,
        "pay_by": pay_by.strftime("%Y-%m-%d") if pay_by else None,
        "pass_until": until.strftime("%Y-%m-%d") if has_pass else None,
        "_oldest_id": min((i["id"] for i in counted), default=None),
    }


def statuses(db: Session, kind: str, partner_ids: Optional[List[int]] = None) -> Dict[int, dict]:
    """The limit state of every partner who owes something (or of the partners asked for)."""
    items = due_items(db, kind, partner_ids)
    ids = list(partner_ids) if partner_ids is not None else list(items)
    if not ids:
        return {}
    cfg = rules(db)
    normal = _limits_of(db, kind, ids, cfg["limits"])
    pays = defaultdict(list)
    for p in (db.query(CommissionPayment).filter(CommissionPayment.partner_type == kind, CommissionPayment.partner_id.in_(ids))
              .order_by(CommissionPayment.id).all()):
        pays[p.partner_id].append(p)
    users = {u.id: u for u in db.query(User).filter(User.id.in_(ids)).all()}
    return {i: _work_out(cfg, normal[i], users.get(i), items.get(i, []), pays[i]) for i in ids}


def status_for(db: Session, kind: str, partner_id: Optional[int]) -> Optional[dict]:
    if not partner_id:
        return None
    s = statuses(db, kind, [partner_id])[partner_id]
    s.pop("_oldest_id")
    from backend.config import settings
    from backend.services import partner_deposit
    s["pay_to"] = settings.COMPANY_BANK_DETAILS or None
    s["deposit"] = partner_deposit.summary(db, partner_id)
    return s


def blocked_ids(db: Session, kind: str) -> set:
    return {i for i, s in statuses(db, kind).items() if s["blocked"]}


def hide_numbers(text: Optional[str]) -> Optional[str]:
    """A stopped partner sees the rides but cannot ring anybody about them: phone numbers typed into the text are hidden."""
    return re.sub(r"(?<!\d)\+?\d(?:[\s\-]?\d){6,}(?!\d)", "(number hidden)", text) if text else text


def require_can_work(db: Session, kind: str, partner_id: Optional[int], company_driver: bool = False) -> None:
    """Refuses new work for a partner over the limit, and says what to do."""
    s = status_for(db, kind, partner_id)
    if not s or not s["blocked"]:
        return
    if company_driver:
        raise HTTPException(status_code=403, detail="Your company must pay the KTM-WDC commission before new trips. Please tell your manager.")
    work = "trips" if kind == FLEET else "jobs"
    why = (f"your limit is Rs. {s['limit_npr']:,.0f}" if s["reason"] == "MONEY"
           else f"it was not paid within {s['grace_days']} days")
    raise HTTPException(status_code=403, detail=f"You cannot take new {work} yet: you owe KTM-WDC Rs. {s['due_npr']:,.0f} commission and {why}. "
                                                f"Pay it and send the payment reference to continue.")


def after_work(db: Session, kind: str, partner_id: Optional[int]) -> None:
    """A trip or job was completed: cut the commission from the deposit, then warn if something is still owed."""
    from backend.services import partner_deposit
    partner_deposit.use_deposit(db, kind, partner_id)
    tell_partner(db, kind, partner_id)


def tell_partner(db: Session, kind: str, partner_id: Optional[int], state: Optional[dict] = None) -> None:
    """One message when a partner comes near the limit and one when they are stopped. Call after saving. Never raises."""
    from backend.services.notification_emails import claim_once
    from backend.services.notification_sla_service import create_client_notification
    try:
        s = state or (statuses(db, kind, [partner_id]).get(partner_id) if partner_id else None)
        if not s or s["state"] == "OK":
            return
        if not claim_once(f"commission-limit:{kind}:{partner_id}:{s['state']}:{s['_oldest_id']}"):
            return
        work = "trips" if kind == FLEET else "jobs"
        if s["state"] == "BLOCKED":
            title = f"New {work} are stopped"
            text = f"You owe KTM-WDC Rs. {s['due_npr']:,.0f} commission. Pay it and send the payment reference to take new {work} again."
        else:
            title = "Please pay your commission soon"
            text = (f"You owe KTM-WDC Rs. {s['due_npr']:,.0f} of your Rs. {s['limit_npr']:,.0f} limit. "
                    f"Pay by {s['pay_by']} so that new {work} do not stop.")
        create_client_notification(db, user_id=partner_id, event_type="COMMISSION_LIMIT", title=title, message=text,
                                   related_type="COMMISSION", related_id=None)
        db.commit()
    except Exception:
        db.rollback()


def daily_reminders(db: Session) -> int:
    """Daily job: the days run out even when nobody opens the app."""
    from backend.services import partner_deposit
    n = 0
    for kind in (FLEET, EQUIPMENT):
        for pid in list(due_items(db, kind)):
            partner_deposit.use_deposit(db, kind, pid)
        for pid, s in statuses(db, kind).items():
            if s["state"] != "OK":
                tell_partner(db, kind, pid, s)
                n += 1
    return n
