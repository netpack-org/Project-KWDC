"""
Phone push notifications through Expo's free push service (no paid key needed).

- Every in-app notification for a user (create_client_notification) is also pushed to their phones.
- When a freight order moves to its next step, the client gets a "trip progress" notification
  (e.g. "▓▓▓▓░ On the road") that the app shows in the phone's notification bar.

Pushes are queued on the database session and only sent after the commit succeeds, so a failed
save never sends a message. Sending never breaks the request: errors are logged and ignored.
Off when KWDC_PUSH_DISABLED=1 and while tests run. On Android, push to an installed app (APK)
also needs the Firebase key set up in EAS at go-live; until then the app still shows the
progress itself while it is open.
"""
import os
import sys
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

EXPO_URL = "https://exp.host/--/api/v2/push/send"
_KEY = "kwdc_push"


def _enabled() -> bool:
    if os.environ.get("KWDC_PUSH_DISABLED", "").strip() in ("1", "true", "yes"):
        return False
    return "pytest" not in sys.modules


def queue_push(db: Session, title: str, body: str, user_ids=None, driver_ids=None, data=None, channel="default"):
    """Remember a push; it goes out after db.commit()."""
    if db is None:
        return
    db.info.setdefault(_KEY, []).append({
        "user_ids": [u for u in (user_ids or []) if u], "driver_ids": [d for d in (driver_ids or []) if d],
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


def _deliver(items):
    import requests
    from backend.database import SessionLocal
    from backend.models import PushToken
    db = SessionLocal()
    try:
        messages = []
        for it in items:
            q = db.query(PushToken)
            toks = []
            if it["user_ids"]:
                toks += [t.token for t in q.filter(PushToken.user_id.in_(it["user_ids"])).all()]
            if it["driver_ids"]:
                toks += [t.token for t in db.query(PushToken).filter(PushToken.driver_id.in_(it["driver_ids"])).all()]
            for tok in dict.fromkeys(toks):
                messages.append({"to": tok, "title": it["title"], "body": it["body"], "data": it["data"],
                                 "sound": "default", "channelId": it["channel"], "priority": "high"})
    finally:
        db.close()
    for i in range(0, len(messages), 100):
        r = requests.post(EXPO_URL, json=messages[i:i + 100], timeout=4,
                          headers={"Accept": "application/json", "Content-Type": "application/json"})
        if r.status_code >= 400:
            print(f"[PUSH] Expo answered {r.status_code}: {r.text[:200]}")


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
                                   push_channel="trips")


_register_freight_listener()


def save_token(db: Session, token: str, user_id=None, driver_id=None, app=None, platform=None):
    from backend.models import PushToken
    tok = (token or "").strip()
    if not tok.startswith("ExponentPushToken[") and not tok.startswith("ExpoPushToken["):
        raise ValueError("Not an Expo push token.")
    row = db.query(PushToken).filter(PushToken.token == tok).first()
    if not row:
        row = PushToken(token=tok)
        db.add(row)
    row.user_id, row.driver_id = user_id, driver_id      # a phone belongs to whoever signed in last
    row.app, row.platform, row.updated_at = app, platform, datetime.utcnow()
    db.commit()
    return row
