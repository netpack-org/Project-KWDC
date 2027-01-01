"""
Admin: everything that happens on the platform, newest first, and the money of every freight trip.

Every notice to any person goes through client_notifications, so this list needs no second log. Site reports of in-charges
and incidents are added. The page asks again every few seconds.
"""
import csv
import io
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from backend.auth_utils import require_roles
from backend.database import get_db
from backend.models import ClientNotification, DispatchOrder, FreightStatus, IncidentReport, User, UserRole, WarehouseActivityLog

router = APIRouter(prefix="/api/admin", tags=["Admin activity"])
ADMIN = require_roles([UserRole.SUPERADMIN])
NEPAL = timedelta(hours=5, minutes=45)

AREAS = {       # filter on the page -> words in event_type / related_type
    "WAREHOUSE": ("WAREHOUSE", "BOOKING", "LEASE", "SCHEDULE", "OWNER", "SITE", "CONTRACT", "FEATURE", "SLA"),
    "STOCK": ("STOCK", "GATE", "INBOUND", "HANDLING", "GOODS"),
    "FREIGHT": ("FREIGHT", "TRIP", "VEHICLE", "DRIVER", "DISPATCH"),
    "MONEY": ("PAY", "BILL", "REFUND", "COMMISSION", "DEPOSIT", "INVOICE", "CASH"),
    "INSURANCE": ("INSURANCE",),
    "SAFETY": ("SOS", "INCIDENT", "GUARD", "SECURITY"),
    "PEOPLE": ("KYC", "USER", "ACCOUNT", "REGISTER"),
    "MACHINES": ("EQUIPMENT",),
}


def _area(*words) -> str:
    text = " ".join(w or "" for w in words).upper()
    return next((a for a, keys in AREAS.items() if any(k in text for k in keys)), "OTHER")


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"


