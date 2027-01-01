"""
Client Notifications & 2-Hour SLA / Gate Pass Lock Sweeper Service
Handles:
1. Persistent ClientNotification creation for booking, SLA, feature requests, scheduled space requests, and gate passes.
2. Automatic expiration of unconfirmed 2-hour SLA booking holds & 30-min SLA warning notifications.
3. Option-A dual confirmation activation helper (requires Client Advance+Deposit Paid AND Admin Confirmation).
4. Automatic GatePass expiration & StockItem lock release.
"""
from datetime import datetime, timezone, timedelta
from typing import Optional
from sqlalchemy.orm import Session

from backend.models import (
    WarehouseRequest, BookingStatus, ClientNotification,
    GatePass, GatePassStockLink, User, UserRole
)


def create_client_notification(
    db: Session,
    user_id: int,
    event_type: str,
    title: str,
    message: str,
    related_type: Optional[str] = None,
    related_id: Optional[int] = None,
    commit: bool = False,
    push_data: Optional[dict] = None,
    push_channel: Optional[str] = None,
) -> ClientNotification:
    # An SOS rings with the alarm sound ("sos"); everything else is a normal message.
    push_channel = push_channel or ("sos" if event_type == "SOS" else "default")
    # Also sent to the user's phones (after the save succeeds). See push_service.
    from backend.services.push_service import queue_push
    queue_push(db, title, message, user_ids=[user_id], channel=push_channel,
               data={"event_type": event_type, "related_type": related_type, "related_id": related_id, **(push_data or {})})
    notif = ClientNotification(
        user_id=user_id,
        event_type=event_type,
        title=title,
        message=message,
        related_type=related_type,
        related_id=related_id,
        is_read=False,
    )
    db.add(notif)
    if commit:
        db.commit()
        db.refresh(notif)
    return notif


def notify_superadmins(
    db: Session,
    event_type: str,
    title: str,
    message: str,
    related_type: Optional[str] = None,
    related_id: Optional[int] = None,
    commit: bool = False,
    push_channel: Optional[str] = None,
) -> list[ClientNotification]:
    """Fan out persistent priority alerts to all active SuperAdmin accounts."""
    admins = db.query(User).filter(User.role == UserRole.SUPERADMIN).all()
    created: list[ClientNotification] = []
    for adm in admins:
        created.append(
            create_client_notification(
                db,
                user_id=adm.id,
                event_type=event_type,
                title=title,
                message=message,
                related_type=related_type,
                related_id=related_id,
                commit=False,
                push_channel=push_channel,
            )
        )
    if commit and created:
        db.commit()
        for n in created:
            db.refresh(n)
    return created


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def try_activate_booking_option_a(db: Session, booking: WarehouseRequest) -> bool:
    """
    Option A Activation:
    Requires BOTH Client Payment (advance_payment_status == 'PAID') AND Admin Confirmation (admin_confirmed == True).
    Returns True if the booking transitioned to ACTIVE_LEASED, False if still awaiting the other party.
    """
    if booking.status == BookingStatus.ACTIVE_LEASED:
        return True
    if booking.status in (BookingStatus.CANCELLED, BookingStatus.COMPLETED):
        return False

    is_paid = (getattr(booking, "advance_payment_status", "PAYMENT_DUE") or "PAYMENT_DUE") in ("PAID", "VERIFIED")
    is_admin_ok = bool(getattr(booking, "admin_confirmed", False))
    if not (is_paid and is_admin_ok):
        return False

    now_naive = datetime.utcnow()
    sla_exp = _to_naive_utc(getattr(booking, "sla_expires_at", None))
    if sla_exp and now_naive > sla_exp:
        return False

    wh = booking.warehouse
    if wh and float(wh.available_sqft or 0.0) < float(booking.allocated_billed_sqft or 0.0):
        return False

    if wh:
        wh.available_sqft = max(0.0, float(wh.available_sqft or 0.0) - float(booking.allocated_billed_sqft or 0.0))

    now_utc = datetime.now(timezone.utc)
    booking.status = BookingStatus.ACTIVE_LEASED
    booking.sla_status = "CONFIRMED"
    booking.assigned_at = now_utc
    booking.lease_start_date = now_utc
    booking.lease_end_date = now_utc + timedelta(days=getattr(booking, "duration_days", 90) or 90)
    booking.is_gate_frozen = False
    if float(getattr(booking, "security_deposit_npr", 0.0) or 0.0) > 0:
        booking.deposit_status = "HELD"

    wh_title = wh.title if wh else f"Warehouse #{booking.warehouse_id}"
    create_client_notification(
        db,
        user_id=booking.client_id,
        event_type="LEASE_ACTIVATED",
        title=f"Lease Activated & Warehouse Assigned: {wh_title}",
        message=(
            f"Your booking #{booking.id} for {booking.space_text} at {wh_title} "
            f"is now ACTIVE in My Active Leases. Digital contract and gate pass clearance are ready."
        ),
        related_type="BOOKING",
        related_id=booking.id,
    )
    create_client_notification(
        db,
        user_id=booking.client_id,
        event_type="CONTRACT_READY",
        title=f"Contract Ready: KWDC-CLI-2083-{booking.id:04d}",
        message=f"Signed storage agreement for {wh_title} is available to download in My Active Leases.",
        related_type="BOOKING",
        related_id=booking.id,
    )
    if wh and wh.owner_id:
        create_client_notification(
            db,
            user_id=wh.owner_id,
            event_type="OWNER_NEW_LEASE",
            title=f"New Active Lease at {wh_title}",
            message=(
                f"{booking.space_text} allocated on Lease #KWDC-LEASE-{booking.id:04d} "
                f"from {booking.lease_start_date.strftime('%Y-%m-%d')} to {booking.lease_end_date.strftime('%Y-%m-%d')}."
            ),
            related_type="BOOKING",
            related_id=booking.id,
        )

    if wh:
        from backend.services.tell import tell_incharges
        c = booking.client or db.query(User).filter(User.id == booking.client_id).first()
        tell_incharges(db, wh.id, "SITE_NEW_LEASE", f"New client at {wh_title}",
                       f"{(c.company_name or c.full_name) if c else 'A client'} now rents {booking.space_text}. Please get it ready.", "BOOKING", booking.id)

    # Owner payout for the first (already collected) rent period
    from backend.services import finance_service
    finance_service.advance_payout_on_activation(db, booking)

    # Emails: client gets lease details + contract; owner gets a notice WITHOUT client details.
    from backend.services import notification_emails
    client_user = booking.client or db.query(User).filter(User.id == booking.client_id).first()
    if client_user:
        notification_emails.lease_activated_client(booking, client_user, wh)
    owner_user = (wh.owner if wh else None) or (
        db.query(User).filter(User.id == wh.owner_id).first() if wh and wh.owner_id else None
    )
    if owner_user and wh:
        notification_emails.lease_activated_owner(booking, owner_user, wh)
    return True


