"""
Phase 2 (part 2): clients can prepay freight fares and machinery rentals to KTM-WDC
(bank reference -> admin verifies, or online gateway). Then:
- provisional invoice (zero-VAT for freight, 13% VAT for machinery), ledger entry
- partner commission auto-settled, partner payout created (fare - commission / base - 10%)
- payout payable only after DELIVERED / COMPLETED; paid with a reference
- driver sees "PREPAID — do NOT collect cash"
Also: admin login from ADMIN_EMAIL / ADMIN_PASSWORD (sync_master_admin).
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from backend.services import notification_emails

client = TestClient(app)
SENT = []


def fake_send(to_email, to_name, subject, html, attachments=None):
    SENT.append({"to": to_email, "subject": subject, "html": html, "files": list(attachments or [])})
    return True


def register(role, tag, **extra):
    email = f"{tag}@kwdc-pre-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    body.update(extra)
    r = client.post("/api/auth/register", json=body)
    assert r.status_code == 200, r.text
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def _uid(email):
    from backend.models import User
    db = _db()
    try:
        return db.query(User).filter(User.email == email).first().id
    finally:
        db.close()


def test_prepaid_freight_and_equipment():
    original = notification_emails.send_email_via_brevo
    notification_emails.send_email_via_brevo = fake_send
    try:
        from backend.models import (DispatchOrder, DeliveryStop, Driver, EquipmentJob, FinanceEntry, FreightStatus,
                                    HeavyEquipment, PartnerPayout, TaxInvoice, VehicleCategory)
        admin = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
        admin_h = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        rid = random.randint(10000, 99999)
        cli_email, cli_h = register("commercial_client", f"pc{rid}")
        oth_email, oth_h = register("commercial_client", f"px{rid}")
        flt_email, flt_h = register("fleet_partner", f"pf{rid}")
        eqo_email, eqo_h = register("property_owner", f"pe{rid}")
        cli_id, flt_id, eqo_id = _uid(cli_email), _uid(flt_email), _uid(eqo_email)

        db = _db()
        order = DispatchOrder(client_id=cli_id, fleet_partner_id=None, cargo_description="Cement",
                              required_vehicle_category=VehicleCategory.MINI_TRUCK, pickup_address="Balaju",
                              pickup_lat=27.73, pickup_lng=85.30, total_distance_km=10, base_freight_tariff=3000.0,
                              client_offered_fare_npr=3000.0, kwdc_margin_amount=300.0, vat_13_percent=0.0,
                              total_fare_npr=3000.0, status=FreightStatus.REQUESTED)
        db.add(order)
        db.flush()
        db.add(DeliveryStop(dispatch_order_id=order.id, stop_sequence=1, consignee_name="B", consignee_phone="9800000002",
                            destination_address="Kalanki", dest_lat=27.69, dest_lng=85.28))
        eq = HeavyEquipment(owner_id=eqo_id, equipment_type="EXCAVATOR", model_name="JCB 3DX", capacity_ton=8.0,
                            daily_rate_npr=20000.0, monthly_rate_npr=400000.0, is_available=True)
        db.add(eq)
        db.flush()
        job = EquipmentJob(equipment_id=eq.id, client_id=cli_id, duration_type="DAILY", duration_units=2,
                           base_cost_npr=40000.0, platform_fee_npr=4000.0, vat_13_percent=5200.0,
                           total_cost_npr=45200.0, status="CONFIRMED")
        db.add(job)
        db.commit()
        oid, jid, eq_id = order.id, job.id, eq.id
        db.close()

        # Freight cannot be paid before a carrier accepts
        r = client.post(f"/api/finance/freight/{oid}/submit-payment", headers=cli_h, json={"payment_ref": "FR-REF-001"})
        assert r.status_code == 400 and "carrier" in r.json()["detail"], r.text
        db = _db()
        o = db.query(DispatchOrder).get(oid)
        o.fleet_partner_id = flt_id
        o.status = FreightStatus.ASSIGNED
        db.commit()
        db.close()

        # Other clients cannot pay / see it
        assert client.post(f"/api/finance/freight/{oid}/submit-payment", headers=oth_h, json={"payment_ref": "FR-REF-001"}).status_code == 404
        # Online gateway is off in tests -> clear 400, not a crash
        assert client.post(f"/api/payments/freight/{oid}/initiate", headers=cli_h, json={"gateway": "ESEWA"}).status_code == 400

        # Client submits bank references
        r = client.post(f"/api/finance/freight/{oid}/submit-payment", headers=cli_h, json={"payment_ref": "FR-REF-001"})
        assert r.status_code == 200, r.text
        assert client.post(f"/api/finance/freight/{oid}/submit-payment", headers=cli_h, json={"payment_ref": "FR-REF-002"}).status_code == 400
        r = client.post(f"/api/finance/equipment/{jid}/submit-payment", headers=cli_h, json={"payment_ref": "EQ-REF-001"})
        assert r.status_code == 200, r.text
        pend = {(p["kind"], p["id"]): p for p in client.get("/api/finance/pending", headers=admin_h).json()}
        assert pend[("FREIGHT", oid)]["amount_npr"] == 3000.0 and pend[("EQUIPMENT", jid)]["amount_npr"] == 45200.0

        # Reject freight once, resubmit, approve both
        SENT.clear()
        assert client.post("/api/finance/verify", headers=admin_h, json={"kind": "FREIGHT", "id": oid, "approve": False,
                                                                          "note": "Not found"}).status_code == 200
        assert any("could not confirm" in m["subject"] for m in SENT if m["to"] == cli_email)
        assert client.post(f"/api/finance/freight/{oid}/submit-payment", headers=cli_h, json={"payment_ref": "FR-REF-003"}).status_code == 200
        SENT.clear()
        for kind, item in (("FREIGHT", oid), ("EQUIPMENT", jid)):
            r = client.post("/api/finance/verify", headers=admin_h, json={"kind": kind, "id": item, "approve": True})
            assert r.status_code == 200, r.text
        conf = [m for m in SENT if m["to"] == cli_email and "Payment confirmed" in m["subject"]]
        assert len(conf) == 2 and all(m["files"] and m["files"][0][1].startswith(b"%PDF") for m in conf)
        assert "not" in conf[0]["html"] and "cash" in conf[0]["html"]

        db = _db()
        try:
            o = db.query(DispatchOrder).get(oid)
            j = db.query(EquipmentJob).get(jid)
            assert o.client_payment_status == "PAID" and o.commission_settled
            assert j.client_payment_status == "PAID" and j.commission_settled
            fi = db.query(TaxInvoice).filter(TaxInvoice.freight_order_id == oid).one()
            ei = db.query(TaxInvoice).filter(TaxInvoice.equipment_job_id == jid).one()
            assert fi.invoice_number.startswith("KWDC-PRV-") and fi.vat_13_percent == 0.0 and fi.gross_total_npr == 3000.0
            assert ei.invoice_number.startswith("KWDC-PRV-") and ei.vat_13_percent == 5200.0 and ei.gross_total_npr == 45200.0
            assert db.query(FinanceEntry).filter(FinanceEntry.category == "FREIGHT_FARE", FinanceEntry.related_id == oid).count() == 1
            pf = db.query(PartnerPayout).filter(PartnerPayout.source_key == f"freight:{oid}").one()
            pe = db.query(PartnerPayout).filter(PartnerPayout.source_key == f"equipment:{jid}").one()
            assert (pf.partner_id, pf.amount_npr, pf.platform_fee) == (flt_id, 2700.0, 300.0)
            assert (pe.partner_id, pe.amount_npr, pe.platform_fee) == (eqo_id, 36000.0, 4000.0)
            pf_id, pe_id = pf.id, pe.id
        finally:
            db.close()

        # Verifying again does not double count
        client.post("/api/finance/verify", headers=admin_h, json={"kind": "FREIGHT", "id": oid, "approve": True})
        db = _db()
        assert db.query(FinanceEntry).filter(FinanceEntry.category == "FREIGHT_FARE", FinanceEntry.related_id == oid).count() == 1
        assert db.query(PartnerPayout).filter(PartnerPayout.related_id == oid, PartnerPayout.partner_type == "FREIGHT").count() == 1
        db.close()

        # COD stays possible: prepaid trip cannot be marked cash; an unpaid trip can, and then can't be prepaid
        r = client.post(f"/api/fleet/orders/{oid}/cash-collected", headers=flt_h)
        assert r.status_code == 400 and "PREPAID" in r.json()["detail"], r.text
        db = _db()
        cod = DispatchOrder(client_id=cli_id, fleet_partner_id=flt_id, cargo_description="Rice",
                            required_vehicle_category=VehicleCategory.TWO_WHEELER, pickup_address="Thamel",
                            pickup_lat=27.71, pickup_lng=85.31, total_distance_km=4, base_freight_tariff=400.0,
                            client_offered_fare_npr=400.0, kwdc_margin_amount=40.0, vat_13_percent=0.0,
                            total_fare_npr=400.0, status=FreightStatus.IN_TRANSIT)
        db.add(cod)
        db.commit()
        cod_id = cod.id
        db.close()
        assert client.post(f"/api/fleet/orders/{cod_id}/cash-collected", headers=oth_h).status_code in (403, 404)
        r = client.post(f"/api/fleet/orders/{cod_id}/cash-collected", headers=flt_h)
        assert r.status_code == 200, r.text
        r = client.post(f"/api/finance/freight/{cod_id}/submit-payment", headers=cli_h, json={"payment_ref": "LATE-REF-1"})
        assert r.status_code == 400 and "cash" in r.json()["detail"], r.text
        cod_row = [s for s in client.get("/api/fleet/earnings", headers=flt_h).json()["settlements"] if s["id"] == cod_id][0]
        assert cod_row["commission_settled"] is False  # partner still owes KTM-WDC the commission on cash trips
        from backend.routers.fleet import _serialize_driver_trip
        db = _db()
        try:
            o2 = db.query(DispatchOrder).get(cod_id)
            fake_drv = type("D", (), {"assigned_vehicle": None, "id": 0, "full_name": "Rider"})()
            o2.client_payment_status = "UNPAID"
            t = _serialize_driver_trip(o2, fake_drv)
            assert t["can_mark_cash"] and "COD" in t["payment_note"]
            o2.client_payment_status = "PAID"
            t = _serialize_driver_trip(o2, fake_drv)
            assert not t["can_mark_cash"] and "do NOT collect" in t["payment_note"]
            db.rollback()
        finally:
            db.close()

        # Client sees statuses + invoices with PDFs
        mine = {o["id"]: o for o in client.get("/api/fleet/client-orders", headers=cli_h).json()}
        assert mine[oid]["client_payment_status"] == "PAID"
        rentals = {r["id"]: r for r in client.get("/api/equipment/my-rentals", headers=cli_h).json()}
        assert rentals[jid]["client_payment_status"] == "PAID"
        invs = client.get("/api/warehouses/my-invoices", headers=cli_h).json()
        kinds = {i["kind"] for i in invs}
        assert {"Freight", "Machinery rental"} <= kinds
        eq_inv = [i for i in invs if i["kind"] == "Machinery rental"][0]
        assert client.get(eq_inv["pdf_url"], headers=cli_h).content.startswith(b"%PDF")
        assert client.get(eq_inv["pdf_url"], headers=oth_h).status_code == 404

        # Fleet earnings: prepaid trip shows no commission due
        earn = client.get("/api/fleet/earnings", headers=flt_h).json()
        row = [s for s in earn["settlements"] if s["id"] == oid][0]
        assert row["commission_settled"] and "PREPAID" in row["status"]

        # Payouts: not payable before the work is done
        pp = {p["id"]: p for p in client.get("/api/finance/partner-payouts?status=DUE", headers=admin_h).json()}
        assert pp[pf_id]["ready"] is False and pp[pe_id]["ready"] is False
        r = client.post("/api/finance/partner-payouts/pay", headers=admin_h,
                        json={"payout_ids": [pf_id], "method": "BANK_TRANSFER", "reference": "NIC-55667"})
        assert r.status_code == 400, r.text
        db = _db()
        db.query(DispatchOrder).get(oid).status = FreightStatus.DELIVERED
        db.query(EquipmentJob).get(jid).status = "COMPLETED"
        db.commit()
        db.close()
        assert client.post("/api/finance/partner-payouts/pay", headers=admin_h,
                           json={"payout_ids": [pf_id, pe_id], "method": "BANK_TRANSFER", "reference": "x"}).status_code == 400
        SENT.clear()
        r = client.post("/api/finance/partner-payouts/pay", headers=admin_h,
                        json={"payout_ids": [pf_id, pe_id], "method": "BANK_TRANSFER", "reference": "NIC-55667"})
        assert r.status_code == 200 and r.json()["amount_npr"] == 38700.0, r.text
        assert any("Payout" in m["subject"] for m in SENT if m["to"] == flt_email)
        assert any("Payout" in m["subject"] for m in SENT if m["to"] == eqo_email)
        led = client.get("/api/finance/ledger", headers=admin_h).json()
        assert {"FREIGHT_FARE", "EQUIPMENT_RENTAL", "FREIGHT_PARTNER_PAYOUT", "EQUIPMENT_PARTNER_PAYOUT"} <= {e["category"] for e in led}
        assert "Freight order" in client.get("/api/finance/export/payouts.csv", headers=admin_h).text

        # Online gateway success path (callback) for a second rental
        from backend.models import PaymentTransaction
        from backend.routers import payments as payments_router
        db = _db()
        try:
            j2 = EquipmentJob(equipment_id=eq_id, client_id=cli_id, duration_type="DAILY", duration_units=1,
                              base_cost_npr=20000.0, platform_fee_npr=2000.0, vat_13_percent=2600.0,
                              total_cost_npr=22600.0, status="CONFIRMED")
            db.add(j2)
            db.flush()
            txn = PaymentTransaction(gateway="KHALTI", purpose="EQUIPMENT_RENTAL", reference_id=j2.id, user_id=cli_id,
                                     amount_npr=22600.0, transaction_uuid=f"KE{j2.id}-{rid}", status="INITIATED",
                                     gateway_mode="sandbox")
            db.add(txn)
            db.commit()
            payments_router._apply_successful_payment(db, txn, "pidx123", {"status": "Completed"})
            db.refresh(j2)
            assert j2.client_payment_status == "PAID" and j2.client_payment_method == "KHALTI"
            assert db.query(PartnerPayout).filter(PartnerPayout.source_key == f"equipment:{j2.id}").count() == 1
        finally:
            db.close()
    finally:
        notification_emails.send_email_via_brevo = original


def test_admin_from_env(monkeypatch):
    import bcrypt
    import backend.models as models
    from backend.auth_utils import verify_password
    from backend.database import sync_master_admin
    rid = random.randint(10000, 99999)
    email = f"real.admin{rid}@example.org"
    monkeypatch.setenv("ADMIN_EMAIL", email.upper())
    monkeypatch.setenv("ADMIN_PASSWORD", "Str0ng#Pass")
    db = _db()
    try:
        sync_master_admin(db, models, bcrypt)   # renames the built-in admin (or creates one)
        db.commit()
        a = db.query(models.User).filter(models.User.email == email).one()
        assert a.role == models.UserRole.SUPERADMIN and verify_password("Str0ng#Pass", a.hashed_password)
        assert db.query(models.User).filter(models.User.email == "admin@kwdc.com.np").first() is None
        r = client.post("/api/auth/login", json={"email": email, "password": "Str0ng#Pass"})
        assert r.status_code == 200, r.text
        # in-app change survives a restart with the same env values
        from backend.auth_utils import get_password_hash
        a.hashed_password = get_password_hash("Changed#2027")
        db.commit()
        sync_master_admin(db, models, bcrypt)
        db.commit()
        assert verify_password("Changed#2027", a.hashed_password)
    finally:
        # put the built-in admin back for other tests in the same DB
        a = db.query(models.User).filter(models.User.email == email).first()
        if a:
            a.email = "admin@kwdc.com.np"
            a.hashed_password = bcrypt.hashpw(b"Admin@123", bcrypt.gensalt()).decode()
            db.commit()
        db.close()


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
