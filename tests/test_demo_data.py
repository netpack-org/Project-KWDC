"""
Admin "Add test data": made-up people for every role land in the KYC queue with drawn photos and SAMPLE papers,
can sign in, never get real email / SMS, and "Remove test data" deletes them again.
"""
import re

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_add_sign_in_and_remove_test_data():
    adm = admin_headers()
    assert client.get("/api/admin/test-data").status_code in (401, 403)
    r = client.post("/api/admin/test-data", headers=adm)
    assert r.status_code == 200, r.text
    d = r.json()
    c = d["counts"]
    assert c["Clients"] == 8 and c["Property owners"] == 5 and c["Fleet owners"] == 4 and c["Independent drivers"] == 6
    assert c["Fleet drivers"] == 12 and c["Machine owners"] == 4 and c["Machine operators"] == 8
    assert c["Independent machine operators"] == 3 and c["Security agencies"] == 3 and c["Security guards"] == 9
    txt = d["logins_text"]
    password = re.search(r"Password for every email login: (\S+)", txt).group(1)
    pin = re.search(r"PIN for every mobile login: (\d+)", txt).group(1)
    assert client.post("/api/admin/test-data", headers=adm).status_code == 409   # only once

    # A client signs in with the password; they wait for KYC approval
    lg = client.post("/api/auth/login", json={"email": "ktmtest.sita.shrestha@example.com", "password": password})
    assert lg.status_code == 200, lg.text

    # A fleet driver signs in to the Ops app with mobile + PIN
    from backend.database import SessionLocal
    from backend.models import Driver, User, UserKycProfile, GuardPersonnel, EquipmentOperator
    db = SessionLocal()
    drv = db.query(Driver).filter(Driver.full_name == "Ganesh Magar").first()
    assert drv.kyc_status.value == "UNDER_REVIEW" and drv.phone_number.startswith("97000")
    u = db.query(User).filter(User.email == "ktmtest.sita.shrestha@example.com").first()
    prof = db.query(UserKycProfile).filter(UserKycProfile.user_id == u.id).first()
    assert u.kyc_status.value == "UNDER_REVIEW" and prof.company_reg_doc_url.startswith("/api/demo-media/doc/company/")
    face, doc = u.profile_photo_url, prof.company_reg_doc_url
    drv_phone = drv.phone_number
    g_phone = db.query(GuardPersonnel).filter(GuardPersonnel.guard_name == "Sarita Tamang").first().phone_number
    db.close()
    dl = client.post("/api/fleet/driver/login", json={"phone_number": drv_phone, "pin": pin})
    assert dl.status_code == 200, dl.text
    gl = client.post("/api/guard/login", json={"phone_number": g_phone, "pin": pin})
    assert gl.status_code == 200, gl.text

    # Admin sees the KYC papers; pictures are drawn on request
    k = client.get(f"/api/admin/users/{u.id}/kyc", headers=adm).json()
    assert k["kyc_status"] == "UNDER_REVIEW" and k["profile"]["company_reg_doc_url"] == doc
    for url in (face, doc, "/api/demo-media/truck/tata-ace-gold.png", "/api/demo-media/machine/jcb-3dx-backhoe.png"):
        p = client.get(url)
        assert p.status_code == 200 and p.content[:4] == b"\x89PNG", url
    assert client.get("/api/demo-media/doc/passport/x.png").status_code == 404

    # Machine owners and agencies show their machines / guards; the overview counts what waits for approval
    from backend.models import User as _U
    db = SessionLocal()
    ag_id = db.query(_U).filter(_U.email == "ktmtest.purna.bahadur.gurung@example.com").first().id
    mo_id = db.query(_U).filter(_U.email == "ktmtest.binod.agrawal@example.com").first().id
    db.close()
    ag = client.get(f"/api/admin/users/{ag_id}/kyc", headers=adm).json()
    assert ag["agency"]["agency_name"] == "Rakshak Security Services" and len(ag["agency"]["guards"]) == 3
    mo = client.get(f"/api/admin/users/{mo_id}/kyc", headers=adm).json()
    assert len(mo["machines"]) == 2 and len(mo["operators"]) == 2 and mo["profile"]["citizenship_front_url"]
    ov = client.get("/api/admin/overview-summary", headers=adm).json()
    assert ov["pending_kyc"] >= 33 and ov["pending_vehicles"] >= 18 and ov["pending_machineries"] >= 11

    # Second step: 100 warehouses, 40 vehicles, bookings with stock
    more = client.post("/api/admin/test-data/more", headers=adm)
    assert more.status_code == 200, more.text
    c = more.json()["counts"]
    assert c["warehouses"] == 100 and c["warehouses approved"] == 90 and c["vehicles"] == 40 and c["client bookings"] == 6, c
    assert client.post("/api/admin/test-data/more", headers=adm).status_code == 409
    assert client.get("/api/admin/test-data", headers=adm).json()["test_warehouses"] == 100
    assert client.get("/api/demo-media/warehouse/balaju-godown-1.png").status_code == 200
    ov = client.get("/api/admin/overview-summary", headers=adm).json()
    assert ov["active_leases"] >= 6 and ov["gross_monthly_volume_npr"] > 0

    # The system never emails or texts them
    from backend.services.email_service import send_email_via_brevo
    assert send_email_via_brevo("ktmtest.sita.shrestha@example.com", "Sita", "x", "<p>x</p>") is True

    # Remove: all gone
    rm = client.request("DELETE", "/api/admin/test-data", headers=adm)
    assert rm.status_code == 200 and rm.json()["removed"] >= 33, rm.text
    st = client.get("/api/admin/test-data", headers=adm).json()
    assert st["test_accounts"] == 0 and st["test_warehouses"] == 0
    db = SessionLocal()
    assert db.query(Driver).filter(Driver.full_name == "Ganesh Magar").count() == 0
    assert db.query(EquipmentOperator).filter(EquipmentOperator.full_name == "Prem Gurung").count() == 0
    db.close()
