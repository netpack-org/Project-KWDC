"""Partners who do not pay the KTM-WDC commission cannot take new trips or machine jobs."""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.auth_utils import create_access_token
from backend.database import SessionLocal
from backend.main import app
from backend.models import (ClientNotification, DispatchOrder, Driver, EquipmentJob, FreightRateCard, FreightStatus, HeavyEquipment,
                            KycStatus, PlatformConfig, User, UserRole, Vehicle, VehicleCategory)
from backend.services import commission_limit as cl
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def _hdr(u):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(u.id), 'email': u.email, 'role': u.role.value})}"}


def _user(db, key, role, phone, **kw):
    u = User(email=f"{key}@cl.test", phone_number=phone, full_name=key.title(), hashed_password="x", role=role, is_verified=True,
             is_active=True, kyc_status=KycStatus.VERIFIED, **kw)
    db.add(u)
    db.flush()
    return u


def _trip(db, cli, boss=None, fee=0.0, days_ago=0, status=FreightStatus.DELIVERED, **kw):
    o = DispatchOrder(client_id=cli.id, fleet_partner_id=boss.id if boss else None, cargo_description="Rice", pickup_address="Kalimati", pickup_lat=27.7, pickup_lng=85.3,
                      required_vehicle_category=VehicleCategory.MINI_TRUCK, total_distance_km=5, base_freight_tariff=fee * 10 or 2000,
                      kwdc_margin_amount=fee, vat_13_percent=0, total_fare_npr=fee * 10 or 2000, status=status,
                      delivered_at=datetime.utcnow() - timedelta(days=days_ago) if status == FreightStatus.DELIVERED else None, **kw)
    db.add(o)
    db.flush()
    return o


