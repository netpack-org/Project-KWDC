"""
The client only says what they need and sees an estimated fare. Every owner and driver with a matching free vehicle
sees the job; the first to accept gets it at that fare. No bargaining. (User decision, 2026-12-29.)
"""
import re

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import (DispatchOrder, Driver, FreightRateCard, FreightStatus, GatePass, KycStatus, User, Vehicle, VehicleCategory,
                            Warehouse)
from backend.routers import freight_rates as fr
from backend.services import push_service
from tests.test_owner_fares import _login, _order
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_first_to_accept_gets_the_job(monkeypatch):
    sent = []
    real = push_service.queue_push
    monkeypatch.setattr(push_service, "queue_push", lambda db, title, body, **k: (sent.append((title, k)), real(db, title, body, **k)))
    adm = admin_headers()
    client.request("DELETE", "/api/admin/test-data", headers=adm)
    txt = client.post("/api/admin/test-data", headers=adm).json()["logins_text"]
    pw = re.search(r"Password for every email login: (\S+)", txt).group(1)
    pin = re.search(r"PIN for every mobile login: (\d+)", txt).group(1)
    db = SessionLocal()
    for u in db.query(User).filter(User.email.like("ktmtest.%")).all():
        u.kyc_status, u.is_verified = KycStatus.VERIFIED, True
    for d in db.query(Driver).all():
        d.kyc_status = KycStatus.VERIFIED
    db.commit()
    assert client.post("/api/admin/test-data/more", headers=adm).status_code == 200
    db.expire_all()
    db.query(Vehicle).update({"is_verified": False}, synchronize_session=False)       # only the three below count
    db.commit()

    # A company with a mini truck (driver on it) and a bike, and an owner-driver with a mini truck
    drivers = [d for d in db.query(Driver).filter(Driver.is_active == True, Driver.assigned_vehicle_id.isnot(None)).all()  # noqa: E712
               if (d.fleet_partner.email or "").startswith("ktmtest.")]
    solo = next(d for d in drivers if d.fleet_partner.fleet_operator_type == "INDEPENDENT_OWNER")
    co = next(d for d in drivers if d.fleet_partner.fleet_operator_type == "COMMERCIAL_3PL")
    boss = co.fleet_partner
    db.query(DispatchOrder).filter(DispatchOrder.status != FreightStatus.DELIVERED).update({"status": FreightStatus.CANCELLED}, synchronize_session=False)
    for v in (solo.assigned_vehicle, co.assigned_vehicle):
        v.category, v.payload_capacity_kg, v.is_verified, v.is_available = VehicleCategory.MINI_TRUCK, 1500, True, True
        v.fuel_type = "DIESEL"
    bike = next(v for v in db.query(Vehicle).filter(Vehicle.fleet_partner_id == boss.id).all() if v.id != co.assigned_vehicle_id)
    bike.category, bike.payload_capacity_kg, bike.is_verified, bike.is_available = VehicleCategory.TWO_WHEELER, 25, True, True
    db.commit()

    def drv(d):
        r = client.post("/api/fleet/driver/login", json={"phone_number": d.phone_number, "pin": pin})
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    cl, bh, sh, ch = _login("ktmtest.sita.shrestha@example.com", pw), _login(boss.email, pw), drv(solo), drv(co)

    def feed(h):
        return [j["id"] for j in client.get("/api/fleet/driver/available-jobs", headers=h).json()["jobs"]]

    def board():
        return {o["id"]: o for o in client.get("/api/fleet/dispatch-orders", headers=bh).json() if o["status"] == "REQUESTED"}

    def ask(**kw):
        o = _order(**kw)
        e = client.post("/api/freight/estimate", headers=cl, json={"required_vehicle_category": o["required_vehicle_category"],
                        "cargo_weight_kg": o["cargo_weight_kg"], "distance_km": o["estimated_distance_km"]})
        assert e.status_code == 200, e.text
        return o, e.json()

    # --- the estimate: one fare and how many could take it, no list of vehicles to pick from
    o, e = ask(wt=500)
    assert e["free_now"] == 2 and e["on_trip"] == 0 and e["estimated_fare_npr"] > 0 and "options" not in e
    assert client.post("/api/freight/estimate", headers=cl, json={"required_vehicle_category": "MINI_TRUCK", "distance_km": 5}).status_code == 400
    # nothing is posted when the fare changed in between
    r = client.post("/api/freight/request", headers=cl, json={"order": o, "shown_fare_npr": e["estimated_fare_npr"] + 500})
    assert r.status_code == 409

    # --- everyone with a match sees it and is told; the client's own number of the fare stays
    sent.clear()
    r = client.post("/api/freight/request", headers=cl, json={"order": o, "shown_fare_npr": e["estimated_fare_npr"]})
    assert r.status_code == 200, r.text
    oid = r.json()["order_id"]
    assert r.json()["total_fare_npr"] == e["estimated_fare_npr"]
    assert oid in feed(sh) and oid in feed(ch) and oid in board()
    assert board()[oid]["matching_vehicle_ids"] == [co.assigned_vehicle_id]          # not the bike
    assert board()[oid]["can_counter_offer"] is False
    jobs = [k for t, k in sent if t == "New job for your vehicle"]
    assert {co.id, solo.id} <= {i for k in jobs for i in (k.get("driver_ids") or [])}
    assert {boss.id, solo.fleet_partner_id} <= {i for k in jobs for i in (k.get("user_ids") or [])}
    for path, h in ((f"/api/fleet/dispatch-orders/{oid}/counter-offer", bh), (f"/api/fleet/driver/jobs/{oid}/counter-offer", sh)):
        assert client.post(path, headers=h, json={"offered_fare_npr": 9999}).status_code == 400

    # --- skipping hides it for this driver only, also for a company driver
    assert client.post(f"/api/fleet/driver/jobs/{oid}/decline", headers=ch).status_code == 200
    assert oid not in feed(ch) and oid in feed(sh) and oid in board()
    assert client.post("/api/fleet/driver/jobs/unskip-all", headers=ch).status_code == 200
    assert oid in feed(ch)

    # --- the wrong vehicle is refused, the first accept wins, the second is told
    assert client.post(f"/api/fleet/dispatch-orders/{oid}/accept", headers=bh, params={"vehicle_id": bike.id}).status_code == 400
    assert client.post(f"/api/fleet/dispatch-orders/{oid}/accept", headers=bh, params={"vehicle_id": solo.assigned_vehicle_id}).status_code == 404
    sent.clear()
    assert client.post(f"/api/fleet/driver/jobs/{oid}/accept", headers=sh).status_code == 200
    assert sum("Truck assigned" in t for t, _ in sent) == 1          # the client is told once
    assert client.post(f"/api/fleet/dispatch-orders/{oid}/accept", headers=bh).status_code == 400
    db.expire_all()
    row = db.get(DispatchOrder, oid)
    assert (row.driver_id, row.vehicle_id, row.total_fare_npr) == (solo.id, solo.assigned_vehicle_id, e["estimated_fare_npr"])
    assert client.post(f"/api/freight/orders/{oid}/cancel-request", headers=cl).status_code == 409

    # two Accepts in the same moment: both read "REQUESTED", only one gets it
    stale = db.get(DispatchOrder, oid)
    with pytest.raises(HTTPException) as err:
        fr.claim(db, stale, boss.id, co.assigned_vehicle_id, co.id)
    assert err.value.status_code == 409
    db.expire_all()
    assert db.get(DispatchOrder, oid).driver_id == solo.id

    # --- a vehicle on a trip gets no new jobs and is counted as "on trip"
    o, e = ask(wt=600)
    assert (e["free_now"], e["on_trip"]) == (1, 1)
    oid2 = client.post("/api/freight/request", headers=cl, json={"order": o}).json()["order_id"]
    assert oid2 not in feed(sh) and oid2 in feed(ch)
    assert client.post(f"/api/fleet/driver/jobs/{oid2}/accept", headers=sh).status_code == 400
    # a company driver may take it; the manager is told
    sent.clear()
    assert client.post(f"/api/fleet/driver/jobs/{oid2}/accept", headers=ch).status_code == 200
    assert "Your driver accepted a booking" in [t for t, _ in sent]

    # --- too heavy for every vehicle: nobody sees it, and the client can cancel
    o, e = ask(wt=1600)
    assert e["free_now"] == 0
    oid3 = client.post("/api/freight/request", headers=cl, json={"order": o}).json()["order_id"]
    assert oid3 not in board()
    assert client.post(f"/api/freight/orders/{oid3}/cancel-request", headers=bh).status_code in (401, 403)
    assert client.post(f"/api/freight/orders/{oid3}/cancel-request", headers=cl).status_code == 200
    assert client.post(f"/api/freight/orders/{oid3}/cancel-request", headers=cl).status_code == 409

    # --- a booking from before that nobody took can be opened to everyone
    db.expire_all()
    for x in (oid, oid2):
        db.get(DispatchOrder, x).status = FreightStatus.DELIVERED
    old = db.get(DispatchOrder, oid3)
    old.status, old.pricing_mode, old.offer_state, old.cargo_weight_kg = FreightStatus.REQUESTED, "RATE_CARD", "NONE_ACCEPTED", 400
    db.commit()
    assert oid3 not in feed(sh)
    assert client.post(f"/api/freight/orders/{oid3}/open", headers=cl).status_code == 200
    assert oid3 in feed(sh) and oid3 in board()

    # --- a truck for "Send goods in": whoever accepts is put on the gate pass, and cancelling frees the pass
    me = db.query(User).filter(User.email == "ktmtest.sita.shrestha@example.com").first()
    gp = GatePass(warehouse_id=db.query(Warehouse.id).first()[0], client_id=me.id, pass_type="INWARD", vehicle_plate="KTM-FREIGHT",
                  driver_name="Pending Driver", status="PENDING")
    db.add(gp)
    db.commit()
    o = _order(wt=300)
    first = client.post("/api/freight/request", headers=cl, json={"order": o, "gate_pass_id": gp.id}).json()["order_id"]
    assert client.post(f"/api/freight/orders/{first}/cancel-request", headers=cl).status_code == 200
    db.expire_all()
    assert gp.dispatch_order_id is None and gp.status == "PENDING"
    second = client.post("/api/freight/request", headers=cl, json={"order": o, "gate_pass_id": gp.id}).json()["order_id"]
    assert client.post(f"/api/fleet/driver/jobs/{second}/accept", headers=sh).status_code == 200
    db.expire_all()
    assert (gp.dispatch_order_id, gp.driver_name, gp.vehicle_plate) == (second, solo.full_name, solo.assigned_vehicle.license_plate)

    # --- the fare is the middle of the owners' prices; without any price the backup formula is used
    assert client.get("/api/freight/vehicle-sizes").status_code == 200
    db.query(FreightRateCard).delete()
    db.commit()
    assert fr.estimate_fare(db, "MINI_TRUCK", 10) == 1800 + 95 * 10
    db.close()
    client.request("DELETE", "/api/admin/test-data", headers=adm)
