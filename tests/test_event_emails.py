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
        w = client.post("/api/warehouses/list-space", headers=owner_h, json={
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


if __name__ == "__main__":
    test_event_emails()
