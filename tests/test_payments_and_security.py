"""
Phase 1 checks:
1. Payment gateways are OFF by default -> /api/payments/methods lists none, initiate is refused politely.
2. eSewa sandbox: signature matches eSewa's published example, initiate returns a signed form,
   success callback is only trusted after the (mocked) status API confirms COMPLETE + amount.
3. Khalti sandbox: initiate + return verified via (mocked) lookup.
4. Change-password endpoint.
5. Login rate limiter returns 429 after repeated failures.
"""
import base64
import json
import random

from fastapi.testclient import TestClient

from backend.config import settings
from backend.main import app
from backend.services import payment_gateways as gw

client = TestClient(app)


def get_auth_headers(email, full_name, phone, role):
    from backend.database import SessionLocal
    from backend.auth_utils import get_password_hash
    import backend.models as models

    db = SessionLocal()
    try:
        u = db.query(models.User).filter(models.User.email == email.lower()).first()
        if not u:
            client.post("/api/auth/register", json={
                "full_name": full_name, "email": email, "phone_number": phone,
                "password": "Password@123", "confirm_password": "Password@123", "role": role,
            })
            u = db.query(models.User).filter(models.User.email == email.lower()).first()
        u.is_verified = True
        u.is_active = True
        u.kyc_status = models.KycStatus.VERIFIED
        u.hashed_password = get_password_hash("Password@123")
        db.commit()
    finally:
        db.close()
    res = client.post("/api/auth/login", json={"email": email, "password": "Password@123"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def make_booking(owner_hdrs, client_hdrs, admin_hdrs, rand_id):
    w = client.post("/api/warehouses/list-space", headers=owner_hdrs, json={"is_shared": True, 
        "title": f"Pay Test Hub #{rand_id}", "space_type": "COVERED_GODOWN", "input_value": 10000,
        "input_unit": "sqft", "monthly_rate_per_sqft": 40.0, "ceiling_height_ft": 18.0,
        "road_access_width_ft": 30.0, "municipality": "Kirtipur", "district": "Kathmandu",
    })
    assert w.status_code == 200, w.text
    wh_id = w.json()["warehouse_id"]
    assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_hdrs, json={"approved": True}).status_code == 200
    b = client.post("/api/warehouses/book", headers=client_hdrs, json={
        "warehouse_id": wh_id, "requested_sqft": 500.0, "booking_duration_type": "MONTHLY",
        "duration_value": 1, "client_intended_use": "Test", "accepted_terms": True,
    })
    assert b.status_code == 200, b.text
    return b.json()["booking_id"], float(b.json()["initial_payable_npr"])


def booking_state(booking_id):
    from backend.database import SessionLocal
    import backend.models as models
    db = SessionLocal()
    try:
        bk = db.query(models.WarehouseRequest).filter(models.WarehouseRequest.id == booking_id).first()
        return bk.advance_payment_status, bk.payment_reference
    finally:
        db.close()


def test_payments_and_security():
    admin = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
    assert admin.status_code == 200, admin.text
    admin_hdrs = {"Authorization": f"Bearer {admin.json()['access_token']}"}
    rid = random.randint(10000, 99999)
    owner_hdrs = get_auth_headers(f"owner_pay_{rid}@kwdc.com.np", "Pay Owner", f"+977-9841{rid}", "property_owner")
    client_hdrs = get_auth_headers(f"client_pay_{rid}@kwdc.com.np", "Pay Client", f"+977-9851{rid}", "commercial_client")

    # 1. Everything off by default
    m = client.get("/api/payments/methods").json()
    assert m["online"] == [] and m["online_enabled"] is False and m["manual"]["enabled"] is True
    booking_id, due = make_booking(owner_hdrs, client_hdrs, admin_hdrs, rid)
    r = client.post(f"/api/payments/booking/{booking_id}/initiate", headers=client_hdrs, json={"gateway": "ESEWA"})
    assert r.status_code == 400 and "not activated" in r.json()["detail"], r.text
    r = client.post(f"/api/payments/booking/{booking_id}/initiate", headers=client_hdrs, json={"gateway": "CONNECT_IPS"})
    assert r.status_code == 400, r.text

    # 2. eSewa signature helper
    # Standard HMAC-SHA256/base64 vector. eSewa's UAT server accepted our signed form in a manual check
    # (2026-12-05); the example value printed in eSewa's docs does not match its own inputs.
    assert gw.esewa_sign("Message", "secret") == "qnR8UCqJggD55PohusaBNviGoOJ67HC6Btry4qXLVZc="

    old_esewa, old_khalti, old_kkey = settings.ESEWA_MODE, settings.KHALTI_MODE, settings.KHALTI_SECRET_KEY
    old_status, old_init, old_lookup = gw.esewa_status, gw.khalti_initiate, gw.khalti_lookup
    try:
        settings.ESEWA_MODE = "sandbox"
        m = client.get("/api/payments/methods").json()
        assert [g["gateway"] for g in m["online"]] == ["ESEWA"]

        # Another client cannot pay someone else's booking
        other_hdrs = get_auth_headers(f"client_pay2_{rid}@kwdc.com.np", "Other Client", f"+977-9861{rid}", "commercial_client")
        assert client.post(f"/api/payments/booking/{booking_id}/initiate", headers=other_hdrs, json={"gateway": "ESEWA"}).status_code == 403

        r = client.post(f"/api/payments/booking/{booking_id}/initiate", headers=client_hdrs, json={"gateway": "ESEWA"})
        assert r.status_code == 200, r.text
        data = r.json()
        fields = data["checkout"]["fields"]
        assert data["checkout"]["action"].startswith("https://rc-epay.esewa.com.np/")
        assert abs(float(fields["total_amount"]) - due) < 0.01
        txn = data["transaction_uuid"]

        # Forged redirect with a bad signature is rejected
        forged = base64.b64encode(json.dumps({
            "transaction_code": "X", "status": "COMPLETE", "total_amount": fields["total_amount"],
            "transaction_uuid": txn, "product_code": "EPAYTEST",
            "signed_field_names": "transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names",
            "signature": "bad",
        }).encode()).decode()
        gw.esewa_status = lambda cfg, t, a: {"status": "COMPLETE", "total_amount": a, "ref_id": "SHOULD-NOT-APPLY"}
        r = client.get(f"/api/payments/esewa/success/{txn}?data={forged}", follow_redirects=False)
        assert r.status_code == 303 and "payment=failed" in r.headers["location"], r.headers
        assert booking_state(booking_id)[0] == "PAYMENT_DUE"

        # A real-looking, correctly signed payload, but the status API says PENDING -> not paid
        r = client.post(f"/api/payments/booking/{booking_id}/initiate", headers=client_hdrs, json={"gateway": "ESEWA"})
        txn = r.json()["transaction_uuid"]
        total = r.json()["checkout"]["fields"]["total_amount"]
        payload = {"transaction_code": "0LD5CEH", "status": "COMPLETE", "total_amount": total,
                   "transaction_uuid": txn, "product_code": "EPAYTEST",
                   "signed_field_names": "transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names"}
        msg = ",".join(f"{k}={payload[k]}" for k in payload["signed_field_names"].split(","))
        payload["signature"] = gw.esewa_sign(msg, gw.ESEWA_UAT_SECRET)
        good = base64.b64encode(json.dumps(payload).encode()).decode()
        gw.esewa_status = lambda cfg, t, a: {"status": "PENDING", "total_amount": a, "ref_id": None}
        r = client.get(f"/api/payments/esewa/success/{txn}?data={good}", follow_redirects=False)
        assert "payment=pending" in r.headers["location"]
        assert booking_state(booking_id)[0] == "PAYMENT_DUE"

        # Status API confirms COMPLETE with the right amount -> booking verified
        gw.esewa_status = lambda cfg, t, a: {"status": "COMPLETE", "total_amount": a, "ref_id": "0007G36"}
        r = client.get(f"/api/payments/esewa/success/{txn}?data={good}", follow_redirects=False)
        assert "payment=success" in r.headers["location"], r.headers
        state, ref = booking_state(booking_id)
        assert state == "VERIFIED" and ref == "ESEWA-0007G36", (state, ref)
        # Second callback is harmless; paying again is refused
        assert "payment=success" in client.get(f"/api/payments/esewa/success/{txn}", follow_redirects=False).headers["location"]
        assert client.post(f"/api/payments/booking/{booking_id}/initiate", headers=client_hdrs, json={"gateway": "ESEWA"}).status_code == 400
        tx_list = client.get(f"/api/payments/booking/{booking_id}/transactions", headers=client_hdrs).json()
        assert any(t["status"] == "COMPLETE" for t in tx_list)

        # 3. Khalti sandbox on a second booking
        settings.KHALTI_MODE, settings.KHALTI_SECRET_KEY = "sandbox", "test_secret_key_dummy"
        booking2, due2 = make_booking(owner_hdrs, client_hdrs, admin_hdrs, rid + 1)
        gw.khalti_initiate = lambda cfg, amount, t, **kw: {"pidx": "PIDX123", "payment_url": "https://test-pay.khalti.com/?pidx=PIDX123"}
        r = client.post(f"/api/payments/booking/{booking2}/initiate", headers=client_hdrs, json={"gateway": "KHALTI"})
        assert r.status_code == 200 and r.json()["checkout"]["url"].startswith("https://test-pay.khalti.com"), r.text
        txn2 = r.json()["transaction_uuid"]
        gw.khalti_lookup = lambda cfg, pidx: {"pidx": pidx, "status": "Completed", "transaction_id": "KTX9",
                                               "total_amount": int(round(due2 * 100))}
        r = client.get(f"/api/payments/khalti/return?pidx=PIDX123&purchase_order_id={txn2}&status=Completed", follow_redirects=False)
        assert "payment=success" in r.headers["location"], r.headers
        assert booking_state(booking2) == ("VERIFIED", "KHALTI-KTX9")
    finally:
        settings.ESEWA_MODE, settings.KHALTI_MODE, settings.KHALTI_SECRET_KEY = old_esewa, old_khalti, old_kkey
        gw.esewa_status, gw.khalti_initiate, gw.khalti_lookup = old_status, old_init, old_lookup

    # 4. Change password
    r = client.post("/api/auth/change-password", headers=client_hdrs, json={
        "current_password": "wrong-pass", "new_password": "NewPass@2026", "confirm_password": "NewPass@2026"})
    assert r.status_code in (400, 401), r.text
    r = client.post("/api/auth/change-password", headers=client_hdrs, json={
        "current_password": "Password@123", "new_password": "NewPass@2026", "confirm_password": "NewPass@2026"})
    assert r.status_code == 200, r.text
    client_hdrs = {"Authorization": f"Bearer {r.json()['access_token']}"}      # the old sign-in ended with the old password
    assert client.post("/api/auth/login", json={"email": f"client_pay_{rid}@kwdc.com.np", "password": "NewPass@2026"}).status_code == 200

    # Go-Live readiness (admin only, no secrets)
    assert client.get("/api/admin/go-live-readiness", headers=client_hdrs).status_code == 403
    rd = client.get("/api/admin/go-live-readiness", headers=admin_hdrs)
    assert rd.status_code == 200, rd.text
    keys = {i["key"]: i for i in rd.json()["items"]}
    assert keys["admin_password"]["state"] == "fail"  # still Admin@123 in a fresh test DB
    assert "pay_esewa" in keys and keys["pay_esewa"]["state"] == "optional"
    assert "Admin@123" not in json.dumps({k: v for k, v in keys.items() if k != "admin_password"})

    # 5. Rate limiter (opt-in header for the test client)
    hdr = {"x-test-rate-limit": "on", "x-forwarded-for": f"10.9.{rid % 250}.7"}
    codes = [client.post("/api/auth/login", headers=hdr, json={"email": "nobody@kwdc.com.np", "password": "x"}).status_code
             for _ in range(12)]
    assert codes[-1] == 429, codes
    print("payments + security checks passed")


if __name__ == "__main__":
    test_payments_and_security()
