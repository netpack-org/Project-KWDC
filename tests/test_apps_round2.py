"""
Mobile apps round 2 (server side):
- independent driver/rider signs up in the Ops app (email code, then PIN login)
- driver trips never expose the delivery code; completing needs it
- driver earnings + commission for independent drivers
- client books a KTM truck to bring goods IN: freight order + linked inbound gate pass;
  when a driver accepts, the pass shows the truck & driver and the trip lists the pass
- stock insurance: first inbound needs a request, later inbounds only warn when over cover
- delete account (Play Store) and verify-otp no longer signs in verified accounts
"""
import random

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)
PHOTO = "https://example.com/doc.jpg"


def register(role, tag):
    email = f"{tag}@kwdc-r2-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    assert client.post("/api/auth/register", json=body).status_code == 200
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def test_verify_otp_cannot_sign_in_verified_account_and_delete_account():
    rid = random.randint(10000, 99999)
    email, hdr = register("commercial_client", f"del{rid}")
    again = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert again.status_code == 400 and "access_token" not in again.text

    assert client.post("/api/auth/delete-account", headers=hdr, json={"password": "Pass@2026", "confirm": "no"}).status_code == 400
    assert client.post("/api/auth/delete-account", headers=hdr, json={"password": "wrong", "confirm": "DELETE"}).status_code == 401
    ok = client.post("/api/auth/delete-account", headers=hdr, json={"password": "Pass@2026", "confirm": "DELETE"})
    assert ok.status_code == 200, ok.text
    assert client.post("/api/auth/login", json={"email": email, "password": "Pass@2026"}).status_code in (400, 401, 403)


