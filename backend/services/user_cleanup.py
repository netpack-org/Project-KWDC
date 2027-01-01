"""
Clean-up of users before go-live (asked by the owner 2026-12-28): keep admins, warehouse owners and warehouses,
delete every other account with everything that belongs to it.

How it decides, table by table, from the links between them:
- a row that must have a deleted person / lease / truck behind it goes too (a client's leases, stock, bills...);
- a row that only mentions one (who inspected a warehouse, which in-charge wrote a temperature) stays, the name is emptied;
- CASCADE lists the optional links that still mean "belongs to" (money records, invoices, guards, phones).
Warehouses with their photos, zones, bays, places and prices never belong to a deleted person, so they always stay.
Everything runs in one step: if any part fails, nothing is deleted.
"""
import enum
import hashlib
import json
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.models import Base, BookingStatus, FreightStatus, User, UserRole, Warehouse

T = Base.metadata.tables

CASCADE = {
    ("finance_ledger", "party_user_id"), ("finance_ledger", "booking_id"), ("payment_transactions", "booking_id"),
    ("tax_invoices", "storage_booking_id"), ("tax_invoices", "freight_order_id"), ("tax_invoices", "lease_bill_id"),
    ("push_tokens", "user_id"), ("push_tokens", "driver_id"), ("push_tokens", "guard_id"), ("push_tokens", "operator_id"),
}
# Never deleted, whatever happens to the people around them. If a link says otherwise the clean-up refuses to run.
PROTECTED = {"warehouses", "warehouse_photos", "warehouse_zones", "warehouse_bays", "warehouse_places", "handling_rates",
             "platform_configs", "invoice_sequences"}
SECRET_COLUMNS = {"hashed_password", "login_pin_hash", "login_pin", "otp_code", "pin_reset_otp", "delivery_otp", "token", "agency_key"}

ROLE_NAMES = {
    "commercial_client": "Clients", "fleet_partner": "Truck owners and owner-drivers", "warehouse_incharge": "Warehouse in-charges and staff",
    "equipment_owner": "Machine owners", "security_agency": "Security agencies", "property_owner": "Warehouse owners", "superadmin": "Admins",
}
RECORD_NAMES = {
    "drivers": "Drivers", "vehicles": "Vehicles", "heavy_equipments": "Machines", "equipment_operators": "Machine operators",
    "guard_personnel": "Security guards", "warehouse_requests": "Warehouse leases and requests", "stock_items": "Stock items",
    "inventory_units": "Boxes and pallets", "gate_passes": "Gate passes", "dispatch_orders": "Truck orders",
    "lease_bills": "Lease bills", "payment_transactions": "Payments", "tax_invoices": "VAT invoices", "refunds": "Refunds",
    "owner_payouts": "Payouts to warehouse owners", "finance_ledger": "Money book entries", "handling_charges": "Loading charges",
    "stock_insurance_policies": "Insurance policies", "equipment_jobs": "Machine jobs",
}


class ListChanged(Exception):
    pass


def _chunks(ids, n=900):
    ids = sorted(ids)
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def _links():
    """(table, column, parent table) for every link that points at a row's id."""
    for t in T.values():
        for c in t.columns:
            for fk in c.foreign_keys:
                yield t, c, fk.column.table.name


def kept_users(db: Session):
    """Admins, warehouse owners, and anyone who owns a warehouse under another account type."""
    owners = {r[0] for r in db.query(Warehouse.owner_id).distinct()}
    return [u for u in db.query(User).order_by(User.id).all()
            if u.role in (UserRole.SUPERADMIN, UserRole.PROPERTY_OWNER) or u.id in owners]


def plan(db: Session) -> dict:
    """{table: ids to delete}. Changes nothing."""
    keep = {u.id for u in kept_users(db)}
    gone = {"users": {r[0] for r in db.query(User.id)} - keep,
            "guard_personnel": {r[0] for r in db.execute(select(T["guard_personnel"].c.id))}}
    todo = {k: set(v) for k, v in gone.items() if v}
    links = [(t, c, p) for t, c, p in _links() if not c.nullable or (t.name, c.name) in CASCADE]
    while todo:
        nxt = {}
        for t, c, parent in links:
            for part in _chunks(todo.get(parent, ())):
                new = {r[0] for r in db.execute(select(t.c.id).where(c.in_(part)))} - gone.get(t.name, set())
                if new:
                    gone.setdefault(t.name, set()).update(new)
                    nxt.setdefault(t.name, set()).update(new)
        todo = nxt
    bad = [k for k in gone if gone[k] and k in PROTECTED]
    if bad:
        raise RuntimeError(f"Stopped: this would delete {', '.join(bad)}.")
    return {k: v for k, v in gone.items() if v}


def fingerprint(gone: dict) -> str:
    """Same list = same code. Deleting is refused when the list changed after it was shown."""
    main = ("users", "guard_personnel", "drivers", "vehicles", "warehouse_requests", "stock_items", "dispatch_orders", "tax_invoices")
    return hashlib.sha256(json.dumps([sorted(gone.get(k, ())) for k in main]).encode()).hexdigest()[:24]