def sweep_expired_sla_and_gate_passes(db: Session) -> dict:
    """
    Lazy & idempotent SLA + GatePass expiration sweep called on catalog, booking, admin, and notification reads.
    """
    now_naive = datetime.utcnow()
    expired_bookings = 0
    warned_bookings = 0
    expired_passes = 0
    changed = False

    pending_holds = (
        db.query(WarehouseRequest)
        .filter(
            WarehouseRequest.status == BookingStatus.PENDING_REVIEW,
            WarehouseRequest.sla_expires_at.isnot(None),
        )
        .all()
    )

    for b in pending_holds:
        if getattr(b, "sla_status", "HOLD_ACTIVE") != "HOLD_ACTIVE":
            continue
        exp = _to_naive_utc(b.sla_expires_at)
        if not exp:
            continue
        wh_title = b.warehouse.title if b.warehouse else f"Warehouse #{b.warehouse_id}"
        if now_naive >= exp:
            b.status = BookingStatus.CANCELLED
            b.sla_status = "EXPIRED"
            if float(getattr(b, "security_deposit_npr", 0.0) or 0.0) > 0 and getattr(b, "deposit_status", "DUE") == "DUE":
                b.deposit_status = "NONE"
            create_client_notification(
                db,
                user_id=b.client_id,
                event_type="SLA_EXPIRED",
                title=f"2-Hour SLA Expired: {wh_title}",
                message=(
                    f"Booking #{b.id} ({b.space_text} at {wh_title}) was not confirmed "
                    f"within the 2-hour SLA window. The space hold has been released back to the catalog."
                ),
                related_type="BOOKING",
                related_id=b.id,
            )
            from backend.services import notification_emails
            if notification_emails.claim_once(f"booking-expired:{b.id}"):
                exp_client = b.client or db.query(User).filter(User.id == b.client_id).first()
                if exp_client:
                    notification_emails.booking_expired(b, exp_client)
            expired_bookings += 1
            changed = True
        elif (exp - now_naive) <= timedelta(minutes=30) and not getattr(b, "sla_warning_sent", False):
            mins_left = max(1, int((exp - now_naive).total_seconds() // 60))
            b.sla_warning_sent = True
            create_client_notification(
                db,
                user_id=b.client_id,
                event_type="SLA_EXPIRING",
                title=f"SLA Hold Expiring Soon ({mins_left}m left)",
                message=(
                    f"Your 2-hour hold for booking #{b.id} at {wh_title} expires in {mins_left} minute(s). "
                    f"Ensure advance payment is completed before expiry."
                ),
                related_type="BOOKING",
                related_id=b.id,
            )
            warned_bookings += 1
            changed = True

    stale_passes = (
        db.query(GatePass)
        .filter(
            GatePass.status == "PENDING",
            GatePass.expires_at.isnot(None),
        )
        .all()
    )
    for gp in stale_passes:
        if getattr(gp, "arrived_at", None):
            continue  # truck is inside; goods are being checked in
        exp = _to_naive_utc(gp.expires_at)
        if exp and now_naive >= exp:
            gp.status = "EXPIRED"
            from backend.services.handling import pass_closed
            pass_closed(db, gp)
            links = db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all()
            for lk in links:
                lk.lock_active = False
            create_client_notification(
                db,
                user_id=gp.client_id,
                event_type="GATE_PASS_UPDATE",
                title=f"Gate Pass Expired: GP-2083-{gp.id:04d}",
                message=f"Pending gate pass GP-2083-{gp.id:04d} ({gp.vehicle_plate}) expired and any linked stock entries were unlocked.",
                related_type="GATE_PASS",
                related_id=gp.id,
            )
            expired_passes += 1
            changed = True

    if changed:
        db.commit()

    return {
        "expired_bookings": expired_bookings,
        "warned_bookings": warned_bookings,
        "expired_passes": expired_passes,
    }
