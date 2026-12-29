"""
Brute-force guard for sign-in, verification codes and PINs.

Counts per client IP, and per account (email / mobile number), over a sliding window (stored in the database so every serverless
instance shares the same counters):
  LOGIN       failed password / PIN sign-ins          -> 10 per 15 min
  CODE_CHECK  failed OTP / reset-code checks          -> 10 per 15 min
  CODE_SEND   requests that send an email/SMS code    ->  8 per 15 min (also limits SMS cost)
"""
import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Request
from fastapi.responses import JSONResponse

WINDOW_MINUTES = 15

LIMITED_PATHS = {
    "/api/auth/login": ("LOGIN", 10, "failures"),
    "/api/fleet/driver/login": ("LOGIN", 10, "failures"),
    "/api/equipment/operator/login": ("LOGIN", 10, "failures"),
    "/api/incharge/pin-login": ("LOGIN", 10, "failures"),
    "/api/incharge/set-pin": ("CODE_CHECK", 10, "failures"),
    "/api/auth/verify-otp": ("CODE_CHECK", 10, "failures"),
    "/api/auth/reset-password": ("CODE_CHECK", 10, "failures"),
    "/api/fleet/driver/reset-pin-otp": ("CODE_CHECK", 10, "failures"),
    "/api/equipment/operator/reset-pin-otp": ("CODE_CHECK", 10, "failures"),
    "/api/auth/change-password": ("CODE_CHECK", 10, "failures"),
    "/api/auth/forgot-password": ("CODE_SEND", 8, "all"),
    "/api/auth/resend-otp": ("CODE_SEND", 8, "all"),
    "/api/auth/register": ("CODE_SEND", 8, "all"),
    "/api/fleet/driver/forgot-pin": ("CODE_SEND", 8, "all"),
    "/api/equipment/operator/forgot-pin": ("CODE_SEND", 8, "all"),
    "/api/ops/login": ("LOGIN", 10, "failures"),
    "/api/guard/login": ("LOGIN", 10, "failures"),
    "/api/ops/reset-pin": ("CODE_CHECK", 10, "failures"),
    "/api/ops/forgot-pin": ("CODE_SEND", 8, "all"),
    "/api/fleet/independent/verify": ("CODE_CHECK", 10, "failures"),
    "/api/fleet/independent/resend-code": ("CODE_SEND", 8, "all"),
    "/api/fleet/independent/signup": ("CODE_SEND", 8, "all"),
    "/api/fleet/independent/delete-account": ("CODE_CHECK", 10, "failures"),
    "/api/auth/delete-account": ("CODE_CHECK", 10, "failures"),
}

# The same account may not be tried from many different phones either: (15 minutes, one day)
ACCOUNT_LIMITS = {"LOGIN": (10, 40), "CODE_CHECK": (10, 40)}


def account_key(raw: bytes) -> Optional[str]:
    """A short code for the email or mobile number in the request (the number itself is not stored)."""
    try:
        d = json.loads(raw)
        who = str(d.get("email") or "").strip().lower()
        if not who:
            digits = re.sub(r"\D", "", str(d.get("phone_number") or ""))
            who = digits[-10:]
        return "acct:" + hashlib.sha256(who.encode()).hexdigest()[:40] if who else None
    except Exception:
        return None


def client_ip(request: Request) -> str:
    # Vercel sets these itself (clients cannot spoof them on Vercel).
    vercel_ip = request.headers.get("x-vercel-forwarded-for", "") or request.headers.get("x-real-ip", "")
    if vercel_ip:
        return vercel_ip.split(",")[0].strip()[:64]
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _count_recent(db, bucket: str, ip: str, minutes: int = WINDOW_MINUTES) -> int:
    from backend.models import AuthRateLimitEvent
    since = datetime.utcnow() - timedelta(minutes=minutes)
    return (
        db.query(AuthRateLimitEvent)
        .filter(
            AuthRateLimitEvent.bucket == bucket,
            AuthRateLimitEvent.client_ip == ip,
            AuthRateLimitEvent.created_at >= since,
        )
        .count()
    )


def _record(db, bucket: str, ip: str, path: str) -> None:
    from backend.models import AuthRateLimitEvent
    db.add(AuthRateLimitEvent(bucket=bucket, client_ip=ip, path=path[:120]))
    # Opportunistic cleanup of old rows so the table stays small.
    cutoff = datetime.utcnow() - timedelta(days=1)
    db.query(AuthRateLimitEvent).filter(AuthRateLimitEvent.created_at < cutoff).delete(synchronize_session=False)
    db.commit()


async def rate_limit_middleware(request: Request, call_next):
    rule: Optional[tuple] = LIMITED_PATHS.get(request.url.path.rstrip("/")) if request.method == "POST" else None
    if not rule:
        return await call_next(request)

    bucket, limit, mode = rule
    # Automated test suites (FastAPI TestClient) are exempt; real traffic always has a real peer.
    if request.client and request.client.host == "testclient" and not request.headers.get("x-forwarded-for"):
        if request.headers.get("x-test-rate-limit") != "on":
            return await call_next(request)
    ip = client_ip(request)
    acct = account_key(await request.body()) if bucket in ACCOUNT_LIMITS else None
    from backend.database import SessionLocal

    db = SessionLocal()
    try:
        try:
            if _count_recent(db, bucket, ip) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": f"Too many attempts. Please wait {WINDOW_MINUTES} minutes and try again."
                    },
                )
            if acct:
                short, day = ACCOUNT_LIMITS[bucket]
                if _count_recent(db, bucket, acct) >= short or _count_recent(db, bucket, acct, 24 * 60) >= day:
                    return JSONResponse(status_code=429, content={
                        "detail": "Too many wrong tries for this account. Please wait 15 minutes, or use 'Forgot'."})
        except Exception as e:  # never block sign-in because the guard itself failed
            print("[RATE LIMIT NOTICE]", e)
            db.rollback()
            return await call_next(request)

        response = await call_next(request)

        failed = response.status_code in (400, 401, 403, 404, 422)
        if mode == "all" or failed:
            try:
                _record(db, bucket, ip, request.url.path)
                if acct and failed:
                    _record(db, bucket, acct, request.url.path)
            except Exception as e:
                print("[RATE LIMIT NOTICE]", e)
                db.rollback()
        return response
    finally:
        db.close()
