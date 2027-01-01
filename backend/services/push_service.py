"""
Phone push notifications through Expo's free push service (no paid key needed).

- Every in-app notification for a user (create_client_notification) is also pushed to their phones.
- When a freight order moves to its next step, the client gets a "trip progress" notification
  (e.g. "▓▓▓▓░ On the road") that the app shows in the phone's notification bar.

Pushes are queued on the database session and only sent after the commit succeeds, so a failed
save never sends a message. Sending never breaks the request: errors are logged and ignored.
Off when KWDC_PUSH_DISABLED=1 and while tests run. On Android the installed app needs
mobile/google-services.json, and Expo needs the Firebase key (both set up 2026-12-31).
Each message is written to push_logs; check_receipts() later asks Expo whether Google took it.
Channels (made in mobile/src/notify.js): default, trips (silent bar), sos (alarm sound).
"""
import os
import sys
from calendar import timegm
from datetime import datetime, timedelta

from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

EXPO_URL = "https://exp.host/--/api/v2/push/send"
RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}
_KEY = "kwdc_push"
MIXED = "PUSH_TOO_MANY_EXPERIENCE_IDS"


def _enabled() -> bool:
    if os.environ.get("KWDC_PUSH_DISABLED", "").strip() in ("1", "true", "yes"):
        return False
    return "pytest" not in sys.modules


def queue_push(db: Session, title: str, body: str, user_ids=None, driver_ids=None, data=None, channel="default",
               guard_ids=None, operator_ids=None, site_id=None, machine_id=None, except_guard=None):
    """Remember a push; it goes out after db.commit().
    site_id: every guard posted at that warehouse. machine_id: every operator of that machine."""
    if db is None:
        return
    keep = lambda ids: [x for x in (ids or []) if x]  # noqa: E731
    db.info.setdefault(_KEY, []).append({
        "user_ids": keep(user_ids), "driver_ids": keep(driver_ids), "guard_ids": keep(guard_ids),
        "operator_ids": keep(operator_ids), "site_id": site_id, "machine_id": machine_id, "except_guard": except_guard,
        "title": (title or "")[:120], "body": (body or "")[:300], "data": data or {}, "channel": channel,
    })


def progress_bar(step: int, total: int) -> str:
    step = max(0, min(step, total))
    return "▓" * step + "░" * (total - step)


@event.listens_for(Session, "after_commit")
def _send_after_commit(session):
    items = session.info.pop(_KEY, None)
    if not items or not _enabled():
        return
    try:
        _deliver(items)
    except Exception as e:  # never break the request
        print(f"[PUSH] not sent: {e}")


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session):
    session.info.pop(_KEY, None)


def _phones(db, it) -> list:
    """The phones a message goes to. Switched-off people get nothing, and neither does a phone that was signed in
    before the password or PIN was changed (a lost phone stops ringing)."""
    from backend.models import Driver, EquipmentOperator, GuardPersonnel, PushToken, User
    guards, operators = set(it["guard_ids"]), set(it["operator_ids"])
    if it["site_id"]:
        guards |= {r[0] for r in db.query(GuardPersonnel.id).filter(GuardPersonnel.assigned_warehouse_id == it["site_id"])}
    guards.discard(it["except_guard"])
    if it["machine_id"]:
        operators |= {r[0] for r in db.query(EquipmentOperator.id).filter(EquipmentOperator.assigned_equipment_id == it["machine_id"])}
    out = []
    for kind, model, col, ids in (("user", User, PushToken.user_id, it["user_ids"]), ("driver", Driver, PushToken.driver_id, it["driver_ids"]),
                                  ("guard", GuardPersonnel, PushToken.guard_id, guards), ("operator", EquipmentOperator, PushToken.operator_id, operators)):
        if not ids:
            continue
        for tok, person in db.query(PushToken, model).join(model, model.id == col).filter(col.in_(list(ids))).all():
            if getattr(person, "is_active", True) is False:
                continue
            if person.sign_in_valid_from and tok.updated_at and timegm(tok.updated_at.timetuple()) < person.sign_in_valid_from:
                continue
            out.append((tok.id, tok.token, f"{kind} {person.id}", tok.app or ""))
    if it["user_ids"]:      # an owner who drives their own truck is signed in as a driver: owner messages must reach that phone too
        same = db.query(Driver.id, Driver.phone_number, User.phone_number).join(User, User.id == Driver.fleet_partner_id).filter(
            User.id.in_(it["user_ids"]), User.fleet_operator_type == "INDEPENDENT_OWNER", Driver.is_active.is_(True)).all()
        ids = [d for d, a, b in same if (a or "").strip() == (b or "").strip() and d not in it["driver_ids"]]
        if ids:
            out += _phones(db, {**it, "user_ids": [], "driver_ids": ids, "guard_ids": [], "operator_ids": [], "site_id": None, "machine_id": None})
    return out


