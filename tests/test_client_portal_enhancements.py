"""
End-to-End Verification Suite for KTM-WDC Client Portal Fixes & Features:
1. VAT-inclusive pricing (0% storage margin), 1-month refundable security deposit, and mandatory Terms acceptance
2. 2-Hour SLA Hold locking ('Booking in Progress' for other clients, 'Booked by You' for owner, auto-expiry sweep, Option A dual activation, partial vs full catalog hiding)
3. Notifications center (unread count, SLA/booking/schedule/feature/gatepass events, mark read)
4. Schedule Warehouse Request flow (Client submit -> Admin queue & process -> Notification)
5. Request Additional Feature on assigned lease (post-assignment guard + separate billing status -> Notification)
6. Inventory 'Whole Space' allocation + pre-gate-pass Edit/Delete + Multi-Vehicle Gate Pass linking, One Active Lock, Unlock on Reject, No Double-Count on Complete
"""
import random
from datetime import datetime, timedelta
from fastapi.testclient import TestClient

from backend.main import app
from backend.database import SessionLocal, init_db_if_needed
from backend.models import WarehouseRequest, Warehouse, ClientNotification, User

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
        "operating_location": "Kathmandu Valley",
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

    owner = register_verified_user("property_owner", str(rand))
    owner_hdrs = {"Authorization": owner["Authorization"]}
    cli1 = register_verified_user("commercial_client", f"a{rand}")
    cli1_hdrs = {"Authorization": cli1["Authorization"]}
    cli2 = register_verified_user("commercial_client", f"b{rand}")
    cli2_hdrs = {"Authorization": cli2["Authorization"]}

    # Provision Warehouse Incharge via Admin
    inc_email = f"incharge_{rand}@kwdc.com.np"
    inc_pw = "Incharge@2026"
    assert client.post("/api/admin/incharges", headers=admin_hdrs, json={
        "full_name": f"Inspector {rand}",
        "email": inc_email,
        "phone_number": f"+977-9801{rand}",
        "password": inc_pw,
    }).status_code == 200
    inc_hdrs = login_token(inc_email, inc_pw)

    # Verify owner KYC and list warehouse (2000 sq ft @ Rs. 50 client VAT-inclusive rate)
    assert client.post("/api/auth/submit-kyc", headers=owner_hdrs, json={
        "citizenship_number": f"CTZ-{rand}",
        "bank_name": "Nabil Bank",
        "bank_account_number": f"ACC-{rand}",
        "bank_account_name": "Owner",
    }).status_code == 200
    owner_id = client.get("/api/auth/me", headers=owner_hdrs).json()["id"]
    assert client.post(f"/api/admin/users/{owner_id}/kyc-verify", headers=admin_hdrs, json={"kyc_status": "VERIFIED"}).status_code == 200

    wh_res = client.post("/api/warehouses/list-space", headers=owner_hdrs, json={"is_shared": True, 
        "title": f"SLA & Ops Hub {rand}",
        "space_type": "COVERED_GODOWN",
        "input_unit": "SQFT",
        "input_value": 2000.0,
        "monthly_rate_per_sqft": 45.0,
        "municipality": "Balaju",
        "district": "Kathmandu",
        "neighborhood_landmark": "Balaju Gate",
        "has_cctv": True,
        "has_forklift_ramp": True,
        "amenities": ["24/7 Security", "Office Space", "Security Guard"],
    })
    assert wh_res.status_code == 200, wh_res.text
    wh_id = wh_res.json()["warehouse_id"]
    assert client.post(f"/api/admin/warehouses/{wh_id}/set-tariff", headers=admin_hdrs, json={"client_rate_per_sqft": 50.0}).status_code == 200
    assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_hdrs).status_code == 200

    # 1. Terms Enforcement & VAT-Inclusive Zero-Margin Pricing + Deposit
    bad_book = client.post("/api/warehouses/book", headers=cli1_hdrs, json={
        "warehouse_id": wh_id,
        "requested_sqft": 1000.0,
        "booking_duration_type": "MONTHLY",
        "duration_value": 3,
        "accepted_terms": False,
    })
    assert bad_book.status_code == 400

    b_partial = client.post("/api/warehouses/book", headers=cli1_hdrs, json={
        "warehouse_id": wh_id,
        "requested_sqft": 1000.0,
        "booking_duration_type": "MONTHLY",
        "duration_value": 3,
        "accepted_terms": True,
    })
    assert b_partial.status_code == 200, b_partial.text
    bd = b_partial.json()
    assert bd["kwdc_margin_npr"] == 0.0
    assert bd["gross_monthly_total_npr"] == 50000.0
    assert bd["security_deposit_npr"] == 50000.0
    assert bd["initial_payable_npr"] == 100000.0
    assert bd["monthly_base_rent_npr"] == round(50000.0 / 1.13, 2)

    # 2. Catalog SLA Hold Isolation: Client 1 sees 'Booked by You'; Client 2 sees 'Booking in Progress' and cannot book
    cat_c1 = [w for w in client.get("/api/warehouses/catalog", headers=cli1_hdrs).json() if w["id"] == wh_id][0]
    cat_c2 = [w for w in client.get("/api/warehouses/catalog", headers=cli2_hdrs).json() if w["id"] == wh_id][0]
    assert cat_c1["sla_hold_by_me"] is True
    assert cat_c2["sla_hold_active"] is True and cat_c2["sla_hold_by_me"] is False
    assert cat_c2["sla_hold_status_label"] == "Booking in Progress"
    conflict = client.post("/api/warehouses/book", headers=cli2_hdrs, json={
        "warehouse_id": wh_id, "requested_sqft": 500.0, "booking_duration_type": "MONTHLY", "duration_value": 1, "accepted_terms": True
    })
    assert conflict.status_code == 409

    # Verify Feature Request is BLOCKED before assignment
    feat_blocked = client.post("/api/warehouses/feature-requests", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": bd["booking_id"], "requested_features": ["Security Guard"]
    })
    assert feat_blocked.status_code == 400

    # Simulate 2-Hour SLA Expiry -> Hold releases cleanly back to catalog & sends SLA_EXPIRED notification
    db = SessionLocal()
    try:
        bk_row = db.query(WarehouseRequest).filter(WarehouseRequest.id == bd["booking_id"]).first()
        bk_row.sla_expires_at = datetime.utcnow() - timedelta(minutes=5)
        db.commit()
    finally:
        db.close()

    cat_after_exp = [w for w in client.get("/api/warehouses/catalog", headers=cli2_hdrs).json() if w["id"] == wh_id][0]
    assert cat_after_exp["sla_hold_active"] is False
    notifs = client.get("/api/warehouses/notifications", headers=cli1_hdrs).json()
    assert any(n["event_type"] == "SLA_EXPIRED" for n in notifs["notifications"])

    # Re-book partial 1000 sqft -> Test Booked -> Payment Submitted -> Payment Verified -> Assign Warehouse
    b2 = client.post("/api/warehouses/book", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "requested_sqft": 1000.0, "booking_duration_type": "MONTHLY", "duration_value": 2, "accepted_terms": True
    }).json()
    b2_id = b2["booking_id"]
    p1 = client.post(f"/api/warehouses/bookings/{b2_id}/pay-advance", headers=cli1_hdrs)
    assert p1.status_code == 200 and p1.json()["advance_payment_status"] == "SUBMITTED"
    v1 = client.post(f"/api/admin/bookings/{b2_id}/verify-payment", headers=admin_hdrs)
    assert v1.status_code == 200 and v1.json()["advance_payment_status"] == "VERIFIED"
    a1 = client.post(f"/api/admin/bookings/{b2_id}/assign-warehouse", headers=admin_hdrs)
    assert a1.status_code == 200 and a1.json()["status"] == "ACTIVE_LEASED"

    # Partial lease confirmed -> Catalog re-enabled for Client 2 with 1,000 sq ft remaining!
    cat_rem = [w for w in client.get("/api/warehouses/catalog", headers=cli2_hdrs).json() if w["id"] == wh_id][0]
    assert cat_rem["sla_hold_active"] is False and cat_rem["available_sqft"] == 1000.0

    # Client 2 books remaining 1,000 sq ft -> Verify Payment + Assign Warehouse -> Full allocation hides warehouse from catalog!
    b3_id = client.post("/api/warehouses/book", headers=cli2_hdrs, json={
        "warehouse_id": wh_id, "requested_sqft": 1000.0, "booking_duration_type": "DAILY", "duration_value": 3, "accepted_terms": True
    }).json()["booking_id"]
    client.post(f"/api/warehouses/bookings/{b3_id}/pay-advance", headers=cli2_hdrs)
    client.post(f"/api/admin/bookings/{b3_id}/verify-payment", headers=admin_hdrs)
    client.post(f"/api/admin/bookings/{b3_id}/assign-warehouse", headers=admin_hdrs)
    cat_full = [w for w in client.get("/api/warehouses/catalog").json() if w["id"] == wh_id]
    assert len(cat_full) == 0

    # 3. Additional Feature Request on Assigned Lease -> Admin Bill Separately + SuperAdmin Priority Notification
    fr_res = client.post("/api/warehouses/feature-requests", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": b2_id, "requested_features": ["Racking System", "Canteen"], "notes": "2 racks + staff canteen"
    })
    assert fr_res.status_code == 200, fr_res.text
    fr_id = fr_res.json()["request_id"]
    adm_notifs_before = client.get("/api/admin/notifications", headers=admin_hdrs).json()
    assert adm_notifs_before["pending_feature_count"] >= 1
    assert any(n["event_type"] == "ADMIN_FEATURE_REQUEST" and not n["is_read"] for n in adm_notifs_before["notifications"])
    assert client.post(f"/api/admin/feature-requests/{fr_id}/process", headers=admin_hdrs, json={
        "status": "BILLED_SEPARATELY", "estimated_addon_charge_npr": 15000.0, "admin_notes": "Billed separately on accounts invoice."
    }).status_code == 200

    # 4. Schedule Warehouse Request -> Admin Approve + SuperAdmin Priority Notification
    sr_res = client.post("/api/warehouses/schedule-requests", headers=cli1_hdrs, json={
        "required_sqft": 4000.0, "location_preference": "Chobhar Dry Port", "duration_type": "MONTHLY", "duration_value": 6,
        "goods_type": "FMCG", "special_needs": ["CCTV Surveillance", "Loading Dock"]
    })
    assert sr_res.status_code == 200, sr_res.text
    sr_id = sr_res.json()["request_id"]
    adm_notifs_after = client.get("/api/admin/notifications", headers=admin_hdrs).json()
    assert adm_notifs_after["pending_schedule_count"] >= 1
    assert adm_notifs_after["total_pending_client_requests"] >= 1
    assert any(n["event_type"] == "ADMIN_SCHEDULE_REQUEST" and not n["is_read"] for n in adm_notifs_after["notifications"])
    assert client.post("/api/admin/notifications/read-all", headers=admin_hdrs).status_code == 200
    assert client.get("/api/admin/notifications", headers=admin_hdrs).json()["unread_count"] == 0
    assert client.post(f"/api/admin/schedule-requests/{sr_id}/process", headers=admin_hdrs, json={
        "status": "APPROVED", "admin_notes": "Chobhar Unit #2 reserved."
    }).status_code == 200

    # 5. Inventory Whole Space + Edit/Delete before GatePass Lock + Multi-Vehicle Gate Pass + Reject Unlock + Complete Adjust
    s1 = client.post("/api/warehouses/my-inventory", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": b2_id, "item_name": "Edible Oil Tins", "unit_type": "CARTOON", "quantity": 50, "allocation_scope": "WHOLE_SPACE"
    })
    assert s1.status_code == 200 and s1.json()["allocation_scope"] == "WHOLE_SPACE"
    s1_id = s1.json()["stock_item_id"]

    # Editable before gate pass
    assert client.put(f"/api/warehouses/my-inventory/{s1_id}", headers=cli1_hdrs, json={"quantity": 60}).status_code == 200
    s_temp_id = client.post("/api/warehouses/my-inventory", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": b2_id, "item_name": "Temp Item", "unit_type": "PALLET", "quantity": 5
    }).json()["stock_item_id"]
    assert client.delete(f"/api/warehouses/my-inventory/{s_temp_id}", headers=cli1_hdrs).status_code == 200

    # First inbound needs an insurance request (submitted is enough); cover-status says so
    cs = client.get("/api/insurance/cover-status", headers=cli1_hdrs, params={"warehouse_id": wh_id})
    assert cs.status_code == 200 and cs.json()["needs_first_insurance_request"] is True, cs.text
    blocked = client.post("/api/warehouses/gate-passes/multi-vehicle", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "movement_type": "INWARD", "invoice_urls": ["https://example.com/bill.jpg"],
        "vehicles": [{"vehicle_plate": "BA 2 KHA 1111", "driver_name": "Driver A", "pallet_count": 1}]})
    assert blocked.status_code == 409, blocked.text
    ins = client.post("/api/insurance/request", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "commodity_type": "Electronics", "declared_valuation_npr": 1000000,
        "covered_quantity": 1000, "stock_manifest_summary": "Cartons"})
    assert ins.status_code == 200, ins.text

    # Multi-vehicle Inward Gate Pass linking s1_id -> locks s1_id
    mv = client.post("/api/warehouses/gate-passes/multi-vehicle", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": b2_id, "movement_type": "INWARD", "invoice_urls": ["https://example.com/bill.jpg"],
        "vehicles": [
            {"vehicle_plate": "BA 2 KHA 1111", "driver_name": "Driver A", "pallet_count": 30, "linked_stock_entries": [{"stock_item_id": s1_id, "quantity": 60}]},
            {"vehicle_plate": "BA 2 KHA 2222", "driver_name": "Driver B", "pallet_count": 30},
        ]
    })
    assert mv.status_code == 200, mv.text
    assert mv.json()["insurance_warning"] is None, mv.text
    gp1_id = mv.json()["passes"][0]["gate_pass_id"]

    # Locked while PENDING -> PUT/DELETE blocked (409), 2nd active pass blocked (409)
    assert client.put(f"/api/warehouses/my-inventory/{s1_id}", headers=cli1_hdrs, json={"quantity": 70}).status_code == 409
    # (Delete is allowed until the truck arrives since the 2026-12-12 stock rules; covered in tests/test_stock_rework.py.)
    dup_gp = client.post("/api/incharge/gate-pass", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "movement_type": "INWARD", "vehicle_plate": "BA 2 KHA 3333", "driver_name": "Driver C",
        "linked_stock_entries": [{"stock_item_id": s1_id, "quantity": 60}]
    })
    assert dup_gp.status_code == 409

    # Reject gp1_id -> unlocks s1_id
    assert client.post(f"/api/incharge/gate-passes/{gp1_id}/process", headers=inc_hdrs, json={"status": "REJECTED", "remarks": "Rescheduled"}).status_code == 200
    assert client.put(f"/api/warehouses/my-inventory/{s1_id}", headers=cli1_hdrs, json={"quantity": 55}).status_code == 200

    # Create unlinked pass -> leaves s1_id editable; then Incharge links & completes with verified count 52 (no double-counting!)
    unlinked_gp = client.post("/api/incharge/gate-pass", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "movement_type": "INWARD", "vehicle_plate": "BA 2 KHA 4444", "driver_name": "Driver D", "pallet_count": 52
    })
    assert unlinked_gp.status_code == 200
    gp_unlinked_id = unlinked_gp.json()["gate_pass_id"]
    assert client.put(f"/api/warehouses/my-inventory/{s1_id}", headers=cli1_hdrs, json={"quantity": 56}).status_code == 200

    comp = client.post(f"/api/incharge/gate-passes/{gp_unlinked_id}/process", headers=inc_hdrs, json={
        "status": "COMPLETED", "verified_links": [{"stock_item_id": s1_id, "quantity": 52}]
    })
    assert comp.status_code == 200, comp.text

    inv_after = client.get("/api/warehouses/my-inventory", headers=cli1_hdrs).json()
    s1_row = [i for i in inv_after["items"] if i["id"] == s1_id][0]
    assert s1_row["available_quantity"] == 52, f"Expected 52 without double-count, got {s1_row['available_quantity']}"
    assert s1_row["is_locked"] is True
    assert client.put(f"/api/warehouses/my-inventory/{s1_id}", headers=cli1_hdrs, json={"quantity": 99}).status_code == 409

    # 6. Per-Unit Box/Pallet QR Stickers + Pagination + Scan Inspection + Incharge Unit Verify + Hybrid >200 Master Batch
    lbl_p1 = client.get(f"/api/warehouses/my-inventory/{s1_id}/qr-labels?page=1&per_page=24", headers=cli1_hdrs)
    assert lbl_p1.status_code == 200, lbl_p1.text
    lbl_d = lbl_p1.json()
    assert lbl_d["batch"]["sticker_mode"] == "PER_UNIT"
    assert lbl_d["pagination"]["total_stickers"] == 56
    assert lbl_d["pagination"]["total_pages"] == 3
    assert len(lbl_d["stickers"]) == 24
    first_sticker = lbl_d["stickers"][0]
    assert first_sticker["qr_data_uri"].startswith("data:image/png;base64,")
    assert "01 / 56" in first_sticker["label_badge"]

    # Both Client and Incharge can fetch labels; inspect URL/hash + HTML scan page works; Incharge can verify unit
    assert client.get(f"/api/warehouses/my-inventory/{s1_id}/qr-labels?page=3&per_page=24", headers=inc_hdrs).status_code == 200
    insp = client.get(f"/api/warehouses/qr/inspect?code={first_sticker['scan_url']}", headers=inc_hdrs)
    assert insp.status_code == 200, insp.text
    assert insp.json()["qr_hash"] == first_sticker["qr_hash"]
    assert insp.json()["can_incharge_verify"] is True
    assert client.get(f"/scan/stock/{first_sticker['qr_hash']}").status_code == 200

    uv = client.post(f"/api/incharge/units/{first_sticker['qr_hash']}/verify", headers=inc_hdrs, json={
        "status": "VERIFIED_IN_STORAGE", "bay_rack_location": "Zone B / Bay-03"
    })
    assert uv.status_code == 200 and uv.json()["unit_status"] == "VERIFIED_IN_STORAGE"

    bulk_s = client.post("/api/warehouses/my-inventory", headers=cli1_hdrs, json={
        "warehouse_id": wh_id, "booking_id": b2_id, "item_name": "Bulk Carton Batch", "unit_type": "PALLET", "quantity": 300, "allocation_scope": "WHOLE_SPACE"
    })
    assert bulk_s.status_code == 200, bulk_s.text
    bulk_id = bulk_s.json()["stock_item_id"]
    bulk_lbl = client.get(f"/api/warehouses/my-inventory/{bulk_id}/qr-labels", headers=cli1_hdrs).json()
    # Big batches also get one QR per box now (no shared master QR); pallets are grouped on the sticker PDF
    assert bulk_lbl["batch"]["sticker_mode"] == "PER_UNIT"
    assert bulk_lbl["pagination"]["total_stickers"] == 300

    # Notifications check & Mark All Read
    n_final = client.get("/api/warehouses/notifications", headers=cli1_hdrs).json()
    assert n_final["unread_count"] > 0
    assert client.post("/api/warehouses/notifications/read-all", headers=cli1_hdrs).status_code == 200
    n_read = client.get("/api/warehouses/notifications", headers=cli1_hdrs).json()
    assert n_read["unread_count"] == 0

    print("[PASS] All Client Portal enhancements (VAT-inclusive, Deposit, 2h SLA, Notifications, Schedule/Feature Requests, Whole Space & Multi-Vehicle Gate Pass Locking) verified!")


if __name__ == "__main__":
    run_tests()
