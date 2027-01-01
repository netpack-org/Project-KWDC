"""
Database session and connection engine.
Seamlessly connects to Supabase PostgreSQL in production with pool_pre_ping for serverless,
and provides graceful failover with automatic table & master admin provisioning.
"""
import os
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from backend.config import settings

db_url = settings.DATABASE_URL or "sqlite:///./kwdc.db"
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
elif db_url.startswith("postgresql://") and "+psycopg" not in db_url:
    db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)

DB_STARTUP_ERROR: str = ""


def get_engine():
    global DB_STARTUP_ERROR
    is_sqlite_url = "sqlite" in db_url
    connect_args = (
        {"check_same_thread": False}
        if is_sqlite_url
        else {"prepare_threshold": None, "connect_timeout": 5}
    )
    eng = create_engine(db_url, connect_args=connect_args, echo=False, pool_pre_ping=True)
    if is_sqlite_url:
        return eng
    try:
        with eng.connect():
            pass
        return eng
    except Exception as e:
        DB_STARTUP_ERROR = str(e).splitlines()[0][:300]
        if not settings.ALLOW_SQLITE_FALLBACK:
            # On Vercel: keep the Postgres engine (it reconnects on the next request) instead of
            # silently writing to a throw-away SQLite file that loses data.
            print(f"[DATABASE ERROR] PostgreSQL unavailable at startup: {DB_STARTUP_ERROR}")
            return eng
        print(f"[DATABASE NOTICE] Remote PostgreSQL unavailable ({e}). Using SQLite storage fallback.")
        sqlite_url = "sqlite:////tmp/kwdc.db" if os.environ.get("VERCEL") else "sqlite:///./kwdc.db"
        return create_engine(sqlite_url, connect_args={"check_same_thread": False}, echo=False)