def preview(db: Session) -> dict:
    from backend.routers.demo_data import is_test_email
    gone = plan(db)
    person = lambda u: {"id": u.id, "name": u.full_name, "company": u.company_name, "email": u.email, "test": is_test_email(u.email)}  # noqa: E731
    groups, kept = {}, {}
    owns = {r[0]: r[1] for r in db.query(Warehouse.owner_id, func.count(Warehouse.id)).group_by(Warehouse.owner_id)}
    for u in db.query(User).order_by(User.full_name).all():
        side = groups if u.id in gone.get("users", ()) else kept
        side.setdefault(u.role.value, []).append({**person(u), "warehouses": owns.get(u.id, 0)})
    order = list(ROLE_NAMES)
    pack = lambda g: [{"role": r, "label": ROLE_NAMES.get(r, r), "count": len(p), "people": p}  # noqa: E731
                      for r, p in sorted(g.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)]
    return {
        "delete": pack(groups), "keep": pack(kept),
        "delete_users": len(gone.get("users", ())), "keep_users": sum(len(p) for p in kept.values()),
        "warehouses_kept": db.query(Warehouse).count(),
        "records": [{"label": RECORD_NAMES[k], "count": len(gone[k])} for k in RECORD_NAMES if gone.get(k)],
        "other_records": sum(len(v) for k, v in gone.items() if k not in RECORD_NAMES and k != "users"),
        "code": fingerprint(gone),
    }


def _plain(col, v):
    if v is None:
        return None
    if col in SECRET_COLUMNS:
        return "(left out)"
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, str) and v.startswith("data:") and len(v) > 500:
        return "(picture left out)"
    return v if isinstance(v, (str, int, float, bool)) else str(v)


def backup(db: Session) -> dict:
    """Everything that would be deleted, to keep as a record. Passwords, PINs and codes are left out."""
    gone, out = plan(db), {}
    for name, ids in sorted(gone.items()):
        rows = out[name] = []
        for part in _chunks(ids):
            for r in db.execute(select(T[name]).where(T[name].c.id.in_(part))).mappings():
                rows.append({k: _plain(k, v) for k, v in r.items()})
    return {"made_at_utc": datetime.utcnow().isoformat(), "code": fingerprint(gone), "tables": out}


def run(db: Session, code: str) -> dict:
    gone = plan(db)
    if fingerprint(gone) != code:
        raise ListChanged()
    try:
        orders, places, wh = T["dispatch_orders"], T["warehouse_places"], T["warehouses"]
        # A truck order of someone who stays cannot go on without its truck.
        live = [FreightStatus.ASSIGNED, FreightStatus.PICKUP_IN_PROGRESS, FreightStatus.IN_TRANSIT, FreightStatus.REQUESTED]
        for col, parent in ((orders.c.fleet_partner_id, "users"), (orders.c.vehicle_id, "vehicles"),
                            (orders.c.driver_id, "drivers"), (orders.c.offered_vehicle_id, "vehicles")):
            for part in _chunks(gone.get(parent, ())):
                db.execute(orders.update().where(col.in_(part), orders.c.status.in_(live)).values(status=FreightStatus.CANCELLED))
        for part in _chunks(gone.get("vehicles", ())):
            db.execute(orders.update().where(orders.c.offered_vehicle_id.in_(part)).values(offered_vehicle_id=None, offer_state=None))
        for part in _chunks(gone.get("warehouse_requests", ())):
            db.execute(places.update().where(places.c.booking_id.in_(part)).values(booking_id=None))
        # Empty the optional links first, then delete from the outermost records inwards.
        for t, c, parent in _links():
            if c.nullable:
                for part in _chunks(gone.get(parent, ())):
                    db.execute(t.update().where(c.in_(part)).values({c.name: None}))
        for t in reversed(Base.metadata.sorted_tables):
            for part in _chunks(gone.get(t.name, ())):
                db.execute(t.delete().where(t.c.id.in_(part)))
        # The space of deleted leases is free again (only leases of people who stay still take space).
        if gone.get("warehouse_requests"):
            req = T["warehouse_requests"]
            used = dict(db.execute(select(req.c.warehouse_id, func.sum(req.c.allocated_billed_sqft)).where(or_(
                req.c.status == BookingStatus.ACTIVE_LEASED, req.c.status == BookingStatus.APPROVED_CONTRACT_DISPATCHED)
            ).group_by(req.c.warehouse_id)).all())
            for wid, total in db.execute(select(wh.c.id, wh.c.total_sqft)).all():
                db.execute(wh.update().where(wh.c.id == wid).values(
                    available_sqft=max(0.0, float(total or 0) - float(used.get(wid) or 0))))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"users": len(gone.get("users", ())), "records": sum(len(v) for k, v in gone.items() if k != "users")}
