"""
Go-Live Readiness checklist for SuperAdmin.

Shows, in plain words, which production settings are done and which still need action.
Never returns secret values — only whether they are set.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, verify_password
from backend.config import is_secret_key_explicit, settings
from backend.database import check_db_connection, get_db, get_db_info, DB_STARTUP_ERROR
from backend.models import User, UserRole
from backend.services import cloud_storage
from backend.services.cloud_storage import get_storage_status
from backend.services.payment_gateways import gateway_status
from backend.services.sms_service import get_sms_provider_mode

router = APIRouter(prefix="/api/admin", tags=["Go-Live Readiness"])


def _item(key, label, state, detail, fix="", required=True):
    # state: ok | warn | fail | optional
    return {"key": key, "label": label, "state": state, "detail": detail, "fix": fix, "required_for_live": required}


@router.get("/go-live-readiness")
def go_live_readiness(
    current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
    db: Session = Depends(get_db),
):
    items = []
    on_vercel = bool(os.environ.get("VERCEL"))

    db_ok, db_err = check_db_connection()
    info = get_db_info()
    if db_ok and not info["is_sqlite"]:
        items.append(_item("database", "Database", "ok", "Connected to Supabase PostgreSQL."))
    elif db_ok:
        items.append(_item("database", "Database", "fail" if on_vercel else "warn",
                           "Using a local SQLite file. Data on Vercel would be lost on every restart.",
                           "Set DATABASE_URL in Vercel to the Supabase pooler connection string."))
    else:
        items.append(_item("database", "Database", "fail",
                           f"Cannot connect: {(db_err or DB_STARTUP_ERROR or 'unknown error')[:200]}",
                           "Check DATABASE_URL in Vercel (password changed? use the pooler URL)."))

    items.append(_item("secret_key", "Login security key (SECRET_KEY)",
                       "ok" if is_secret_key_explicit() else "warn",
                       "Set." if is_secret_key_explicit() else "Not set — using an automatic fallback key.",
                       "Add SECRET_KEY in Vercel (a long random text, 64 characters)."))

    items.append(_item("cron_secret", "Daily automation secret (CRON_SECRET)",
                       "ok" if settings.CRON_SECRET else "warn",
                       "Set." if settings.CRON_SECRET else "Not set — only Vercel's scheduler can run the daily sweep.",
                       "Add CRON_SECRET in Vercel (a random text, 32+ characters)."))

    admin_default = False
    for admin in db.query(User).filter(User.role == UserRole.SUPERADMIN).all():
        try:
            if admin.hashed_password and verify_password("Admin@123", admin.hashed_password):
                admin_default = True
        except Exception:
            pass
    items.append(_item("admin_password", "Admin password",
                       "fail" if admin_default else "ok",
                       "An admin account still uses the default password Admin@123!" if admin_default else "Changed from default.",
                       "Add ADMIN_PASSWORD in Vercel (then Redeploy), or Profile menu (top right) → Change Password."))
    import os as _os
    legacy_admin = db.query(User).filter(User.email == "admin@kwdc.com.np").first()
    items.append(_item("admin_email", "Admin e-mail (ADMIN_EMAIL)",
                       "ok" if (_os.getenv("ADMIN_EMAIL") and not legacy_admin) else "warn",
                       f"Admin signs in with {_os.getenv('ADMIN_EMAIL')}." if (_os.getenv("ADMIN_EMAIL") and not legacy_admin)
                       else "Admin still uses the built-in address admin@kwdc.com.np.",
                       "Add ADMIN_EMAIL (your real e-mail) and ADMIN_PASSWORD in Vercel, then Redeploy."))

    items.append(_item("demo_shortcuts", "Test shortcuts (OTP 123456 / delivery code 1234)",
                       "warn" if settings.ALLOW_DEMO_SHORTCUTS else "ok",
                       "ON — fine for testing, must be OFF at launch." if settings.ALLOW_DEMO_SHORTCUTS else "OFF.",
                       "At launch add ALLOW_DEMO_SHORTCUTS = false in Vercel."))

    brevo_ok = bool(settings.BREVO_API_KEY and settings.BREVO_SENDER_EMAIL)
    items.append(_item("email", "Email sending (Brevo)",
                       "ok" if brevo_ok else "warn",
                       "Configured." if brevo_ok else "Not configured — emails (OTP, receipts) are only logged, not sent.",
                       "Add BREVO_API_KEY and BREVO_SENDER_EMAIL in Vercel."))

    sms_mode = get_sms_provider_mode()
    items.append(_item("sms", "SMS (Sparrow SMS)",
                       "ok" if sms_mode != "SANDBOX_OUTBOX" else "optional",
                       f"Provider: {sms_mode}." if sms_mode != "SANDBOX_OUTBOX" else "Not set — SMS go to the test outbox. Add at go-live.",
                       "Add SPARROW_SMS_TOKEN (and SPARROW_SMS_FROM) in Vercel when you buy Sparrow SMS.",
                       required=False))

    cloud_storage.ensure_supabase_bucket()
    storage = get_storage_status()
    trouble = cloud_storage.STORAGE_PROBLEM if storage["cloud_enabled"] else None
    items.append(_item("storage", "File storage (Supabase Storage)",
                       "warn" if trouble else "ok" if storage["cloud_enabled"] else "warn",
                       f"Videos cannot be uploaded. {trouble['text']} {trouble['detail']}".strip() if trouble else "Supabase Storage enabled." if storage["cloud_enabled"] else "Files are saved in the database (4 MB limit).",
                       "Add SUPABASE_SERVICE_ROLE_KEY in Vercel."))

    items.append(_item("maps", "Google Maps",
                       "ok" if settings.GOOGLE_MAPS_API_KEY else "optional",
                       "Key set." if settings.GOOGLE_MAPS_API_KEY else "Not set — map features use the basic fallback.",
                       "Add GOOGLE_MAPS_API_KEY in Vercel.", required=False))

    items.append(_item("public_url", "Website address (PUBLIC_BASE_URL)",
                       "ok" if settings.PUBLIC_BASE_URL else "optional",
                       settings.PUBLIC_BASE_URL or "Not set — detected automatically from each request.",
                       "Add PUBLIC_BASE_URL = https://your-domain in Vercel (needed once you use a custom domain).",
                       required=False))

    from backend.services.finance_service import company_profile
    company = company_profile()
    items.append(_item("company", "Company & VAT registration (invoices)",
                       "ok" if company["registered"] else "optional",
                       f"Registered: {company['name']}, PAN/VAT {company['pan']}." if company["registered"] else
                       "Not registered yet — invoices are issued as PROVISIONAL (series PRV), not IRD tax invoices.",
                       "After registration add COMPANY_LEGAL_NAME, COMPANY_PAN, COMPANY_ADDRESS and "
                       "COMPANY_VAT_REGISTERED=true in Vercel. Add COMPANY_BANK_DETAILS so bills show where to pay.",
                       required=False))
    items.append(_item("bank_details", "Bank details on rent bills (COMPANY_BANK_DETAILS)",
                       "ok" if company["bank_details"] else "warn",
                       company["bank_details"] or "Not set — bills do not tell clients which account to pay into.",
                       "Add COMPANY_BANK_DETAILS in Vercel, e.g. 'Nabil Bank, A/C 0123..., KTM-WDC'.", required=False))

    for g in gateway_status():
        if g["enabled"]:
            state = "ok" if g["mode"] == "live" else "optional"
            detail = f"Active in {g['mode'].upper()} mode."
        elif g["mode"] != "off":
            state, detail = "warn", f"Mode is {g['mode']} but missing: {', '.join(g['missing'])}."
        else:
            state, detail = "optional", "Off — clients pay by bank transfer. Turn on at go-live."
        env_prefix = g["gateway"].replace("_", "")
        items.append(_item(f"pay_{g['gateway'].lower()}", f"{g['label']} online payment", state, detail,
                           f"Set {env_prefix}_MODE (sandbox/live) and its keys in Vercel.", required=False))

    blocking = [i for i in items if i["required_for_live"] and i["state"] in ("fail", "warn")]
    return {
        "ready_for_live": not blocking,
        "blocking_count": len(blocking),
        "items": items,
    }
