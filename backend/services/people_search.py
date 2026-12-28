"""
Admin search box: finds a person while they are on the phone (agreed 2026-12-28).

Looks for the words in names, companies, emails and places (the person's own area and the areas and names of their
warehouses). Numbers are compared digit by digit, so "+977 98-5112" and "985112" find the same person. Drivers, machine
operators and guards are found too. A vehicle plate finds its owner; a lease, trip or machine job number finds its client.
"""
import re
from typing import Dict, List

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.models import (
    DispatchOrder, Driver, EquipmentJob, EquipmentOperator, GuardPersonnel, SecurityAgency, User, UserKycProfile, UserRole,
    Vehicle, Warehouse, WarehouseRequest,
)

LIMIT = 30
ROLE_NAMES = {
    UserRole.PROPERTY_OWNER: "Warehouse owner", UserRole.COMMERCIAL_CLIENT: "Client", UserRole.FLEET_PARTNER: "Truck owner",
    UserRole.EQUIPMENT_OWNER: "Machine owner", UserRole.WAREHOUSE_INCHARGE: "Warehouse in-charge",
    UserRole.SECURITY_AGENCY: "Security agency", UserRole.SUPERADMIN: "Admin",
}
_REF = re.compile(r"(LEASE|FRT-2083|EQJOB-2083)-0*(\d+)$")
_REF_MODEL = {"LEASE": WarehouseRequest, "FRT-2083": DispatchOrder, "EQJOB-2083": EquipmentJob}


def _digits(q: str) -> str:
    """The number typed, without +977, spaces and dashes. Empty when the text is not a phone number."""
    if re.search(r"[^\d\s+()\-.]", q):
        return ""
    d = re.sub(r"\D", "", q)
    if len(d) > 10 and d.startswith("977"):
        d = d[3:]
    return d if len(d) >= 3 else ""


def _phone_like(col, digits: str):
    for ch in ("-", " ", "+", "(", ")"):
        col = func.replace(col, ch, "")
    return col.contains(digits)


def _all_words(words: List[str], cols, extra=None):
    """Every word must be somewhere: in one of the columns, or in what extra(word) allows."""
    return [or_(*[c.icontains(w, autoescape=True) for c in cols], *([extra(w)] if extra else [])) for w in words]


def search_people(db: Session, text: str) -> dict:
    q = " ".join((text or "").split())
    if len(q) < 2:
        return {"query": q, "people": [], "more": False}
    words, digits = q.split(), _digits(q)

    def owns_place(w):
        return User.id.in_(db.query(Warehouse.owner_id).filter(or_(*[
            c.icontains(w, autoescape=True) for c in (Warehouse.title, Warehouse.municipality, Warehouse.district, Warehouse.neighborhood_landmark)])))

    hit = [User.id.in_(ids) for ids in [_by_reference(db, q)] if ids]
    hit.append(User.id.in_(db.query(Vehicle.fleet_partner_id).filter(Vehicle.license_plate.icontains(q, autoescape=True))))
    if digits:
        hit += [_phone_like(User.phone_number, digits),
                User.id.in_(db.query(UserKycProfile.user_id).filter(_phone_like(UserKycProfile.contact_phone, digits)))]
    users = db.query(User).filter(or_(*hit)).limit(LIMIT + 1).all()
    if len(users) <= LIMIT:
        have = {u.id for u in users}
        by_words = db.query(User).filter(*_all_words(words, (User.full_name, User.company_name, User.email, User.operating_location), owns_place))
        users += [u for u in by_words.order_by(User.full_name).limit(LIMIT * 4).all() if u.id not in have]

    places: Dict[int, list] = {}
    for w in db.query(Warehouse).filter(Warehouse.owner_id.in_([u.id for u in users])).order_by(Warehouse.id).all():
        places.setdefault(w.owner_id, []).append(f"{w.title} ({w.municipality or w.district})")
    people = [{
        "kind": "user", "open_user_id": u.id, "name": u.full_name, "company": u.company_name, "role": ROLE_NAMES.get(u.role, u.role.value),
        "phone": u.phone_number, "email": u.email, "location": u.operating_location, "is_active": bool(u.is_active),
        "note": None if not places.get(u.id) else ", ".join(places[u.id][:3]) + (f" +{len(places[u.id]) - 3} more" if len(places[u.id]) > 3 else ""),
    } for u in users] + _staff(db, words, digits)

    low = q.lower()

    def rank(p):
        name = (p["name"] or "").lower()
        number = bool(digits) and digits in re.sub(r"\D", "", p["phone"] or "")
        return (not number, not name.startswith(low), low not in name, low not in (p["company"] or "").lower(), low not in (p["email"] or "").lower())

    people.sort(key=rank)
    return {"query": q, "people": people[:LIMIT], "more": len(people) > LIMIT}


def _by_reference(db: Session, q: str) -> list:
    m = _REF.search(q.upper())
    if not m:
        return []
    model = _REF_MODEL[m.group(1)]
    return [r[0] for r in db.query(model.client_id).filter(model.id == int(m.group(2)[:9])).all() if r[0]]


def _staff(db: Session, words, digits) -> list:
    """Drivers, machine operators and guards: they sign in with a phone number and have no user account."""
    out = []
    for model, name, role, boss_col in ((Driver, Driver.full_name, "Driver", Driver.fleet_partner_id),
                                        (EquipmentOperator, EquipmentOperator.full_name, "Machine operator", EquipmentOperator.owner_id),
                                        (GuardPersonnel, GuardPersonnel.guard_name, "Security guard", None)):
        cond = _phone_like(model.phone_number, digits) if digits else _all_words(words, (name,))
        rows = db.query(model).filter(*(cond if isinstance(cond, list) else [cond])).limit(LIMIT).all()
        if model is GuardPersonnel:
            agency = dict(db.query(SecurityAgency.id, SecurityAgency.user_id).filter(SecurityAgency.id.in_([r.agency_id for r in rows if r.agency_id])).all())
            sites = dict(db.query(Warehouse.id, Warehouse.title).filter(Warehouse.id.in_([r.assigned_warehouse_id for r in rows if r.assigned_warehouse_id])).all())
        boss_ids = [agency.get(r.agency_id) if boss_col is None else getattr(r, boss_col.key) for r in rows]
        bosses = {u.id: u for u in db.query(User).filter(User.id.in_([b for b in boss_ids if b])).all()}
        for r, b in zip(rows, boss_ids):
            boss = bosses.get(b)
            if model is Driver and boss and (boss.phone_number or "").strip() == (r.phone_number or "").strip():
                continue          # drives their own vehicle: already listed as the truck owner
            site = sites.get(r.assigned_warehouse_id) if model is GuardPersonnel else None
            note = [f"Works for {boss.company_name or boss.full_name}" if boss else None, f"At {site}" if site else None]
            out.append({"kind": role, "open_user_id": b if boss else None, "name": r.guard_name if model is GuardPersonnel else r.full_name,
                        "company": None, "role": role, "phone": r.phone_number, "email": None, "location": None,
                        "is_active": bool(r.is_active), "note": " · ".join(n for n in note if n) or None})
    return out
