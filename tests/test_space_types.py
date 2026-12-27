"""
Warehouse types (2026-12-27): one list everywhere, and bays / racks / floor plan only for a Racked Warehouse.
In every other type goods are simply in the client's "Whole leased space".
"""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.space_types import NOT_PLACED, SPACE_TYPES, WHOLE_SPACE_TEXT
from tests.test_app_screens import _setup
from tests.test_stock_rework import _admin, _row

client = TestClient(app)
VALUES = [t[0] for t in SPACE_TYPES]


def _set_type(wh, value):
    return client.post(f"/api/admin/warehouses/{wh}/space-type", headers=_admin(), json={"space_type": value})


def _register(hdr, wh, name, **extra):
    r = client.post("/api/warehouses/stock/register", headers=hdr, json={
        "warehouse_id": wh, "items": [{"item_name": name, "quantity": 3, "unit_value_npr": 100, **extra}]})
    assert r.status_code == 200, r.text
    return r.json()["items"][0]["stock_item_id"]


def test_one_list_everywhere():
    from backend.models import SpaceType
    assert set(VALUES) == {t.value for t in SpaceType}
    api = client.get("/api/warehouses/space-types").json()
    assert [t["value"] for t in api] == VALUES
    assert [t["value"] for t in api if t["uses_bays"]] == ["RACKED_WAREHOUSE"]
    pages = Path(__file__).resolve().parent.parent / "frontend" / "templates"
    for page, box in (("client_dashboard.html", "filterType"), ("owner_dashboard.html", "propSpaceType"), ("marketplace.html", "filterType")):
        html = (pages / page).read_text(encoding="utf-8")
        block = html[html.index(f'<select id="{box}"'):]
        block = block[:block.index("</select>")]
        assert [v for v in re.findall(r'<option value="([^"]*)"', block) if v not in ("", "ALL")] == VALUES, page
    admin = (pages / "admin_dashboard.html").read_text(encoding="utf-8")
    line = next(ln for ln in admin.splitlines() if "const WAREHOUSE_TYPES" in ln)
    assert re.findall(r"\['([A-Z_]+)'", line) == VALUES
    for v in VALUES:
        assert client.get("/api/warehouses/rate-guidance", params={"space_type": v}).json()["space_type"] == v


def test_bays_only_in_a_racked_warehouse():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    # Racked: places are kept, goods without a place say so
    tea = _register(cli, wh, "Tea", bay_code="C1")
    salt = _register(cli, wh, "Salt")
    assert _row(cli, tea)["bay_rack_location"] == "C1" and _row(cli, salt)["bay_rack_location"] == NOT_PLACED
    assert client.get(f"/api/incharge/warehouses/{wh}/bay-map", headers=inc).json()["uses_bays"] is True
    assert client.post(f"/api/incharge/warehouses/{wh}/bays", headers=inc, json={"code": "C1"}).status_code == 200

    # Only an admin may change the type, and only to one on the list
    assert client.post(f"/api/admin/warehouses/{wh}/space-type", headers=cli, json={"space_type": "COVERED_GODOWN"}).status_code == 403
    assert _set_type(wh, "CASTLE").status_code == 400
    assert _set_type(wh, "COVERED_GODOWN").json()["uses_bays"] is False

    # Godown: no bays anywhere, even for goods that had one before
    row = _row(cli, tea)
    assert (row["bay_rack_location"], row["bay_code"], row["allocation_scope"], row["uses_bays"]) == (WHOLE_SPACE_TEXT, None, "WHOLE_SPACE", False)
    summary = client.get("/api/warehouses/my-inventory", headers=cli).json()["summary"]
    assert "utilization_percent" not in summary and "estimated_occupied_sqft" not in summary
    bm = client.get(f"/api/incharge/warehouses/{wh}/bay-map", headers=inc).json()
    assert bm["bays"] == [] and bm["uses_bays"] is False and bm["whole_space_units"] > 0
    assert client.post(f"/api/incharge/warehouses/{wh}/bays", headers=inc, json={"code": "Z9"}).status_code == 400
    sm = client.get(f"/api/app/space-map?warehouse_id={wh}", headers=cli).json()
    assert sm["bays"] == [] and sm["has_bays"] is False and sm["whole_space"]
    rice = _register(cli, wh, "Rice sacks", bay_code="C1")
    v = client.post(f"/api/incharge/stock/{rice}/verify", headers=inc, json={"bay_rack_location": "Zone B / Rack 3"})
    assert v.status_code == 200 and v.json()["bay_rack_location"] == WHOLE_SPACE_TEXT, v.text
    assert client.get(f"/api/stock/{rice}/journey", headers=cli).json().get("bay", WHOLE_SPACE_TEXT) == WHOLE_SPACE_TEXT

    # Changed back: the old places are still there, and godown goods can now be put in a bay
    assert _set_type(wh, "RACKED_WAREHOUSE").status_code == 200
    assert _row(cli, tea)["bay_rack_location"] == "C1"
    v = client.post(f"/api/incharge/stock/{rice}/verify", headers=inc, json={"bay_rack_location": WHOLE_SPACE_TEXT})
    assert v.json()["bay_rack_location"] == WHOLE_SPACE_TEXT          # the shown text sent back is not a bay name
    v = client.post(f"/api/incharge/stock/{rice}/verify", headers=inc, json={"bay_rack_location": "D4"})
    assert v.json()["bay_rack_location"] == "D4", v.text
    assert _row(cli, rice)["bay_rack_location"] == "D4"


def test_count_without_bays_covers_one_clients_space():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    _set_type(wh, "COVERED_GODOWN")
    a, b = _register(cli, wh, "Mine"), _register(oth, wh, "Theirs")
    for i in (a, b):
        assert client.post(f"/api/incharge/stock/{i}/verify", headers=inc, json={}).status_code == 200
    from tests.test_stock_rework import _units
    codes = [u[1] for u in _units(a)]
    r = client.post("/api/incharge/stock-count", headers=inc, json={"warehouse_id": wh, "bay": "A1", "codes": codes, "apply_moves": True}).json()
    assert r["bay"] == WHOLE_SPACE_TEXT and r["found"] == 3 and r["moved"] == 0
    assert all(m["item_name"] != "Theirs" for m in r["missing"])      # another client's goods are not reported missing
    assert client.post("/api/incharge/stock-count", headers=inc, json={"warehouse_id": wh, "bay": "A1", "codes": []}).status_code == 400


def test_owner_types_are_saved_as_chosen():
    from backend.routers.warehouses import normalize_space_type
    assert [normalize_space_type(v).value for v in VALUES] == VALUES
    assert normalize_space_type("dry_storage").value == "COVERED_GODOWN" and normalize_space_type("open_yard").value == "WALLED_LAND_PLOT"
