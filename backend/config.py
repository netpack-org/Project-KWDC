"""
Kathmandu Warehousing & Distribution Center (KTM-WDC)
Platform Configuration
"""
import hashlib
import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional

def get_brevo_key() -> str:
    env_k = (os.environ.get("BREVO_API_KEY") or "").strip()
    if env_k and "your-brevo" not in env_k:
        return env_k
    # No key configured: emails are printed to the server log instead of being sent.
    return ""


def get_secret_key() -> str:
    """JWT signing key. Set SECRET_KEY in Vercel. If missing, derive a stable key from the
    (secret) database URL so all serverless instances agree, instead of a public hard-coded value."""
    env_k = (os.environ.get("SECRET_KEY") or "").strip()
    if env_k and env_k != "kwdc-production-jwt-nepal-2026-secure-key":
        return env_k
    seed = (os.environ.get("DATABASE_URL") or "").strip()
    if seed:
        return hashlib.sha256(("kwdc-jwt-derived:" + seed).encode("utf-8")).hexdigest()
    return "kwdc-local-development-only-key"


def is_secret_key_explicit() -> bool:
    env_k = (os.environ.get("SECRET_KEY") or "").strip()
    return bool(env_k) and env_k != "kwdc-production-jwt-nepal-2026-secure-key"


