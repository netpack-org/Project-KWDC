"""
Phase 2 money flows (company NOT registered yet -> provisional invoices):
booking payment -> provisional invoice number by fiscal year + ledger + owner payout on activation,
monthly rent bill -> client submits reference -> admin verifies -> invoice + payout -> overdue state,
reject path, owner payout paid with reference, lease close -> deposit refund with deduction,
CSV exports, invoice/bill PDFs, access control, cron billing.
"""
import random
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import app
from backend.services import finance_service, notification_emails

client = TestClient(app)
SENT = []


def fake_send(to_email, to_name, subject, html, attachments=None):
    SENT.append({"to": to_email, "subject": subject, "html": html, "files": list(attachments or [])})
    return True


def mails_to(email):
    return [m for m in SENT if m["to"] == email]


def register(role, tag):
    email = f"{tag}@kwdc-fin-test.com"
    r = client.post("/api/auth/register", json={
        "role": role, "full_name": f"Name {tag}", "email": email, "phone_number": f"98{random.randint(10000000, 99999999)}",
        "operating_location": "Kathmandu", "company_name": f"Company {tag}",
        "password": "Pass@2026", "confirm_password": "Pass@2026",
    })
    assert r.status_code == 200, r.text
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def _set_kyc(email):
    from backend.models import User
    db = _db()
    try:
        u = db.query(User).filter(User.email == email).first()
        u.kyc_status = "VERIFIED"
        db.commit()
        return u.id
    finally:
        db.close()


def test_fiscal_year_and_profile():
    assert finance_service.fiscal_year_label(datetime(2026, 7, 15)) == "2082-83"
    assert finance_service.fiscal_year_label(datetime(2026, 7, 16)) == "2083-84"
    assert finance_service.fiscal_year_label(datetime(2027, 1, 10)) == "2083-84"
    p = finance_service.company_profile()
    assert p["registered"] is False and p["series"] == "PRV" and "pending" in p["pan"].lower()


