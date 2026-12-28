"""The KYC form asks for a mobile number; the admin sees it, and the sign-in number is never changed by it."""
from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import User, UserRole
from backend.auth_utils import create_access_token
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_kyc_phone():
    db = SessionLocal()
    db.query(User).filter(User.email == "kyc.phone@kwdc.com.np").delete()
    u = User(email="kyc.phone@kwdc.com.np", phone_number="9811177001", full_name="Phone Test", hashed_password="x",
             role=UserRole.COMMERCIAL_CLIENT, is_verified=True)
    db.add(u)
    db.commit()
    uid = u.id
    db.close()
    h = {"Authorization": f"Bearer {create_access_token({'sub': str(uid), 'email': 'kyc.phone@kwdc.com.np', 'role': 'commercial_client'})}"}
    adm = admin_headers()
    assert client.get("/api/auth/kyc-profile", headers=h).json()["contact_phone"] == "9811177001"   # filled in for them
    base = {"company_reg_number": "R-1", "company_pan_vat": "600000001", "authorized_signatory_name": "P T"}
    for bad in ("", "12345", "014412345", "98111770011"):
        r = client.post("/api/auth/submit-kyc", headers=h, json={**base, "contact_phone": bad})
        assert r.status_code == 400 and "10-digit" in r.json()["detail"], bad
    assert client.get("/api/auth/kyc-profile", headers=h).json()["kyc_status"] == "PENDING_SUBMISSION"
    assert client.post("/api/auth/submit-kyc", headers=h, json={**base, "contact_phone": "+977 984-1177002"}).status_code == 200
    d = client.get(f"/api/admin/users/{uid}/kyc", headers=adm).json()
    assert d["profile"]["contact_phone"] == "9841177002" and d["phone_number"] == "9811177001"
    # an older phone app does not send it: accepted, and the number given before stays
    assert client.post("/api/auth/submit-kyc", headers=h, json=base).status_code == 200
    assert client.get("/api/auth/kyc-profile", headers=h).json()["contact_phone"] == "9841177002"
    # sending back the photo already on the account is fine, even a test-data one; a new odd one is still refused
    db = SessionLocal()
    db.query(User).filter(User.id == uid).update({"profile_photo_url": "/api/demo-media/face/f-x"})
    db.commit()
    db.close()
    assert client.post("/api/auth/submit-kyc", headers=h, json={**base, "profile_photo_url": "/api/demo-media/face/f-x"}).status_code == 200
    assert client.post("/api/auth/submit-kyc", headers=h, json={**base, "profile_photo_url": "javascript:alert(1)"}).status_code == 400
