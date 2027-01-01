"""
Admin officials: the Super Admin's work split into three jobs (agreed 2026-12-19, "small set of 4").

An official is a SUPERADMIN user with `admin_scope` set to LEASING, OPERATIONS or FINANCE. The Super Admin has no
scope (None) and keeps everything. Officials may LOOK at admin pages (except a few Super-Admin-only ones), but may
CHANGE only what their job covers. Every other change is refused here, in one place, before the route runs: so a new
admin action is Super-Admin-only until it is added to a job below.
"""
import re
from typing import Optional

from fastapi import HTTPException, Request

SCOPES = {
    "LEASING": "Leasing / Client Relations Officer",
    "OPERATIONS": "Property & Operations Manager",
    "FINANCE": "Finance Officer",
}

_P = r"[^/]+"   # one path part, e.g. an id

# Changes each job may make (method, path pattern). Patterns match the real request path.
_WRITES = {
    "LEASING": [
        ("POST", rf"/api/admin/schedule-requests/{_P}/(process|match-book)"),
        ("POST", rf"/api/admin/feature-requests/{_P}/process"),
        ("POST", rf"/api/admin/bookings/{_P}/(assign-warehouse|activate|reject|contact-client|start-renewal)"),
    ],
    "OPERATIONS": [   # warehouses, inspections, in-charges and guards; KYC and vehicle checks; trucks
        ("POST", rf"/api/admin/warehouses/{_P}/(assign-incharge|set-tariff|space-type|shared|partner|approve|review|audit)"),
        ("PUT", rf"/api/admin/warehouses/{_P}/admin-override"),
        ("POST|PUT", r"/api/admin/incharges(/.*)?"),
        ("POST", rf"/api/admin/incharge-logs/{_P}/feedback"),
        ("POST", rf"/api/admin/maintenance-holds/{_P}/action"),
        ("POST", rf"/api/admin/change-requests/{_P}/process"),
        ("POST", r"/api/admin/rate-guidance(/lease-discount)?"),
        ("POST", rf"/api/admin/users/{_P}/(kyc-verify|verify-email|resend-otp)"),
        ("POST", rf"/api/auth/admin/verify-kyc/{_P}"),
        ("POST", rf"/api/admin/vehicles/{_P}/verify"),
        ("POST", rf"/api/admin/security-agencies/{_P}/verify"),
        ("POST", rf"/api/equipment/admin/{_P}/approve"),
        ("POST", rf"/api/warehouses/{_P}/media"),
        ("POST|PUT|PATCH|DELETE", r"/api/(incharge|inbound-assist|guard)/.*"),
        ("POST", r"/api/security/guards.*"),
        ("PUT", rf"/api/handling/warehouses/{_P}/rates"),
        ("POST", rf"/api/handling/passes/{_P}/(worker|pay|give-back)"),
    ],
    "FINANCE": [   # money in / out, tax invoices; stock problems, insurance and the 60-day lien
        ("POST", rf"/api/finance/(verify|run-billing|payouts/pay|partner-payouts/pay|refunds/{_P}/pay|leases/{_P}/close)"),
        ("POST", rf"/api/admin/bookings/{_P}/(verify-payment|push-lien-reminder)"),
        ("POST", rf"/api/admin/payouts/{_P}/disburse"),
        ("POST", r"/api/admin/lien-sweep"),
        ("POST", rf"/api/finance/deposits/{_P}/refund"),
        ("PUT", rf"/api/finance/commission-limits/partners/{_P}"),   # the general limit stays with the Super Admin
        ("POST", rf"/api/admin/auctions/{_P}/update"),          # a final SOLD needs the Super Admin (checked in the route)
        ("POST", r"/api/insurance/admin/.*"),
        ("POST", rf"/api/admin/stock-problems/{_P}/decide"),
        ("POST", r"/api/admin/stock-health/fix"),
    ],
}

# Changes every official may make for themselves.
_COMMON_WRITES = [
    ("POST", r"/api/auth/(logout|change-password|profile-photo)"),
    ("POST", r"/api/admin/notifications/.*"),
    ("POST", r"/api/uploads/.*"),
    ("POST", r"/api/labels/.*"),
    ("POST", r"/api/app/push-token(/forget)?"),
]

# Pages only the Super Admin may even look at.
_SUPER_ONLY_READS = [
    r"/api/admin/sms-outbox",                 # holds sign-in and reset codes
    r"/api/admin/backups(/.*)?",
    r"/api/admin/phone-notifications(/.*)?",
    r"/api/admin/officials(/.*)?",
    r"/api/admin/test-data(/.*)?",
    r"/api/admin/user-cleanup(/.*)?",
    r"/api/admin/go-live-readiness(/.*)?",
]


def _hit(rules, method: str, path: str) -> bool:
    for meths, pat in rules:
        if method in meths.split("|") and re.fullmatch(pat, path):
            return True
    return False


def scope_of(user) -> Optional[str]:
    s = (getattr(user, "admin_scope", None) or "").strip().upper()
    return s or None


def is_full_superadmin(user) -> bool:
    from backend.models import UserRole
    return getattr(user, "role", None) == UserRole.SUPERADMIN and not scope_of(user)


def may(user, method: str, path: str) -> bool:
    """True if this official may make this request (always True for everyone who is not an official)."""
    scope = scope_of(user)
    if not scope:
        return True
    method = method.upper()
    path = path.rstrip("/") or "/"
    if method in ("GET", "HEAD", "OPTIONS"):
        return not any(re.fullmatch(p, path) for p in _SUPER_ONLY_READS)
    return _hit(_COMMON_WRITES, method, path) or _hit(_WRITES.get(scope, []), method, path)


def enforce(request: Request, user) -> None:
    """Called for every signed-in request: refuses an official's request outside their job."""
    from backend.models import UserRole
    if getattr(user, "role", None) != UserRole.SUPERADMIN or not scope_of(user):
        return
    if not may(user, request.method, request.url.path):
        title = SCOPES.get(scope_of(user), "official")
        raise HTTPException(status_code=403,
                            detail=f"Not part of your role ({title}). Please ask the Super Admin to do this.")