def test_commission_limit():
    adm = admin_headers()
    db = SessionLocal()
    cli = _user(db, "clcli", UserRole.COMMERCIAL_CLIENT, "9811150001")
    boss = _user(db, "clboss", UserRole.FLEET_PARTNER, "9811150002", fleet_operator_type="COMMERCIAL_3PL")
    solo = _user(db, "clsolo", UserRole.FLEET_PARTNER, "9811150003", fleet_operator_type="INDEPENDENT_OWNER")
    eqo = _user(db, "cleq", UserRole.EQUIPMENT_OWNER, "9811150004")
    vs = {}
    for u, plate in ((boss, "BA 1 CL 11"), (solo, "BA 1 CL 22")):
        v = Vehicle(fleet_partner_id=u.id, license_plate=plate, category=VehicleCategory.MINI_TRUCK, model_name="Tata", bluebook_number=plate, is_verified=True,
                    is_available=True, payload_capacity_kg=3000)
        db.add(v)
        db.flush()
        db.add(FreightRateCard(owner_id=u.id, vehicle_category="MINI_TRUCK", min_fare_npr=1000, min_km=3, per_km_npr=50))
        db.add(Driver(fleet_partner_id=u.id, full_name=u.full_name, phone_number=u.phone_number if u is solo else "9811150009",
                      license_number=plate, citizenship_no=plate, login_pin="4826", assigned_vehicle_id=v.id, kyc_status=KycStatus.VERIFIED, is_active=True))
        vs[u.id] = v.id
    db.commit()
    cfg = db.query(PlatformConfig).first()
    assert cfg.commission_grace_days == 15 and cfg.commission_rule_from
    rules_url = "/api/finance/commission-limits/rules"
    set_rules = lambda days=15, who=adm, **ch: client.put(rules_url, headers=who, json={"limits": {**cl.DEFAULT_LIMITS, **ch}, "grace_days": days})
    # By size: a bike has a small limit, a trailer a big one; approved vehicles are added up, unapproved ones are not
    d = cl.DEFAULT_LIMITS
    assert d["TWO_WHEELER"] < d["THREE_WHEELER"] < d["MINI_TRUCK"] < d["MEDIUM_PICKUP"] < d["SIX_WHEELER"] < d["TEN_WHEELER"] < d["CONTAINER_TRAILER"]
    many = _user(db, "clmany", UserRole.FLEET_PARTNER, "9811150010")
    of = lambda: cl.status_for(db, "FLEET", many.id)["limit_npr"]
    put = lambda cat, ok: db.add(Vehicle(fleet_partner_id=many.id, license_plate=f"{cat}{ok}", category=cat, model_name="x", bluebook_number="x",
                                         payload_capacity_kg=100, is_verified=ok))
    put(VehicleCategory.TWO_WHEELER, True)
    db.commit()
    assert of() == 500
    put(VehicleCategory.CONTAINER_TRAILER, False)
    db.commit()
    assert of() == 500
    put(VehicleCategory.CONTAINER_TRAILER, True)
    db.commit()
    assert of() == 25500
    assert set_rules(MINI_TRUCK=5000).status_code == 200      # the rest of this test uses Rs. 5,000 for a mini truck
    cfg.commission_rule_from = datetime.utcnow() - timedelta(days=100)
    db.commit()
    H, C = _hdr(boss), _hdr(cli)
    limit = lambda h=H: client.get("/api/fleet/earnings", headers=h).json()["commission_limit"]
    quote = lambda: {o["vehicle_id"] for o in client.post("/api/freight/quote", headers=C, json={
        "required_vehicle_category": "MINI_TRUCK", "cargo_weight_kg": 500, "distance_km": 5}).json()["options"]}

    # Only delivered, unpaid, not prepaid trips are owed
    _trip(db, cli, boss, 3000)
    _trip(db, cli, boss, 9000, status=FreightStatus.IN_TRANSIT).vehicle_id = None
    _trip(db, cli, boss, 9000, status=FreightStatus.CANCELLED)
    _trip(db, cli, boss, 9000, client_payment_status="PAID")
    _trip(db, cli, boss, 9000, client_payment_status="SUBMITTED")
    _trip(db, cli, boss, 9000, commission_settled=True)
    db.commit()
    s = limit()
    assert (s["due_npr"], s["state"], s["used_percent"]) == (3000, "OK", 60), s
    assert {vs[boss.id], vs[solo.id]} <= quote()
    # exactly the limit is still allowed, with a warning; one rupee more is not
    t = _trip(db, cli, boss, 2000)
    db.commit()
    assert limit()["state"] == "NEAR" and vs[boss.id] in quote()
    t.kwdc_margin_amount = 2001
    db.commit()
    s = limit()
    assert s["blocked"] and s["reason"] == "MONEY"

    # Stopped: not offered to clients, cannot accept or bid; the client only hears "choose another"
    assert vs[boss.id] not in quote() and vs[solo.id] in quote()
    open_o = _trip(db, cli, status=FreightStatus.REQUESTED)
    open_o.cargo_description = "50 bags rice 1000 kg, call 98511-23456"
    db.commit()
    # The ride is still seen, but it cannot be accepted and no phone number is shown
    see = lambda h: next(o for o in client.get("/api/fleet/dispatch-orders", headers=h).json() if o["id"] == open_o.id)
    assert see(H)["accept_stopped"] and see(H)["cargo_description"] == "50 bags rice 1000 kg, call (number hidden)"
    assert "accept_stopped" not in see(_hdr(many)) and "98511-23456" in see(_hdr(many))["cargo_description"]
    r = client.post(f"/api/fleet/dispatch-orders/{open_o.id}/accept", headers=H)
    assert r.status_code == 403 and "5,001" in r.json()["detail"]
    r = client.post(f"/api/fleet/dispatch-orders/{open_o.id}/counter-offer", headers=H, json={"offered_fare_npr": 2500})
    assert r.status_code == 400      # no bargaining for anybody
    comp = client.post("/api/fleet/driver/login", json={"phone_number": "9811150009", "pin": "4826"}).json()["access_token"]
    jobs = client.get("/api/fleet/driver/available-jobs", headers={"Authorization": f"Bearer {comp}"}).json()
    assert jobs["not_bookable"] == "COMPANY_FEE_DUE" and "commission_limit" not in jobs    # no amounts for company drivers
    booking = _trip(db, cli, status=FreightStatus.REQUESTED, pricing_mode="RATE_CARD", offer_state="WAITING",
                    offered_vehicle_id=vs[boss.id], offer_expires_at=datetime.utcnow() + timedelta(minutes=5))
    db.commit()
    jobs = client.get("/api/fleet/driver/available-jobs", headers={"Authorization": f"Bearer {comp}"}).json()["jobs"]
    assert jobs and all(j["accept_stopped"] for j in jobs)
    r = client.post(f"/api/fleet/driver/jobs/{booking.id}/accept", headers={"Authorization": f"Bearer {comp}"})
    assert r.status_code == 403 and "manager" in r.json()["detail"]
    # A trip already on the road can be finished, and the partner is told once
    road = _trip(db, cli, boss, 100, status=FreightStatus.IN_TRANSIT)
    db.commit()
    assert client.post(f"/api/fleet/dispatch-orders/{road.id}/status?status_str=delivered", headers=H).status_code == 200
    # Nobody can finish another owner's trip, and a finished trip cannot be reopened to lose its commission
    st = lambda o, to, h: client.post(f"/api/fleet/dispatch-orders/{o.id}/status?status_str={to}", headers=h).status_code
    other = _trip(db, cli, boss, 0, status=FreightStatus.IN_TRANSIT)
    db.commit()
    assert st(other, "delivered", _hdr(many)) == 403 and st(open_o, "delivered", _hdr(many)) == 403
    assert st(road, "in_transit", H) == 409 and st(road, "cancelled", H) == 409
    d_id = db.query(Driver).filter(Driver.fleet_partner_id == boss.id).first().id
    assert client.post(f"/api/fleet/dispatch-orders/{road.id}/assign?vehicle_id={vs[boss.id]}&driver_id={d_id}", headers=H).status_code == 409
    cl.daily_reminders(db)
    cl.daily_reminders(db)
    assert db.query(ClientNotification).filter_by(user_id=boss.id, event_type="COMMISSION_LIMIT").count() == 1

    # Reporting the payment opens the account while it is checked
    pay = lambda ref: client.post(f"/api/fleet/commission/settle?payment_ref={ref}", headers=H).json()
    p = pay("BANK-0001")
    assert p["amount_npr"] == 5101
    s = limit()
    assert s["state"] == "OK" and s["checking_npr"] == 5101 and s["to_pay_npr"] == 0
    # Not found in the bank: stopped again, and a second report does not open it before it is confirmed
    verify = lambda pid, ok: client.post("/api/finance/verify", headers=adm, json={"kind": "COMMISSION", "id": pid, "approve": ok, "note": "-"})
    assert verify(p["commission_payment_id"], False).status_code == 200
    assert limit()["blocked"]
    p = pay("BANK-0002")
    assert limit()["blocked"]
    assert verify(p["commission_payment_id"], True).status_code == 200
    s = limit()
    assert s["state"] == "OK" and s["due_npr"] == 0
    assert client.post(f"/api/fleet/dispatch-orders/{open_o.id}/accept", headers=H).status_code == 200

    # Days: a small amount unpaid too long also stops the owner-driver; old debts count from the day the rule began
    old = _trip(db, cli, solo, 200, days_ago=20)
    db.commit()
    S = _hdr(solo)
    assert limit(S)["blocked"] and limit(S)["reason"] == "DAYS"
    cfg.commission_rule_from = datetime.utcnow()
    db.commit()
    assert limit(S)["state"] == "OK" and limit(S)["days_left"] >= 14
    cfg.commission_rule_from = datetime.utcnow() - timedelta(days=100)
    db.commit()
    d = client.post("/api/fleet/driver/login", json={"phone_number": "9811150003", "pin": "4826"}).json()["access_token"]
    dh = {"Authorization": f"Bearer {d}"}
    assert client.get("/api/fleet/driver/available-jobs", headers=dh).json()["commission_limit"]["blocked"]
    assert client.get("/api/fleet/driver/earnings", headers=dh).json()["commission_due_npr"] == 200
    o2 = _trip(db, cli, status=FreightStatus.REQUESTED)
    db.commit()
    assert client.post(f"/api/fleet/driver/jobs/{o2.id}/accept", headers=dh).status_code == 403
    r = client.post("/api/fleet/independent/delete-account", headers=dh, json={"confirm": "DELETE", "pin": "4826"})
    assert r.status_code == 409 and "commission" in r.json()["detail"]

    # Admin: list, extra days, own limit, general rule
    lst = client.get("/api/finance/commission-limits", headers=adm).json()
    assert lst["blocked"] == 1 and lst["partners"][0]["partner_id"] == solo.id
    one = f"/api/finance/commission-limits/partners/{solo.id}"
    assert client.put(one, headers=adm, json={"extra_days": 3}).json()["status"]["state"] == "OK"
    assert client.put(one, headers=adm, json={}).json()["status"]["blocked"]
    old.delivered_at = datetime.utcnow()
    db.commit()
    assert not limit(S)["blocked"]
    assert client.put(one, headers=adm, json={"limit_npr": 100}).json()["status"]["blocked"]
    client.put(one, headers=adm, json={})
    assert set_rules(MINI_TRUCK=0).status_code == 200
    assert limit(S)["blocked"]                      # 0 = pay after every trip
    assert set_rules(MINI_TRUCK=-1).status_code == 400
    assert client.put(one, headers=H, json={"limit_npr": 1}).status_code == 403
    assert client.put(rules_url, headers=adm, json={"limits": {"MINI_TRUCK": 1}, "grace_days": 15}).status_code == 400
    set_rules(MINI_TRUCK=5000)
    fin = _user(db, "clfin", UserRole.SUPERADMIN, "9811150005", admin_scope="FINANCE")
    ops = _user(db, "clops", UserRole.SUPERADMIN, "9811150006", admin_scope="OPERATIONS")
    db.commit()
    assert client.put(one, headers=_hdr(fin), json={}).status_code == 200
    assert client.put(one, headers=_hdr(ops), json={}).status_code == 403
    assert set_rules(who=_hdr(fin)).status_code == 403

    # Machines work the same way
    e = [HeavyEquipment(owner_id=eqo.id, equipment_type="Forklift", model_name=f"FL{i}", capacity_ton=3, daily_rate_npr=210000,
                        monthly_rate_npr=100000, is_approved=True, is_available=True, location_city="Kathmandu") for i in (1, 2)]
    db.add_all(e)
    db.commit()
    book = lambda i: client.post("/api/equipment/book", headers=C, json={"equipment_id": e[i].id, "duration_type": "DAILY",
                                                                        "duration_units": 1, "site_address": "Balaju"})
    job = book(0).json()["job_id"]
    E = _hdr(eqo)
    assert client.get("/api/equipment/my-fleet", headers=E).json()["commission_limit"]["due_npr"] == 0
    assert client.post(f"/api/equipment/jobs/{job}/status?status_str=COMPLETED", headers=E).status_code == 200
    assert client.get("/api/equipment/my-fleet", headers=E).json()["commission_limit"]["blocked"]
    db.expire_all()
    assert db.get(EquipmentJob, job).completed_at
    assert e[1].id not in [x["id"] for x in client.get("/api/equipment/catalog").json()]
    assert book(1).status_code == 409
    assert client.post("/api/equipment/commission/settle?payment_ref=ESEWA-1", headers=E).status_code == 200
    assert book(1).status_code == 200
    db.close()