def _deliver(items):
    from backend.database import SessionLocal
    from backend.models import PushLog
    db = SessionLocal()
    try:
        apps, logs, seen = {}, [], set()      # Expo refuses one request with phones of both apps: each app gets its own
        for it in sorted(items, key=lambda i: not i["driver_ids"]):      # a driver's own message first (it opens the right tab)
            for tid, tok, who, app in _phones(db, it):
                if (tok, it["title"], it["body"]) in seen:      # one person, two roles: ring once
                    continue
                seen.add((tok, it["title"], it["body"]))
                sos = it["channel"] == "sos"
                row = PushLog(push_token_id=tid, who=who, title=it["title"], channel=it["channel"], status="FAILED")
                logs.append(row)
                apps.setdefault(app, []).append(({"to": tok, "title": it["title"], "body": it["body"], "data": it["data"],
                                                  "sound": "sos_alarm.wav" if sos else "default", "channelId": it["channel"], "priority": "high"}, row))
        db.rollback()      # nothing stays open in the database while Expo is asked
        for part, rows in [tuple(zip(*(pairs[i:i + 100]))) for pairs in apps.values() for i in range(0, len(pairs), 100)]:
            tries = 2 if any(m["channelId"] == "sos" for m in part) else 1
            tickets, why = _send(list(part), tries)
            if MIXED in why and len(part) > 1:      # a phone saved without its app's name: send one by one
                one = [_send([m], tries) for m in part]
                tickets = [(t[0] if t else {"status": "error", "message": w or "Expo gave no answer for this phone."}) for t, w in one]
            for k, row in enumerate(rows):
                t = tickets[k] if k < len(tickets) else {"status": "error", "message": why or "Expo gave no answer for this phone."}
                if t.get("status") == "ok":
                    row.status, row.ticket_id = "SENT", t.get("id")
                else:
                    _failed(db, row, t)
        db.add_all(logs)
        db.commit()
    finally:
        db.close()


def _send(part: list, tries: int = 1):
    """(answers, what went wrong). An SOS is tried a second time when Expo does not answer."""
    import requests
    why = ""
    for _ in range(tries):
        try:
            r = requests.post(EXPO_URL, json=part, timeout=4, headers=_HEADERS)
            if r.status_code < 400:
                return (r.json() or {}).get("data") or [], ""
            why = f"Expo answered {r.status_code}: {r.text[:200]}"
            if r.status_code < 500 and r.status_code != 429:
                break
        except Exception as e:
            why = f"Expo did not answer: {type(e).__name__}"
    print(f"[PUSH] {why}")
    return [], why


def _failed(db: Session, row, answer: dict) -> None:
    from backend.models import PushToken
    code = (answer.get("details") or {}).get("error") or ""
    row.status, row.error = "FAILED", f"{code}: {answer.get('message') or ''}".strip(": ")[:300]
    if code == "DeviceNotRegistered" and row.push_token_id:      # the app was removed from that phone
        db.query(PushToken).filter(PushToken.id == row.push_token_id).delete()


def check_receipts(db: Session) -> dict:
    """Ask Expo what became of the messages it took: did Google accept them for the phone? Also drops rows older than 14 days."""
    import requests
    from backend.models import PushLog
    now = datetime.utcnow()
    db.query(PushLog).filter(PushLog.created_at < now - timedelta(days=14)).delete()
    rows = (db.query(PushLog).filter(PushLog.status == "SENT", PushLog.ticket_id.isnot(None), PushLog.created_at > now - timedelta(hours=24))
            .order_by(PushLog.id.desc()).limit(900).all())
    done = 0
    if rows:
        r = requests.post(RECEIPTS_URL, json={"ids": [x.ticket_id for x in rows]}, timeout=8, headers=_HEADERS)
        r.raise_for_status()
        got = (r.json() or {}).get("data") or {}
        for x in rows:
            a = got.get(x.ticket_id)
            if not a:
                continue
            done += 1
            if a.get("status") == "ok":
                x.status = "DELIVERED"
            else:
                _failed(db, x, a)
    db.commit()
    return {"checked": done, "waiting": len(rows) - done}


# ---------------------------------------------------------------------------------------------
# Freight trip progress: tell the client every time their truck moves to the next step.
# ---------------------------------------------------------------------------------------------
TRIP_STEPS = {
    "ASSIGNED": (2, "Truck assigned", "A driver and truck are on your order."),
    "PICKUP_IN_PROGRESS": (3, "Truck going to pickup", "The truck is on its way to collect your goods."),
    "IN_TRANSIT": (4, "On the road", "Your goods are loaded and on the way."),
    "DELIVERED": (5, "Delivered", "Your goods were delivered. Tap to rate the driver."),
    "CANCELLED": (0, "Cancelled", "This freight order was cancelled."),
}


