"""
The in-charge never has to scan: 1000 boxes are counted, the number is typed and approved, coming in and going out.
Scanning stays possible and can be mixed with a count. Drivers, in-charges and equipment owners use the phone apps, not web pages.
"""
from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_profile_photo_and_pin import admin_headers
from tests.test_stock_checkin import _boxes, _guard, _item

client = TestClient(app)


def _goods(cli, wh, name, n):
    r = client.post("/api/warehouses/my-inventory", headers=cli, json={"warehouse_id": wh, "item_name": name, "quantity": n, "unit_value_npr": 10})
    assert r.status_code == 200, r.text
    j = r.json()
    client.post("/api/insurance/request", headers=cli, json={"warehouse_id": wh, "commodity_type": name, "declared_valuation_npr": 100000,
                                                              "covered_quantity": n, "stock_manifest_summary": name})
    return j.get("id") or j.get("stock_item_id") or j["item"]["id"]


def _truck_in(cli, inc, wh, item, n):
    p = client.post("/api/incharge/gate-pass", headers=cli, json={
        "warehouse_id": wh, "pass_type": "inbound", "vehicle_plate": "BA 4 KHA 4", "driver_name": "Ram",
        "linked_stock_entries": [{"stock_item_id": item, "quantity": n}]})
    assert p.status_code == 200, p.text
    gp = p.json()["gate_pass_id"]
    assert client.post(f"/api/incharge/gate-passes/{gp}/arrived", headers=inc).status_code == 200
    return gp


def _count(inc, gp, item, n):
    return client.post(f"/api/incharge/gate-passes/{gp}/lot-count", headers=inc, json={"stock_item_id": item, "counted": n})


def _truck_out(cli, item, n):
    from backend.models import GatePass, GatePassStockLink
    d = client.post("/api/warehouses/my-inventory/dispatch", headers=cli, json={"stock_item_id": item, "quantity": n,
                    "vehicle_plate": "BA 5 KHA 5", "driver_name": "Hari", "driver_phone": "9800000000"})
    assert d.status_code == 200, d.text
    db = _db()
    gp = (db.query(GatePass).join(GatePassStockLink, GatePassStockLink.gate_pass_id == GatePass.id)
          .filter(GatePassStockLink.stock_item_id == item, GatePass.pass_type == "OUTWARD").order_by(GatePass.id.desc()).first().id)
    db.close()
    return gp


def test_a_thousand_boxes_by_count_in_and_out():
    ids, cli, _oth, inc, _drv = _setup()
    wh = ids["wh"]
    item = _goods(cli, wh, "Noodles", 1000)
    gp = _truck_in(cli, inc, wh, item, 1000)
    prog = _count(inc, gp, item, 998).json()["progress"]
    assert prog["scanned"] == 998 and prog["items"][0]["counted"] == 998
    assert client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc, json={"status": "COMPLETED"}).status_code == 200
    it = _item(cli, item)
    assert it["total_quantity"] == 998 and it["expected_quantity"] == 0
    st = [b[2] for b in _boxes(item)]
    assert st.count("IN_STORAGE") == 998 and st.count("MISSING") == 2

    out = _truck_out(cli, item, 600)
    guard = _guard(inc, wh)
    assert client.post(f"/api/guard/passes/{out}/decide", headers=guard, json={"decision": "ALLOW"}).status_code == 400   # not loaded yet
    assert _count(inc, out, item, 601).status_code == 400           # never more than the pass allows
    assert _count(inc, out, item, 600).status_code == 200
    assert client.post(f"/api/incharge/gate-passes/{out}/finish-loading", headers=inc, json={}).status_code == 200
    ok = client.post(f"/api/guard/passes/{out}/decide", headers=guard, json={"decision": "ALLOW"})
    assert ok.status_code == 200, ok.text
    it = _item(cli, item)
    assert it["total_quantity"] == 398 and it["dispatched_quantity"] == 600 and it["reserved_quantity"] == 0

    # Box 1 is marked as gone, but it is still on the shelf: scanning it is fine, another box takes its place. Numbers stay equal.
    boxes = _boxes(item)
    assert boxes[0][2] == "DISPATCHED"
    out2 = _truck_out(cli, item, 1)
    s = client.post(f"/api/incharge/gate-passes/{out2}/scan-box", headers=inc, json={"code": boxes[0][1]}).json()
    assert s["ok"], s
    st = [b[2] for b in _boxes(item)]
    assert st.count("DISPATCHED") == 600 and st.count("LOADED") == 1 and st.count("IN_STORAGE") == 397
    client.post(f"/api/incharge/gate-passes/{out2}/finish-loading", headers=inc, json={})
    assert client.post(f"/api/guard/passes/{out2}/decide", headers=guard, json={"decision": "ALLOW"}).status_code == 200
    # It was really scanned out now: the same sticker again is a copy and is refused
    out3 = _truck_out(cli, item, 1)
    s = client.post(f"/api/incharge/gate-passes/{out3}/scan-box", headers=inc, json={"code": boxes[0][1]}).json()
    assert not s["ok"] and s["reason"] == "GONE"


