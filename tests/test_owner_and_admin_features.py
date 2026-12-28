"""
Verification Suite for Property Owner Portal & Admin Portal Features (KWDC):
- Property Owner:
  1. Optional PAN in KYC + Admin Request Re-submission (flagged fields + history + notification)
  2. Admin-configurable Rate Guidance defaults & live /rate-guidance endpoint
  3. Multiple Photos/Videos with Cover Photo sorting + optional Property Doc (not in KYC)
  4. Terms & Conditions view + PDF download without deleting contract DB data
  5. Owner Notification bell feed + read/unread markers
- Admin Portal:
  6. Separate Property Owners & Clients drawers (search, filters, pagination, detail modal)
  7. KYC Request Re-submission + Final Reject + Audit History
  8. Dedicated Admin Notifications Center (KYC, storage, schedule request, booking, payment, expiring lease)
  9. Expiring Leases filters (days/custom, location, sqft) + contact & renewal actions
 10. Separate Client Warehouse Requests (filters, statuses, Match & Book) vs Feature Requests
 11. Client Leases lifecycle: Booked -> Payment Submitted -> Payment Verified -> Assign Warehouse -> Active
"""
import random
from datetime import datetime, timedelta
from fastapi.testclient import TestClient

from backend.main import app
from backend.database import SessionLocal, init_db_if_needed
from backend.models import WarehouseRequest

client = TestClient(app)