def test_finance_phase2_flow():
    original = notification_emails.send_email_via_brevo
    notification_emails.send_email_via_brevo = fake_send
    try:
        admin = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
        admin_h = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        rid = random.randint(10000, 99999)
        owner_email, owner_h = register("property_owner", f"fo{rid}")
        client_email, client_h = register("commercial_client", f"fc{rid}")
        other_email, other_h = register("commercial_client", f"fx{rid}")
        _set_kyc(owner_email)
        _set_kyc(client_email)

        w = client.post("/api/warehouses/list-space", headers=owner_h, json={"is_shared": True, 
            "title": f"Finance Hub {rid}", "space_type": "COVERED_GODOWN", "input_value": 5000, "input_unit": "sqft",
            "monthly_rate_per_sqft": 40.0, "ceiling_height_ft": 18.0, "road_access_width_ft": 30.0,
            "municipality": "Kirtipur", "district": "Kathmandu"})
        assert w.status_code == 200, w.text
        wh_id = w.json()["warehouse_id"]
        assert client.post(f"/api/admin/warehouses/{wh_id}/approve", headers=admin_h, json={"approved": True}).status_code == 200

        # --- Booking: draft invoice number until money is confirmed
        b = client.post("/api/warehouses/book", headers=client_h, json={
            "warehouse_id": wh_id, "requested_sqft": 1000.0, "booking_duration_type": "MONTHLY",
            "duration_value": 3, "client_intended_use": "Rice", "accepted_terms": True})
        assert b.status_code == 200, b.text
        bid = b.json()["booking_id"]
        from backend.models import (FinanceEntry, LeaseBill, OwnerPayout, Refund, TaxInvoice, WarehouseRequest)
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        assert bk.invoice is None or bk.invoice.invoice_number.startswith("DRAFT")
        rent, deposit, base = float(bk.total_monthly_bill), float(bk.security_deposit_npr or 0), float(bk.monthly_base_rent)
        db.close()

        assert client.post(f"/api/warehouses/bookings/{bid}/pay-advance?payment_method=BANK_TRANSFER&payment_ref=VCH-9001",
                           headers=client_h).status_code == 200
        pend = client.get("/api/finance/pending", headers=admin_h).json()
        assert any(p["kind"] == "BOOKING" and p["id"] == bid for p in pend)
        assert client.get("/api/finance/pending", headers=client_h).status_code == 403

        # Reject first, then client re-submits, then admin confirms
        SENT.clear()
        r = client.post("/api/finance/verify", headers=admin_h, json={"kind": "BOOKING", "id": bid, "approve": False, "note": "Not in statement"})
        assert r.status_code == 200, r.text
        assert any("could not confirm" in m["subject"] for m in mails_to(client_email))
        assert client.post(f"/api/warehouses/bookings/{bid}/pay-advance?payment_method=BANK_TRANSFER&payment_ref=VCH-9002",
                           headers=client_h).status_code == 200
        SENT.clear()
        r = client.post("/api/finance/verify", headers=admin_h, json={"kind": "BOOKING", "id": bid, "approve": True})
        assert r.status_code == 200, r.text
        conf = mails_to(client_email)[0]
        assert conf["files"] and "Provisional-Invoice-KWDC-PRV-" in conf["files"][0][0] and conf["files"][0][1].startswith(b"%PDF")

        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        fy = finance_service.fiscal_year_label()
        assert bk.invoice.invoice_number.startswith(f"KWDC-PRV-{fy}-") and bk.invoice.is_provisional
        assert "PROVISIONAL" in bk.invoice.qr_payload and "600987654" not in bk.invoice.qr_payload
        cats = {e.category: e.amount_npr for e in db.query(FinanceEntry).filter(FinanceEntry.booking_id == bid).all()}
        assert cats["BOOKING_ADVANCE"] == round(rent, 2)
        if deposit:
            assert cats["DEPOSIT_RECEIVED"] == round(deposit, 2)
        db.close()

        # verifying twice does not double-book the ledger
        client.post(f"/api/admin/bookings/{bid}/verify-payment", headers=admin_h)
        db = _db()
        assert db.query(FinanceEntry).filter(FinanceEntry.booking_id == bid, FinanceEntry.category == "BOOKING_ADVANCE").count() == 1
        db.close()

        # --- Activation creates the first owner payout (90% of VAT-exclusive rent)
        assert client.post(f"/api/admin/bookings/{bid}/assign-warehouse", headers=admin_h).status_code == 200
        payouts = client.get("/api/finance/payouts?status=DUE", headers=admin_h).json()
        mine = [p for p in payouts if p["booking_id"] == bid]
        assert len(mine) == 1 and abs(mine[0]["amount_npr"] - round(base * 0.9, 2)) < 0.02
        legacy = client.get("/api/admin/payouts", headers=admin_h).json()
        assert any(p["payout_id"] == mine[0]["id"] and p["payout_status"] == "APPROVED_PENDING_DISBURSEMENT" for p in legacy)

        # --- Monthly bill: move lease start back 27 days so bill #1 (due day 30) is within 5 days
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        start = datetime.utcnow() - timedelta(days=27)
        bk.lease_start_date = start
        bk.lease_end_date = start + timedelta(days=90)
        db.commit()
        db.close()
        SENT.clear()
        r = client.post("/api/finance/run-billing", headers=admin_h)
        assert r.status_code == 200 and r.json()["bills_created"] == 1, r.text
        assert client.post("/api/finance/run-billing", headers=admin_h).json()["bills_created"] == 0  # idempotent
        bills = client.get("/api/finance/my-bills", headers=client_h).json()["bills"]
        assert len(bills) == 1 and bills[0]["bill_number"] == f"BILL-{bid:04d}-01" and bills[0]["status"] == "DUE"
        bill_id = bills[0]["id"]
        assert client.get("/api/finance/my-bills", headers=other_h).json()["bills"] == []
        pdf = client.get(f"/api/finance/bills/{bill_id}/pdf", headers=client_h)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert client.get(f"/api/finance/bills/{bill_id}/pdf", headers=other_h).status_code == 404

        # Bill email from the daily reminder run (once)
        db = _db()
        try:
            SENT.clear()
            c = notification_emails.run_daily_email_reminders(db)
            assert c["rent_due"] == 1 and "Rent-Bill" in mails_to(client_email)[0]["files"][0][0]
            assert notification_emails.run_daily_email_reminders(db)["rent_due"] == 0
        finally:
            db.close()

        # Client submits a bill payment -> admin verifies -> invoice + payout
        assert client.post(f"/api/finance/bills/{bill_id}/submit-payment", headers=client_h,
                           json={"payment_method": "BANK_TRANSFER", "payment_ref": "x"}).status_code == 400
        assert client.post(f"/api/finance/bills/{bill_id}/submit-payment", headers=other_h,
                           json={"payment_method": "BANK_TRANSFER", "payment_ref": "BILL-REF-1"}).status_code == 404
        r = client.post(f"/api/finance/bills/{bill_id}/submit-payment", headers=client_h,
                        json={"payment_method": "BANK_TRANSFER", "payment_ref": "BILL-REF-1"})
        assert r.status_code == 200, r.text
        assert any(p["kind"] == "BILL" and p["id"] == bill_id for p in client.get("/api/finance/pending", headers=admin_h).json())
        SENT.clear()
        r = client.post("/api/finance/verify", headers=admin_h, json={"kind": "BILL", "id": bill_id, "approve": True})
        assert r.status_code == 200, r.text
        bmail = mails_to(client_email)[0]
        assert "Rent payment confirmed" in bmail["subject"] and bmail["files"]
        invs = client.get("/api/warehouses/my-invoices", headers=client_h).json()
        rent_inv = [i for i in invs if i["kind"] == "Monthly rent"]
        assert len(rent_inv) == 1 and rent_inv[0]["pdf_url"] and rent_inv[0]["is_provisional"]
        numbers = sorted(i["invoice_number"] for i in invs if i["invoice_number"].startswith("KWDC-PRV"))
        assert len(numbers) == 2 and numbers[0] != numbers[1]
        pdf = client.get(rent_inv[0]["pdf_url"], headers=client_h)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert client.get(rent_inv[0]["pdf_url"], headers=other_h).status_code == 404
        assert client.get(rent_inv[0]["pdf_url"], headers=admin_h).status_code == 200
        payouts = [p for p in client.get("/api/finance/payouts?status=DUE", headers=admin_h).json() if p["booking_id"] == bid]
        assert len(payouts) == 2

        # Pay owner payouts with a reference
        assert client.post("/api/finance/payouts/pay", headers=admin_h,
                           json={"payout_ids": [p["id"] for p in payouts], "method": "BANK_TRANSFER", "reference": "x"}).status_code == 400
        SENT.clear()
        r = client.post("/api/finance/payouts/pay", headers=admin_h,
                        json={"payout_ids": [p["id"] for p in payouts], "method": "BANK_TRANSFER", "reference": "NABIL-7788"})
        assert r.status_code == 200, r.text
        assert len([m for m in mails_to(owner_email) if "Payout" in m["subject"]]) == 2
        assert not [p for p in client.get("/api/finance/payouts?status=DUE", headers=admin_h).json() if p["booking_id"] == bid]

        # --- Overdue: next bill past due -> lease overdue; paying it clears the lien clock
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        start = datetime.utcnow() - timedelta(days=63)
        bk.lease_start_date = start
        bk.lease_end_date = start + timedelta(days=90)
        db.commit()
        db.close()
        client.post("/api/finance/run-billing", headers=admin_h)
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        assert bk.overdue_since is not None
        bill2 = db.query(LeaseBill).filter(LeaseBill.booking_id == bid, LeaseBill.cycle_no == 2).first()
        assert bill2 and bill2.status == "DUE"
        bill2_id = bill2.id
        db.close()
        # client uses the legacy "pay arrears" button -> goes to verification, does NOT self-clear
        r = client.post(f"/api/warehouses/bookings/{bid}/pay-advance?payment_method=BANK_TRANSFER&payment_ref=ARR-555", headers=client_h)
        assert r.status_code == 200, r.text
        db = _db()
        assert db.query(WarehouseRequest).get(bid).overdue_since is not None
        assert db.query(LeaseBill).get(bill2_id).status == "SUBMITTED"
        db.close()
        assert client.post("/api/finance/verify", headers=admin_h, json={"kind": "BILL", "id": bill2_id, "approve": True}).status_code == 200
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        assert bk.overdue_since is None and bk.advance_payment_status == "VERIFIED"
        db.close()

        # --- Online gateway success on a bill (eSewa/Khalti callback path) -> confirmed + invoice
        from backend.models import PaymentTransaction
        from backend.routers import payments as payments_router
        db = _db()
        try:
            gb = LeaseBill(bill_number=f"BILL-{bid:04d}-09", booking_id=bid, client_id=bk.client_id, cycle_no=9,
                           period_start=datetime.utcnow(), period_end=datetime.utcnow() + timedelta(days=30),
                           due_date=datetime.utcnow() + timedelta(days=3), amount_npr=1130.0, status="DUE")
            db.add(gb)
            db.flush()
            txn = PaymentTransaction(gateway="ESEWA", purpose="LEASE_BILL", booking_id=bid, reference_id=gb.id,
                                     user_id=bk.client_id, amount_npr=1130.0, transaction_uuid=f"KB{gb.id}-T{rid}",
                                     status="INITIATED", gateway_mode="sandbox")
            db.add(txn)
            db.commit()
            payments_router._apply_successful_payment(db, txn, "ES-REF-1", {"status": "COMPLETE"})
            payments_router._apply_successful_payment(db, txn, "ES-REF-1", {"status": "COMPLETE"})  # idempotent
            db.refresh(gb)
            assert gb.status == "PAID" and txn.status == "COMPLETE"
            assert db.query(TaxInvoice).filter(TaxInvoice.lease_bill_id == gb.id).count() == 1
            assert db.query(FinanceEntry).filter(FinanceEntry.related_type == "LEASE_BILL", FinanceEntry.related_id == gb.id).count() == 1
        finally:
            db.close()

        # --- Close lease -> deposit refund with deduction
        summary = client.get("/api/finance/summary", headers=admin_h).json()
        assert summary["company"]["registered"] is False and summary["collected_today_npr"] > 0
        SENT.clear()
        r = client.post(f"/api/finance/leases/{bid}/close", headers=admin_h, json={"note": "Client moved out"})
        assert r.status_code == 200, r.text
        assert client.post(f"/api/finance/leases/{bid}/close", headers=admin_h, json={}).status_code == 400
        assert any("closed" in m["subject"] for m in mails_to(client_email))
        db = _db()
        bk = db.query(WarehouseRequest).get(bid)
        assert str(getattr(bk.status, "value", bk.status)) == "COMPLETED"
        db.close()
        assert deposit > 0, "test lease should carry a security deposit"
        if deposit:
            refunds = [x for x in client.get("/api/finance/refunds", headers=admin_h).json() if x["booking_id"] == bid]
            assert len(refunds) == 1 and refunds[0]["status"] == "DUE"
            rf = refunds[0]
            assert client.post(f"/api/finance/refunds/{rf['id']}/pay", headers=admin_h,
                               json={"deduction_npr": 500, "reference": "REF-1234"}).status_code == 400  # reason required
            SENT.clear()
            r = client.post(f"/api/finance/refunds/{rf['id']}/pay", headers=admin_h,
                            json={"deduction_npr": 500, "deduction_reason": "Broken shelf", "reference": "REF-1234"})
            assert r.status_code == 200, r.text
            assert abs(r.json()["amount_paid_npr"] - (deposit - 500)) < 0.01
            assert any("refund" in m["subject"].lower() and "Broken shelf" in m["html"] for m in mails_to(client_email))
            db = _db()
            assert db.query(WarehouseRequest).get(bid).deposit_status == "PARTIALLY_REFUNDED"
            db.close()

        # --- Exports
        for what in ("ledger", "invoices", "payouts"):
            res = client.get(f"/api/finance/export/{what}.csv", headers=admin_h)
            assert res.status_code == 200 and "text/csv" in res.headers["content-type"], what
        inv_csv = client.get("/api/finance/export/invoices.csv", headers=admin_h).text
        assert "KWDC-PRV-" in inv_csv and "Provisional" in inv_csv and "DRAFT" not in inv_csv
        led = client.get("/api/finance/ledger", headers=admin_h).json()
        assert {"BOOKING_ADVANCE", "LEASE_BILL", "OWNER_PAYOUT"} <= {e["category"] for e in led}
        assert client.get("/api/finance/export/ledger.csv", headers=client_h).status_code == 403

        # --- Readiness shows the company item
        items = client.get("/api/admin/go-live-readiness", headers=admin_h).json()["items"]
        assert any(i["key"] == "company" for i in items)
    finally:
        notification_emails.send_email_via_brevo = original


if __name__ == "__main__":
    test_fiscal_year_and_profile()
    test_finance_phase2_flow()
    print("[PASS] Phase 2 finance flows")