engine = get_engine()
is_sqlite = "sqlite" in str(engine.url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def check_db_connection() -> tuple[bool, str]:
    """Live connectivity check used by /health."""
    try:
        from sqlalchemy import text
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, ""
    except Exception as e:
        return False, str(e).splitlines()[0][:300]


def get_db_info() -> dict:
    return {
        "engine": "sqlite" if is_sqlite else "postgresql",
        "label": "SQLite Local Storage (Offline Fallback)" if is_sqlite else "Supabase PostgreSQL 17 (Live)",
        "is_sqlite": is_sqlite
    }

def ensure_db_schema_extensions():
    try:
        from sqlalchemy import text, inspect
        inspector = inspect(engine)
        table_cols: dict[str, set[str]] = {}
        if not is_sqlite:
            with engine.connect() as conn:
                rows = conn.execute(text(
                    "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
                )).fetchall()
                for tbl, col in rows:
                    table_cols.setdefault(tbl, set()).add(col)
            existing_tables = set(table_cols.keys())
        else:
            existing_tables = set(inspector.get_table_names())

        def add_col_if_missing(table_name: str, col_name: str, col_def: str):
            if table_name not in existing_tables:
                return
            if table_name not in table_cols:
                table_cols[table_name] = {c["name"] for c in inspector.get_columns(table_name)}
            if col_name not in table_cols[table_name]:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def};"))
                table_cols[table_name].add(col_name)

        add_col_if_missing("drivers", "license_category", "VARCHAR(255) DEFAULT 'Category B (Van / Pickup / Light 4-Wheeler)'")
        add_col_if_missing("drivers", "id_document_type", "VARCHAR(50) DEFAULT 'CITIZENSHIP'")
        add_col_if_missing("vehicles", "bluebook_pages_json", "TEXT")
        # KTMWDC System document (2027-01-01)
        for _t, _c in (("warehouses", "owner_rates_json"), ("warehouses", "client_rates_json"), ("gate_passes", "invoice_urls_json"),
                       ("warehouse_change_requests", "requested_rates_json"), ("platform_configs", "lease_discount_json"),
                       ("drivers", "more_vehicle_ids_json"), ("stock_insurance_policies", "agency_note"),
                       ("stock_insurance_policies", "document_urls_json")):
            add_col_if_missing(_t, _c, "TEXT")
        add_col_if_missing("stock_insurance_policies", "agency_id", "INTEGER")
        add_col_if_missing("stock_insurance_policies", "agency_key", "VARCHAR(40)")
        for _c in ("agency_sent_at", "quoted_at", "documents_sent_at"):
            add_col_if_missing("stock_insurance_policies", _c, "TIMESTAMP")
        add_col_if_missing("vehicles", "insurance_pages_json", "TEXT")
        add_col_if_missing("vehicles", "removed_at", "TIMESTAMP")
        add_col_if_missing("drivers", "license_photo_front_url", "VARCHAR(500)")
        add_col_if_missing("drivers", "license_photo_back_url", "VARCHAR(500)")
        add_col_if_missing("drivers", "id_doc_front_url", "VARCHAR(500)")
        add_col_if_missing("drivers", "id_doc_back_url", "VARCHAR(500)")
        add_col_if_missing("drivers", "blood_group", "VARCHAR(10)")
        add_col_if_missing("drivers", "emergency_contact_name", "VARCHAR(255)")
        add_col_if_missing("drivers", "emergency_contact_phone", "VARCHAR(50)")
        add_col_if_missing("drivers", "has_clean_traffic_record", "BOOLEAN DEFAULT 1" if is_sqlite else "BOOLEAN DEFAULT TRUE")
        add_col_if_missing("drivers", "is_standby", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("drivers", "login_pin", "VARCHAR(255)")
        add_col_if_missing("drivers", "pin_reset_otp", "VARCHAR(10)")
        add_col_if_missing("drivers", "pin_reset_expires_at", "TIMESTAMP")
        add_col_if_missing("equipment_operators", "pin_reset_otp", "VARCHAR(10)")
        add_col_if_missing("equipment_operators", "pin_reset_expires_at", "TIMESTAMP")

        if not is_sqlite and "drivers" in existing_tables:
            try:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE drivers ALTER COLUMN license_category TYPE VARCHAR(255);"))
            except Exception:
                pass

        add_col_if_missing("users", "fleet_operator_type", "VARCHAR(50)")

        add_col_if_missing("dispatch_orders", "reassigned_from_vehicle_id", "INTEGER")
        add_col_if_missing("dispatch_orders", "reassigned_from_driver_id", "INTEGER")
        add_col_if_missing("dispatch_orders", "reassignment_reason", "VARCHAR(500)")
        add_col_if_missing("dispatch_orders", "delivery_otp", "VARCHAR(6)")
        add_col_if_missing("dispatch_orders", "delivered_at", "TIMESTAMP")
        add_col_if_missing("dispatch_orders", "benchmark_fare_npr", "FLOAT")
        add_col_if_missing("dispatch_orders", "client_offered_fare_npr", "FLOAT")
        add_col_if_missing("dispatch_orders", "cargo_weight_kg", "FLOAT DEFAULT 1000.0")

        add_col_if_missing("warehouse_requests", "booking_duration_type", "VARCHAR(20) DEFAULT 'MONTHLY'")
        add_col_if_missing("warehouse_requests", "duration_value", "INTEGER DEFAULT 3")
        add_col_if_missing("warehouse_requests", "duration_days", "INTEGER DEFAULT 90")
        add_col_if_missing("warehouse_requests", "client_intended_use", "VARCHAR(255) DEFAULT 'Commercial Freight'")
        add_col_if_missing("warehouse_requests", "advance_payment_status", "VARCHAR(50) DEFAULT 'PAYMENT_DUE'")
        add_col_if_missing("warehouse_requests", "overdue_since", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "default_countdown_deadline", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "is_gate_frozen", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_requests", "is_forfeited", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_requests", "last_reminder_sent_at", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "last_reminder_stage", "VARCHAR(50)")
        add_col_if_missing("warehouses", "client_rate_per_sqft", "FLOAT")
        for col in ("price_per_place", "price_per_bay", "price_whole_building", "rack_area_sqft"):
            add_col_if_missing("warehouses", col, "FLOAT")
        for tbl in ("warehouse_requests", "scheduled_space_requests"):
            add_col_if_missing(tbl, "lease_unit", "VARCHAR(10) DEFAULT 'AREA'")
            add_col_if_missing(tbl, "unit_count", "INTEGER")
        add_col_if_missing("warehouse_places", "booking_id", "INTEGER")
        # Partner warehouses (2026-12-27)
        _no = "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE"
        add_col_if_missing("warehouses", "run_by_partner", _no)
        add_col_if_missing("warehouses", "is_shared", "BOOLEAN")
        add_col_if_missing("stock_insurance_policies", "packing_list_doc_url", "VARCHAR(500)")
        add_col_if_missing("warehouse_zones", "is_private", _no)
        add_col_if_missing("users", "employer_id", "INTEGER")
        add_col_if_missing("users", "commission_limit_npr", "FLOAT")
        add_col_if_missing("users", "commission_pass_until", "TIMESTAMP")
        add_col_if_missing("equipment_jobs", "completed_at", "TIMESTAMP")
        add_col_if_missing("platform_configs", "commission_limits_json", "TEXT")
        add_col_if_missing("platform_configs", "commission_grace_days", "INTEGER DEFAULT 15")
        add_col_if_missing("platform_configs", "commission_rule_from", "TIMESTAMP")

        add_col_if_missing("heavy_equipments", "registration_no", "VARCHAR(100)")
        add_col_if_missing("heavy_equipments", "hourly_rate_npr", "FLOAT DEFAULT 1500.0")
        add_col_if_missing("heavy_equipments", "operator_included", "BOOLEAN DEFAULT 1" if is_sqlite else "BOOLEAN DEFAULT TRUE")
        add_col_if_missing("heavy_equipments", "photo_url", "VARCHAR(500)")
        add_col_if_missing("heavy_equipments", "is_approved", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")

        add_col_if_missing("equipment_jobs", "site_address", "VARCHAR(255) DEFAULT 'Kathmandu Valley Facility'")
        add_col_if_missing("equipment_jobs", "notes", "VARCHAR(500)")
        add_col_if_missing("equipment_jobs", "base_cost_npr", "FLOAT DEFAULT 0.0")
        add_col_if_missing("equipment_jobs", "platform_fee_npr", "FLOAT DEFAULT 0.0")
        add_col_if_missing("equipment_jobs", "vat_13_percent", "FLOAT DEFAULT 0.0")

        add_col_if_missing("dispatch_orders", "commission_settled", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("dispatch_orders", "commission_settled_at", "TIMESTAMP")
        add_col_if_missing("dispatch_orders", "client_rating", "INTEGER")
        add_col_if_missing("dispatch_orders", "client_rating_note", "VARCHAR(300)")
        add_col_if_missing("dispatch_orders", "rated_at", "TIMESTAMP")

        add_col_if_missing("stock_items", "booking_id", "INTEGER")
        add_col_if_missing("stock_items", "reserved_quantity", "INTEGER DEFAULT 0")
        add_col_if_missing("stock_items", "dispatched_quantity", "INTEGER DEFAULT 0")
        add_col_if_missing("stock_items", "verification_status", "VARCHAR(40) DEFAULT 'PENDING_DOCK_VERIFICATION'")
        add_col_if_missing("stock_items", "bay_rack_location", "VARCHAR(100) DEFAULT 'Zone A / Bay-1'")

        add_col_if_missing("gate_passes", "stock_item_id", "INTEGER")
        add_col_if_missing("gate_passes", "booking_id", "INTEGER")

        add_col_if_missing("users", "equipment_operator_type", "VARCHAR(50)")
        add_col_if_missing("equipment_jobs", "operator_id", "INTEGER")
        add_col_if_missing("equipment_jobs", "commission_settled", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("equipment_jobs", "site_photos_json", "TEXT")
        add_col_if_missing("stock_insurance_policies", "payment_status", "VARCHAR(50) DEFAULT 'UNPAID'")
        add_col_if_missing("stock_insurance_policies", "payment_ref", "VARCHAR(120)")
        add_col_if_missing("warehouses", "video_urls", "TEXT")
        add_col_if_missing("stock_items", "packing_list_doc_url", "VARCHAR(500)")
        add_col_if_missing("media_assets", "category", "VARCHAR(60) DEFAULT 'GENERAL'")
        add_col_if_missing("media_assets", "file_size_bytes", "INTEGER DEFAULT 0")
        add_col_if_missing("media_assets", "storage_provider", "VARCHAR(40) DEFAULT 'POSTGRES_FALLBACK'")
        add_col_if_missing("media_assets", "cloud_url", "VARCHAR(500)")
        add_col_if_missing("media_assets", "storage_path", "VARCHAR(500)")

        # Client Portal Enhancements: Inclusive VAT, Security Deposit, 2h SLA, Whole Space & Gate Pass Locks
        add_col_if_missing("warehouses", "amenities_json", "TEXT")
        add_col_if_missing("warehouse_requests", "security_deposit_npr", "FLOAT DEFAULT 0.0")
        add_col_if_missing("warehouse_requests", "deposit_status", "VARCHAR(30) DEFAULT 'NONE'")
        add_col_if_missing("warehouse_requests", "vat_inclusive_rate", "FLOAT")
        add_col_if_missing("warehouse_requests", "terms_accepted", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_requests", "terms_accepted_at", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "sla_expires_at", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "sla_status", "VARCHAR(30) DEFAULT 'HOLD_ACTIVE'")
        add_col_if_missing("warehouse_requests", "sla_warning_sent", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_requests", "admin_confirmed", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_requests", "admin_confirmed_at", "TIMESTAMP")
        add_col_if_missing("stock_items", "allocation_scope", "VARCHAR(30) DEFAULT 'BAY_RACK'")
        add_col_if_missing("stock_items", "bay_code", "VARCHAR(50)")
        add_col_if_missing("stock_items", "rack_code", "VARCHAR(50)")
        add_col_if_missing("gate_passes", "status", "VARCHAR(30) DEFAULT 'PENDING'")
        add_col_if_missing("gate_passes", "batch_group_id", "VARCHAR(64)")
        add_col_if_missing("gate_passes", "expires_at", "TIMESTAMP")
        add_col_if_missing("gate_passes", "verified_at", "TIMESTAMP")
        add_col_if_missing("gate_passes", "dispatch_order_id", "INTEGER")
        add_col_if_missing("gate_passes", "driver_phone", "VARCHAR(50)")
        add_col_if_missing("stock_items", "unit_value_npr", "FLOAT")
        add_col_if_missing("stock_insurance_policies", "covered_quantity", "INTEGER")

        # Property Owner & Admin Portal Feature Migrations
        add_col_if_missing("user_kyc_profiles", "contact_phone", "VARCHAR(20)")
        add_col_if_missing("user_kyc_profiles", "owner_pan_number", "VARCHAR(50)")
        add_col_if_missing("user_kyc_profiles", "owner_pan_doc_url", "VARCHAR(500)")
        add_col_if_missing("user_kyc_profiles", "resubmission_fields_json", "TEXT")
        add_col_if_missing("user_kyc_profiles", "kyc_history_json", "TEXT")
        add_col_if_missing("warehouses", "property_doc_url", "VARCHAR(500)")
        add_col_if_missing("warehouse_photos", "is_cover", "BOOLEAN DEFAULT 0" if is_sqlite else "BOOLEAN DEFAULT FALSE")
        add_col_if_missing("warehouse_photos", "sort_order", "INTEGER DEFAULT 0")
        add_col_if_missing("warehouse_requests", "payment_submitted_at", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "payment_reference", "VARCHAR(120)")
        add_col_if_missing("warehouse_requests", "payment_verified_at", "TIMESTAMP")
        add_col_if_missing("warehouse_requests", "payment_verified_by_id", "INTEGER")
        add_col_if_missing("warehouse_requests", "assigned_at", "TIMESTAMP")
        add_col_if_missing("platform_configs", "rate_guidance_json", "TEXT")
        # Phase 2 finance: invoices linked to monthly bills, gateway payments for bills/premiums
        add_col_if_missing("tax_invoices", "lease_bill_id", "INTEGER")
        add_col_if_missing("tax_invoices", "fiscal_year", "VARCHAR(10)")
        add_col_if_missing("tax_invoices", "is_provisional", "BOOLEAN DEFAULT 1" if is_sqlite else "BOOLEAN DEFAULT TRUE")
        add_col_if_missing("payment_transactions", "reference_id", "INTEGER")
        add_col_if_missing("tax_invoices", "equipment_job_id", "INTEGER")
        for _t in ("users", "drivers", "equipment_operators"):
            add_col_if_missing(_t, "profile_photo_url", "VARCHAR(500)")
        add_col_if_missing("users", "login_pin_hash", "VARCHAR(255)")
        add_col_if_missing("users", "admin_scope", "VARCHAR(20)")
        add_col_if_missing("push_tokens", "guard_id", "INTEGER")
        add_col_if_missing("push_tokens", "operator_id", "INTEGER")
        for t in ("users", "drivers", "equipment_operators", "guard_personnel"):
            add_col_if_missing(t, "sign_in_valid_from", "INTEGER")
        if not is_sqlite and "equipment_operators" in existing_tables:      # a hashed PIN is longer
            try:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE equipment_operators ALTER COLUMN login_pin TYPE VARCHAR(255), ALTER COLUMN login_pin DROP DEFAULT"))
                    conn.execute(text("ALTER TABLE drivers ALTER COLUMN login_pin DROP DEFAULT"))
            except Exception as e:
                print("[DATABASE] login_pin columns not changed:", e)
        add_col_if_missing("guard_personnel", "login_pin_hash", "VARCHAR(255)")
        add_col_if_missing("guard_personnel", "profile_photo_url", "VARCHAR(500)")
        add_col_if_missing("guard_personnel", "added_by_user_id", "INTEGER")
        add_col_if_missing("guard_personnel", "last_login_at", "TIMESTAMP")
        # Stock check-in rule (2026-12-08): unchecked goods are "expected", not "in storage"
        if "stock_items" in existing_tables:
            if "stock_items" not in table_cols:
                table_cols["stock_items"] = {c["name"] for c in inspector.get_columns("stock_items")}
            _first_expected = "expected_quantity" not in table_cols["stock_items"]
            add_col_if_missing("stock_items", "expected_quantity", "INTEGER DEFAULT 0")
            if _first_expected:
                with engine.begin() as conn:
                    conn.execute(text("UPDATE stock_items SET expected_quantity = COALESCE(total_quantity, 0), total_quantity = 0 "
                                      "WHERE verification_status = 'PENDING_DOCK_VERIFICATION'"))
                    conn.execute(text("UPDATE stock_items SET expected_quantity = 0 WHERE expected_quantity IS NULL"))
        for _col, _def in (("box_index", "INTEGER"), ("is_group", "BOOLEAN DEFAULT FALSE"), ("parent_unit_id", "INTEGER"),
                           ("inbound_gate_pass_id", "INTEGER"), ("outbound_gate_pass_id", "INTEGER"),
                           ("checked_in_at", "TIMESTAMP"), ("printed_at", "TIMESTAMP")):
            add_col_if_missing("inventory_units", _col, _def)
        if "inventory_units" in existing_tables and "stock_items" in existing_tables:
            with engine.begin() as conn:
                conn.execute(text("UPDATE inventory_units SET status = 'EXPECTED' WHERE status IN ('IN_STORAGE', 'VERIFIED_IN_STORAGE') "
                                  "AND checked_in_at IS NULL AND stock_item_id IN (SELECT id FROM stock_items WHERE "
                                  "COALESCE(total_quantity, 0) = 0 AND COALESCE(reserved_quantity, 0) = 0 AND COALESCE(expected_quantity, 0) > 0)"))
        add_col_if_missing("gate_passes", "arrived_at", "TIMESTAMP")
        # Stock rework (2026-12-12): lots, one record of the truth, loading finished, insurance reminder
        add_col_if_missing("stock_items", "qr_mode", "VARCHAR(10) DEFAULT 'BOX'")
        add_col_if_missing("stock_items", "units_version", "INTEGER DEFAULT 0")
        add_col_if_missing("inventory_units", "quantity", "INTEGER DEFAULT 1")
        add_col_if_missing("gate_passes", "loaded_at", "TIMESTAMP")
        add_col_if_missing("gate_passes", "handling_by", "VARCHAR(12)")
        add_col_if_missing("gate_passes", "handling_rates_json", "TEXT")
        add_col_if_missing("stock_insurance_policies", "expiry_reminded_at", "TIMESTAMP")
        add_col_if_missing("inbound_assist_requests", "stock_item_ids_json", "TEXT")
        # Owner-set fares
        add_col_if_missing("vehicles", "fuel_type", "VARCHAR(20) DEFAULT 'DIESEL'")
        add_col_if_missing("vehicles", "ev_range_km", "FLOAT")
        for _col, _def in (("pricing_mode", "VARCHAR(20)"), ("offered_vehicle_id", "INTEGER"), ("offer_expires_at", "TIMESTAMP"),
                           ("offer_state", "VARCHAR(20)"), ("offer_queue_json", "TEXT"), ("rate_options_json", "TEXT")):
            add_col_if_missing("dispatch_orders", _col, _def)
        for _t in ("dispatch_orders", "equipment_jobs"):
            add_col_if_missing(_t, "client_payment_status", "VARCHAR(20) DEFAULT 'UNPAID'")
            add_col_if_missing(_t, "client_payment_method", "VARCHAR(30)")
            add_col_if_missing(_t, "client_payment_ref", "VARCHAR(120)")
            add_col_if_missing(_t, "client_paid_at", "TIMESTAMP")

        if not is_sqlite:
            try:
                with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                    conn.execute(text("ALTER TYPE kycstatus ADD VALUE IF NOT EXISTS 'RESUBMISSION_REQUESTED'"))
            except Exception:
                pass
            # Warehouse types (2026-12-27). Not swallowed: without them saving such a warehouse would fail,
            # so a failure here is printed and tried again on the next start.
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                for _v in ("RACKED_WAREHOUSE", "COLD_STORAGE", "BONDED_WAREHOUSE"):
                    conn.execute(text(f"ALTER TYPE spacetype ADD VALUE IF NOT EXISTS '{_v}'"))
            try:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE media_assets ALTER COLUMN data_base64 DROP NOT NULL"))
            except Exception:
                pass
            try:   # in-house guards have no security agency
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE guard_personnel ALTER COLUMN agency_id DROP NOT NULL"))
            except Exception:
                pass
    except Exception as e:
        print("[DATABASE SCHEMA EXTENSION NOTICE]", e)
        return False
    return True


# ---------------------------------------------------------------------------------------------
# Speed: the table/column checks above take many round trips to the database. They only need to run
# when the code that defines the tables changes, so a stamp of that code is kept in the database and
# a cold start skips the checks when the stamp matches.
# ---------------------------------------------------------------------------------------------
def _schema_fingerprint() -> str:
    import hashlib
    import pathlib
    h = hashlib.sha1()
    here = pathlib.Path(__file__).parent
    for f in ("models.py", "database.py"):
        try:
            h.update((here / f).read_bytes())
        except Exception:
            h.update(f.encode())
    return h.hexdigest()[:20]


def _schema_is_current(fp: str) -> bool:
    if is_sqlite:
        return False
    try:
        from sqlalchemy import text
        with engine.connect() as conn:
            row = conn.execute(text("SELECT v FROM kwdc_schema_stamp WHERE k = 'schema'")).fetchone()
        return bool(row and row[0] == fp)
    except Exception:
        return False


def _save_schema_stamp(fp: str):
    if is_sqlite:
        return
    try:
        from sqlalchemy import text
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS kwdc_schema_stamp (k VARCHAR(40) PRIMARY KEY, v VARCHAR(64))"))
            conn.execute(text("DELETE FROM kwdc_schema_stamp WHERE k = 'schema'"))
            conn.execute(text("INSERT INTO kwdc_schema_stamp (k, v) VALUES ('schema', :v)"), {"v": fp})
    except Exception as e:
        print("[SCHEMA STAMP NOTICE]", e)

_db_initialized = False

LEGACY_ADMIN_EMAIL = "admin@kwdc.com.np"


def sync_master_admin(db, models, bcrypt) -> None:
    """
    Make sure a SuperAdmin exists.

    - ADMIN_EMAIL set (Vercel): that address is the master admin. The old built-in admin@kwdc.com.np
      account is renamed to it (keeps its history), or a new admin is created.
    - ADMIN_PASSWORD set: applied once per new value. Changing it in Vercel resets the admin password;
      changing the password inside the app afterwards is NOT overwritten on the next restart.
    - Nothing set (local / tests): the built-in admin@kwdc.com.np / Admin@123 is used.
    Passwords are never printed.
    """
    import hashlib

    env_email = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
    env_password = os.getenv("ADMIN_PASSWORD") or ""
    env_name = (os.getenv("ADMIN_NAME") or "").strip()
    env_phone = (os.getenv("ADMIN_PHONE") or "").strip()

    if not env_email:
        admin = db.query(models.User).filter(models.User.email == LEGACY_ADMIN_EMAIL).first()
        if not admin and not db.query(models.User).filter(models.User.role == models.UserRole.SUPERADMIN).first():
            admin = models.User(
                email=LEGACY_ADMIN_EMAIL, phone_number="+977-9801000001", full_name="KTM-WDC Master Admin",
                hashed_password=bcrypt.hashpw(b"Admin@123", bcrypt.gensalt()).decode("utf-8"),
                role=models.UserRole.SUPERADMIN, is_active=True, is_verified=True,
                kyc_status=models.KycStatus.VERIFIED,
            )
            db.add(admin)
            print(f"[DATABASE INIT] Built-in Master Admin created ({LEGACY_ADMIN_EMAIL}). Set ADMIN_EMAIL/ADMIN_PASSWORD for production.")
        return

    admin = db.query(models.User).filter(models.User.email == env_email).first()
    if admin and admin.role != models.UserRole.SUPERADMIN:
        print(f"[DATABASE INIT] WARNING: ADMIN_EMAIL belongs to a non-admin account; it was NOT made admin. Use another e-mail.")
        return
    if not admin:
        legacy = db.query(models.User).filter(models.User.email == LEGACY_ADMIN_EMAIL).first()
        if legacy:
            legacy.email = env_email
            admin = legacy
            print("[DATABASE INIT] Master Admin e-mail moved to ADMIN_EMAIL.")
        else:
            if not env_password:
                print("[DATABASE INIT] WARNING: ADMIN_EMAIL is set without ADMIN_PASSWORD; no admin created.")
                return
            phone = env_phone or "+977-9801000001"
            if db.query(models.User).filter(models.User.phone_number == phone).first():
                phone = f"+977-98010{abs(hash(env_email)) % 100000:05d}"
            admin = models.User(
                email=env_email, phone_number=phone, full_name=env_name or "KTM-WDC Master Admin",
                hashed_password="!", role=models.UserRole.SUPERADMIN, is_active=True, is_verified=True,
                kyc_status=models.KycStatus.VERIFIED,
            )
            db.add(admin)
            print("[DATABASE INIT] Master Admin created from ADMIN_EMAIL.")
    if env_name and admin.full_name in (None, "", "KTM-WDC Master Admin"):
        admin.full_name = env_name
    if env_phone and admin.phone_number != env_phone and not db.query(models.User).filter(
            models.User.phone_number == env_phone, models.User.id != (admin.id or 0)).first():
        admin.phone_number = env_phone
    admin.is_active = True

    if env_password:
        if len(env_password) < 8:
            print("[DATABASE INIT] WARNING: ADMIN_PASSWORD is shorter than 8 characters and was ignored.")
            return
        marker = "admin-env-password:" + hashlib.sha256(f"{env_email}|{env_password}".encode()).hexdigest()[:40]
        if not db.query(models.EmailEventLog.id).filter(models.EmailEventLog.event_key == marker).first():
            admin.hashed_password = bcrypt.hashpw(env_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
            db.add(models.EmailEventLog(event_key=marker))
            print("[DATABASE INIT] Master Admin password set from ADMIN_PASSWORD.")


def init_db_if_needed():
    global _db_initialized
    if _db_initialized:
        return
    try:
        import backend.models as models
        import bcrypt
        fp = _schema_fingerprint()
        if not _schema_is_current(fp):
            Base.metadata.create_all(bind=engine)
            if ensure_db_schema_extensions():
                _save_schema_stamp(fp)
        db = SessionLocal()

        # 1. Master SuperAdmin (real e-mail + password can come from ADMIN_EMAIL / ADMIN_PASSWORD)
        sync_master_admin(db, models, bcrypt)

        # Optional Demo/Audit Users (only seeded if SEED_AUDIT_USERS=true)
        if os.getenv("SEED_AUDIT_USERS", "false").lower() == "true":
            # 2. Seed Property Owner for Audit
            owner = db.query(models.User).filter(models.User.email == "owner_audit@kwdc.com.np").first()
            if not owner:
                hashed = bcrypt.hashpw(b"Owner@123", bcrypt.gensalt()).decode("utf-8")
                owner = models.User(
                    email="owner_audit@kwdc.com.np",
                    phone_number="+977-9841223344",
                    full_name="Ram Bahadur Shrestha",
                    hashed_password=hashed,
                    role=models.UserRole.PROPERTY_OWNER,
                    operating_location="Kathmandu Valley",
                    is_active=True,
                    is_verified=True,
                    kyc_status=models.KycStatus.VERIFIED
                )
                db.add(owner)

            # 3. Seed Commercial Client for Audit
            client = db.query(models.User).filter(models.User.email == "client_audit@kwdc.com.np").first()
            if not client:
                hashed = bcrypt.hashpw(b"Client@123", bcrypt.gensalt()).decode("utf-8")
                client = models.User(
                    email="client_audit@kwdc.com.np",
                    phone_number="+977-9851098765",
                    full_name="Kathmandu FMCG Distributors",
                    hashed_password=hashed,
                    role=models.UserRole.COMMERCIAL_CLIENT,
                    operating_location="Kathmandu Valley",
                    is_active=True,
                    is_verified=True,
                    kyc_status=models.KycStatus.PENDING_SUBMISSION
                )
                db.add(client)

            # 4. Seed Fleet Partner for Audit
            fleet_user = db.query(models.User).filter(models.User.email == "fleet_audit@kwdc.com.np").first()
            if not fleet_user:
                hashed = bcrypt.hashpw(b"Fleet@123", bcrypt.gensalt()).decode("utf-8")
                fleet_user = models.User(
                    email="fleet_audit@kwdc.com.np",
                    phone_number="+977-9811223344",
                    full_name="Nepal Freight Logistics",
                    hashed_password=hashed,
                    role=models.UserRole.FLEET_PARTNER,
                    operating_location="Kathmandu Valley",
                    is_active=True,
                    is_verified=True,
                    kyc_status=models.KycStatus.PENDING_SUBMISSION
                )
                db.add(fleet_user)

            # 5. Seed Warehouse Incharge for Audit
            incharge_user = db.query(models.User).filter(models.User.email == "incharge_audit@kwdc.com.np").first()
            if not incharge_user:
                hashed = bcrypt.hashpw(b"Incharge@123", bcrypt.gensalt()).decode("utf-8")
                incharge_user = models.User(
                    email="incharge_audit@kwdc.com.np",
                    phone_number="+977-9801122334",
                    full_name="Bikram Karki (On-Site Incharge)",
                    hashed_password=hashed,
                    role=models.UserRole.WAREHOUSE_INCHARGE,
                    operating_location="Kathmandu",
                    is_active=True,
                    is_verified=True,
                    kyc_status=models.KycStatus.VERIFIED
                )
                db.add(incharge_user)

        # 6. Default Platform Configuration (Margin & Tariff Base Formula)
        cfg = db.query(models.PlatformConfig).filter(models.PlatformConfig.config_key == "DEFAULT_CONFIG").first()
        if not cfg:
            cfg = models.PlatformConfig(
                config_key="DEFAULT_CONFIG",
                platform_margin_percent=10.0,
                flag_drop_van_pickup=1200.0,
                flag_drop_mini_truck=1800.0,
                flag_drop_heavy_truck=3200.0,
                flag_drop_container_trailer=5000.0,
                rate_per_km_van_pickup=65.0,
                rate_per_km_mini_truck=85.0,
                rate_per_km_heavy_truck=125.0,
                rate_per_km_container_trailer=175.0,
                weight_rate_per_tonne=150.0,
                vat_rate_percent=13.0,
                fuel_multiplier=1.0
            )
            db.add(cfg)
        elif cfg.commission_rule_from is None:
            from datetime import datetime
            cfg.commission_rule_from = datetime.utcnow()   # the allowed days for old commission start now

        db.commit()
        db.close()
        _db_initialized = True
    except Exception as e:
        print("[DATABASE INIT NOTICE]", e)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
