"""
Owner-set fares: owners / independent drivers set their own prices (24 h lock, history), the client sees
priced vehicles and picks one, that owner accepts or declines within 10 minutes (then the next vehicle at
the same price or cheaper), no bargaining, and the admin only watches the prices.
"""
import re
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import DispatchOrder, Driver, FreightRateCard, KycStatus, User, UserRole, Vehicle
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def _login(email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _order(cat="MINI_TRUCK", km=12, wt=500):
    return {"cargo_description": "Rice bags", "required_vehicle_category": cat, "pickup_address": "Balaju",
            "pickup_contact_name": "Sita", "pickup_contact_phone": "9700000001", "destination_address": "Koteshwor",
            "consignee_name": "Ram", "consignee_phone": "9700000002", "estimated_distance_km": km, "cargo_weight_kg": wt,
            "pickup_lat": 27.734, "pickup_lng": 85.302, "dest_lat": 27.678, "dest_lng": 85.349}


def test_owner_set_fares_flow():
    adm = admin_headers()
    r = client.post("/api/admin/test-data", headers=adm)
    if r.status_code == 409:
        client.request("DELETE", "/api/admin/test-data", headers=adm)
        r = client.post("/api/admin/test-data", headers=adm)
    txt = r.json()["logins_text"]
    pw = re.search(r"Password for every email login: (\S+)", txt).group(1)
    pin = re.search(r"PIN for every mobile login: (\d+)", txt).group(1)
    db = SessionLocal()
    for u in db.query(User).filter(User.email.like("ktmtest.%")).all():   # admin approved everyone
        u.kyc_status, u.is_verified = KycStatus.VERIFIED, True
    for d in db.query(Driver).all():
        d.kyc_status = KycStatus.VERIFIED
    for v in db.query(Vehicle).all():   # approving a fleet owner's KYC also approves their vehicles
        v.is_verified = True
    db.commit()
    db.close()
    more = client.post("/api/admin/test-data/more", headers=adm)
    assert more.status_code == 200, more.text
    assert more.json()["counts"]["price cards"] >= 10

    # --- fleet owner sees and changes their own prices; then locked for 24 h
    fo = _login("ktmtest.suresh.bhandari@example.com", pw)
    mine = client.get("/api/freight/rates/mine", headers=fo).json()
    size = next(s for s in mine["sizes"] if s["card"])
    card = size["card"]
    body = {k: card[k] for k in ("min_fare_npr", "min_km", "per_km_npr", "waiting_per_hour_npr", "full_day_npr",
                                  "loading_help_npr", "night_extra_pct")}
    body.update(vehicle_category=size["vehicle_category"], per_km_npr=card["per_km_npr"] + 5)
    s1 = client.put("/api/freight/rates/mine", json=body, headers=fo)
    assert s1.status_code == 200 and s1.json()["card"]["locked"], s1.text
    body["per_km_npr"] += 1
    s2 = client.put("/api/freight/rates/mine", json=body, headers=fo)
    assert s2.status_code == 423 and "24 hours" in s2.json()["detail"]
    hist = client.get("/api/freight/rates/mine", headers=fo).json()["history"]
    assert hist[0]["old"] and hist[0]["new"]["per_km_npr"] == card["per_km_npr"] + 5

    # a client cannot set prices; a fleet company's driver cannot either; an independent driver can
    cl = _login("ktmtest.sita.shrestha@example.com", pw)
    assert client.get("/api/freight/rates/mine", headers=cl).status_code == 403
    db = SessionLocal()
    co_phone = db.query(Driver).filter(Driver.full_name == "Ganesh Magar").first().phone_number
    solo = db.query(Driver).filter(Driver.full_name == "Rohit Basnet").first()
    solo_phone, solo_vid = solo.phone_number, solo.assigned_vehicle_id
    db.close()
    co = client.post("/api/fleet/driver/login", json={"phone_number": co_phone, "pin": pin}).json()["access_token"]
    assert client.get("/api/freight/rates/mine", headers={"Authorization": f"Bearer {co}"}).status_code == 403
    sd = {"Authorization": "Bearer " + client.post("/api/fleet/driver/login", json={"phone_number": solo_phone, "pin": pin}).json()["access_token"]}
    sm = client.get("/api/freight/rates/mine", headers=sd)
    assert sm.status_code == 200 and sm.json()["is_independent"], sm.text
    assert client.put(f"/api/freight/vehicles/{solo_vid}/fuel", json={"fuel_type": "EV"}, headers=sd).status_code == 400
    assert client.put(f"/api/freight/vehicles/{solo_vid}/fuel", json={"fuel_type": "EV", "ev_range_km": 90}, headers=sd).status_code == 200

    # --- client sees priced vehicles, cheapest first; EV beyond range is not offered
    q = client.post("/api/freight/quote", json={"required_vehicle_category": "MINI_TRUCK", "distance_km": 12, "cargo_weight_kg": 500}, headers=cl)
    assert q.status_code == 200, q.text
    opts = q.json()["options"]
    assert len(opts) >= 3 and [o["price_npr"] for o in opts] == sorted(o["price_npr"] for o in opts)
    assert all(o["vehicle_id"] != solo_vid for o in client.post("/api/freight/quote", json={
        "required_vehicle_category": "MINI_TRUCK", "distance_km": 120, "cargo_weight_kg": 300}, headers=cl).json()["options"])

    # --- book the most expensive so cheaper ones queue up behind it
    pick = opts[-1]
    b = client.post("/api/freight/book", json={"vehicle_id": pick["vehicle_id"], "order": _order()}, headers=cl)
    assert b.status_code == 200 and b.json()["total_fare_npr"] == pick["price_npr"], b.text
    oid = b.json()["order_id"]
    db = SessionLocal()
    o = db.get(DispatchOrder, oid)
    assert o.pricing_mode == "RATE_CARD" and o.offer_state == "WAITING" and o.offered_vehicle_id == pick["vehicle_id"]
    first_owner = db.get(Vehicle, pick["vehicle_id"]).fleet_partner.email
    db.close()

    # no bargaining
    owner_h = _login(first_owner, pw)
    assert client.post(f"/api/fleet/dispatch-orders/{oid}/counter-offer", json={"offered_fare_npr": 99}, headers=owner_h).status_code == 400

    # only the picked vehicle's owner sees it; others do not
    seen = [x["id"] for x in client.get("/api/fleet/dispatch-orders", headers=owner_h).json()]
    assert oid in seen
    other = _login("ktmtest.pooja.lama@example.com" if "pooja" not in first_owner else "ktmtest.kamala.rai@example.com", pw)
    assert oid not in [x["id"] for x in client.get("/api/fleet/dispatch-orders", headers=other).json()]

    # --- declined: goes to the next vehicle at the same price or cheaper
    d = client.post(f"/api/freight/offers/{oid}/decline", json={}, headers=owner_h)
    assert d.status_code == 200, d.text
    db = SessionLocal()
    o = db.get(DispatchOrder, oid)
    assert o.offer_state == "WAITING" and o.offered_vehicle_id != pick["vehicle_id"] and o.total_fare_npr <= pick["price_npr"]
    # --- 10 minutes pass with no answer: moves on again
    before = o.offered_vehicle_id
    o.offer_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    lst = client.get("/api/fleet/client-orders", headers=cl).json()
    mine_o = next(x for x in lst if x["id"] == oid)
    assert mine_o["offered_vehicle_id"] != before or mine_o["offer_state"] == "NONE_ACCEPTED"

    # --- the current owner accepts: trip assigned with that vehicle and its driver
    db = SessionLocal()
    o = db.get(DispatchOrder, oid)
    if o.offer_state == "WAITING":
        v = db.get(Vehicle, o.offered_vehicle_id)
        em, vid = v.fleet_partner.email, v.id
        db.close()
        acc = client.post(f"/api/fleet/dispatch-orders/{oid}/accept", headers=_login(em, pw))
        assert acc.status_code == 200, acc.text
        db = SessionLocal()
        o = db.get(DispatchOrder, oid)
        assert o.status.value == "ASSIGNED" and o.vehicle_id == vid and o.offer_state == "ACCEPTED"
    db.close()

    # --- nobody left: the client picks again
    b2 = client.post("/api/freight/book", json={"vehicle_id": opts[0]["vehicle_id"], "order": _order()}, headers=cl)
    oid2 = b2.json()["order_id"]
    db = SessionLocal()
    o2 = db.get(DispatchOrder, oid2)
    o2.offer_queue_json = "[]"
    o2.offer_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    st = next(x for x in client.get("/api/fleet/client-orders", headers=cl).json() if x["id"] == oid2)
    assert st["offer_state"] == "NONE_ACCEPTED"
    again = client.get(f"/api/freight/orders/{oid2}/options", headers=cl).json()["options"]
    ch = client.post(f"/api/freight/orders/{oid2}/choose-vehicle", json={"vehicle_id": again[0]["vehicle_id"]}, headers=cl)
    assert ch.status_code == 200 and ch.json()["offer_state"] == "WAITING", ch.text

    # --- independent driver gets a booking for their own vehicle and accepts it from the Ops app
    q2 = client.post("/api/freight/quote", json={"required_vehicle_category": "MINI_TRUCK", "distance_km": 10, "cargo_weight_kg": 300}, headers=cl).json()["options"]
    mine_opt = next((x for x in q2 if x["vehicle_id"] == solo_vid), None)
    assert mine_opt, "independent driver vehicle should be offered"
    if mine_opt:
        b3 = client.post("/api/freight/book", json={"vehicle_id": solo_vid, "order": _order(km=10, wt=300)}, headers=cl).json()
        jobs = client.get("/api/fleet/driver/available-jobs", headers=sd).json()["jobs"]
        j = next(x for x in jobs if x["id"] == b3["order_id"])
        assert j["offered_to_me"] and j["offer_seconds_left"] > 0 and not j["can_counter_offer"]
        a = client.post(f"/api/fleet/driver/jobs/{b3['order_id']}/accept", headers=sd)
        assert a.status_code == 200, a.text

    # --- admin Rate watch
    w = client.get("/api/admin/rate-watch", headers=adm)
    assert w.status_code == 200 and w.json()["table"] and w.json()["recent_changes"], w.text
    assert client.get("/api/admin/rate-watch", headers=cl).status_code == 403

    client.request("DELETE", "/api/admin/test-data", headers=adm)