def test_deposit():
    from backend.models import FinanceEntry, PartnerDepositEntry
    from backend.services import finance_service, partner_deposit
    adm = admin_headers()
    db = SessionLocal()
    cli = _user(db, "dpcli", UserRole.COMMERCIAL_CLIENT, "9811160001")
    boss = _user(db, "dpboss", UserRole.FLEET_PARTNER, "9811160002")
    db.commit()
    H = _hdr(boss)
    add = lambda amt, ref, h=H: client.post("/api/finance/deposit", headers=h, json={"amount_npr": amt, "payment_ref": ref})
    lim = lambda: client.get("/api/fleet/earnings", headers=H).json()["commission_limit"]
    entry = lambda ref: db.query(PartnerDepositEntry).filter_by(reference=ref).order_by(PartnerDepositEntry.id.desc()).first().id
    verify = lambda i, ok=True: client.post("/api/finance/verify", headers=adm, json={"kind": "DEPOSIT", "id": i, "approve": ok})
    finish = lambda o: client.post(f"/api/fleet/dispatch-orders/{o.id}/status?status_str=delivered", headers=H)

    old = _trip(db, cli, boss, 300, days_ago=2)          # owed before the deposit
    db.commit()
    assert add(50, "DEP-0000").status_code == 400 and add(500, "x").status_code == 400
    assert add(500, "DEP-CLI", _hdr(cli)).status_code == 403
    assert add(1000, "DEP-0001").status_code == 200 and add(1000, "dep-0001").status_code == 409     # same reference twice
    s = lim()
    assert s["deposit"]["balance_npr"] == 0 and s["deposit"]["checking_npr"] == 1000 and s["due_npr"] == 300   # not usable before it is checked
    assert any(p["kind"] == "DEPOSIT" for p in client.get("/api/finance/pending", headers=adm).json())
    assert verify(entry("DEP-0001")).status_code == 200 and verify(entry("DEP-0001")).status_code == 400
    s = lim()
    assert s["deposit"]["balance_npr"] == 700 and s["due_npr"] == 0       # the old commission was cut first

    # Each finished trip is cut once; accepting costs nothing
    t = _trip(db, cli, boss, 200, status=FreightStatus.IN_TRANSIT)
    db.commit()
    assert lim()["deposit"]["balance_npr"] == 700
    assert finish(t).status_code == 200 and finish(t).status_code == 200
    s = lim()
    assert s["deposit"]["balance_npr"] == 500 and s["due_npr"] == 0
    assert s["deposit"]["history"][0]["amount_npr"] == -200 and s["deposit"]["history"][0]["job"] == f"FRT-2083-{t.id:04d}"
    # A prepaid trip is not cut; a trip the deposit cannot cover stays owed and the deposit is untouched
    assert finish(_mk(db, cli, boss, 100, client_payment_status="PAID")).status_code == 200
    big = _mk(db, cli, boss, 900)
    assert finish(big).status_code == 200
    s = lim()
    assert s["deposit"]["balance_npr"] == 500 and s["due_npr"] == 900
    # More deposit pays it
    add(600, "DEP-0002")
    verify(entry("DEP-0002"))
    s = lim()
    assert s["deposit"]["balance_npr"] == 200 and s["due_npr"] == 0
    # The client pays KTM-WDC after the trip: commission comes from that money, so the cut is given back, once
    db.expire_all()
    for _ in range(2):
        finance_service.confirm_service_payment(db, "FREIGHT", db.get(DispatchOrder, big.id), method="BANK", reference="CLI-1")
        db.commit()
    assert lim()["deposit"]["balance_npr"] == 1100
    # Not found in the bank: nothing added, and the reference may be sent again
    add(400, "DEP-0003")
    assert verify(entry("DEP-0003"), False).status_code == 200
    assert lim()["deposit"]["balance_npr"] == 1100 and add(400, "DEP-0003").status_code == 200
    verify(entry("DEP-0003"), False)
    # Giving money back
    back = lambda amt, h=adm: client.post(f"/api/finance/deposits/{boss.id}/refund", headers=h, json={"amount_npr": amt, "payment_ref": "OUT-0001"})
    assert back(1200).status_code == 400 and back(100, H).status_code == 403
    r = client.get("/api/finance/commission-limits", headers=adm).json()
    assert next(p for p in r["partners"] if p["partner_id"] == boss.id)["deposit_npr"] == 1100
    assert back(1100).status_code == 200 and lim()["deposit"]["balance_npr"] == 0
    cash = {(e.direction, e.category): e.amount_npr for e in db.query(FinanceEntry).filter(FinanceEntry.party_user_id == boss.id)
            .filter(FinanceEntry.reference.in_(["DEP-0001", "OUT-0001"]))}
    assert cash == {("IN", "PARTNER_DEPOSIT"): 1000, ("OUT", "PARTNER_DEPOSIT_REFUND"): 1100}
    db.close()


def _mk(db, cli, boss, fee, **kw):
    o = _trip(db, cli, boss, fee, status=FreightStatus.IN_TRANSIT, **kw)
    db.commit()
    return o