def _register_freight_listener():
    from backend.models import DispatchOrder

    from sqlalchemy.orm.base import NEVER_SET, NO_VALUE

    @event.listens_for(DispatchOrder.status, "set", active_history=True)
    def _freight_status_changed(target, value, oldvalue, initiator):
        if oldvalue is NO_VALUE or oldvalue is NEVER_SET or oldvalue is None:
            return
        new = value.value if hasattr(value, "value") else str(value or "")
        old = oldvalue.value if hasattr(oldvalue, "value") else str(oldvalue)
        if new == old or new not in TRIP_STEPS or not target.id or not target.client_id:
            return
        db = object_session(target)
        if db is None:
            return
        step, head, text = TRIP_STEPS[new]
        ref = f"FRT-2083-{target.id:04d}"
        title = f"{ref} · {head}"
        body = (f"{progress_bar(step, 5)}  {text}" if step else text)
        from backend.services.notification_sla_service import create_client_notification
        create_client_notification(db, target.client_id, f"FREIGHT_{new}", title, body, "FREIGHT", target.id,
                                   push_data={"kind": "freight", "id": target.id, "step": step, "trip": True},
                                   push_channel="trips" if new in ("PICKUP_IN_PROGRESS", "IN_TRANSIT") else "default")   # big moments ring
        if new == "CANCELLED":
            stop = "This trip is cancelled. Do not go to the pickup."
            queue_push(db, f"{ref} is cancelled", stop, driver_ids=[target.driver_id], data={"kind": "newtrip", "id": target.id})
            if target.fleet_partner_id:
                create_client_notification(db, target.fleet_partner_id, "FREIGHT_CANCELLED", f"{ref} is cancelled", stop, "FREIGHT", target.id)


_register_freight_listener()


def _register_machine_listener():
    """The client is told when work with their rented machine starts, ends or is cancelled."""
    from backend.models import EquipmentJob
    words = {"IN_PROGRESS": "work has started", "COMPLETED": "work is finished", "CANCELLED": "rental is cancelled"}

    @event.listens_for(EquipmentJob.status, "set", active_history=True)
    def _job_status_changed(target, value, oldvalue, initiator):
        if value == oldvalue or value not in words or not target.id or not target.client_id:
            return
        db = object_session(target)
        if db is None:
            return
        from backend.services.notification_sla_service import create_client_notification
        name = target.equipment.model_name if target.equipment else "Your machine"
        create_client_notification(db, target.client_id, f"EQUIPMENT_{value}", f"{name}: {words[value]}",
                                   f"EQJOB-2083-{target.id:04d} at {target.site_address}.", "EQUIPMENT_JOB", target.id)


_register_machine_listener()


def _register_gate_listener():
    """The guards at the gate are told about each new gate pass, wherever in the system it was made."""
    from backend.models import GatePass

    @event.listens_for(GatePass, "after_insert")
    def _new_pass(mapper, connection, gp):
        if (gp.status or "").upper() != "PENDING":
            return
        way = "in" if (gp.pass_type or "").upper() == "INWARD" else "out"
        queue_push(object_session(gp), f"New gate pass: truck coming to {'bring goods in' if way == 'in' else 'take goods out'}",
                   f"GP-2083-{gp.id:04d} · {gp.vehicle_plate} · {gp.driver_name}", site_id=gp.warehouse_id, data={"kind": "pass", "id": gp.id})


_register_gate_listener()


def save_token(db: Session, token: str, user_id=None, driver_id=None, guard_id=None, operator_id=None, app=None, platform=None):
    from backend.models import PushToken
    tok = (token or "").strip()
    if not tok.startswith("ExponentPushToken[") and not tok.startswith("ExpoPushToken["):
        raise ValueError("Not an Expo push token.")
    row = db.query(PushToken).filter(PushToken.token == tok).first()
    if not row:
        row = PushToken(token=tok)
        db.add(row)
    row.user_id, row.driver_id, row.guard_id, row.operator_id = user_id, driver_id, guard_id, operator_id   # a phone belongs to whoever signed in last
    row.app, row.platform, row.updated_at = app, platform, datetime.utcnow()
    db.commit()
    return row


def forget_token(db: Session, token: str) -> None:
    from backend.models import PushToken
    db.query(PushToken).filter(PushToken.token == (token or "").strip()).delete()
    db.commit()
