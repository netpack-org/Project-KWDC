"""
- a bluebook has several pages, vehicle insurance papers are optional
- the fleet owner edits and removes vehicles and drivers; trips in progress and other companies are safe
- no sign-in with a password until the emailed code was typed
- the search box file of the app and of the website are the same
"""
import random
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_apps_round2 import _db, register
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)
P = "https://example.com/{}.jpg"


def fleet():
    rid = random.randint(100000, 999999)
    email, h = register("fleet_partner", f"fleet{rid}")
    return rid, h


def add_vehicle(h, rid, **more):
    r = client.post("/api/fleet/vehicles", headers=h, json={"category": "MINI_TRUCK", "model_name": "Tata Ace", "license_plate": f"BA {rid}",
                                                             "bluebook_number": f"BB{rid}", "payload_capacity_kg": 900, **more})
    assert r.status_code == 200, r.text
    return r.json()["vehicle_id"]


def add_driver(h, rid, phone, **more):
    r = client.post("/api/fleet/drivers", headers=h, json={"full_name": "Hari Driver", "phone_number": phone, "license_number": f"L{rid}",
                                                            "citizenship_no": "12-34", "login_pin": "5829", **more})
    assert r.status_code == 200, r.text
    return r.json()["driver_id"]


def mine(h):
    return client.get("/api/fleet/my-fleet", headers=h).json()


def test_papers_edit_and_remove_vehicle():
    rid, h = fleet()
    _, other = fleet()
    vid = add_vehicle(h, rid, bluebook_photo_urls=[P.format("details"), P.format("tax")])
    v = mine(h)["vehicles"][0]
    assert v["bluebook_photo_urls"] == [P.format("details"), P.format("tax")] and v["bluebook_photo_url"] == P.format("details")
    assert v["insurance_photo_urls"] == []                                      # optional
    old = add_vehicle(h, rid + 1, bluebook_photo_url=P.format("one"))           # an app that was not updated yet
    assert [x for x in mine(h)["vehicles"] if x["id"] == old][0]["bluebook_photo_urls"] == [P.format("one")]
    bad = client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"bluebook_photo_urls": ["javascript:alert(1)"]})
    assert bad.status_code == 400
    assert client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"insurance_photo_urls": ["//evil.example/x.png"]}).status_code == 400
    assert client.put(f"/api/fleet/vehicles/{old}", headers=h, json={"bluebook_photo_urls": ["/api/demo/doc.png?x=1"]}).status_code == 200

    r = client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"model_name": "Tata Ace Gold", "insurance_photo_urls": [P.format("ins")]})
    assert r.status_code == 200, r.text
    v = [x for x in mine(h)["vehicles"] if x["id"] == vid][0]
    assert v["model_name"] == "Tata Ace Gold" and v["insurance_photo_urls"] == [P.format("ins")] and len(v["bluebook_photo_urls"]) == 2
    adm = [x for x in client.get("/api/admin/vehicles", headers=admin_headers()).json() if x["id"] == vid][0]
    assert len(adm["bluebook_photo_urls"]) == 2 and adm["insurance_photo_urls"]
    assert client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"license_plate": f"ba {rid + 1}"}).status_code == 400     # taken
    assert client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"license_plate": " "}).status_code == 400
    for call in (client.put, client.delete):
        assert call(f"/api/fleet/vehicles/{vid}", headers=other, **({"json": {"model_name": "x"}} if call == client.put else {})).status_code == 404

    from backend.models import DispatchOrder, FreightStatus, User, Vehicle
    db = _db()
    owner = db.get(Vehicle, vid).fleet_partner_id
    o = DispatchOrder(client_id=db.query(User).first().id, fleet_partner_id=owner, vehicle_id=vid, pickup_address="A", pickup_lat=27.7, pickup_lng=85.3,
                      base_freight_tariff=100, kwdc_margin_amount=10, vat_13_percent=13, total_fare_npr=123,
                      status=FreightStatus.IN_TRANSIT)
    db.add(o)
    db.commit()
    assert client.delete(f"/api/fleet/vehicles/{vid}", headers=h).status_code == 409
    assert client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"license_plate": "NEW 1"}).status_code == 409
    assert client.put(f"/api/fleet/vehicles/{vid}", headers=h, json={"model_name": "Ace"}).status_code == 409      # nothing changes during a trip
    o.status = FreightStatus.DELIVERED
    db.commit()
    assert client.delete(f"/api/fleet/vehicles/{vid}", headers=h).status_code == 200
    assert vid not in [x["id"] for x in mine(h)["vehicles"]]
    assert vid not in [x["id"] for x in client.get("/api/admin/vehicles", headers=admin_headers()).json()]
    assert db.get(DispatchOrder, o.id).vehicle_id == vid                        # the old trip still knows its vehicle
    add_vehicle(other, rid)                                                     # sold: the new owner can add the same plate
    db.close()


