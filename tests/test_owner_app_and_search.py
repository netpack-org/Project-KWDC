"""Admin search box, owner photos and videos, editing a waiting listing, the owner's first page."""
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.auth_utils import create_access_token
from backend.database import SessionLocal
from backend.main import app
from backend.models import (BookingStatus, Driver, KycStatus, OwnerPayout, RepairRequest, User, UserRole, Vehicle, VehicleCategory, Warehouse,
                            WarehouseRequest)
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def _user(db, key, role, phone, **kw):
    u = User(email=f"{key}@own.test", phone_number=phone, hashed_password="x", role=role, is_verified=True, is_active=True,
             kyc_status=KycStatus.VERIFIED, **{"full_name": key.title(), **kw})
    db.add(u)
    db.commit()
    return u


def _hdr(u):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(u.id), 'email': u.email, 'role': u.role.value})}"}


def _space(h, title, **kw):
    r = client.post("/api/warehouses/list-space", headers=h, json={
        "title": title, "space_type": "COVERED_GODOWN", "input_unit": "SQFT", "input_value": 1000, "total_sqft": 1000, "monthly_rate_per_sqft": 40,
        "district": "Kaski", "municipality": "Pokhara", "ward_no": 7, "latitude": 28.2, "longitude": 83.98, **kw})
    assert r.status_code == 200, r.text
    return r.json()["warehouse_id"]


def test_search():
    adm = admin_headers()
    db = SessionLocal()
    own = _user(db, "zorawar", UserRole.PROPERTY_OWNER, "+977 98-6111 0001", full_name="Zorawar Khadka", company_name="Khadka 100% Stores")
    cli = _user(db, "zcli", UserRole.COMMERCIAL_CLIENT, "9861110002", full_name="Zenisha Rai", operating_location="Dhankuta")
    boss = _user(db, "zboss", UserRole.FLEET_PARTNER, "9861110003", full_name="Zubin Truckwala")
    _space(_hdr(own), "Lakeside godown")
    db.add(Vehicle(fleet_partner_id=boss.id, license_plate="GA 9 ZZ 7788", category=VehicleCategory.MINI_TRUCK, model_name="x", bluebook_number="z1",
                   payload_capacity_kg=100))
    db.add(Driver(fleet_partner_id=boss.id, full_name="Zanak Driver", phone_number="9861110004", license_number="ZL-1", citizenship_no="z1"))
    db.add(Driver(fleet_partner_id=boss.id, full_name="Zubin Truckwala", phone_number="9861110003", license_number="ZL-2", citizenship_no="z2"))
    db.commit()
    find = lambda q: client.get("/api/admin/search", headers=adm, params={"q": q}).json()["people"]
    names = lambda q: [p["name"] for p in find(q)]

    assert names("zorawar") == ["Zorawar Khadka"] and names("KHADKA zora") == ["Zorawar Khadka"]
    assert names("9861110001") == names("+977 9861110001") == names("98-61110001") == ["Zorawar Khadka"]    # any way of writing it
    assert set(names("98611100")) == {"Zorawar Khadka", "Zenisha Rai", "Zubin Truckwala", "Zanak Driver"}
    assert names("zcli@own.test") == ["Zenisha Rai"] and names("dhankuta") == ["Zenisha Rai"]
    assert "Zorawar Khadka" in names("lakeside pokhara") and "Zorawar Khadka" in names("Kaski")     # by where the warehouse is
    assert names("ga 9 zz") == ["Zubin Truckwala"]
    drv = find("zanak")[0]
    assert drv["role"] == "Driver" and drv["open_user_id"] == boss.id and "Zubin" in drv["note"]
    assert len([n for n in names("9861110003")]) == 1                    # an owner who drives is listed once
    assert names("100% stores") == ["Zorawar Khadka"] and names("%%") == [] and names("z") == [] and names("nobody-here-xyz") == []
    assert client.get("/api/admin/search?q=zorawar", headers=_hdr(cli)).status_code == 403
    assert client.get("/api/admin/search?q=zorawar").status_code == 401

    wid = db.query(Warehouse).filter(Warehouse.owner_id == own.id).first().id
    b = WarehouseRequest(client_id=cli.id, warehouse_id=wid, allocated_billed_sqft=100, requested_sqft=100, monthly_base_rent=4000,
                         kwdc_margin_amount=400, vat_13_percent=520, total_monthly_bill=4520, status=BookingStatus.ACTIVE_LEASED)
    db.add(b)
    db.commit()
    assert names(f"KWDC-LEASE-{b.id:04d}") == ["Zenisha Rai"]
    db.close()


