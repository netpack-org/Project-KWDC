"""
KTM-WDC Database Reset & Clean Script
Empties all tables (PostgreSQL or SQLite) completely so you start 100% fresh,
keeping only the Master SuperAdmin account (admin@kwdc.com.np).
"""
import bcrypt
from sqlalchemy import text
from backend.database import engine, Base, SessionLocal, is_sqlite, ensure_db_schema_extensions
from backend.models import User, UserRole, KycStatus


def reset_db_clean(create_admin: bool = True):
    print(f"Resetting database ({engine.dialect.name})...")
    if is_sqlite:
        Base.metadata.drop_all(bind=engine)
    else:
        with engine.connect() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
            conn.commit()
    print("Schema cleared.")

    print("Re-creating all clean schema tables...")
    Base.metadata.create_all(bind=engine)
    ensure_db_schema_extensions()

    if create_admin:
        db = SessionLocal()
        try:
            hashed = bcrypt.hashpw(b"Admin@123", bcrypt.gensalt()).decode("utf-8")
            admin = User(
                email="admin@kwdc.com.np",
                phone_number="+977-9801000001",
                full_name="KTM-WDC Master Admin",
                hashed_password=hashed,
                role=UserRole.SUPERADMIN,
                is_active=True,
                is_verified=True,
                kyc_status=KycStatus.VERIFIED,
            )
            db.add(admin)
            db.commit()
            print("Master Admin account created: admin@kwdc.com.np / Admin@123")
        finally:
            db.close()

    print("DATABASE IS NOW COMPLETELY FRESH AND EMPTY OF ALL SAMPLE DATA!")


if __name__ == "__main__":
    reset_db_clean(create_admin=True)