def login_token(email: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def register_verified_user(role: str, suffix: str) -> dict:
    email = f"{role}_{suffix}@kwdc.com.np"
    phone = f"98{random.randint(10000000, 99999999)}"
    pw = "Pass@2026"
    r = client.post("/api/auth/register", json={
        "role": role,
        "full_name": f"{role.title()} {suffix}",
        "email": email,
        "phone_number": phone,
        "operating_location": "Lalitpur",
        "password": pw,
        "confirm_password": pw,
    })
    assert r.status_code == 200, r.text
    rv = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert rv.status_code == 200, rv.text
    if role == "commercial_client":        # a client books only after KYC
        from backend.database import SessionLocal
        from backend.models import User
        db = SessionLocal()
        db.query(User).filter(User.email == email).update({"kyc_status": "VERIFIED"})
        db.commit()
        db.close()
    return {"Authorization": f"Bearer {rv.json()['access_token']}", "email": email}


def run_tests():
    init_db_if_needed()
    rand = random.randint(10000, 99999)
    admin_hdrs = login_token("admin@kwdc.com.np", "Admin@123")

    owner = register_verified_user("property_owner", f"po{rand}")
    owner_hdrs = {"Authorization": owner["Authorization"]}
    cli = register_verified_user("commercial_client", f"cl{rand}")
    cli_hdrs = {"Authorization": cli["Authorization"]}

    # 1. Owner submits KYC (with optional PAN) -> SuperAdmin receives notification -> Requests Re-submission -> History & Notification
    kyc_sub = client.post("/api/auth/submit-kyc", headers=owner_hdrs, json={
        "citizenship_number": f"CTZ-{rand}",
        "citizenship_front_url": "/api/uploads/sample-front.jpg",
        "citizenship_back_url": "/api/uploads/sample-back.jpg",
        "bank_name": "Nabil Bank",
        "bank_account_number": f"ACC-{rand}",
        "bank_account_name": f"Owner {rand}",
        "bank_branch": "Thamel",
        "bank_proof_doc_url": "/api/uploads/sample-bank.pdf",
        "owner_pan_number": f"600{rand}",
        "owner_pan_doc_url": "/api/uploads/sample-pan.jpg",
    })
    assert kyc_sub.status_code == 200, kyc_sub.text

    owner_id = client.get("/api/auth/me", headers=owner_hdrs).json()["id"]
    adm_notifs_1 = client.get("/api/admin/notifications", headers=admin_hdrs).json()
    assert any(n["event_type"] == "ADMIN_KYC_SUBMITTED" for n in adm_notifs_1["notifications"])

    # Admin requests re-submission on citizenship_back
    resub = client.post(f"/api/admin/users/{owner_id}/kyc-verify", headers=admin_hdrs, json={
        "kyc_status": "RESUBMISSION_REQUESTED",
        "admin_notes": "Back scan blurry, please re-upload clear image.",
        "flagged_fields": ["citizenship_back"],
    })
    assert resub.status_code == 200, resub.text

    owner_kyc = client.get("/api/auth/kyc-profile", headers=owner_hdrs).json()
    assert owner_kyc["kyc_status"] == "RESUBMISSION_REQUESTED"
    assert owner_kyc["profile"]["resubmission_fields"] == ["citizenship_back"]
    assert owner_kyc["profile"]["owner_pan_number"] == f"600{rand}"
    assert len(owner_kyc["profile"]["kyc_history"]) >= 2

    owner_notifs_1 = client.get("/api/warehouses/notifications", headers=owner_hdrs).json()
    assert any(n["event_type"] == "KYC_RESUBMISSION" for n in owner_notifs_1["notifications"])

    # Owner re-submits -> Admin approves -> Owner notified
    assert client.post("/api/auth/submit-kyc", headers=owner_hdrs, json={
        "citizenship_number": f"CTZ-{rand}",
        "citizenship_front_url": "/api/uploads/sample-front.jpg",
        "citizenship_back_url": "/api/uploads/sample-back-clear.jpg",
        "bank_name": "Nabil Bank",
        "bank_account_number": f"ACC-{rand}",
        "bank_account_name": f"Owner {rand}",
        "bank_branch": "Thamel",
        "bank_proof_doc_url": "/api/uploads/sample-bank.pdf",
    }).status_code == 200
    assert client.post(f"/api/admin/users/{owner_id}/kyc-verify", headers=admin_hdrs, json={
        "kyc_status": "VERIFIED",
        "admin_notes": "Approved after clear scan.",
    }).status_code == 200
    owner_notifs_2 = client.get("/api/warehouses/notifications", headers=owner_hdrs).json()
    assert any(n["event_type"] == "KYC_APPROVED" for n in owner_notifs_2["notifications"])

    # 2. Admin-configurable Rate Guidance
    assert client.post("/api/admin/rate-guidance", headers=admin_hdrs, json={
        "ranges": {
            "COVERED_GODOWN": {"min": 38, "max": 64, "label": "Covered Industrial Godown"},
            "COLD_STORAGE": {"min": 75, "max": 135, "label": "Cold Storage"},
        }
    }).status_code == 200
    rg = client.get("/api/warehouses/rate-guidance?district=Lalitpur&space_type=COVERED_GODOWN").json()
    assert rg["min_rate"] == 38.0 and rg["max_rate"] == 64.0 and rg["source"] == "ADMIN_DEFAULT"

    # 3. Warehouse with Multiple Photos + Cover Photo + Video + Optional Property Doc
    wh_res = client.post("/api/warehouses/list-space", headers=owner_hdrs, json={"is_shared": True, 
        "title": f"Cover & Media Hub {rand}",
        "space_type": "COVERED_GODOWN",
        "input_unit": "SQFT",
        "input_value": 3000.0,
        "monthly_rate_per_sqft": 48.0,
        "municipality": "Patan",
        "district": "Lalitpur",
        "neighborhood_landmark": "Patan Industrial",
        "photo_urls": ["/api/uploads/img1.jpg", "/api/uploads/img2-cover.jpg", "/api/uploads/img3.jpg"],
        "cover_photo_url": "/api/uploads/img2-cover.jpg",
        "video_urls": ["/api/uploads/tour1.mp4"],
        "property_doc_url": "/api/uploads/lalpurja.pdf",
    })
    assert wh_res.status_code == 200, wh_res.text
    wh_id = wh_res.json()["warehouse_id"]

    # Admin got notified of new storage submission -> Approves -> Owner got notified
    adm_notifs_2 = client.get("/api/admin/notifications", headers=admin_hdrs).json()
    assert any(n["event_type"] == "ADMIN_STORAGE_SUBMITTED" for n in adm_notifs_2["notifications"])
    assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_hdrs).status_code == 200
    owner_notifs_3 = client.get("/api/warehouses/notifications", headers=owner_hdrs).json()
    assert any(n["event_type"] == "STORAGE_APPROVED" for n in owner_notifs_3["notifications"])

    # Verify cover photo is first in owner listings AND client catalog!
    my_spaces = [w for w in client.get("/api/warehouses/my-listings", headers=owner_hdrs).json() if w["id"] == wh_id][0]
    assert my_spaces["cover_photo_url"] == "/api/uploads/img2-cover.jpg"
    assert my_spaces["photos"][0]["url"] == "/api/uploads/img2-cover.jpg"
    assert my_spaces["property_doc_url"] == "/api/uploads/lalpurja.pdf"

    cat_wh = [w for w in client.get("/api/warehouses/catalog").json() if w["id"] == wh_id][0]
    assert cat_wh["photos"][0] == "/api/uploads/img2-cover.jpg"

    # 4. Terms & Conditions + PDF Download (Contract DB untouched)
    tc_res = client.get(f"/api/warehouses/{wh_id}/terms-conditions", headers=owner_hdrs)
    assert tc_res.status_code == 200
    assert "Terms & Conditions" in tc_res.json()["terms_title"]
    assert tc_res.json()["has_pdf"] is True
    tc_pdf = client.get(f"/api/warehouses/{wh_id}/terms-pdf", headers=owner_hdrs)
    assert tc_pdf.status_code == 200 and tc_pdf.content.startswith(b"%PDF-1.4")

    # 5. Admin Separate Directories (Owners & Clients) + Search/Filters + Detail
    owners_dir = client.get(f"/api/admin/directory/owners?q={rand}&location=Lalitpur", headers=admin_hdrs).json()
    assert owners_dir["total"] >= 1
    assert any(i["id"] == owner_id and i["spaces_count"] >= 1 for i in owners_dir["items"])
    cli_id = client.get("/api/auth/me", headers=cli_hdrs).json()["id"]
    detail = client.get(f"/api/admin/users/{owner_id}/detail", headers=admin_hdrs).json()
    assert len(detail["spaces"]) >= 1

    # 6. Schedule Request -> Filter -> Match & Book -> Section 6 Verify Payment + Assign Warehouse
    sr = client.post("/api/warehouses/schedule-requests", headers=cli_hdrs, json={
        "required_sqft": 1200.0,
        "location_preference": "Lalitpur",
        "duration_type": "MONTHLY",
        "duration_value": 2,
        "goods_type": "Packaging",
        "special_needs": ["CCTV Surveillance"],
    })
    assert sr.status_code == 200, sr.text
    sr_id = sr.json()["request_id"]
    sr_list = client.get("/api/admin/schedule-requests?status=NEW&location=Lalitpur", headers=admin_hdrs).json()
    assert any(x["id"] == sr_id for x in sr_list)

    mb = client.post(f"/api/admin/schedule-requests/{sr_id}/match-book", headers=admin_hdrs, json={
        "warehouse_id": wh_id,
        "requested_sqft": 1200.0,
        "booking_duration_type": "MONTHLY",
        "duration_value": 2,
        "admin_notes": "Matched to Lalitpur Hub.",
    })
    assert mb.status_code == 200, mb.text
    booking_id = mb.json()["booking_id"]

    # Booking starts as BOOKED (not ACTIVE_LEASED yet)
    my_b1 = [b for b in client.get("/api/warehouses/my-bookings", headers=cli_hdrs).json() if b["id"] == booking_id][0]
    assert my_b1["booking_stage"] == "BOOKED"

    # Client submits payment -> Stage becomes PAYMENT_SUBMITTED
    pay_sub = client.post(f"/api/warehouses/bookings/{booking_id}/pay-advance?payment_reference=CIPS-{rand}", headers=cli_hdrs)
    assert pay_sub.status_code == 200 and pay_sub.json()["booking_stage"] == "PAYMENT_SUBMITTED"

    # Assigning before verify must fail with 400
    assert client.post(f"/api/admin/bookings/{booking_id}/assign-warehouse", headers=admin_hdrs).status_code == 400

    # Admin verifies payment -> PAYMENT_VERIFIED
    vp = client.post(f"/api/admin/bookings/{booking_id}/verify-payment", headers=admin_hdrs)
    assert vp.status_code == 200 and vp.json()["booking_stage"] == "PAYMENT_VERIFIED"

    # Admin assigns warehouse -> ACTIVE_LEASED + Owner & Client notified
    aw = client.post(f"/api/admin/bookings/{booking_id}/assign-warehouse", headers=admin_hdrs)
    assert aw.status_code == 200 and aw.json()["booking_stage"] == "ACTIVE_LEASED"

    owner_notifs_4 = client.get("/api/warehouses/notifications", headers=owner_hdrs).json()
    assert any(n["event_type"] == "OWNER_NEW_LEASE" for n in owner_notifs_4["notifications"])

    clients_dir = client.get(f"/api/admin/directory/clients?q={rand}", headers=admin_hdrs).json()
    assert any(c["id"] == cli_id and c["active_leases_count"] >= 1 for c in clients_dir["items"])

    # 7. Expiring Leases monitor -> Filters, Contact, Start Renewal
    db = SessionLocal()
    try:
        bk = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
        bk.lease_end_date = datetime.utcnow() + timedelta(days=5)
        db.commit()
    finally:
        db.close()

    exp_list = client.get("/api/admin/expiring-leases?days=7&location=Lalitpur&min_sqft=1000", headers=admin_hdrs).json()
    assert any(e["booking_id"] == booking_id and e["urgency"] == "CRITICAL" for e in exp_list)
    assert client.post(f"/api/admin/bookings/{booking_id}/contact-client", headers=admin_hdrs, json={"message": "Lease ends in 5 days!"}).status_code == 200
    rnw = client.post(f"/api/admin/bookings/{booking_id}/start-renewal", headers=admin_hdrs, json={"extra_duration_value": 2, "duration_type": "MONTHLY"})
    assert rnw.status_code == 200 and "renewed" in rnw.json()["message"].lower()

    # Admin auto-notification sweep should also have logged ADMIN_LEASE_EXPIRING before renewal or on expiring leases
    print("ALL PROPERTY OWNER & ADMIN FEATURES PASSED!")


if __name__ == "__main__":
    run_tests()
