"""Every important event reaches the phone of the person it is about (follow-up of test_phone_push.py)."""
from datetime import datetime, timedelta

import pytest

from backend.database import SessionLocal
from backend.models import (BookingStatus, ClientNotification, DispatchOrder, Driver, EquipmentJob, FreightStatus, GatePass, HeavyEquipment,
                            InsuranceClaim, LeaseBill, StockInsurancePolicy, User, UserRole, Vehicle, Warehouse, WarehouseActivityLog,
                            WarehouseChangeRequest, WarehouseInchargeAssignment, WarehouseRequest)
from backend.services import push_service
from tests import test_phone_push as base
from tests.test_phone_push import S, c, expo, tok, user_headers  # noqa: F401

U = {}


def setup_module():
    base.setup_module()
    db = SessionLocal()
    wh = db.get(Warehouse, S["wh"])
    for name, role in (("client", UserRole.COMMERCIAL_CLIENT), ("fleet", UserRole.FLEET_PARTNER), ("mach", UserRole.EQUIPMENT_OWNER)):
        U[name] = db.query(User).filter(User.role == role).order_by(User.id.desc()).first().id
    U["owner"], U["boss"] = wh.owner_id, S["boss"]
    v = db.query(Vehicle).filter(Vehicle.fleet_partner_id.isnot(None), Vehicle.removed_at.is_(None)).first()
    d1, d2 = [d for d in db.query(Driver).filter(Driver.is_active.is_(True)).all()][:2]
    U["fleet"] = v.fleet_partner_id
    U.update(vehicle=v.id, d1=d1.id, d2=d2.id)
    for n in ("client", "owner", "fleet", "mach"):
        push_service.save_token(db, tok(n), user_id=U[n])
    push_service.save_token(db, tok("d1"), driver_id=d1.id)
    push_service.save_token(db, tok("d2"), driver_id=d2.id)
    b = WarehouseRequest(client_id=U["client"], warehouse_id=wh.id, requested_sqft=500, allocated_billed_sqft=500, status=BookingStatus.ACTIVE_LEASED,
                         lease_start_date=datetime.utcnow() - timedelta(days=28, hours=1), lease_end_date=datetime.utcnow() + timedelta(days=90),
                         booking_duration_type="MONTHLY", total_monthly_bill=20000, monthly_base_rent=17000, kwdc_margin_amount=1700, vat_13_percent=2300, advance_payment_status="PAID")
    db.add(b)
    p = StockInsurancePolicy(client_id=U["client"], warehouse_id=wh.id, policy_number="P-PUSH-1", status="ACTIVE_INSURED", declared_valuation_npr=500000,
                             commodity_type="Rice", stock_manifest_summary="Rice", coverage_end_date=datetime.utcnow() + timedelta(days=200))
    db.add(p)
    db.commit()
    U["lease"], U["policy"] = b.id, p.id
    db.close()


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def got(expo):  # noqa: F811
    """got('client') -> titles that person's phone received since the last call to got.clear()."""
    def titles(name):
        return " | ".join(m["title"] for m in expo["sent"] if m["to"] == tok(name))
    titles.clear = expo["sent"].clear
    titles.all = lambda: expo["sent"]
    return titles


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def test_rent_reminders_and_late_rent(got, db):
    from backend.services.notification_emails import run_daily_email_reminders
    from backend.services.overdue_monitor import push_lien_notification
    now = datetime.utcnow()
    run_daily_email_reminders(db, now)
    assert "New rent bill: Rs. 20,000" in got("client")
    got.clear()
    run_daily_email_reminders(db, now)                                   # the same day again: silent
    assert got("client") == ""
    bill = db.query(LeaseBill).filter(LeaseBill.booking_id == U["lease"]).first()
    run_daily_email_reminders(db, bill.due_date.replace(hour=1))
    assert "Rent is due today" in got("client")
    got.clear()
    b = db.get(WarehouseRequest, U["lease"])
    run_daily_email_reminders(db, b.lease_end_date - timedelta(days=7))
    assert "Your lease ends in 7 days" in got("client") and "A lease ends in 7 days" in got("owner")
    got.clear()
    push_lien_notification(db, b, "PAYMENT_DUE")
    push_lien_notification(db, b, "GATE_FROZEN_5_DAYS")
    assert got("client") == "Your rent is late | Your goods are locked: rent not paid" and "Do not let this client" in got("boss")
    b.is_gate_frozen, b.advance_payment_status, b.overdue_since = False, "PAID", None
    db.commit()