def test_some_scanned_and_the_rest_counted():
    ids, cli, _oth, inc, _drv = _setup()
    item = _goods(cli, ids["wh"], "Soap", 10)
    gp = _truck_in(cli, inc, ids["wh"], item, 10)
    for b in _boxes(item)[:3]:
        assert client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc, json={"code": b[1]}).json()["ok"]
    assert _count(inc, gp, item, 2).status_code == 400              # fewer than already scanned
    assert _count(inc, gp, item, 9).json()["progress"]["scanned"] == 9
    assert client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc, json={"status": "COMPLETED"}).status_code == 200
    it = _item(cli, item)
    st = [b[2] for b in _boxes(item)]
    assert it["total_quantity"] == 9 and it["expected_quantity"] == 0
    assert st.count("IN_STORAGE") == 9 and st.count("MISSING") == 1

    # Stock count by number: equal is fine, a difference is reported once and changes nothing by itself
    url = "/api/incharge/stock-count/by-number"
    row = next(r for r in client.get(url, headers=inc, params={"warehouse_id": ids["wh"]}).json() if r["stock_item_id"] == item)
    assert row["on_hand"] == 9
    body = lambda n: {"warehouse_id": ids["wh"], "counts": [{"stock_item_id": item, "counted": n}]}  # noqa: E731
    assert client.post(url, headers=inc, json=body(9)).json()["different"] == 0
    r = client.post(url, headers=inc, json=body(7)).json()
    assert r["different"] == 1 and r["reports_sent"] == 1
    assert client.post(url, headers=inc, json=body(7)).json()["reports_sent"] == 0
    assert _item(cli, item)["total_quantity"] == 9
    past = client.get("/api/incharge/stock-count", headers=inc, params={"warehouse_id": ids["wh"]}).json()
    assert past[0]["missing"] == 2 and past[0]["found"] == 7
    assert client.post(url, headers=cli, json=body(7)).status_code == 403
    open_ = [p for p in client.get("/api/stock-problems", headers=admin_headers(), params={"status": "OPEN"}).json() if p["stock_item_id"] == item]
    assert len(open_) == 1 and open_[0]["kind"] == "MISSING" and open_[0]["quantity"] == 2


def test_phone_app_roles_have_no_web_page():
    for path, app_name in (("/driver", "KTM-WDC Ops"), ("/incharge", "KTM-WDC Ops"), ("/equipment", "KTM-WDC")):
        r = client.get(path)
        assert r.status_code == 200 and f"work in the {app_name} app" in r.text and "Get the app" not in r.text
    for path in ("/client", "/owner", "/fleet", "/security", "/admin"):
        assert "please use the app" not in client.get(path).text


def test_no_stock_on_a_cancelled_booking():
    from backend.models import BookingStatus, WarehouseRequest
    ids, cli, _oth, _inc, _drv = _setup()
    _goods(cli, ids["wh"], "Tea", 2)
    db = _db()
    mine = db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id == ids["wh"]).all()
    assert mine
    for b in mine:
        b.status = BookingStatus.CANCELLED
    db.commit()
    db.close()
    r = client.post("/api/warehouses/my-inventory", headers=cli, json={"warehouse_id": ids["wh"], "item_name": "Tea", "quantity": 2, "unit_value_npr": 10})
    assert r.status_code == 400 and "cancelled" in r.json()["detail"]
    places = client.get("/api/warehouses/my-inventory", headers=cli).json()["active_bookings"]
    assert not any(b["warehouse_id"] == ids["wh"] for b in places)