def test_photos_videos_and_edit():
    db = SessionLocal()
    own, other = _user(db, "pho", UserRole.PROPERTY_OWNER, "9861120001"), _user(db, "pho2", UserRole.PROPERTY_OWNER, "9861120002")
    H, O = _hdr(own), _hdr(other)
    wid = _space(H, "Photo godown", has_cctv=True, has_security_guard=True, photo_urls=["/p/1", "/p/2"])
    mine = lambda: next(w for w in client.get("/api/warehouses/my-listings", headers=H).json() if w["id"] == wid)
    urls = lambda: [p["url"] for p in mine()["photos"]]
    assert urls() == ["/p/1", "/p/2"] and mine()["has_cctv"] and mine()["has_security_guard"] and not mine()["has_fire_safety"]

    # Editing a waiting listing keeps its photos, saves new ones, and does not lose what was not sent
    edit = {"title": "Photo godown 2", "space_type": "COVERED_GODOWN", "input_unit": "SQFT", "input_value": 1200, "monthly_rate_per_sqft": 42, "has_cctv": True,
            "district": "Kaski", "municipality": "Lekhnath", "latitude": 28.1, "longitude": 84.0, "has_fire_safety": True, "photo_urls": ["/p/2", "/p/3"]}
    assert client.put(f"/api/warehouses/{wid}/owner-edit", headers=H, json=edit).status_code == 200
    w = mine()
    assert urls() == ["/p/1", "/p/2", "/p/3"] and w["municipality"] == "Lekhnath" and w["ward_no"] == 7 and w["total_sqft"] == 1200
    assert w["has_security_guard"] and w["has_fire_safety"] and w["has_cctv"]

    # Cover and delete
    pid = lambda u: next(p["id"] for p in mine()["photos"] if p["url"] == u)
    assert client.post(f"/api/warehouses/{wid}/photos/{pid('/p/3')}/cover", headers=O).status_code == 403
    assert client.post(f"/api/warehouses/{wid}/photos/{pid('/p/3')}/cover", headers=H).status_code == 200
    assert urls() == ["/p/3", "/p/1", "/p/2"] and mine()["cover_photo_url"] == "/p/3"
    gone = pid("/p/3")
    assert client.delete(f"/api/warehouses/{wid}/photos/{gone}", headers=O).status_code == 403
    assert client.delete(f"/api/warehouses/{wid}/photos/{gone}", headers=H).status_code == 200
    assert client.delete(f"/api/warehouses/{wid}/photos/{gone}", headers=H).status_code == 404
    assert urls() == ["/p/1", "/p/2"] and mine()["photos"][0]["is_cover"]
    other_wid = _space(O, "Other godown", photo_urls=["/o/1"])
    assert client.delete(f"/api/warehouses/{other_wid}/photos/{pid('/p/1')}", headers=O).status_code == 404      # a photo of another warehouse

    # Videos
    add = lambda v: client.post(f"/api/warehouses/{wid}/media", headers=H, json={"video_urls": [v]})
    add("https://x/v1.mp4"), add("https://x/v2.mp4")
    assert client.post(f"/api/warehouses/{wid}/videos/remove", headers=O, json={"url": "https://x/v1.mp4"}).status_code == 403
    assert client.post(f"/api/warehouses/{wid}/videos/remove", headers=H, json={"url": "https://x/v1.mp4"}).status_code == 200
    assert mine()["video_urls"] == ["https://x/v2.mp4"]

    # The app's "Pause for maintenance" really pauses, and ends
    for on in (True, False):
        r = client.post(f"/api/warehouses/{wid}/request-maintenance-hold", headers=H, json={"is_on_maintenance_hold": on, "hold_reason_note": "Roof repair work"})
        assert r.status_code == 200 and mine()["is_on_maintenance_hold"] is on

    # A warehouse clients can see keeps at least one photo
    db.query(Warehouse).filter(Warehouse.id == wid).update({"is_approved": True})
    db.commit()
    assert client.delete(f"/api/warehouses/{wid}/photos/{pid('/p/1')}", headers=H).status_code == 200
    assert client.delete(f"/api/warehouses/{wid}/photos/{pid('/p/2')}", headers=H).status_code == 409
    db.close()


def test_owner_first_page():
    db = SessionLocal()
    own, cli = _user(db, "tod", UserRole.PROPERTY_OWNER, "9861130001"), _user(db, "todcli", UserRole.COMMERCIAL_CLIENT, "9861130002", full_name="Secret Client")
    H = _hdr(own)
    get = lambda: client.get("/api/app/owner-today", headers=H)
    e = get().json()
    assert e["spaces"] == [] and e["money"]["paid_total_npr"] == 0 and e["kyc_status"] == "VERIFIED"
    wid = _space(H, "Today godown")
    now = datetime.utcnow()

    def lease(days, status=BookingStatus.ACTIVE_LEASED):
        b = WarehouseRequest(client_id=cli.id, warehouse_id=wid, allocated_billed_sqft=100, monthly_base_rent=4000, vat_13_percent=520, total_monthly_bill=4520,
                             requested_sqft=100, kwdc_margin_amount=400, status=status, lease_end_date=now + timedelta(days=days))
        db.add(b)
        db.flush()
        return b

    soon, far, over = lease(10), lease(90), lease(-2)
    lease(5, BookingStatus.CANCELLED)
    pay = lambda k, amt, st, at=None: db.add(OwnerPayout(owner_id=own.id, booking_id=soon.id, source_key=f"tod:{k}", gross_base_rent=amt / 0.9,
                                                         platform_fee=amt / 9, amount_npr=amt, status=st, paid_at=at))
    pay("a", 900, "PAID", now), pay("b", 1800, "PAID", now - timedelta(days=70)), pay("c", 2700, "DUE")
    for title, urg, st in (("Lamp", "LOW", "OPEN"), ("Roof leak", "URGENT", "ACKNOWLEDGED"), ("Old", "URGENT", "CLOSED")):
        db.add(RepairRequest(warehouse_id=wid, raised_by_id=own.id, title=title, urgency=urg, status=st))
    db.commit()
    r = get()
    d = r.json()
    assert d["money"] == {"paid_this_month_npr": 900, "waiting_npr": 2700, "rent_total_npr": 6000, "fee_total_npr": 600, "rent_tax_npr": 600,
                          "paid_total_npr": 2700}
    assert [x["lease_ref"][-4:] for x in d["leases_ending"]] == [f"{over.id:04d}", f"{soon.id:04d}"] and d["leases_ending"][1]["days_left"] == 10
    assert [x["title"] for x in d["repairs"]] == ["Roof leak", "Lamp"] and d["repairs"][0]["urgent"]
    assert "Secret Client" not in r.text and far.id
    assert client.get("/api/app/owner-today", headers=_hdr(cli)).status_code == 403
    db.close()
