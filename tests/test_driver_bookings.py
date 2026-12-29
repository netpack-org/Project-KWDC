"""
A client's booking is seen by the driver of the picked vehicle: a company driver sees it and may accept it (only the manager declines),
an owner-driver sees and accepts it even when the vehicle was never linked to them, and each driver is told
when no booking can arrive (no vehicle, no price).
"""
import re

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import DispatchOrder, Driver, FreightRateCard, KycStatus, User, UserRole, Vehicle
from backend.services import push_service
from tests.test_owner_fares import _login, _order
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_booking_reaches_the_driver(monkeypatch):
    sent = []
    real = push_service.queue_push
    monkeypatch.setattr(push_service, "queue_push", lambda db, title, body, **k: (sent.append((title, body, k)), real(db, title, body, **k)))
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
    for v in db.query(Vehicle).all():
        v.is_verified = True
    db.commit()
    assert client.post("/api/admin/test-data/more", headers=adm).status_code == 200

    def drv(d):
        r = client.post("/api/fleet/driver/login", json={"phone_number": d.phone_number, "pin": pin})
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    cl = _login("ktmtest.sita.shrestha@example.com", pw)

    def book(v):
        cat = v.category.value
        r = client.post("/api/freight/book", json={"vehicle_id": v.id, "order": _order(cat=cat, km=10, wt=50)}, headers=cl)
        assert r.status_code == 200, r.text
        return r.json()["order_id"]

    def feed(h):
        return client.get("/api/fleet/driver/available-jobs", headers=h).json()

    # --- company driver: sees the booking for their truck, cannot answer it, other drivers do not see it
    co = db.query(Driver).filter(Driver.full_name == "Ganesh Magar").first()
    boss, truck = co.fleet_partner, co.assigned_vehicle
    ch = drv(co)
    assert boss.fleet_operator_type == "COMMERCIAL_3PL" and feed(ch)["jobs"] == [] and feed(ch)["not_bookable"] is None
    oid = book(truck)
    f = feed(ch)
    assert [j["id"] for j in f["jobs"]] == [oid] and f["jobs"][0]["offered_to_me"] and f["jobs"][0]["offer_seconds_left"] > 0
    assert f["can_bid"] is False and f["can_answer_bookings"] is False and f["can_accept_bookings"] and f["manager_phone"] == boss.phone_number
    assert any(co.id in (k.get("driver_ids") or []) and "Accept within" in b for _, b, k in sent)
    assert client.post(f"/api/fleet/driver/jobs/{oid}/decline", headers=ch).status_code == 403
    co.kyc_status = KycStatus.UNDER_REVIEW   # not approved yet: sees it, but the manager must accept
    db.commit()
    assert feed(ch)["can_accept_bookings"] is False
    assert client.post(f"/api/fleet/driver/jobs/{oid}/accept", headers=ch).status_code == 403
    co.kyc_status = KycStatus.VERIFIED
    db.commit()
    solo = db.query(Driver).filter(Driver.full_name == "Rohit Basnet").first()
    sh = drv(solo)
    f = feed(sh)
    assert oid not in [j["id"] for j in f["jobs"]] and f["booked_with_others"] >= 1
    assert client.post(f"/api/fleet/driver/jobs/{oid}/accept", headers=sh).status_code == 403   # not their vehicle

    # the manager accepts: the trip is on the driver's first page and their phone is told
    r = client.post(f"/api/fleet/dispatch-orders/{oid}/accept", params={"driver_id": co.id}, headers=_login(boss.email, pw))
    assert r.status_code == 200, r.text
    assert client.get("/api/fleet/driver/active-trip", headers=ch).json()["trip"]["id"] == oid
    assert any(t == "New trip for you" and co.id in k["driver_ids"] for t, _, k in sent)
    assert feed(ch)["jobs"] == []

    # the driver accepts by themselves: the trip belongs to the company and the manager is told
    db.get(DispatchOrder, oid).status = "DELIVERED"
    db.commit()
    oid1 = book(truck)
    r = client.post(f"/api/fleet/driver/jobs/{oid1}/accept", headers=ch)
    assert r.status_code == 200, r.text
    db.expire_all()
    o = db.get(DispatchOrder, oid1)
    assert (o.fleet_partner_id, o.driver_id, o.vehicle_id, o.offer_state) == (boss.id, co.id, truck.id, "ACCEPTED")
    assert any(t == "Your driver accepted a booking" and boss.id in (k.get("user_ids") or []) for t, _, k in sent)
    late = client.post(f"/api/fleet/dispatch-orders/{oid1}/accept", headers=_login(boss.email, pw))
    assert late.status_code == 400   # already taken

    # --- owner-driver whose vehicle was never linked: still sees the booking and accepts it
    own = solo.assigned_vehicle
    solo.assigned_vehicle_id = None
    db.commit()
    oid2 = book(own)
    f = feed(sh)
    assert f["jobs"][0]["id"] == oid2 and f["jobs"][0]["offered_to_me"] and f["can_answer_bookings"]
    assert client.post(f"/api/fleet/driver/jobs/{oid2}/accept", headers=sh).status_code == 200
    db.expire_all()
    o = db.get(DispatchOrder, oid2)
    assert o.vehicle_id == own.id and o.driver_id == solo.id
    assert client.get("/api/fleet/driver/active-trip", headers=sh).json()["trip"]["id"] == oid2

    # --- a fleet account that never chose its type, where the driver is the owner: may accept too
    solo.fleet_partner.fleet_operator_type = None
    o.status = "DELIVERED"
    db.commit()
    oid3 = book(own)
    f = feed(sh)
    assert f["jobs"][0]["id"] == oid3 and f["can_answer_bookings"]
    assert client.post(f"/api/fleet/driver/jobs/{oid3}/accept", headers=sh).status_code == 200

    # --- why no booking can come
    db.query(FreightRateCard).filter(FreightRateCard.owner_id == solo.fleet_partner_id).delete()
    db.commit()
    assert feed(sh)["not_bookable"] is None      # open jobs come without own prices too
    co.assigned_vehicle_id = None
    db.commit()
    assert feed(ch)["not_bookable"] == "NO_VEHICLE"
    db.close()
    client.request("DELETE", "/api/admin/test-data", headers=adm)