def test_edit_and_remove_driver():
    rid, h = fleet()
    rid2, other = fleet()
    phone = f"98{random.randint(10000000, 99999999)}"
    vid = add_vehicle(h, rid)
    did = add_driver(h, rid, phone, assigned_vehicle_id=vid)
    tok = client.post("/api/ops/login", json={"phone_number": phone, "pin": "5829"}).json()["access_token"]
    dh = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/fleet/driver/active-trip", headers=dh).status_code == 200

    r = client.put(f"/api/fleet/drivers/{did}", headers=h, json={"full_name": "Hari B. Driver", "phone_number": f"+977 {phone}", "assigned_vehicle_id": None})
    assert r.status_code == 200, r.text
    d = mine(h)["drivers"][0]
    assert d["full_name"] == "Hari B. Driver" and d["assigned_vehicle_id"] is None and d["phone_number"] == phone
    foreign = add_vehicle(other, rid2)
    assert client.put(f"/api/fleet/drivers/{did}", headers=h, json={"assigned_vehicle_id": foreign}).status_code == 404
    assert client.put(f"/api/fleet/drivers/{did}", headers=other, json={"full_name": "x"}).status_code == 404
    assert client.delete(f"/api/fleet/drivers/{did}", headers=other).status_code == 404
    assert client.post("/api/fleet/drivers", headers=other, json={"full_name": "Dup", "phone_number": f"+977{phone}", "license_number": "zz9",
                                                                  "citizenship_no": "1", "login_pin": "5829"}).status_code == 400

    assert client.delete(f"/api/fleet/drivers/{did}", headers=h).status_code == 200
    assert mine(h)["drivers"] == []
    assert client.get("/api/fleet/driver/active-trip", headers=dh).status_code == 403          # signed out at once
    assert client.post("/api/ops/login", json={"phone_number": phone, "pin": "5829"}).status_code == 403
    add_driver(other, rid, phone)                                                              # joins another company
    assert client.post("/api/ops/login", json={"phone_number": phone, "pin": "5829"}).status_code == 200


def test_independent_driver_signs_up_with_pages():
    rid = random.randint(100000, 999999)
    body = {"full_name": "Solo Rider", "phone_number": f"97{random.randint(10000000, 99999999)}", "email": f"solo{rid}@kwdc-test.com", "pin": "4826",
            "license_number": f"S{rid}", "citizenship_no": "1-2", "license_photo_front_url": P.format("l"), "id_doc_front_url": P.format("c"),
            "vehicle_license_plate": f"SOLO {rid}", "vehicle_model_name": "Shine", "bluebook_number": f"B{rid}"}
    assert client.post("/api/fleet/independent/signup", json=body).status_code == 400          # a bluebook photo is still needed
    r = client.post("/api/fleet/independent/signup", json={**body, "bluebook_photo_urls": [P.format("a"), P.format("b")]})
    assert r.status_code == 200, r.text
    from backend.models import Driver, Vehicle
    db = _db()
    v = db.query(Vehicle).filter(Vehicle.license_plate == f"SOLO {rid}").one()
    assert v.bluebook_pages == [P.format("a"), P.format("b")] and v.insurance_pages == []
    db.close()


def test_password_sign_in_needs_the_emailed_code(monkeypatch):
    from backend.models import User
    rid = random.randint(100000, 999999)
    email = f"nocode{rid}@kwdc-test.com"
    body = {"role": "commercial_client", "full_name": "No Code", "email": email, "phone_number": f"98{random.randint(10000000, 99999999)}",
            "operating_location": "Kathmandu", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    assert client.post("/api/auth/register", json=body).status_code == 200
    login = {"email": email, "password": "Pass@2026"}
    db = _db()
    code = db.query(User).filter(User.email == email).one().otp_code
    r = client.post("/api/auth/login", json=login)
    assert r.status_code == 403 and r.json()["needs_code"] is True and "access_token" not in r.text and "set-cookie" not in r.headers
    db.expire_all()
    u = db.query(User).filter(User.email == email).one()
    assert u.otp_code == code                                                   # the code already sent still works
    assert client.post("/api/auth/login", json={**login, "password": "wrong"}).status_code == 401

    from datetime import datetime, timedelta
    u.otp_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.post("/api/auth/verify-otp", json={"email": email, "otp_code": code}).status_code == 400   # too old
    assert client.post("/api/auth/login", json=login).status_code == 403
    db.expire_all()
    fresh = db.query(User).filter(User.email == email).one().otp_code
    assert fresh and fresh != code

    import backend.database as database
    monkeypatch.setattr(database, "get_db_info", lambda: {"is_sqlite": False})   # like the live server
    assert client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"}).status_code == 400
    ok = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": fresh})
    assert ok.status_code == 200 and ok.json()["access_token"]
    assert client.post("/api/auth/login", json=login).status_code == 200         # from now on without a code
    db.close()


def test_search_box():
    root = Path(__file__).resolve().parent.parent
    assert (root / "mobile/src/search.js").read_text("utf-8") == (root / "frontend/static/js/warehouse_search.js").read_text("utf-8")
    r = subprocess.run(["node", str(root / "tests/test_warehouse_search.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    places = client.get("/api/warehouses/places").json()
    assert places["kalanki"] and len(places) > 80
