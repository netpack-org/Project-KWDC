"""Clean-up before go-live: only admins, warehouse owners and warehouses stay; one step, nothing half done."""
import re

from fastapi.testclient import TestClient
from sqlalchemy import select

import backend.database as database
from backend.database import SessionLocal
from backend.main import app
from backend.models import (Base, BookingStatus, Driver, GuardPersonnel, KycStatus, User, UserRole, Vehicle, Warehouse,
                            WarehouseInchargeAssignment, WarehouseRequest)
from backend.services import user_cleanup
from tests.test_owner_fares import _login, _order
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)
URL = "/api/admin/user-cleanup"


def _broken_links(db):
    """Every link must still point at something."""
    bad = []
    for t, c, parent in user_cleanup._links():
        p = Base.metadata.tables[parent]
        n = len(db.execute(select(t.c.id).where(c.isnot(None), c.notin_(select(p.c.id)))).all())
        if n:
            bad.append((t.name, c.name, n))
    return bad


def test_only_admins_owners_and_warehouses_stay(monkeypatch):
    adm = admin_headers()
    client.request("DELETE", "/api/admin/test-data", headers=adm)
    txt = client.post("/api/admin/test-data", headers=adm).json()["logins_text"]
    pw = re.search(r"Password for every email login: (\S+)", txt).group(1)
    db = SessionLocal()
    for u in db.query(User).filter(User.email.like("ktmtest.%")).all():
        u.kyc_status, u.is_verified = KycStatus.VERIFIED, True
    for d in db.query(Driver).all():
        d.kyc_status = KycStatus.VERIFIED
    for v in db.query(Vehicle).all():
        v.is_verified = True
    db.commit()
    assert client.post("/api/admin/test-data/more", headers=adm).status_code == 200
    cl = _login("ktmtest.sita.shrestha@example.com", pw)
    truck = db.query(Driver).filter(Driver.full_name == "Ganesh Magar").first().assigned_vehicle
    assert client.post("/api/freight/book", json={"vehicle_id": truck.id, "order": _order(cat=truck.category.value, km=9, wt=50)},
                       headers=cl).status_code == 200
    # an in-charge on a warehouse, a guard added by a warehouse owner, and a warehouse owner under a truck-owner account
    w = db.query(Warehouse).first()
    inc = User(email="inc.clean@kwdc.com.np", phone_number="9811100022", full_name="In Charge", hashed_password="x",
               role=UserRole.WAREHOUSE_INCHARGE)
    db.add(inc)
    db.flush()
    db.add(WarehouseInchargeAssignment(incharge_id=inc.id, warehouse_id=w.id))
    db.add(GuardPersonnel(guard_name="Owner Guard", phone_number="9811100033", added_by_user_id=w.owner_id, assigned_warehouse_id=w.id))
    w.audited_by_incharge_id = inc.id
    switched = db.query(Warehouse).filter(Warehouse.owner_id != w.owner_id).first().owner
    switched.role = UserRole.FLEET_PARTNER
    db.commit()
    switched_id, wid, inc_id = switched.id, w.id, inc.id
    warehouses = {x.id: (x.title, x.owner_id) for x in db.query(Warehouse).all()}
    inside = {n: len(db.execute(select(Base.metadata.tables[n].c.id)).all()) for n in user_cleanup.PROTECTED}
    leased = db.query(WarehouseRequest).filter(WarehouseRequest.status == BookingStatus.ACTIVE_LEASED).count()
    assert leased and db.query(Warehouse).filter(Warehouse.available_sqft < Warehouse.total_sqft).count()

    # --- only the full Super Admin
    owner_h = _login(db.query(User).filter(User.role == UserRole.PROPERTY_OWNER, User.email.like("ktmtest.%")).first().email, pw)
    for h in (cl, owner_h, {}):
        assert client.get(URL, headers=h).status_code in (401, 403)
        assert client.get(URL + "/backup", headers=h).status_code in (401, 403)
        assert client.post(URL, json={"confirm": "DELETE", "code": "x"}, headers=h).status_code in (401, 403)
    boss = db.query(User).filter(User.role == UserRole.SUPERADMIN).first()
    boss.admin_scope = "FINANCE"
    db.commit()
    assert client.get(URL, headers=adm).status_code == 403
    assert client.post(URL, json={"confirm": "DELETE", "code": "x"}, headers=adm).status_code == 403
    boss.admin_scope = None
    db.commit()

    # --- the list changes nothing and names the right people
    before = db.query(User).count()
    p = client.get(URL, headers=adm).json()
    assert {g["role"] for g in p["keep"]} == {"superadmin", "property_owner", "fleet_partner"}
    assert [x["id"] for g in p["keep"] if g["role"] == "fleet_partner" for x in g["people"]] == [switched_id]
    assert p["delete_users"] + p["keep_users"] == before == db.query(User).count()
    b = client.get(URL + "/backup", headers=adm)
    assert b.json()["code"] == p["code"] and len(b.json()["tables"]["users"]) == p["delete_users"]
    assert "$2b$" not in b.text and b.json()["tables"]["users"][0]["hashed_password"] == "(left out)"

    # --- wrong word, an old list, or a failure half-way: nothing is deleted
    assert client.post(URL, json={"confirm": "delete", "code": p["code"]}, headers=adm).status_code == 400
    assert client.post(URL, json={"confirm": "DELETE", "code": "old"}, headers=adm).status_code == 409
    with monkeypatch.context() as m:
        real = user_cleanup.func.sum
        m.setattr(user_cleanup, "BookingStatus", None)
        assert client.post(URL, json={"confirm": "DELETE", "code": p["code"]}, headers=adm).status_code == 500
        assert real
    db.expire_all()
    assert db.query(User).count() == before and db.query(WarehouseRequest).count()

    # --- for real
    r = client.post(URL, json={"confirm": "DELETE", "code": p["code"]}, headers=adm)
    assert r.status_code == 200 and r.json()["users"] == p["delete_users"], r.text
    db.expire_all()
    assert {u.id for u in db.query(User)} == {x["id"] for g in p["keep"] for x in g["people"]}
    assert {x.id: (x.title, x.owner_id) for x in db.query(Warehouse).all()} == warehouses
    assert {n: len(db.execute(select(Base.metadata.tables[n].c.id)).all()) for n in user_cleanup.PROTECTED} == inside
    for name in ("drivers", "vehicles", "guard_personnel", "warehouse_requests", "stock_items", "inventory_units", "gate_passes",
                 "dispatch_orders", "lease_bills", "warehouse_incharge_assignments"):
        assert not db.execute(select(Base.metadata.tables[name].c.id)).first(), name
    assert db.query(Warehouse).filter(Warehouse.available_sqft != Warehouse.total_sqft).count() == 0
    assert db.get(Warehouse, wid).audited_by_incharge_id is None and db.get(User, inc_id) is None
    assert _broken_links(db) == []

    # --- a deleted person who is still signed in does not come back (on the real database)
    n = db.query(User).count()
    monkeypatch.setattr(database, "is_sqlite", False)
    assert client.get("/api/fleet/client-orders", headers=cl).status_code == 401
    assert db.query(User).count() == n

    # --- what stays still works, and there is nothing more to delete
    assert client.get("/api/admin/warehouses", headers=adm).status_code in (200, 404)
    assert client.get("/api/warehouses/my-listings", headers=owner_h).status_code in (200, 404)
    assert client.get(URL, headers=adm).json()["delete_users"] == 0
    db.close()