def get_google_maps_key() -> str:
    return (
        os.environ.get("GOOGLE_MAPS_API_KEY")
        or os.environ.get("MAPS_API_KEY")
        or os.environ.get("NEXT_PUBLIC_GOOGLE_MAPS_API_KEY")
        or ""
    ).strip()

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="allow")

    APP_NAME: str = "Kathmandu Warehousing & Distribution Center (KTM-WDC)"
    # Company details printed on invoices. Leave empty until the company is registered:
    # invoices are then marked PROVISIONAL (not IRD tax invoices) and show "registration in progress".
    COMPANY_LEGAL_NAME: str = os.getenv("COMPANY_LEGAL_NAME", "").strip()
    COMPANY_PAN: str = os.getenv("COMPANY_PAN", "").strip()
    COMPANY_ADDRESS: str = os.getenv("COMPANY_ADDRESS", "Kathmandu, Nepal").strip()
    COMPANY_PHONE: str = os.getenv("COMPANY_PHONE", "").strip()
    COMPANY_EMAIL: str = os.getenv("COMPANY_EMAIL", "").strip()      # shown on the privacy page
    COMPANY_VAT_REGISTERED: bool = os.getenv("COMPANY_VAT_REGISTERED", "false").lower() in ("true", "1", "yes")
    # Bank account shown to clients for bank transfers (optional)
    COMPANY_BANK_DETAILS: str = os.getenv("COMPANY_BANK_DETAILS", "").strip()
    APP_ENV: str = "production"
    SECRET_KEY: str = get_secret_key()
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    # Database
    # Set in Vercel (Supabase *pooler* URL). Empty locally = local SQLite file ./kwdc.db
    DATABASE_URL: str = os.environ.get("DATABASE_URL", "").strip()
    # Local SQLite fallback when Postgres is unreachable. Always OFF on Vercel (it would silently lose data).
    ALLOW_SQLITE_FALLBACK: bool = (
        os.getenv("ALLOW_SQLITE_FALLBACK", "false" if os.environ.get("VERCEL") else "true").lower() in ("true", "1", "yes")
    )

    # Google Maps API (Geocoding, Places Autocomplete, Distance Matrix)
    GOOGLE_MAPS_API_KEY: str = get_google_maps_key()

    # Brevo Transactional Email API (Fallback decode for serverless runtime)
    BREVO_API_KEY: str = get_brevo_key()
    BREVO_SENDER_EMAIL: str = os.getenv("BREVO_SENDER_EMAIL", "").strip()
    BREVO_SENDER_NAME: str = os.getenv("BREVO_SENDER_NAME", "KTM-WDC").strip()
    # Optional: where admin alerts go (comma-separated). Empty = every SuperAdmin account email.
    ADMIN_NOTIFICATION_EMAIL: str = os.getenv("ADMIN_NOTIFICATION_EMAIL", "").strip()

    # SMS Gateway Providers (Sparrow SMS for Nepal, Twilio for International, else Dev Outbox)
    SPARROW_SMS_TOKEN: str = os.getenv("SPARROW_SMS_TOKEN", "").strip()
    SPARROW_SMS_FROM: str = os.getenv("SPARROW_SMS_FROM", "KTMWDC").strip()
    TWILIO_ACCOUNT_SID: str = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    TWILIO_AUTH_TOKEN: str = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    TWILIO_FROM_NUMBER: str = os.getenv("TWILIO_FROM_NUMBER", "").strip()

    # Cloud Object Storage (Supabase Storage CDN for Photos, Videos, KYC PDFs, Invoices/Packing Lists)
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "https://wnecdwukwnqyeiiseotp.supabase.co").strip().rstrip("/")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    SUPABASE_STORAGE_BUCKET: str = os.getenv("SUPABASE_STORAGE_BUCKET", "kwdc-media").strip()
    MAX_CLOUD_UPLOAD_MB: int = int(os.getenv("MAX_CLOUD_UPLOAD_MB", "50"))

    # Production Security & Cron Automation Controls
    # Set ALLOW_DEMO_SHORTCUTS=false in production to disable test OTP "123456"/PIN "1234" shortcuts
    ALLOW_DEMO_SHORTCUTS: bool = os.getenv("ALLOW_DEMO_SHORTCUTS", "true").lower() in ("true", "1", "yes")
    CRON_SECRET: str = os.getenv("CRON_SECRET", "").strip()

    # ---- Nepal payment gateways (all OPTIONAL; set at go-live) ----
    # Public site address used for gateway return URLs, e.g. https://ktmwdc.vercel.app
    PUBLIC_BASE_URL: str = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    # Where people download the two phone apps (Play Store or Expo link). Optional: without it the page says to ask KTM-WDC.
    APP_LINK_CLIENT: str = os.getenv("APP_LINK_CLIENT", "").strip()
    APP_LINK_OPS: str = os.getenv("APP_LINK_OPS", "").strip()
    # eSewa ePay v2. ESEWA_MODE: off | sandbox | live. Sandbox works with eSewa's public test merchant.
    ESEWA_MODE: str = os.getenv("ESEWA_MODE", "off").strip().lower()
    ESEWA_PRODUCT_CODE: str = os.getenv("ESEWA_PRODUCT_CODE", "").strip()
    ESEWA_SECRET_KEY: str = os.getenv("ESEWA_SECRET_KEY", "").strip()
    # Khalti ePayment v2. KHALTI_MODE: off | sandbox | live. Needs a (free) Khalti test merchant secret key.
    KHALTI_MODE: str = os.getenv("KHALTI_MODE", "off").strip().lower()
    KHALTI_SECRET_KEY: str = os.getenv("KHALTI_SECRET_KEY", "").strip()
    # ConnectIPS (NCHL). Needs merchant onboarding + signing certificate; activated at go-live.
    CONNECTIPS_MODE: str = os.getenv("CONNECTIPS_MODE", "off").strip().lower()
    CONNECTIPS_MERCHANT_ID: str = os.getenv("CONNECTIPS_MERCHANT_ID", "").strip()
    CONNECTIPS_APP_ID: str = os.getenv("CONNECTIPS_APP_ID", "").strip()
    CONNECTIPS_APP_NAME: str = os.getenv("CONNECTIPS_APP_NAME", "").strip()
    CONNECTIPS_PASSWORD: str = os.getenv("CONNECTIPS_PASSWORD", "").strip()
    CONNECTIPS_CREDITOR_PFX_BASE64: str = os.getenv("CONNECTIPS_CREDITOR_PFX_BASE64", "").strip()

    # Fiscal & IRD Nepal Parameters
    VAT_RATE: float = 0.13
    MIN_ADMIN_MARGIN: float = 0.10
    MAX_ADMIN_MARGIN: float = 0.15
    SPACE_BLOCK_PERCENT: float = 0.10
    KWDC_IDLE_HOLDING_LIABILITY: float = 0.0

settings = Settings()

# Never sign logins with the old key that was published in the public repository.
if settings.SECRET_KEY == "kwdc-production-jwt-nepal-2026-secure-key":
    settings.SECRET_KEY = get_secret_key()

