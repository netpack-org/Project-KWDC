"""
One warehouse in-charge can look after several warehouses: admin sets them up with many warehouses, changes the
list later (add / take off without touching the others), and the in-charge sees all of them.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_incharge_with_several_warehouses():
    from backend.database import SessionLocal
    from backend.models import SpaceType, User, UserRole, Warehouse
    ah = admin_headers()
    rid = random.randint(10000, 99999)
    db = SessionLocal()
    owner = db.query(User).filter(User.role == UserRole.SUPERADMIN).first()
    ids = []
    for n in ("A", "B", "C"):
        w = Warehouse(owner_id=owner.id, title=f"Multi {n} {rid}", space_type=list(SpaceType)[0], total_sqft=5000,
                      available_sqft=1000, monthly_rate_per_sqft=20, municipality="Kathmandu", neighborhood_landmark="Teku",
                      latitude=27.69, longitude=85.30, is_approved=True, is_available=True)
        db.add(w)
        db.commit()
        ids.append(w.id)
    db.close()
    a, b, c = ids

    pw = f"Incharge@{rid}"
    r = client.post("/api/admin/incharges", headers=ah, json={
        "full_name": "Multi Site", "email": f"multi{rid}@kwdc-test.com", "phone_number": f"97{random.randint(10000000, 99999999)}",
        "password": pw, "warehouse_ids": [a, b, a]})
    assert r.status_code == 200, r.text
    inc_id = r.json()["incharge_id"]
    assert r.json()["assigned_facility_ids"] == [a, b]

    def sites():
        row = next(x for x in client.get("/api/admin/incharges", headers=ah).json() if x["id"] == inc_id)
        return sorted(w["id"] for w in row["warehouses"])

    assert sites() == sorted([a, b])

    # the in-charge sees both
    tok = client.post("/api/auth/login", json={"email": f"multi{rid}@kwdc-test.com", "password": pw}).json()["access_token"]
    ih = {"Authorization": f"Bearer {tok}"}
    mine = client.get("/api/incharge/assigned-warehouses", headers=ih).json()
    mine = mine if isinstance(mine, list) else (mine.get("warehouses") or mine.get("items") or [])
    assert sorted({w.get("warehouse_id") or w.get("id") for w in mine}) == sorted([a, b])

    # change the list: take A off, add C; B stays
    s = client.put(f"/api/admin/incharges/{inc_id}/warehouses", headers=ah, json={"warehouse_ids": [b, c]})
    assert s.status_code == 200, s.text
    assert sites() == sorted([b, c])

    # the older "reassign" call now ADDS a warehouse instead of removing the others
    assert client.put(f"/api/admin/incharges/{inc_id}/reassign", headers=ah, json={"warehouse_id": a}).status_code == 200
    assert sites() == sorted([a, b, c])

    # empty list = no warehouses; a missing warehouse is refused
    assert client.put(f"/api/admin/incharges/{inc_id}/warehouses", headers=ah, json={"warehouse_ids": [999999]}).status_code == 404
    assert client.put(f"/api/admin/incharges/{inc_id}/warehouses", headers=ah, json={"warehouse_ids": []}).status_code == 200
    assert sites() == []

    # the old single warehouse_id still works
    r2 = client.post("/api/admin/incharges", headers=ah, json={
        "full_name": "Single Site", "email": f"single{rid}@kwdc-test.com", "phone_number": f"97{random.randint(10000000, 99999999)}",
        "warehouse_id": c})
    assert r2.status_code == 200 and r2.json()["assigned_facility_ids"] == [c], r2.text