def test_independent_driver_signup_trip_inbound_and_insurance():
    from backend.models import (User, Driver, Warehouse, GatePass, DispatchOrder, KycStatus, SpaceType)
    rid = random.randint(10000, 99999)
    phone = f"97{random.randint(10000000, 99999999)}"
    signup = {
        "full_name": f"Rider {rid}", "phone_number": phone, "email": f"rider{rid}@kwdc-r2-test.com", "pin": "4826",
        "license_number": f"LIC-{rid}", "citizenship_no": f"CIT-{rid}", "license_photo_front_url": PHOTO,
        "id_doc_front_url": PHOTO, "vehicle_category": "MINI_TRUCK", "vehicle_license_plate": f"BA 1 PA {rid}",
        "vehicle_model_name": "Tata Ace", "bluebook_number": f"BB-{rid}", "bluebook_photo_url": PHOTO,
    }
    assert client.post("/api/fleet/independent/signup", json={**signup, "pin": "1234"}).status_code == 400   # weak PIN
    assert client.post("/api/fleet/independent/signup", json={**signup, "bluebook_photo_url": ""}).status_code == 400
    r = client.post("/api/fleet/independent/signup", json=signup)
    assert r.status_code == 200, r.text
    assert client.post("/api/fleet/independent/signup", json=signup).status_code == 400   # same email/phone again

    # Cannot sign in before entering the emailed code
    blocked = client.post("/api/fleet/driver/login", json={"phone_number": phone, "pin": "4826"})
    assert blocked.status_code == 403, blocked.text
    assert client.post("/api/fleet/independent/verify", json={"phone_number": phone, "otp_code": "000000", "pin": "4826"}).status_code == 400
    v = client.post("/api/fleet/independent/verify", json={"phone_number": phone, "otp_code": "123456", "pin": "4826"})
    assert v.status_code == 200, v.text
    drv = v.json()
    assert drv["driver"]["is_independent"] is True and drv["driver"]["driver_mode"] == "INDEPENDENT_OWNER"
    d_hdr = {"Authorization": f"Bearer {drv['access_token']}"}

    # Admin verifies KYC (done directly here) so the rider can see open jobs
    db = _db()
    partner = db.query(User).filter(User.phone_number == phone).first()
    partner.kyc_status = KycStatus.VERIFIED
    driver = db.query(Driver).filter(Driver.phone_number == phone).first()
    driver.kyc_status = KycStatus.VERIFIED
    driver.assigned_vehicle.is_verified = True      # the admin's approval does this too
    owner_email, _ = register("property_owner", f"own{rid}")
    owner = db.query(User).filter(User.email == owner_email).first()
    wh = Warehouse(owner_id=owner.id, title=f"R2 Hub {rid}", space_type=list(SpaceType)[0], total_sqft=5000,
                   available_sqft=5000, monthly_rate_per_sqft=20, municipality="Kathmandu",
                   neighborhood_landmark="Balaju", latitude=27.73, longitude=85.30)
    db.add(wh)
    db.commit()
    wh_id = wh.id
    db.close()

    # Client: first inbound needs insurance; KTM-truck inbound is refused until a request exists
    cli_email, cli_hdr = register("commercial_client", f"cli{rid}")
    truck = {"warehouse_id": wh_id, "pickup_address": "Kalimati Bazaar, Kathmandu", "cargo_description": "Rice sacks",
             "pallet_count": 40, "declared_value_npr": 200000, "required_vehicle_category": "mini_truck",
             "client_offered_fare_npr": 2500}
    r = client.post("/api/warehouses/inbound/ktm-truck", headers=cli_hdr, json=truck)
    assert r.status_code == 409 and "insurance" in r.json()["detail"].lower(), r.text
    ins = client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh_id, "commodity_type": "Rice", "declared_valuation_npr": 100000,
        "covered_quantity": 30, "stock_manifest_summary": "Rice sacks"})
    assert ins.status_code == 200, ins.text
    r = client.post("/api/warehouses/inbound/ktm-truck", headers=cli_hdr, json=truck)
    assert r.status_code == 200, r.text
    booked = r.json()
    # 40 sacks / Rs 2 lakh against cover of 30 / Rs 1 lakh -> caution only
    assert "not cover" in booked["insurance_warning"].lower()
    cs = client.get("/api/insurance/cover-status", headers=cli_hdr, params={"warehouse_id": wh_id}).json()
    assert cs["has_insurance_request"] is True and cs["needs_first_insurance_request"] is False

    # Rider sees the job, accepts it -> gate pass gets truck plate + driver name
    jobs = client.get("/api/fleet/driver/available-jobs", headers=d_hdr)
    assert jobs.status_code == 200, jobs.text
    acc = client.post(f"/api/fleet/driver/jobs/{booked['dispatch_order_id']}/accept", headers=d_hdr)
    assert acc.status_code == 200, acc.text
    db = _db()
    gp = db.query(GatePass).get(booked["gate_pass_id"])
    assert gp.dispatch_order_id == booked["dispatch_order_id"]
    assert gp.vehicle_plate == signup["vehicle_license_plate"] and gp.driver_name == signup["full_name"]
    order = db.query(DispatchOrder).get(booked["dispatch_order_id"])
    order.delivery_otp = "5821"
    db.commit()
    db.close()

    trip = client.get("/api/fleet/driver/active-trip", headers=d_hdr)
    assert trip.status_code == 200, trip.text
    body = trip.text
    assert '"5821"' not in body and ':5821' not in body.replace(' ', ''), "delivery code must never reach the driver"
    t = trip.json()
    t = t.get("trip", t) if isinstance(t, dict) else t
    assert any(p["pass_token"] == booked["pass_token"] for p in t["gate_passes"]), t

    # Completing needs the receiver's code
    client.post(f"/api/fleet/driver/trips/{booked['dispatch_order_id']}/start", headers=d_hdr)
    no_code = client.post(f"/api/fleet/driver/trips/{booked['dispatch_order_id']}/complete", headers=d_hdr, json={})
    assert no_code.status_code == 400, no_code.text
    done = client.post(f"/api/fleet/driver/trips/{booked['dispatch_order_id']}/complete", headers=d_hdr,
                       json={"delivery_otp": "5821", "proof_photo_url": PHOTO, "signature_url": PHOTO})
    assert done.status_code == 200, done.text
    db = _db()
    assert db.query(DispatchOrder).get(booked["dispatch_order_id"]).consignee_signature_url == PHOTO
    db.close()

    earn = client.get("/api/fleet/driver/earnings", headers=d_hdr)
    assert earn.status_code == 200, earn.text
    e = earn.json()
    assert e["is_independent"] is True and e["trips_count"] == 1
    assert e["trips"][0]["fare_npr"] == booked["estimated_fare_npr"] and e["commission_due_npr"] > 0

    settle = client.post("/api/fleet/driver/commission/settle", headers=d_hdr, json={"payment_ref": "ESW-88231"})
    assert settle.status_code == 200, settle.text

    # Client sees the QR of open gate passes (to share with their own driver)
    mine = client.get("/api/incharge/my-gate-passes", headers=cli_hdr).json()
    assert all("qr_image" in g for g in mine)

    # Independent rider closes the account: wrong PIN first
    assert client.post("/api/fleet/independent/delete-account", headers=d_hdr, json={"pin": "0000", "confirm": "DELETE"}).status_code == 401


