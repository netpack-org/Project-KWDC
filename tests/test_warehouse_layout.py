"""
Layout of a Racked Warehouse (step 2, 2026-12-28): zones and numbered places, real utilization, putting goods in a
place, blocking / removing places, rack stickers, and who may do it.
"""
import re

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.space_types import NOT_PLACED
from tests.test_app_screens import _setup
from tests.test_space_types import _register, _set_type
from tests.test_stock_rework import _admin, _row

client = TestClient(app)


def _build(inc, wh, **kw):
    body = {"code": "a", "name": "Dry goods", "aisles": 2, "bays": 3, "levels": 2, "positions": 2, "max_weight_kg": 1000, **kw}
    return client.post(f"/api/incharge/warehouses/{wh}/layout/zones", headers=inc, json=body)


def _get(inc, wh):
    r = client.get(f"/api/incharge/warehouses/{wh}/layout", headers=inc)
    assert r.status_code == 200, r.text
    return r.json()


def _put(inc, wh, item, to, **kw):
    return client.post(f"/api/incharge/warehouses/{wh}/layout/put", headers=inc, json={"stock_item_id": item, "to": to, **kw})


def _places(inc, wh, **kw):
    return client.post(f"/api/incharge/warehouses/{wh}/layout/places", headers=inc, json=kw)


def test_build_a_layout_and_who_may():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    assert _get(inc, wh)["has_layout"] is False
    r = _build(inc, wh)
    assert r.status_code == 200 and r.json()["added"] == 24, r.text
    r = _build(inc, wh, aisles=3)                      # one more aisle: the first two stay as they are
    assert (r.json()["added"], r.json()["already_there"]) == (12, 24)
    assert client.post(f"/api/incharge/warehouses/{wh}/layout/zones", headers=_admin(), json={"code": "F", "kind": "FLOOR", "spots": 4}).json()["added"] == 4
    o = _get(inc, wh)
    assert [z["code"] for z in o["zones"]] == ["A", "F"] and o["utilization"]["places"] == 40
    assert o["zones"][0]["bays"][0]["code"] == "A-01-01" and o["zones"][0]["bays"][0]["places"] == 4
    assert o["utilization"]["floor_area"] == {"total_sqft": 5000.0, "leased_sqft": 4000.0, "percent": 80.0}

    for bad in ({"code": "1A"}, {"code": "ABCD"}, {"levels": 0}, {"kind": "FLOOR"}, {"code": "F"}, {"code": "Z", "aisles": 99, "bays": 99}):
        assert _build(inc, wh, **bad).status_code in (400, 422), bad
    assert _build(cli, wh).status_code == 403          # clients never build
    _set_type(wh, "COVERED_GODOWN")
    assert _build(inc, wh, code="B").status_code == 400
    _set_type(wh, "RACKED_WAREHOUSE")
    # The operations official may, the finance official may not
    from backend.services.official_scope import _WRITES, _hit
    path = f"/api/incharge/warehouses/{wh}/layout/zones"
    assert _hit(_WRITES["OPERATIONS"], "POST", path) and not _hit(_WRITES["FINANCE"], "POST", path)


