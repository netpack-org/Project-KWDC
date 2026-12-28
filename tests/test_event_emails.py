"""
Event email checks (emails are captured, nothing is really sent):
signup welcome+code, KYC submitted/resubmission/approved/rejected, warehouse listed/approved
(contract + certificate PDFs), lease activated (client contract PDF, owner notice without client
details), insurance requested (admin) and issued (client cover note PDF).
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from backend.services import notification_emails

client = TestClient(app)
SENT = []


def fake_send(to_email, to_name, subject, html, attachments=None):
    SENT.append({"to": to_email, "subject": subject, "html": html,
                 "files": [(n, d) for n, d in (attachments or [])]})
    return True


def mails_to(email):
    return [m for m in SENT if m["to"] == email]


def register(role, tag):
    email = f"{tag}@kwdc-mail-test.com"
    r = client.post("/api/auth/register", json={
        "role": role, "full_name": f"Name {tag}", "email": email, "phone_number": f"98{random.randint(10000000, 99999999)}",
        "operating_location": "Kathmandu", "company_name": f"Company {tag}",
        "password": "Pass@2026", "confirm_password": "Pass@2026",
    })
    assert r.status_code == 200, r.text
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def user_id(email):
    from backend.database import SessionLocal
    from backend.models import User
    db = SessionLocal()
    try:
        return db.query(User).filter(User.email == email).first().id
    finally:
        db.close()


def test_event_emails():
    original = notification_emails.send_email_via_brevo
    notification_emails.send_email_via_brevo = fake_send
    try:
        admin = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
        admin_h = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        rid = random.randint(10000, 99999)

        # Signup: greeting + activation code
        owner_email, owner_h = register("property_owner", f"owner{rid}")
        welcome = mails_to(owner_email)[0]
        assert "Welcome" in welcome["subject"] and "activation" in welcome["subject"].lower()
        client_email, client_h = register("commercial_client", f"client{rid}")
        other_email, other_h = register("commercial_client", f"other{rid}")

        # KYC submitted -> admin + user
        SENT.clear()
        assert client.post("/api/auth/submit-kyc", headers=client_h, json={
            "company_name": "Client Co", "company_reg_number": "123", "company_pan_vat": "600123456",
            "company_reg_doc_url": "https://x/doc.pdf", "company_pan_doc_url": "https://x/pan.pdf",
            "authorized_signatory_name": "Ram"}).status_code == 200
        assert any("[KYC]" in m["subject"] and m["to"] == "admin@kwdc.com.np" for m in SENT), [m["subject"] for m in SENT]
        assert any("under review" in m["subject"] for m in mails_to(client_email))

        # KYC re-submission -> user with reason + flagged docs
        SENT.clear()
        cid = user_id(client_email)
        r = client.post(f"/api/admin/users/{cid}/kyc-verify", headers=admin_h, json={
            "kyc_status": "RESUBMISSION_REQUESTED", "flagged_fields": ["company_pan_doc_url"], "admin_notes": "PAN copy is unclear"})
        assert r.status_code == 200, r.text
        m = mails_to(client_email)[0]
        assert "re-submit" in m["subject"] and "PAN copy is unclear" in m["html"] and "company pan doc url" in m["html"]

        # KYC approved / rejected
        SENT.clear()
        assert client.post(f"/api/admin/users/{cid}/kyc-verify", headers=admin_h, json={"kyc_status": "VERIFIED"}).status_code == 200
        assert "approved" in mails_to(client_email)[0]["subject"]
        oid = user_id(other_email)
        assert client.post(f"/api/admin/users/{oid}/kyc-verify", headers=admin_h,
                           json={"kyc_status": "REJECTED", "admin_notes": "Fake documents"}).status_code == 200
        rej = mails_to(other_email)[0]
        assert "not approved" in rej["subject"] and "Fake documents" in rej["html"]
        assert client.post(f"/api/admin/users/{user_id(owner_email)}/kyc-verify", headers=admin_h,
                           json={"kyc_status": "VERIFIED"}).status_code == 200

        # Warehouse listed -> admin (location, owner, photos)
        SENT.clear()
        w = client.post("/api/warehouses/list-space", headers=owner_h, json={"is_shared": True, 
            "title": f"Mail Hub {rid}", "space_type": "COVERED_GODOWN", "input_value": 5000, "input_unit": "sqft",
            "monthly_rate_per_sqft": 40.0, "ceiling_height_ft": 18.0, "road_access_width_ft": 30.0,
            "municipality": "Kirtipur", "district": "Kathmandu",
            "photo_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"]})
        assert w.status_code == 200, w.text
        wh_id = w.json()["warehouse_id"]
        listed = [m for m in SENT if "[New Listing]" in m["subject"]]
        assert listed and "Kirtipur" in listed[0]["html"] and f"Name owner{rid}" in listed[0]["html"]
        assert "https://example.com/a.jpg" in listed[0]["html"]

        # Warehouse approved -> owner with contract + certificate PDFs
        SENT.clear()
        assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_h, json={"approved": True}).status_code == 200
        appr = mails_to(owner_email)[0]
        names = [n for n, _ in appr["files"]]
        assert any("Agreement" in n for n in names) and any("Certificate" in n for n in names), names
        assert all(d.startswith(b"%PDF") for _, d in appr["files"])

        # Lease activated -> client (contract PDF) + owner (no client details)
        b = client.post("/api/warehouses/book", headers=client_h, json={
            "warehouse_id": wh_id, "requested_sqft": 800.0, "booking_duration_type": "MONTHLY",
            "duration_value": 2, "client_intended_use": "Secret Pharma Goods", "accepted_terms": True})
        assert b.status_code == 200, b.text
        bid = b.json()["booking_id"]
        assert client.post(f"/api/warehouses/bookings/{bid}/pay-advance?payment_method=BANK_TRANSFER&payment_ref=VCH-1",
                           headers=client_h).status_code == 200
        assert client.post(f"/api/admin/bookings/{bid}/verify-payment", headers=admin_h).status_code == 200
        SENT.clear()
        r = client.post(f"/api/admin/bookings/{bid}/assign-warehouse", headers=admin_h)
        assert r.status_code == 200, r.text
        cmail = mails_to(client_email)[0]
        assert "Lease active" in cmail["subject"] and cmail["files"] and cmail["files"][0][1].startswith(b"%PDF")
        omail = mails_to(owner_email)[0]
        assert "on lease" in omail["subject"] and "payout will be accounted from today" in omail["html"].lower()
        for secret in (f"client{rid}", "Client Co", "Secret Pharma", client_email):
            assert secret not in omail["html"], f"owner email leaks client detail: {secret}"

        # Insurance requested -> admin; issued -> client with cover note
        SENT.clear()
        ins = client.post("/api/insurance/request", headers=client_h, json={
            "warehouse_id": wh_id, "booking_id": bid, "commodity_type": "Medicines",
            "declared_valuation_npr": 2500000, "stock_manifest_summary": "200 cartons"})
        assert ins.status_code == 200, ins.text
        assert any("[Insurance]" in m["subject"] for m in SENT)
        SENT.clear()
        pr = client.post(f"/api/insurance/admin/{ins.json()['policy_id']}/process", headers=admin_h,
                         json={"status": "ACTIVE_INSURED", "premium_rate_percent": 0.3})
        assert pr.status_code == 200, pr.text
        imail = mails_to(client_email)[0]
        assert "Insurance active" in imail["subject"] and imail["files"][0][1].startswith(b"%PDF")

        # Emails never break the action even if sending crashes
        def boom(*a, **k):
            raise RuntimeError("smtp down")
        notification_emails.send_email_via_brevo = boom
        assert notification_emails.kyc_approved(type("U", (), {"email": "a@b.c", "full_name": "X", "role": "x"})()) is False
        print("event emails OK")
    finally:
        notification_emails.send_email_via_brevo = original


def _db_booking(booking_id, **changes):
    from backend.database import SessionLocal
    from backend.models import WarehouseRequest
    db = SessionLocal()
    try:
        b = db.query(WarehouseRequest).filter(WarehouseRequest.id == booking_id).first()
        for k, v in changes.items():
            setattr(b, k, v)
        db.commit()
    finally:
        db.close()


def test_more_event_emails():
    from datetime import datetime, timedelta
    original = notification_emails.send_email_via_brevo
    notification_emails.send_email_via_brevo = fake_send
    try:
        admin_h = {"Authorization": "Bearer " + client.post("/api/auth/login", json={
            "email": "admin@kwdc.com.np", "password": "Admin@123"}).json()["access_token"]}
        rid = random.randint(10000, 99999)
        owner_email, owner_h = register("property_owner", f"o2{rid}")
        client_email, client_h = register("commercial_client", f"c2{rid}")
        for e in (owner_email, client_email):
            assert client.post(f"/api/admin/users/{user_id(e)}/kyc-verify", headers=admin_h,
                               json={"kyc_status": "VERIFIED"}).status_code == 200
        w = client.post("/api/warehouses/list-space", headers=owner_h, json={"is_shared": True, 
            "title": f"Remind Hub {rid}", "space_type": "COVERED_GODOWN", "input_value": 9000, "input_unit": "sqft",
            "monthly_rate_per_sqft": 40.0, "ceiling_height_ft": 18.0, "road_access_width_ft": 30.0,
            "municipality": "Lalitpur", "district": "Lalitpur"})
        wh_id = w.json()["warehouse_id"]
        assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_h, json={"approved": True}).status_code == 200

        def book(sqft=500.0, months=3):
            r = client.post("/api/warehouses/book", headers=client_h, json={
                "warehouse_id": wh_id, "requested_sqft": sqft, "booking_duration_type": "MONTHLY",
                "duration_value": months, "client_intended_use": "Goods", "accepted_terms": True})
            assert r.status_code == 200, r.text
            return r.json()["booking_id"]

        # 6. Booking received -> client + admin
        SENT.clear()
        bid = book()
        assert any("please pay within 2 hours" in m["subject"] for m in mails_to(client_email))
        assert any("[Booking]" in m["subject"] for m in SENT if m["to"] == "admin@kwdc.com.np")

        # 1. Bank reference submitted -> admin + client; verified -> client with tax invoice PDF
        SENT.clear()
        assert client.post(f"/api/warehouses/bookings/{bid}/pay-advance?payment_method=BANK_TRANSFER&payment_ref=NIC-778",
                           headers=client_h).status_code == 200
        assert any("[Payment] Verify" in m["subject"] for m in SENT)
        assert any("reference received" in m["subject"] for m in mails_to(client_email))
        SENT.clear()
        assert client.post(f"/api/admin/bookings/{bid}/verify-payment", headers=admin_h).status_code == 200
        conf = mails_to(client_email)[0]
        assert "Payment confirmed" in conf["subject"] and conf["files"] and conf["files"][0][1].startswith(b"%PDF")
        assert client.post(f"/api/admin/bookings/{bid}/assign-warehouse", headers=admin_h).status_code == 200

        # 4. Owner payout sent
        SENT.clear()
        r = client.post(f"/api/admin/payouts/{bid}/disburse", headers=admin_h,
                        json={"transaction_ref": "IPS-55", "payment_method": "CONNECT_IPS"})
        assert r.status_code == 200, r.text
        assert any("Payout" in m["subject"] and "IPS-55" in m["html"] for m in mails_to(owner_email))

        # 5. Insurance premium paid -> admin + client
        ins = client.post("/api/insurance/request", headers=client_h, json={
            "warehouse_id": wh_id, "booking_id": bid, "commodity_type": "Rice", "declared_valuation_npr": 900000,
            "stock_manifest_summary": "300 sacks"}).json()
        client.post(f"/api/insurance/admin/{ins['policy_id']}/process", headers=admin_h, json={"status": "ACTIVE_INSURED"})
        SENT.clear()
        assert client.post(f"/api/insurance/{ins['policy_id']}/pay-premium", headers=client_h,
                           json={"payment_method": "BANK_TRANSFER", "payment_ref": "PREM-1"}).status_code == 200
        assert any("Premium paid" in m["subject"] for m in SENT) and mails_to(client_email)

        # 7. Booking rejected / expired
        SENT.clear()
        bid2 = book(sqft=300.0)
        SENT.clear()
        assert client.post(f"/api/admin/bookings/{bid2}/reject?reason=Under%20repair", headers=admin_h).status_code == 200
        rej = mails_to(client_email)[0]
        assert "could not be accepted" in rej["subject"] and "Under repair" in rej["html"]
        bid3 = book(sqft=200.0)
        _db_booking(bid3, sla_expires_at=datetime.utcnow() - timedelta(minutes=1))
        SENT.clear()
        client.get("/api/warehouses/catalog")
        client.get("/api/warehouses/catalog")
        assert len([m for m in mails_to(client_email) if "expired" in m["subject"]]) == 1

        # 2/3/8/9. Daily reminders on simulated dates (lease of 90 days starting at S)
        S = datetime.utcnow().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=200)
        _db_booking(bid, lease_start_date=S, lease_end_date=S + timedelta(days=90))
        from backend.database import SessionLocal
        def run(day):
            db = SessionLocal()
            try:
                SENT.clear()
                return notification_emails.run_daily_email_reminders(db, today=S + timedelta(days=day))
            finally:
                db.close()
        c = run(25)
        assert c["rent_due"] == 1, c
        due5 = mails_to(client_email)[0]
        assert "due in 5 days" in due5["subject"] and due5["files"] and "Rent" in due5["files"][0][0]
        assert run(25)["rent_due"] == 0  # never twice
        c = run(29); assert c["rent_due"] == 1 and "tomorrow" in mails_to(client_email)[0]["subject"]
        c = run(60); assert c["lease_ending"] == 1 and mails_to(client_email) and mails_to(owner_email)
        c = run(83); assert c["lease_ending"] == 1 and "7 days" in mails_to(client_email)[0]["subject"]
        c = run(90); assert c["lease_ended"] == 1 and "deposit" in mails_to(client_email)[0]["html"].lower()
        assert run(91)["lease_ended"] == 0

        # 11. New sign-in: first device silent, same device silent, new device -> email
        e3, _ = register("commercial_client", f"d3{rid}")
        def login(ua):
            SENT.clear()
            r = client.post("/api/auth/login", headers={"user-agent": ua}, json={"email": e3, "password": "Pass@2026"})
            assert r.status_code == 200
            return [m for m in mails_to(e3) if "New sign-in" in m["subject"]]
        assert login("Mozilla/5.0 (Windows NT 10.0) Chrome/120") == []
        assert login("Mozilla/5.0 (Windows NT 10.0) Chrome/120") == []
        new = login("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1")
        assert len(new) == 1 and "iPhone" in new[0]["html"]

        # 12. Password changed (in account) and reset (with code)
        SENT.clear()
        r = client.post("/api/auth/change-password", headers={"Authorization": client_h["Authorization"]}, json={
            "current_password": "Pass@2026", "new_password": "Newpass@2027", "confirm_password": "Newpass@2027"})
        assert r.status_code == 200, r.text
        assert any("password was changed" in m["subject"] for m in mails_to(client_email))
        from backend.models import User
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.email == client_email).first()
            u.otp_code = "654321"; u.otp_expires_at = datetime.utcnow() + timedelta(minutes=10)
            db.commit()
        finally:
            db.close()
        SENT.clear()
        r = client.post("/api/auth/reset-password", json={"email": client_email, "otp_code": "654321",
                                                          "new_password": "Third@2028", "confirm_password": "Third@2028"})
        assert r.status_code == 200, r.text
        assert any("reset using a code" in m["html"] for m in mails_to(client_email))
        print("more event emails OK")
    finally:
        notification_emails.send_email_via_brevo = original


if __name__ == "__main__":
    test_event_emails()
    test_more_event_emails()