def test_client_changes_a_lease(got):
    ok(c.post(f"/api/warehouses/bookings/{U['lease']}/modify", headers=_h("client"), json={"action": "RENEW", "extra_duration_value": 1, "duration_type": "MONTHLY"}))
    assert "a longer lease" in got("owner")


def _h(name):
    s = SessionLocal()
    h = user_headers(s.get(User, U[name]))
    s.close()
    return h


def test_incharge_hears_about_trucks_duty_and_handover(got, db):
    r = c.post("/api/incharge/gate-pass", headers=_h("client"), json={"warehouse_id": S["wh"], "pass_type": "INWARD", "vehicle_plate": "Ba 2 Kha 77",
               "driver_name": "Ram", "unit_type": "PALLET", "scanned_units_count": 4, "booking_id": U["lease"]})
    if r.status_code == 200:
        assert "Truck coming to bring goods in" in got("boss") and "New gate pass" in got("guard0")
        gid = r.json().get("gate_pass_id") or r.json().get("pass_id") or db.query(GatePass).order_by(GatePass.id.desc()).first().id
    else:
        pytest.fail(r.text)
    got.clear()
    ok(c.post(f"/api/guard/passes/{gid}/decide", headers=S["h"][0], json={"decision": "ALLOW"}))
    assert "Your truck has arrived" in got("client") and "truck let in" in got("boss")
    got.clear()
    other = db.query(Warehouse).filter(Warehouse.id != S["wh"]).first()
    ok(c.put(f"/api/admin/incharges/{S['boss']}/warehouses", headers=S["adm"], json={"warehouse_ids": [S["wh"], other.id]}))
    assert got("boss") == "New warehouse for you"
    got.clear()
    ok(c.put(f"/api/admin/incharges/{S['boss']}/warehouses", headers=S["adm"], json={"warehouse_ids": [S["wh"]]}))
    assert got("boss") == "Warehouse taken off your list"
    got.clear()
    two = User(email="ic_two@kwdc.com.np", phone_number="+977-9800011133", full_name="Second In-charge", role=UserRole.WAREHOUSE_INCHARGE, hashed_password="x", is_verified=True)
    db.add(two)
    db.flush()
    db.add(WarehouseInchargeAssignment(warehouse_id=S["wh"], incharge_id=two.id, is_active=True))
    db.commit()
    push_service.save_token(db, tok("two"), user_id=two.id)
    ok(c.post("/api/incharge/handovers", headers=S["boss_h"], json={"warehouse_id": S["wh"], "notes": "Gate 2 lock is weak"}))
    assert "Handover note" in got("two") and got("boss") == ""


def test_problems_and_replies(got, db):
    ok(c.post("/api/incharge/incident-report", headers=S["boss_h"], json={"warehouse_id": S["wh"], "incident_category": "Water leak", "severity": "major", "description": "Roof"}))
    assert "Water leak" in got("owner")
    log = WarehouseActivityLog(warehouse_id=S["wh"], incharge_id=S["boss"], log_type="DAILY", summary="x", detailed_notes="x")
    db.add(log)
    db.commit()
    ok(c.post(f"/api/admin/incharge-logs/{log.id}/feedback", headers=S["adm"], params={"feedback": "Good work"}))
    assert "replied to your report" in got("boss")