def test_machine_edit_operator_photos_and_claim():
    from backend.models import User, HeavyEquipment, EquipmentJob, EquipmentOperator, UserRole
    from backend.auth_utils import get_password_hash
    rid = random.randint(10000, 99999)
    own_email, own_hdr = register("property_owner", f"eqo{rid}")
    cli_email, _ = register("commercial_client", f"eqc{rid}")
    db = _db()
    owner = db.query(User).filter(User.email == own_email).first()
    owner.role = UserRole.EQUIPMENT_OWNER
    owner.equipment_operator_type = "INDEPENDENT_OPERATOR"
    client_id = db.query(User).filter(User.email == cli_email).first().id
    eq = HeavyEquipment(owner_id=owner.id, equipment_type="Forklift", model_name="Toyota 3T", capacity_ton=3,
                        daily_rate_npr=8000, monthly_rate_npr=150000, is_approved=True, is_available=True)
    db.add(eq)
    db.flush()
    op_phone = f"96{random.randint(10000000, 99999999)}"
    op = EquipmentOperator(owner_id=owner.id, assigned_equipment_id=eq.id, full_name="Op Ram", phone_number=op_phone,
                           certification_no="C-1", login_pin="5827")
    db.add(op)
    job = EquipmentJob(equipment_id=eq.id, client_id=client_id, duration_type="DAILY", duration_units=1,
                       base_cost_npr=8000, platform_fee_npr=800, vat_13_percent=1040, total_cost_npr=9040,
                       status="CONFIRMED", site_address="Balaju site")
    db.add(job)
    db.commit()
    eq_id, job_id = eq.id, job.id
    db.close()

    # E2: owner edits rates and marks the machine unavailable
    r = client.put(f"/api/equipment/{eq_id}/owner-edit", headers=own_hdr, json={"daily_rate_npr": 9000, "is_available": False})
    assert r.status_code == 200 and r.json()["is_available"] is False, r.text
    assert client.put(f"/api/equipment/{eq_id}/owner-edit", headers=own_hdr, json={"daily_rate_npr": -5}).status_code == 400
    _, other_hdr = register("commercial_client", f"eqx{rid}")
    assert client.put(f"/api/equipment/{eq_id}/owner-edit", headers=other_hdr, json={"daily_rate_npr": 1}).status_code == 403

    # M2: independent operator takes the open job; M1: adds a site photo
    login = client.post("/api/equipment/operator/login", json={"phone_number": op_phone, "pin": "5827"})
    assert login.status_code == 200, login.text
    op_hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}
    claim = client.post(f"/api/equipment/operator/jobs/{job_id}/claim", headers=op_hdr)
    assert claim.status_code == 200, claim.text
    assert client.post(f"/api/equipment/operator/jobs/{job_id}/claim", headers=op_hdr).status_code == 409
    ph = client.post(f"/api/equipment/operator/jobs/{job_id}/photo", headers=op_hdr, json={"photo_url": PHOTO, "note": "before"})
    assert ph.status_code == 200 and len(ph.json()["site_photos"]) == 1, ph.text
    bad = client.post(f"/api/equipment/operator/jobs/{job_id}/photo", headers=op_hdr, json={"photo_url": "javascript:alert(1)"})
    assert bad.status_code == 400
    active = client.get("/api/equipment/operator/active-job", headers=op_hdr).json()
    assert active["assigned_jobs"][0]["site_photos"][0]["url"] == PHOTO
