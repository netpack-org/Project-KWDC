"""Admin Match & Book: warehouses ranked by space (+/-10% first, then 10-20% more), distance and features."""
import json
import random

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def test_find_place_and_groups():
    from backend.services.space_match import find_place, space_group
    assert find_place("near kalimati")["name"] == "Kalimati"
    assert find_place("New Baneshwor, Kathmandu")["name"] == "New Baneshwor"
    assert find_place("koteshwar side")["name"] == "Koteshwor"  # small spelling mistake
    assert find_place("somewhere unknown") is None
    assert space_group(1500, 1500)[0] == 1
    assert space_group(1380, 1500)[0] == 1
    assert space_group(1650, 1500)[0] == 1
    assert space_group(1780, 1500)[0] == 2
    assert space_group(6000, 1500)[0] == 3
    assert space_group(1000, 1500)[0] == 4


def test_ranked_matches_api():
    from backend.models import ScheduledSpaceRequest, SpaceType, User, UserRole, Warehouse
    rid = random.randint(10000, 99999)
    db = _db()
    owner = db.query(User).filter(User.role == UserRole.SUPERADMIN).first()



    def wh(title, free, lat, lng, amen):
        w = Warehouse(owner_id=owner.id, title=f"{title} {rid}", space_type=list(SpaceType)[0], is_shared=True, total_sqft=20000, available_sqft=free,
                      monthly_rate_per_sqft=25, municipality="Kathmandu", neighborhood_landmark=title, latitude=lat, longitude=lng,
                      is_approved=True, is_available=True, amenities_json=json.dumps(amen))
        db.add(w)
        return w

    near_exact = wh("Teku Store", 1500, 27.6960, 85.3060, ["24/7 Security", "Washroom"])          # ~0.7 km, exact space
    far_exact = wh("Lubhu Store", 1450, 27.6430, 85.3800, ["24/7 Security", "Washroom"])          # ~10 km, exact space
    near_good = wh("Balkhu Store", 1750, 27.6840, 85.2970, ["24/7 Security", "Restroom Facilities"])  # 10-20% more
    near_big = wh("Kalanki Big", 9000, 27.6935, 85.2810, ["24/7 Security", "Washroom"])
    near_small = wh("Kuleshwor Small", 600, 27.6920, 85.2950, ["24/7 Security", "Washroom"])
    hold = wh("Hold Store", 1500, 27.6990, 85.2990, [])
    hold.is_on_maintenance_hold = True
    req = ScheduledSpaceRequest(client_id=owner.id, required_sqft=1500, location_preference="near kalimati", goods_type="electronics",
                                special_needs_json=json.dumps(["24/7 Security", "Washroom"]))
    db.add(req)
    db.commit()
    ids = {k: v.id for k, v in dict(near_exact=near_exact, far_exact=far_exact, near_good=near_good, near_big=near_big,
                                    near_small=near_small, hold=hold).items()}
    req_id = req.id
    db.close()

    tok = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"}).json()["access_token"]
    r = client.get(f"/api/admin/schedule-requests/{req_id}/matches", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["place"]["name"] == "Kalimati"
    mine = [m for m in d["matches"] if m["warehouse_id"] in ids.values()]
    order = [m["warehouse_id"] for m in mine]
    assert ids["hold"] not in order
    # space group first, then nearer
    assert order[:5] == [ids["near_exact"], ids["far_exact"], ids["near_good"], ids["near_big"], ids["near_small"]], order
    first = mine[0]
    assert first["label"] == "Best match" and first["distance_km"] < 2 and first["feature_pct"] == 100
    good = next(m for m in mine if m["warehouse_id"] == ids["near_good"])
    assert good["label"] == "Good match" and good["feature_pct"] == 100  # Restroom Facilities counts as Washroom
    small = next(m for m in mine if m["warehouse_id"] == ids["near_small"])
    assert small["label"] == "Too small" and small["can_allocate_sqft"] == 600