def test_goods_in_places_and_real_utilization():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    old = client.get(f"/api/incharge/warehouses/{wh}/bay-map", headers=inc).json()
    assert old["bays"]                                 # simple bays keep working until a layout is built
    _build(inc, wh)
    o = _get(inc, wh)
    assert o["utilization"]["filled"] == 0 and o["units_without_place"] > 0   # goods from before have no numbered place

    # The client cannot choose a place; goods on the way fill nothing
    tea = _register(cli, wh, "Tea", bay_code="A-01-01-1-1")
    assert _row(cli, tea)["bay_rack_location"] == NOT_PLACED
    assert _put(inc, wh, tea, "A-01-01-1-1").status_code == 400

    # Checked in to a real place; a wrong code is refused before anything is counted
    v = client.post(f"/api/incharge/stock/{tea}/verify", headers=inc, json={"bay_rack_location": "A-09-01-1-1", "verified_quantity": 3})
    assert v.status_code == 400 and _row(cli, tea)["expected_quantity"] == 3
    v = client.post(f"/api/incharge/stock/{tea}/verify", headers=inc, json={"bay_rack_location": "a-01-01-1-1", "verified_quantity": 3})
    assert v.status_code == 200 and v.json()["bay_rack_location"] == "A-01-01-1-1", v.text
    u = _get(inc, wh)["utilization"]
    assert (u["filled"], u["places"], u["percent"], u["warn"]) == (1, 24, 4.2, False)

    # One box moves with the sticker's QR text; the count of the goods does not change
    r = _put(inc, wh, tea, f"KWP:{wh}:A-01-02-2-1", from_place="A-01-01-1-1", quantity=1)
    assert r.status_code == 200 and r.json()["moved"] == 1, r.text
    assert _get(inc, wh)["utilization"]["filled"] == 2 and _row(cli, tea)["total_quantity"] == 3
    assert _put(inc, wh, tea, "A-01-02-2-1", from_place="A-01-01-1-1", quantity=9).status_code == 400
    assert _put(inc, wh, tea, f"KWP:{wh + 999}:A-01-02-2-1", from_place="A-01-01-1-1").status_code == 400
    assert _put(inc, wh, tea, "A-01-02", from_place="A-01-01-1-1").status_code == 400     # a bay is not one place
    assert _put(oth, wh, tea, "A-01-02-2-1").status_code == 403
    bay = client.get(f"/api/incharge/warehouses/{wh}/layout/bay", headers=inc, params={"code": "A-01-02"}).json()
    top = next(p for p in bay["places"] if p["code"] == "A-01-02-2-1")
    assert bay["places"][0]["level"] == 2 and top["goods"][0]["units"] == 1 and top["goods"][0]["item_name"] == "Tea"

    # The client may edit the entry's name without losing the places
    assert client.put(f"/api/warehouses/my-inventory/{tea}", headers=cli, json={"item_name": "Green tea", "bay_code": "X"}).status_code == 200
    assert _get(inc, wh)["utilization"]["filled"] == 2

    # Old goods (from before every box had a sticker) get a place too, also part of them
    lost = _get(inc, wh)["without_place"][0]
    before = _get(inc, wh)["units_without_place"]
    assert _put(inc, wh, lost["item_id"], "A-02-01-1-1", quantity=2).json()["moved"] == 2
    assert _get(inc, wh)["units_without_place"] == before - 2
    r = _put(inc, wh, lost["item_id"], "A-02-01-1-1")         # 25 kg a box is recorded: too much for one place
    assert r.status_code == 400 and "Too heavy" in r.json()["detail"]
    assert _put(inc, wh, lost["item_id"], "A-02-01-1-1", weight_kg=400).status_code == 200    # the real weight
    o = _get(inc, wh)
    assert all(g["item_id"] != lost["item_id"] for g in o["without_place"]) and o["utilization"]["filled"] == 3

    # Too heavy is shown; blocked and used places are protected
    assert _places(inc, wh, codes=["A-01-01-1-1"], action="WEIGHT", max_weight_kg=10).status_code == 200
    assert "A-01-01-1-1" in _get(inc, wh)["too_heavy"]
    assert _places(inc, wh, codes=["A-01-01-1-1"], action="BLOCK").status_code == 409
    assert _places(inc, wh, bay="A-01-01", action="REMOVE").status_code == 409
    assert _places(inc, wh, bay="A-02-03", action="BLOCK", note="broken beam").json()["changed"] == 4
    r = _put(inc, wh, tea, "A-02-03-1-1", from_place="A-01-01-1-1")
    assert r.status_code == 400 and "broken beam" in r.json()["detail"]
    u = _get(inc, wh)["utilization"]
    assert (u["blocked"], u["free"], u["percent"]) == (4, 17, 15.0)
    zone = _get(inc, wh)["zones"][0]["id"]
    assert client.delete(f"/api/incharge/warehouses/{wh}/layout/zones/{zone}", headers=inc).status_code == 409

    # Warning from 85%: leave only the 3 filled places open
    codes = [f"A-{a:02d}-{b:02d}-{lv}-{p}" for a in (1, 2) for b in (1, 2, 3) for lv in (1, 2) for p in (1, 2)]
    free = [c for c in codes if c not in ("A-01-01-1-1", "A-01-02-2-1", "A-02-01-1-1")]
    assert _places(inc, wh, codes=free, action="BLOCK").status_code == 200
    u = _get(inc, wh)["utilization"]
    assert u["percent"] == 100.0 and u["warn"] is True

    # The phone apps still get a bay map in the shape they know, by bay
    bm = client.get(f"/api/incharge/warehouses/{wh}/bay-map", headers=inc).json()
    b = next(x for x in bm["bays"] if x["code"] == "A-01-01")
    assert b["used_units"] == 2 and b["fill_percent"] == 100 and b["status"] == "FULL"
    assert client.post(f"/api/incharge/warehouses/{wh}/bays", headers=inc, json={"code": "Q1"}).status_code == 400
    sm = {x["code"]: x for x in client.get(f"/api/app/space-map?warehouse_id={wh}", headers=cli).json()["bays"]}
    assert sm["A-01-01"]["state"] == "MINE" and sm["A-01-01"]["units"] == 2
    other = client.get(f"/api/app/space-map?warehouse_id={wh}", headers=oth).json()["bays"]
    assert all(x["code"] != "A-01-01" for x in other)      # another client learns nothing about it

    # Counting a bay covers all its places
    cnt = client.post("/api/incharge/stock-count", headers=inc, json={"warehouse_id": wh, "bay": "A-01-01", "codes": [], "apply_moves": False}).json()
    assert cnt["expected"] == 2 and len(cnt["missing"]) == 2


def test_rack_stickers():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    _build(inc, wh)
    _build(inc, wh, code="B", aisles=1)
    r = client.post(f"/api/labels/places/{wh}/link", headers=inc, json={"zone": "A", "aisle": 2, "size": "r100"})
    assert r.status_code == 200 and r.json()["stickers"] == 12, r.text
    pdf = client.get(re.sub(r"^https?://[^/]+", "", r.json()["url"]))          # the link opens without signing in
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert client.get(f"/api/labels/places/{wh}.pdf").status_code == 403
    assert client.post(f"/api/labels/places/{wh}/link", headers=cli, json={}).status_code == 403
    assert client.post(f"/api/labels/places/{wh}/link", headers=inc, json={"zone": "Q"}).status_code == 404
    for size in ("a4", "r50"):
        assert client.get(f"/api/labels/places/{wh}.pdf?size={size}", headers=inc).status_code == 200


def test_empty_zone_can_go():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    zone = _build(inc, wh, code="C").json()["zone_id"]
    assert _places(inc, wh, codes=["C-01-01-1-1"], action="REMOVE").json()["changed"] == 1
    assert client.delete(f"/api/incharge/warehouses/{wh}/layout/zones/{zone}", headers=inc).status_code == 200
    assert _get(inc, wh)["has_layout"] is False
