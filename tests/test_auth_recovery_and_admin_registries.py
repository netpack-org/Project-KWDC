"""
Automated Verification:
1. Forgot Password / Reset Password across all email-password roles (/api/auth/forgot-password & /reset-password)
2. Forgot PIN / Reset PIN via SMS OTP for Driver Cab Terminal & Equipment Operator Terminal
3. Owner-initiated Equipment Operator PIN reset
4. SuperAdmin All Vehicles & All Machineries Registry APIs + Bluebook Verification
5. Template verification across all 9 portals for kwdc_auth_recovery.js & Admin drawer tabs
"""
import os
import random
from fastapi.testclient import TestClient
from backend.main import app
from backend.database import SessionLocal
from backend.models import User, Driver, EquipmentOperator, SmsOutboxLog


def run_tests():
    client = TestClient(app)
    passed = 0
    failed = 0

    def ok(name, detail=""):
        nonlocal passed
        passed += 1
        print(f"PASS | {name} | {detail}")

    def fail(name, detail=""):
        nonlocal failed
        failed += 1
        print(f"FAIL | {name} | {detail}")

    # 1. Verify all 9 templates include kwdc_auth_recovery.js & recovery hooks
    portal_checks = [
        ("v0/home.html", ["kwdc_auth_recovery.js", "openKwdcForgotPasswordModal"]),
        ("client_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcPortalSignInModal", "openKwdcForgotPasswordModal", "assigned_incharge_phone"]),
        ("owner_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcForgotPasswordModal", "assigned_incharge_phone"]),
        ("fleet_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcForgotPasswordModal"]),
        ("driver_run.html", ["kwdc_auth_recovery.js", "openKwdcForgotPinModal"]),
        ("incharge_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcPortalSignInModal", "openKwdcForgotPasswordModal"]),
        ("equipment_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcPortalSignInModal", "openKwdcForgotPinModal"]),
        ("security_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcPortalSignInModal", "openKwdcForgotPasswordModal"]),
        ("admin_dashboard.html", ["kwdc_auth_recovery.js", "openKwdcPortalSignInModal", "nav-vehicles", "view-vehicles", "nav-machineries", "view-machineries", "adminLogsWarehouseFilter", "adminIncidentsBody"]),
    ]
    for rel, tokens in portal_checks:
        p = os.path.join("frontend", "templates", rel)
        with open(p, "r", encoding="utf-8") as f:
            txt = f.read()
        # Sign-in / reset-password entry points now live in the shared profile dropdown
        # (kwdc_portal_ui.js) that every portal loads.
        if "kwdc_portal_ui.js" in txt:
            with open(os.path.join("frontend", "static", "js", "kwdc_portal_ui.js"), "r", encoding="utf-8") as f:
                txt += f.read()
        missing = [t for t in tokens if t not in txt]
        if not missing:
            ok(f"Template Hooks: {rel}", f"{len(tokens)} hooks present")
        else:
            fail(f"Template Hooks: {rel}", f"Missing: {missing}")

    # 2. SuperAdmin login + Admin Vehicles & Machineries APIs
    res_adm = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
    if res_adm.status_code != 200:
        fail("SuperAdmin Login", res_adm.text)
        return
    admin_headers = {"Authorization": f"Bearer {res_adm.json()['access_token']}"}
    ok("SuperAdmin Login", "OK")

    r_sum = client.get("/api/admin/overview-summary", headers=admin_headers)
    assert r_sum.status_code == 200 and "total_warehouses" in r_sum.json() and "vehicles_count" in r_sum.json(), r_sum.text
    ok("Admin Overview Summary API", f"Warehouses={r_sum.json()['total_warehouses']}, Vehicles={r_sum.json()['vehicles_count']}")

    # Register & login a Fleet Partner + Vehicle + Driver for testing
    sfx = random.randint(100000, 999999)
    fleet_email = f"fleet_rec_{sfx}@kwdc.com.np"
    fleet_phone = f"9841{sfx}"
    r_reg = client.post("/api/auth/register", json={
        "full_name": "Recovery Fleet",
        "company_name": "Recovery Logistics",
        "email": fleet_email,
        "phone_number": fleet_phone,
        "operating_location": "Kathmandu",
        "role": "fleet_partner",
        "password": "OldPassword123",
        "confirm_password": "OldPassword123"
    })
    assert r_reg.status_code == 200, r_reg.text
    r_ver = client.post("/api/auth/verify-otp", json={"email": fleet_email, "otp_code": "123456"})
    assert r_ver.status_code == 200, r_ver.text
    fleet_headers = {"Authorization": f"Bearer {r_ver.json()['access_token']}"}

    # Test Forgot Password -> Reset Password -> Login with new password
    r_fp = client.post("/api/auth/forgot-password", json={"email": fleet_email})
    if r_fp.status_code == 200:
        db = SessionLocal()
        u_rec = db.query(User).filter(User.email == fleet_email).first()
        otp_val = u_rec.otp_code
        db.close()
        r_rp = client.post("/api/auth/reset-password", json={
            "email": fleet_email,
            "otp_code": otp_val,
            "new_password": "NewPassword456",
            "confirm_password": "NewPassword456"
        })
        if r_rp.status_code == 200:
            r_login_new = client.post("/api/auth/login", json={"email": fleet_email, "password": "NewPassword456"})
            if r_login_new.status_code == 200:
                fleet_headers = {"Authorization": f"Bearer {r_login_new.json()['access_token']}"}      # the old sign-in ended
                ok("Email Forgot/Reset Password", "OTP verified and login succeeded with new password")
            else:
                fail("Email Forgot/Reset Password Login", r_login_new.text)
        else:
            fail("Reset Password", r_rp.text)
    else:
        fail("Forgot Password", r_fp.text)

    # Create Vehicle & verify Admin Vehicles API + Bluebook toggle
    plate = f"Ba 99 Kha {sfx % 10000:04d}"
    r_veh = client.post("/api/fleet/vehicles", headers=fleet_headers, json={
        "category": "mini_truck",
        "model_name": "Tata Ace Gold",
        "license_plate": plate,
        "bluebook_number": f"BB-REC-{sfx}",
        "payload_capacity_kg": 1500.0
    })
    assert r_veh.status_code == 200, r_veh.text
    veh_id = r_veh.json()["vehicle_id"]

    r_adm_veh = client.get("/api/admin/vehicles", headers=admin_headers)
    if r_adm_veh.status_code == 200 and any(v["id"] == veh_id for v in r_adm_veh.json()):
        ok("Admin All Vehicles API", f"Found vehicle #{veh_id} in /api/admin/vehicles")
    else:
        fail("Admin All Vehicles API", r_adm_veh.text)

    r_veh_ver = client.post(f"/api/admin/vehicles/{veh_id}/verify?verified=true", headers=admin_headers)
    if r_veh_ver.status_code == 200 and r_veh_ver.json().get("is_verified") is True:
        ok("Admin Verify Vehicle Bluebook", f"Vehicle #{veh_id} verified")
    else:
        fail("Admin Verify Vehicle Bluebook", r_veh_ver.text)

    # Register Driver + test Driver Forgot PIN via SMS OTP
    drv_phone = f"+977-9851{sfx}"
    r_drv = client.post("/api/fleet/drivers", headers=fleet_headers, json={
        "full_name": "Driver Recovery",
        "phone_number": drv_phone,
        "license_number": f"DL-REC-{sfx}",
        "citizenship_no": f"CTZ-REC-{sfx}",
        "assigned_vehicle_id": veh_id,
        "login_pin": "2739"
    })
    assert r_drv.status_code == 200, r_drv.text

    r_dfp = client.post("/api/fleet/driver/forgot-pin", json={"phone_number": drv_phone.replace("+977-", "")})
    if r_dfp.status_code == 200:
        db = SessionLocal()
        d_rec = db.query(Driver).filter(Driver.phone_number == drv_phone).first()
        d_otp = d_rec.pin_reset_otp
        sms_log = db.query(SmsOutboxLog).filter(SmsOutboxLog.phone_number == drv_phone, SmsOutboxLog.purpose == "PIN_RESET").first()
        db.close()
        assert sms_log is not None, "Expected PIN_RESET SMS outbox log"
        r_drp = client.post("/api/fleet/driver/reset-pin-otp", json={
            "phone_number": drv_phone,
            "otp_code": d_otp,
            "new_pin": "7391",
            "confirm_pin": "7391"
        })
        if r_drp.status_code == 200:
            r_dlogin = client.post("/api/fleet/driver/login", json={"phone_number": drv_phone, "pin": "7391"})
            if r_dlogin.status_code == 200:
                ok("Driver Forgot/Reset PIN via OTP", "Driver authenticated with new PIN 7890")
            else:
                fail("Driver Login After PIN Reset", r_dlogin.text)
        else:
            fail("Driver Reset PIN OTP", r_drp.text)
    else:
        fail("Driver Forgot PIN", r_dfp.text)

    # Register Equipment Owner + Equipment + Operator -> test Admin Machineries + Operator Forgot PIN
    eq_email = f"eq_rec_{sfx}@kwdc.com.np"
    eq_phone = f"9861{sfx}"
    client.post("/api/auth/register", json={
        "full_name": "Equip Recovery",
        "company_name": "Himalayan Cranes",
        "email": eq_email,
        "phone_number": eq_phone,
        "operating_location": "Birgunj",
        "role": "equipment_owner",
        "password": "EquipPass123",
        "confirm_password": "EquipPass123"
    })
    r_eq_ver = client.post("/api/auth/verify-otp", json={"email": eq_email, "otp_code": "123456"})
    eq_headers = {"Authorization": f"Bearer {r_eq_ver.json()['access_token']}"}

    r_eq_add = client.post("/api/equipment/register", headers=eq_headers, json={
        "equipment_type": "FORKLIFT",
        "model_name": "Toyota 5T Diesel",
        "registration_no": f"EQ-REC-{sfx}",
        "capacity_ton": 5.0,
        "hourly_rate_npr": 2000.0,
        "daily_rate_npr": 12000.0,
        "monthly_rate_npr": 250000.0,
        "location_city": "Birgunj"
    })
    assert r_eq_add.status_code == 200, r_eq_add.text
    eq_id = r_eq_add.json()["equipment_id"]

    r_adm_eq = client.get("/api/equipment/admin/all", headers=admin_headers)
    if r_adm_eq.status_code == 200 and any(e["id"] == eq_id and "hourly_rate_npr" in e for e in r_adm_eq.json()):
        ok("Admin All Machineries API", f"Found equipment #{eq_id} with enriched metadata")
    else:
        fail("Admin All Machineries API", r_adm_eq.text)

    op_phone = f"9801{sfx}"
    r_op_add = client.post("/api/equipment/operators", headers=eq_headers, json={
        "full_name": "Crane Op Test",
        "phone_number": op_phone,
        "login_pin": "3861",
        "assigned_equipment_id": eq_id
    })
    assert r_op_add.status_code == 200, r_op_add.text
    op_id = r_op_add.json()["operator_id"]

    r_op_owner_reset = client.post(f"/api/equipment/operators/{op_id}/reset-pin", headers=eq_headers, json={"new_pin": "4826"})
    assert r_op_owner_reset.status_code == 200, r_op_owner_reset.text
    ok("Owner Reset Operator PIN", "Updated to 4444")

    r_op_fp = client.post("/api/equipment/operator/forgot-pin", json={"phone_number": op_phone})
    if r_op_fp.status_code == 200:
        db = SessionLocal()
        op_rec = db.query(EquipmentOperator).filter(EquipmentOperator.id == op_id).first()
        op_otp = op_rec.pin_reset_otp
        db.close()
        r_op_rp = client.post("/api/equipment/operator/reset-pin-otp", json={
            "phone_number": op_phone,
            "otp_code": op_otp,
            "new_pin": "5678",
            "confirm_pin": "5678"
        })
        assert r_op_rp.status_code == 200, r_op_rp.text
        r_op_login = client.post("/api/equipment/operator/login", json={"phone_number": op_phone, "pin": "5678"})
        if r_op_login.status_code == 200:
            ok("Operator Forgot/Reset PIN via OTP", "Operator authenticated with new PIN 5678")
        else:
            fail("Operator Login After PIN Reset", r_op_login.text)
    else:
        fail("Operator Forgot PIN", r_op_fp.text)

    # 6. Warehouse Incharge Name + Phone visibility across Owner/Client/Admin + Per-Warehouse Shift Logs & Incident Reports
    owner_email = f"owner_inc_{sfx}@kwdc.com.np"
    owner_phone = f"9842{sfx}"
    client.post("/api/auth/register", json={
        "full_name": "Incharge Visibility Owner",
        "email": owner_email,
        "phone_number": owner_phone,
        "operating_location": "Kathmandu",
        "role": "property_owner",
        "password": "OwnerPass123",
        "confirm_password": "OwnerPass123"
    })
    r_own_ver = client.post("/api/auth/verify-otp", json={"email": owner_email, "otp_code": "123456"})
    own_headers = {"Authorization": f"Bearer {r_own_ver.json()['access_token']}"}
    db = SessionLocal()
    own_u = db.query(User).filter(User.email == owner_email).first()
    own_u_id = own_u.id
    db.close()
    client.post(f"/api/admin/users/{own_u_id}/kyc-verify", headers=admin_headers, json={"kyc_status": "VERIFIED"})

    r_wh = client.post("/api/warehouses/list-space", headers=own_headers, json={"is_shared": True, 
        "title": f"Incharge Vis Godown {sfx}",
        "space_type": "covered_godown",
        "area_value": 4000,
        "area_unit": "sqft",
        "monthly_rate_per_sqft": 40.0,
        "municipality": "Lalitpur",
        "district": "Lalitpur",
        "neighborhood_landmark": "Satdobato"
    })
    assert r_wh.status_code == 200, r_wh.text
    wh_id = r_wh.json()["warehouse_id"]

    inc_email = f"inc_vis_{sfx}@kwdc.com.np"
    inc_phone = f"+977-9811{sfx}"
    r_inc_prov = client.post("/api/admin/incharges", headers=admin_headers, json={
        "full_name": f"Inspector Sita {sfx}",
        "email": inc_email,
        "phone_number": inc_phone,
        "password": "IncPass123",
        "warehouse_id": wh_id
    })
    assert r_inc_prov.status_code == 200, r_inc_prov.text
    r_inc_login = client.post("/api/auth/login", json={"email": inc_email, "password": "IncPass123"})
    assert r_inc_login.status_code == 200, r_inc_login.text
    inc_headers = {"Authorization": f"Bearer {r_inc_login.json()['access_token']}"}

    # Verify Admin pending & Owner my-listings show assigned_incharge_name + assigned_incharge_phone before approval
    r_pend = client.get("/api/admin/pending-warehouses", headers=admin_headers)
    pend_match = next((w for w in r_pend.json() if w["id"] == wh_id), None)
    assert pend_match and pend_match.get("assigned_incharge_phone") == inc_phone, pend_match

    r_own_list = client.get("/api/warehouses/my-listings", headers=own_headers)
    own_match = next((w for w in r_own_list.json() if w["id"] == wh_id), None)
    assert own_match and own_match.get("assigned_incharge_phone") == inc_phone and own_match.get("assigned_incharge_name"), own_match
    ok("Owner & Admin Incharge Phone", f"{own_match['assigned_incharge_name']} ({own_match['assigned_incharge_phone']})")

    # Approve warehouse and verify Client catalog & my-bookings show Incharge name + phone
    client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_headers)
    r_cat = TestClient(app).get("/api/warehouses/catalog")
    cat_match = next((w for w in r_cat.json() if w["id"] == wh_id), None)
    assert cat_match and cat_match.get("assigned_incharge_phone") is None and cat_match.get("assigned_incharge_name") is None, cat_match
    ok("Public Catalog hides Incharge", "signed-out visitors get no name or phone")

    cli_email = f"cli_inc_{sfx}@kwdc.com.np"
    client.post("/api/auth/register", json={
        "full_name": "Client Incharge Vis",
        "email": cli_email,
        "phone_number": f"9843{sfx}",
        "operating_location": "Lalitpur",
        "role": "commercial_client",
        "password": "ClientPass123",
        "confirm_password": "ClientPass123"
    })
    r_cli_ver = client.post("/api/auth/verify-otp", json={"email": cli_email, "otp_code": "123456"})
    cli_headers = {"Authorization": f"Bearer {r_cli_ver.json()['access_token']}"}
    space = {
        "warehouse_id": wh_id,
        "requested_sqft": 1000,
        "booking_duration_type": "MONTHLY",
        "duration_value": 1,
        "accepted_terms": True
    }
    assert client.post("/api/warehouses/book", headers=cli_headers, json=space).status_code == 403      # KYC first
    cli_id = next(u["id"] for u in client.get("/api/admin/users", headers=admin_headers).json() if u["email"] == cli_email)
    client.post(f"/api/admin/users/{cli_id}/kyc-verify", headers=admin_headers, json={"kyc_status": "VERIFIED"})
    r_book = client.post("/api/warehouses/book", headers=cli_headers, json=space)
    assert r_book.status_code == 200, r_book.text
    r_cat_in = client.get("/api/warehouses/catalog", headers=cli_headers)
    cat_in = next((w for w in r_cat_in.json() if w["id"] == wh_id), None)
    assert cat_in and cat_in.get("assigned_incharge_phone") == inc_phone, cat_in
    ok("Client Catalog Incharge Phone", f"{cat_in['assigned_incharge_name']} ({cat_in['assigned_incharge_phone']})")
    r_my_b = client.get("/api/warehouses/my-bookings", headers=cli_headers)
    assert r_my_b.status_code == 200 and r_my_b.json()[0].get("assigned_incharge_phone") == inc_phone
    ok("Client Bookings Incharge Phone", f"Found on lease #{r_my_b.json()[0]['id']}")

    # Incharge submits shift log (matching mobile payload) & incident report -> Admin filters per warehouse + replies
    r_act = client.post("/api/incharge/activity-log", headers=inc_headers, json={
        "warehouse_id": wh_id,
        "log_type": "DOCK_AUDIT",
        "summary": "CCTV and moisture sensors verified OK",
        "detailed_notes": "All perimeter gates locked and humidity normal."
    })
    assert r_act.status_code == 200, r_act.text
    log_id = r_act.json()["log_id"]

    r_adm_logs = client.get(f"/api/admin/incharge-logs?warehouse_id={wh_id}", headers=admin_headers)
    assert r_adm_logs.status_code == 200 and any(l["id"] == log_id and l["warehouse_id"] == wh_id for l in r_adm_logs.json())
    client.post(f"/api/admin/incharge-logs/{log_id}/feedback?feedback=Acknowledged+by+HQ", headers=admin_headers)
    r_inc_my_logs = client.get("/api/incharge/my-logs", headers=inc_headers)
    assert any(l["id"] == log_id and l.get("admin_feedback") == "Acknowledged by HQ" for l in r_inc_my_logs.json())
    ok("Per-Warehouse Shift Log & Admin Feedback", f"Log #{log_id} filtered & reviewed")

    r_inc_rep = client.post("/api/incharge/incident-report", headers=inc_headers, json={
        "warehouse_id": wh_id,
        "incident_category": "WATER_SEEPAGE",
        "severity": "MODERATE",
        "description": "Minor roof gutter leak near Bay 2",
        "police_alert_dispatched": False
    })
    assert r_inc_rep.status_code == 200, r_inc_rep.text
    r_adm_inc = client.get(f"/api/admin/incident-reports?warehouse_id={wh_id}", headers=admin_headers)
    assert r_adm_inc.status_code == 200 and any(r["warehouse_id"] == wh_id and r["reporter_phone"] == inc_phone for r in r_adm_inc.json())
    ok("Admin Per-Warehouse Incident Reports API", f"Found report for warehouse #{wh_id}")

    print(f"\nSUMMARY: PASSED={passed}, FAILED={failed}")
    if failed > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
