"""
Optional profile photo during KYC (every role) and phone + PIN sign-in for warehouse in-charges
(KTM-WDC Ops app). Driver and equipment operator can set their own photo.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)
PHOTO = "https://example.supabase.co/storage/v1/object/public/kwdc/face.jpg"


def register(role, tag):
    email = f"{tag}@kwdc-photo-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 200, r.text
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def admin_headers():
    r = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_kyc_photo_is_optional_and_saved():
    rid = random.randint(10000, 99999)
    _, h = register("commercial_client", f"ph{rid}")
    # KYC without a photo still works
    r = client.post("/api/auth/submit-kyc", headers=h, json={"company_reg_number": "REG-1", "company_pan_vat": "601111111",
                                                             "authorized_signatory_name": "Hari"})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/kyc-profile", headers=h).json()["profile_photo_url"] is None
    # with a photo
    r = client.post("/api/auth/submit-kyc", headers=h, json={"company_reg_number": "REG-1", "profile_photo_url": PHOTO})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/kyc-profile", headers=h).json()["profile_photo_url"] == PHOTO
    assert client.get("/api/auth/me", headers=h).json()["profile_photo_url"] == PHOTO
    # unsafe link refused
    bad = client.post("/api/auth/profile-photo", headers=h, json={"photo_url": "javascript:alert(1)"})
    assert bad.status_code == 400
    # remove it
    r = client.post("/api/auth/profile-photo", headers=h, json={"photo_url": ""})
    assert r.status_code == 200 and r.json()["profile_photo_url"] is None
    # owner too, and admin sees it in the dossier
    oe, oh = register("property_owner", f"po{rid}")
    r = client.post("/api/auth/submit-kyc", headers=oh, json={"citizenship_number": "27-01", "profile_photo_url": PHOTO})
    assert r.status_code == 200, r.text
    uid = client.get("/api/auth/me", headers=oh).json()["id"]
    dossier = client.get(f"/api/admin/users/{uid}/kyc", headers=admin_headers()).json()
    assert dossier["profile_photo_url"] == PHOTO


def test_incharge_phone_pin_login():
    ah = admin_headers()
    rid = random.randint(10000, 99999)
    phone = f"97{random.randint(10000000, 99999999)}"
    r = client.post("/api/admin/incharges", headers=ah, json={"full_name": "Bikash", "email": f"inc{rid}@kwdc-photo-test.com",
                                                             "phone_number": phone, "password": "Incharge@2026"})
    assert r.status_code == 200, r.text
    inc_id = r.json()["incharge_id"]
    assert r.json()["login_pin"] is None
    # no PIN yet -> refused
    assert client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "5829"}).status_code == 401
    # weak PIN refused
    assert client.post(f"/api/admin/incharges/{inc_id}/set-pin", headers=ah, json={"pin": "1111"}).status_code == 400
    assert client.post(f"/api/admin/incharges/{inc_id}/set-pin", headers=ah, json={"pin": "5829"}).status_code == 200
    assert client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "5830"}).status_code == 401
    ok = client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "5829"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["user_role"] == "warehouse_incharge"
    ih = {"Authorization": f"Bearer {ok.json()['access_token']}"}
    assert client.get("/api/incharge/assigned-warehouses", headers=ih).status_code == 200
    assert client.get("/api/auth/me", headers=ih).json()["has_login_pin"] is True
    # in-charge changes own PIN (needs portal password)
    assert client.post("/api/incharge/set-pin", headers=ih, json={"current_password": "wrong", "pin": "7741"}).status_code == 401
    assert client.post("/api/incharge/set-pin", headers=ih, json={"current_password": "Incharge@2026", "pin": "7741"}).status_code == 200
    assert client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "7741"}).status_code == 200
    # a client account can never use PIN login
    _, ch = register("commercial_client", f"pn{rid}")
    assert client.post("/api/incharge/set-pin", headers=ch, json={"current_password": "Pass@2026", "pin": "7741"}).status_code == 403
    # provisioning with a PIN
    phone2 = f"97{random.randint(10000000, 99999999)}"
    r = client.post("/api/admin/incharges", headers=ah, json={"full_name": "Sita", "email": f"inc2{rid}@kwdc-photo-test.com",
                                                             "phone_number": phone2, "login_pin": "6402"})
    assert r.status_code == 200 and r.json()["login_pin"] == "6402"
    assert client.post("/api/incharge/pin-login", json={"phone_number": phone2, "pin": "6402"}).status_code == 200


def test_driver_and_operator_photo():
    from backend.database import SessionLocal
    from backend.models import Driver, EquipmentOperator, User
    rid = random.randint(10000, 99999)
    fe, _ = register("fleet_partner", f"pd{rid}")
    db = SessionLocal()
    try:
        owner = db.query(User).filter(User.email == fe).first()
        dphone = f"96{random.randint(10000000, 99999999)}"
        ophone = f"96{random.randint(10000000, 99999999)}"
        db.add(Driver(fleet_partner_id=owner.id, full_name="Ram", phone_number=dphone, license_number=f"L-{rid}",
                      citizenship_no=f"C-{rid}", login_pin="4820"))
        db.add(EquipmentOperator(owner_id=owner.id, full_name="Shyam", phone_number=ophone, login_pin="4821"))
        db.commit()
    finally:
        db.close()
    d = client.post("/api/fleet/driver/login", json={"phone_number": dphone, "pin": "4820"})
    assert d.status_code == 200, d.text
    assert d.json()["driver"]["profile_photo_url"] is None
    dh = {"Authorization": f"Bearer {d.json()['access_token']}"}
    r = client.post("/api/fleet/driver/profile-photo", headers=dh, json={"photo_url": PHOTO})
    assert r.status_code == 200 and r.json()["profile_photo_url"] == PHOTO
    assert client.post("/api/fleet/driver/login", json={"phone_number": dphone, "pin": "4820"}).json()["profile_photo_url"] == PHOTO

    o = client.post("/api/equipment/operator/login", json={"phone_number": ophone, "pin": "4821"})
    assert o.status_code == 200, o.text
    oh = {"Authorization": f"Bearer {o.json()['access_token']}"}
    r = client.post("/api/equipment/operator/profile-photo", headers=oh, json={"photo_url": PHOTO})
    assert r.status_code == 200 and r.json()["profile_photo_url"] == PHOTO


if __name__ == "__main__":
    test_kyc_photo_is_optional_and_saved()
    test_incharge_phone_pin_login()
    test_driver_and_operator_photo()
    print("profile photo + in-charge PIN: all checks passed")