@router.get("/activity")
def activity(q: str = "", area: str = "", before: Optional[int] = None, current_user: User = Depends(ADMIN), db: Session = Depends(get_db)):
    """One row per notice; the people who got the same notice are joined. `before` = the id to go on from (older rows)."""
    words, area = q.strip()[:80], area.strip().upper()
    rows = db.query(ClientNotification).options(joinedload(ClientNotification.user))
    if before:
        rows = rows.filter(ClientNotification.id < before)
    if words:
        people = db.query(User.id).filter(or_(User.full_name.ilike(_like(words), escape="\\"), User.company_name.ilike(_like(words), escape="\\")))
        rows = rows.filter(or_(ClientNotification.title.ilike(_like(words), escape="\\"), ClientNotification.message.ilike(_like(words), escape="\\"),
                               ClientNotification.user_id.in_(people)))
    if area in AREAS:
        rows = rows.filter(or_(*[c.ilike(_like(k), escape="\\") for k in AREAS[area] for c in (ClientNotification.event_type, ClientNotification.related_type)]))
    found = rows.order_by(ClientNotification.id.desc()).limit(400).all()
    out, same = [], {}
    for n in found:
        key = (n.event_type, n.title, n.message, n.related_id, int(n.created_at.timestamp() // 120) if n.created_at else 0)
        who = {"name": (n.user.company_name or n.user.full_name) if n.user else "Deleted user", "role": n.user.role.value if n.user else "", "seen": bool(n.is_read)}
        if key in same:
            same[key]["to"].append(who)
            continue
        same[key] = {"id": f"n{n.id}", "at": n.created_at, "area": _area(n.event_type, n.related_type), "event": n.event_type, "title": n.title,
                     "text": n.message, "related_type": n.related_type, "related_id": n.related_id, "to": [who]}
        out.append(same[key])
    oldest = found[-1].created_at if len(found) == 400 else None
    if not before:
        since = oldest or datetime(2000, 1, 1)
        if area in ("", "WAREHOUSE"):
            for r in db.query(WarehouseActivityLog).filter(WarehouseActivityLog.created_at >= since).order_by(WarehouseActivityLog.id.desc()).limit(60):
                out.append({"id": f"r{r.id}", "at": r.created_at, "area": "WAREHOUSE", "event": "SITE_REPORT", "title": f"Site report: {r.summary}", "text": r.detailed_notes,
                            "related_type": "WAREHOUSE", "related_id": r.warehouse_id, "to": []})
        if area in ("", "SAFETY"):
            for r in db.query(IncidentReport).filter(IncidentReport.created_at >= since).order_by(IncidentReport.id.desc()).limit(60):
                out.append({"id": f"i{r.id}", "at": r.created_at, "area": "SAFETY", "event": "INCIDENT", "title": f"Incident: {r.incident_category.replace('_', ' ').lower()}",
                            "text": getattr(r, "description", "") or "", "related_type": "WAREHOUSE", "related_id": r.warehouse_id, "to": []})
        if words:
            out = [x for x in out if x["id"][0] == "n" or words.lower() in f"{x['title']} {x['text']}".lower()]
    out.sort(key=lambda x: x["at"] or datetime(2000, 1, 1), reverse=True)
    for x in out:
        x["at"] = (x["at"] + NEPAL).strftime("%Y-%m-%d %H:%M") if x["at"] else ""
    return {"rows": out, "older_from": found[-1].id if len(found) == 400 else None, "areas": list(AREAS)}


# ---------------------------------------------------------------- freight money
def _day(v: str, what: str) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.strptime(v, "%Y-%m-%d") - NEPAL
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{what} is not a correct date.")


def _trip(o: DispatchOrder, people: dict, due: dict) -> dict:
    fare = round(float(o.base_freight_tariff or o.total_fare_npr or 0), 2)
    fee = round(float(o.kwdc_margin_amount or 0), 2)
    pay = o.client_payment_status or "UNPAID"
    done = o.status == FreightStatus.DELIVERED
    how = "CASH" if pay == "CASH_COLLECTED" else "DIGITAL" if pay == "PAID" else "CHECKING" if pay == "SUBMITTED" else "UNPAID"
    payout = due.get(o.id)
    if how == "DIGITAL":
        partner = "PAID" if payout and payout.status == "PAID" else "TO_PAY"
    else:
        partner = "HAS_CASH" if how == "CASH" else ""
    return {
        "id": o.id, "number": f"FRT-2083-{o.id:04d}", "date": (o.created_at + NEPAL).strftime("%Y-%m-%d") if o.created_at else "",
        "client": people.get(o.client_id, ""), "partner": people.get(o.fleet_partner_id, ""), "driver": o.driver.full_name if o.driver else "",
        "vehicle": o.vehicle.license_plate if o.vehicle else "", "route": f"{o.pickup_address} → {o.stops[-1].destination_address}" if o.stops else o.pickup_address,
        "status": o.status.value, "done": done, "fare": fare, "how": how, "commission": fee,
        "commission_state": "RECEIVED" if o.commission_settled else "DUE" if done or how == "CASH" else "LATER",
        "partner_share": round(max(0.0, fare - fee), 2), "partner_state": partner,
    }


@router.get("/freight-ledger")
def freight_ledger(start: str = "", end: str = "", how: str = "", q: str = "", export: bool = False,
                   current_user: User = Depends(ADMIN), db: Session = Depends(get_db)):
    from backend.models import PartnerPayout
    a, b = _day(start, "The first day"), _day(end, "The last day")
    rows = db.query(DispatchOrder).options(joinedload(DispatchOrder.driver), joinedload(DispatchOrder.vehicle), joinedload(DispatchOrder.stops)).filter(
        DispatchOrder.status.notin_([FreightStatus.REQUESTED, FreightStatus.CANCELLED]))
    if a:
        rows = rows.filter(DispatchOrder.created_at >= a)
    if b:
        rows = rows.filter(DispatchOrder.created_at < b + timedelta(days=1))
    orders = rows.order_by(DispatchOrder.id.desc()).limit(5000).all()
    ids = {i for o in orders for i in (o.client_id, o.fleet_partner_id) if i}
    people = {i: c or n for i, c, n in db.query(User.id, User.company_name, User.full_name).filter(User.id.in_(ids or {-1}))}
    due = {p.related_id: p for p in db.query(PartnerPayout).filter(PartnerPayout.partner_type == "FREIGHT")}
    trips = [_trip(o, people, due) for o in orders]
    if how:
        trips = [t for t in trips if t["how"] == how.upper()]
    if q.strip():
        w = q.strip().lower()
        trips = [t for t in trips if w in " ".join((t["number"], t["client"], t["partner"], t["driver"], t["vehicle"], t["route"])).lower()]
    add = lambda key, test=lambda t: True: round(sum(t[key] for t in trips if test(t)), 2)  # noqa: E731
    total = {
        "trips": len(trips), "fare": add("fare"), "cash": add("fare", lambda t: t["how"] == "CASH"), "digital": add("fare", lambda t: t["how"] == "DIGITAL"),
        "unpaid": add("fare", lambda t: t["how"] in ("UNPAID", "CHECKING")), "commission": add("commission"),
        "commission_received": add("commission", lambda t: t["commission_state"] == "RECEIVED"),
        "commission_due": add("commission", lambda t: t["commission_state"] == "DUE"),
        "partner_share": add("partner_share"), "payout_to_send": add("partner_share", lambda t: t["partner_state"] == "TO_PAY"),
    }
    if export:
        f = io.StringIO()
        cols = ["number", "date", "client", "partner", "driver", "vehicle", "route", "status", "fare", "how", "commission", "commission_state", "partner_share", "partner_state"]
        w = csv.writer(f)
        w.writerow(cols)
        for t in trips:     # a cell that starts with = + - @ would run as a formula in Excel
            w.writerow([f"'{v}" if isinstance(v := t[c], str) and v[:1] in "=+-@" else v for c in cols])
        return Response("\ufeff" + f.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="freight-ledger.csv"'})
    return {"total": total, "trips": trips[:500], "shown": min(500, len(trips))}
