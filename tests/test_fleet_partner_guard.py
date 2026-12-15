"""
Truck-owner (fleet partner) pages are only for fleet partners and the admin. A client, owner or in-charge who
opens them is refused, and their account is NOT turned into a fleet partner (it used to be, for good).
"""
import re

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import User, UserRole
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def _login(email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_only_fleet_partners_reach_fleet_routes():
    adm = admin_headers()
    r = client.post("/api/admin/test-data", headers=adm)
    if r.status_code == 409:
        client.request("DELETE", "/api/admin/test-data", headers=adm)
        r = client.post("/api/admin/test-data", headers=adm)
    assert r.status_code == 200, r.text
    pw = re.search(r"Password for every email login: (\S+)", r.json()["logins_text"]).group(1)

    db = SessionLocal()
    by_role = {}
    for u in db.query(User).filter(User.email.like("ktmtest.%")).all():
        by_role.setdefault(u.role, u.email)
    db.close()
    others = [by_role[r] for r in (UserRole.COMMERCIAL_CLIENT, UserRole.PROPERTY_OWNER) if r in by_role]
    assert others and UserRole.FLEET_PARTNER in by_role

    for email in others:
        h = _login(email, pw)
        for path in ("/api/fleet/my-fleet", "/api/fleet/dispatch-orders", "/api/fleet/earnings"):
            res = client.get(path, headers=h)
            assert res.status_code == 403, (email, path, res.status_code)
            assert "truck owners" in res.json()["detail"]
        db = SessionLocal()
        role = db.query(User).filter(User.email == email).first().role
        db.close()
        assert role != UserRole.FLEET_PARTNER, f"{email} was turned into a fleet partner"

    # a real fleet partner and the admin still get in
    fp = _login(by_role[UserRole.FLEET_PARTNER], pw)
    assert client.get("/api/fleet/my-fleet", headers=fp).status_code == 200
    assert client.get("/api/fleet/dispatch-orders", headers=adm).status_code == 200