def test_sos_from_either_button_rings_everybody(got, db):
    """Asked for on 31 Dec 2026: client, owner, in-charge and guard, whether a guard or an in-charge presses."""
    push_service.save_token(db, tok("client"), user_id=U["client"], app="client")
    push_service.save_token(db, tok("owner"), user_id=U["owner"], app="client")
    away = User(email="away_client@kwdc.com.np", phone_number="+977-9800011155", full_name="Away Client", role=UserRole.COMMERCIAL_CLIENT, hashed_password="x", is_verified=True)
    db.add(away)
    db.commit()
    push_service.save_token(db, tok("away"), user_id=away.id, app="client")           # a client with nothing in this warehouse
    far = User(email="far_boss@kwdc.com.np", phone_number="+977-9800011166", full_name="Far In-charge", role=UserRole.WAREHOUSE_INCHARGE, hashed_password="x", is_verified=True)
    past = User(email="past_boss@kwdc.com.np", phone_number="+977-9800011177", full_name="Past In-charge", role=UserRole.WAREHOUSE_INCHARGE, hashed_password="x", is_verified=True)
    db.add_all([far, past])
    db.flush()
    other = db.query(Warehouse).filter(Warehouse.id != S["wh"]).first()
    db.add(WarehouseInchargeAssignment(warehouse_id=other.id, incharge_id=far.id, is_active=True))
    db.add(WarehouseInchargeAssignment(warehouse_id=S["wh"], incharge_id=past.id, is_active=False))      # was moved away from here
    db.commit()
    push_service.save_token(db, tok("far"), user_id=far.id, app="ops")
    push_service.save_token(db, tok("past"), user_id=past.id, app="ops")
    who = ("client", "owner", "boss", "guard0", "guard1")
    for sender, path, h, body in (("guard0", "/api/guard/sos", S["h"][0], {"kind": "OTHER"}),
                                  ("boss", "/api/incharge/sos", S["boss_h"], {"kind": "OTHER", "warehouse_id": S["wh"]})):
        got.clear()
        r = ok(c.post(path, headers=h, json=body))
        rung = {n for n in who if got(n)}
        assert rung == set(who) - {sender}, (sender, rung)
        assert got("away") == got("guard2") == got("far") == got("past") == ""        # nobody from another warehouse
        assert all(m["channelId"] == "sos" and m["sound"] == "sos_alarm.wav" for m in got.all())
        told = " ".join(m["body"] for m in got.all() if m["to"] == tok("client"))
        assert "emergency" in told and "98" not in told and "Push In-charge" not in told          # no staff names or numbers for clients
        got.clear()
        ok(c.post(f"{path}/{r['incident_id']}/details", headers=h, json={"kind": "FIRE", "note": "Store 2"}))
        assert "Fire" in got("client") and got(sender) == "" and all(m["channelId"] == "default" for m in got.all())
        assert {n for n in who if got(n)} == set(who) - {sender}
        assert got("away") == got("guard2") == got("far") == got("past") == ""


def test_owner_requests(got, db):
    q = WarehouseChangeRequest(warehouse_id=S["wh"], owner_id=U["owner"], request_type="RATE_REVISION", requested_rate_per_sqft=55, reason_note="Higher costs", status="PENDING_REVIEW")
    db.add(q)
    db.commit()
    ok(c.post(f"/api/admin/change-requests/{q.id}/process", headers=S["adm"], json={"status": "APPROVED"}))
    ok(c.post(f"/api/admin/maintenance-holds/{S['wh']}/action", headers=S["adm"], json={"action": "RELEASE"}))
    assert "Request approved" in got("owner") and "open again" in got("owner")


def test_insurance_claim(got, db):
    cl = InsuranceClaim(policy_id=U["policy"], client_id=U["client"], warehouse_id=S["wh"], claim_number="CLM-T-1", incident_type="FIRE", incident_date="2026-12-01",
                        claim_amount_npr=1000, description="x", status="SUBMITTED")
    db.add(cl)
    db.commit()
    ok(c.post(f"/api/insurance/admin/claims/{cl.id}/process", headers=S["adm"], json={"status": "APPROVED", "approved_payout_npr": 900}))
    assert "CLM-T-1 is approved" in got("client")


