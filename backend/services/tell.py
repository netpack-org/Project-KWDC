"""Short helpers for bell + phone messages that several pages send. The message goes out when the caller commits."""
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from backend.models import BookingStatus, IncidentReport, StockItem, User, Warehouse, WarehouseInchargeAssignment, WarehouseRequest
from backend.services.notification_sla_service import create_client_notification, notify_superadmins
from backend.services.push_service import queue_push


def tell_incharges(db: Session, warehouse_id: int, event: str, title: str, message: str,
                   related_type: Optional[str] = None, related_id: Optional[int] = None, skip: Optional[int] = None) -> None:
    """Everybody who looks after this warehouse (skip: the person who did it)."""
    ids = {r[0] for r in db.query(WarehouseInchargeAssignment.incharge_id).filter(
        WarehouseInchargeAssignment.warehouse_id == warehouse_id, WarehouseInchargeAssignment.is_active.is_(True))}
    for uid in sorted(ids - {skip}):
        create_client_notification(db, uid, event, title, message, related_type, related_id)


def tell_new_duty(db: Session, incharge_id: int, added: Iterable[int], removed: Iterable[int] = ()) -> None:
    """An in-charge's warehouses changed."""
    names = lambda ids: ", ".join(r[0] for r in db.query(Warehouse.title).filter(Warehouse.id.in_(list(ids))).order_by(Warehouse.title))  # noqa: E731
    added, removed = set(added), set(removed)
    if added:
        create_client_notification(db, incharge_id, "SITE_ASSIGNED", "New warehouse for you", f"You now also look after: {names(added)}.")
    if removed:
        create_client_notification(db, incharge_id, "SITE_ASSIGNED", "Warehouse taken off your list", f"You no longer look after: {names(removed)}.")


def tell_truck_booked(db: Session, passes: list, warehouse_title: str) -> None:
    """A client made gate passes: the in-charge can get ready. (The guards are told by push_service.)"""
    gp = passes[0]
    way = "bring goods in" if (gp.pass_type or "").upper() == "INWARD" else "take goods out"
    many = len(passes) > 1
    tell_incharges(db, gp.warehouse_id, "GATE_PASS_NEW", f"{len(passes)} trucks coming to {way}" if many else f"Truck coming to {way}",
                   f"{warehouse_title}: " + ", ".join(f"GP-2083-{p.id:04d} ({p.vehicle_plate})" for p in passes[:6]) + ".", "GATE_PASS", gp.id)


def tell_truck_arrived(db: Session, gp) -> None:
    create_client_notification(db, gp.client_id, "GATE_PASS_UPDATE", f"Your truck has arrived: GP-2083-{gp.id:04d}",
                               f"Truck {gp.vehicle_plate or ''} was let in. The in-charge is now checking your goods.", "GATE_PASS", gp.id)


def clients_at(db: Session, warehouse_id: int) -> set:
    """Clients who rent space here now, or still have goods inside."""
    rent = db.query(WarehouseRequest.client_id).filter(WarehouseRequest.warehouse_id == warehouse_id, WarehouseRequest.status == BookingStatus.ACTIVE_LEASED)
    goods = db.query(StockItem.client_id).filter(StockItem.warehouse_id == warehouse_id, StockItem.total_quantity > 0)
    return {r[0] for r in rent.all() + goods.all() if r[0]}


SOS_WORDS = {"FIRE": "Fire", "THEFT": "Theft or break-in", "MEDICAL": "Injury or medical", "ATTACK": "Threat or fight", "OTHER": "Emergency"}


def tell_sos(db: Session, wh: Warehouse, rep: IncidentReport, kind: str, title: str, message: str, *, by_user: Optional[int] = None,
             by_guard: Optional[int] = None, update: bool = False) -> set:
    """The one place that sends an SOS, whoever pressed the button (guard or in-charge): admins, warehouse owner, clients,
    in-charges and guards. The first alarm rings with the siren, later details are a normal message.
    The person who pressed is not rung. Clients do not get the staff's names and numbers. Returns the staff's mobile numbers for SMS."""
    channel = "default" if update else "sos"
    notify_superadmins(db, "SOS", title, message, "INCIDENT", rep.id, push_channel=channel)
    bosses = {r[0] for r in db.query(WarehouseInchargeAssignment.incharge_id).filter(
        WarehouseInchargeAssignment.warehouse_id == wh.id, WarehouseInchargeAssignment.is_active.is_(True))}
    staff = (bosses | ({wh.owner_id} if wh.owner_id else set())) - {by_user}
    for uid in sorted(staff):
        create_client_notification(db, uid, "SOS", title, message, "INCIDENT", rep.id, push_channel=channel)
    word = SOS_WORDS.get(kind, "Emergency")
    for uid in sorted(clients_at(db, wh.id) - staff - {by_user}):
        create_client_notification(db, uid, "SOS", f"SOS update at {wh.title}: {word}" if update else f"SOS at {wh.title}",
                                   "The warehouse team is handling it. We will contact you if your goods are affected." if update else
                                   "An emergency was reported at the warehouse where you keep goods. The in-charge, owner and KTM-WDC were told.",
                                   "INCIDENT", rep.id, push_channel=channel)
    queue_push(db, title, message, site_id=wh.id, except_guard=by_guard, data={"kind": "sos"}, channel=channel)
    return {p for (p,) in db.query(User.phone_number).filter(User.id.in_(list(staff) or [-1])) if p}