def test_vehicle_machine_and_commission(got, db):
    v = db.get(Vehicle, U["vehicle"])
    v.is_verified = False
    e = db.query(HeavyEquipment).filter(HeavyEquipment.owner_id == U["mach"]).first()
    if e is None:
        e = db.query(HeavyEquipment).first()
        push_service.save_token(db, tok("mach"), user_id=e.owner_id)
    e.is_approved = False
    db.commit()
    plate, model, eid, mach = v.license_plate, e.model_name, e.id, e.owner_id
    ok(c.post(f"/api/admin/vehicles/{v.id}/verify", headers=S["adm"]))
    ok(c.post(f"/api/admin/vehicles/{v.id}/verify", headers=S["adm"]))                   # pressed twice: told once
    assert got("fleet") == f"{plate} is approved"
    ok(c.post(f"/api/equipment/admin/{eid}/approve", headers=S["adm"]))
    assert got("mach") == f"{model} is approved"
    got.clear()
    ok(c.put(f"/api/finance/commission-limits/partners/{U['fleet']}", headers=S["adm"], json={"limit_npr": 9000, "extra_days": 3}))
    assert "commission limit was changed" in got("fleet")
    got.clear()
    j = EquipmentJob(equipment_id=eid, client_id=U["client"], duration_type="DAILY", duration_units=1, site_address="Kalanki", base_cost_npr=1, platform_fee_npr=0,
                     vat_13_percent=0, total_cost_npr=1, status="CONFIRMED")
    db.add(j)
    db.commit()
    jid = j.id
    s = SessionLocal()
    h = user_headers(s.get(User, mach))
    s.close()
    ok(c.post(f"/api/equipment/jobs/{jid}/status", params={"status_str": "IN_PROGRESS"}, headers=h))
    assert "work has started" in got("client")


def test_trips(got, db):
    o = DispatchOrder(client_id=U["client"], fleet_partner_id=U["fleet"], vehicle_id=U["vehicle"], driver_id=U["d1"], cargo_description="Rice",
                      pickup_address="Balkhu", pickup_lat=27.7, pickup_lng=85.3, base_freight_tariff=5000, kwdc_margin_amount=500, vat_13_percent=0, total_fare_npr=5000, status=FreightStatus.ASSIGNED)
    db.add(o)
    db.commit()
    oid = o.id
    from backend.routers.fleet import start_driver_trip
    start_driver_trip(oid, db.get(Driver, U["d1"]), db)
    assert "trip started" in got("fleet") and "On the road" in got("client")
    assert [m["channelId"] for m in got.all() if m["to"] == tok("client")] == ["trips"]
    got.clear()
    ok(c.post(f"/api/fleet/orders/{oid}/reassign", headers=_h("fleet"), json={"new_vehicle_id": U["vehicle"], "new_driver_id": U["d2"], "breakdown_reason": "Engine"}))
    assert got("d2") == "New trip for you" and "another driver" in got("d1") and "another truck" in got("client")
    got.clear()
    db.expire_all()
    o = db.get(DispatchOrder, oid)
    o.status = FreightStatus.CANCELLED
    db.commit()
    assert "is cancelled" in got("d2") and "is cancelled" in got("fleet")
    assert [m["channelId"] for m in got.all() if m["to"] == tok("client")] == ["default"]          # this one rings


def test_a_driver_with_their_own_truck_gets_the_owner_messages(got, db):
    u = User(email="self_drv@kwdc.com.np", phone_number="+977-9800011144", full_name="Self Driver", role=UserRole.FLEET_PARTNER, hashed_password="x",
             is_verified=True, fleet_operator_type="INDEPENDENT_OWNER")
    db.add(u)
    db.flush()
    d = Driver(fleet_partner_id=u.id, full_name="Self Driver", phone_number="+977-9800011144", license_number="L-SELF-1", citizenship_no="C-1")
    db.add(d)
    db.commit()
    push_service.save_token(db, tok("self"), driver_id=d.id)
    ok(c.put(f"/api/finance/commission-limits/partners/{u.id}", headers=S["adm"], json={"extra_days": 5}))
    assert got("self") == "Your commission limit was changed"
    got.clear()                                                          # the same news for both of their roles rings once, and opens the jobs tab
    push_service.queue_push(db, "New job", "x", user_ids=[u.id], data={"event_type": "FREIGHT_NEW_JOB"})
    push_service.queue_push(db, "New job", "x", driver_ids=[d.id], data={"kind": "job"})
    db.commit()
    assert [m["data"] for m in got.all() if m["to"] == tok("self")] == [{"kind": "job"}]


def test_everything_is_also_under_the_bell(db):
    kinds = {r[0] for r in db.query(ClientNotification.event_type).distinct()}
    assert {"RENT_PAYMENT_DUE", "RENT_PAYMENT_LATE", "LEASE_ENDING", "GATE_PASS_NEW", "SITE_ASSIGNED", "INCIDENT", "INSURANCE_CLAIM", "VEHICLE_APPROVED",
            "MACHINE_APPROVED", "EQUIPMENT_IN_PROGRESS", "FREIGHT_CANCELLED"} <= kinds
