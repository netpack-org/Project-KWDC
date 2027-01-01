"""
Daily work in a Racked Warehouse (step 4, 2026-12-27): a place is suggested, goods are scanned into it, bad places are
refused, pick lists go oldest first in walking order, and counting understands pallet stickers.
"""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_lease_units import _book, _pay_and_start, _warehouse
from tests.test_space_types import _register, _set_type
from tests.test_stock_rework import _admin, _row
from tests.test_warehouse_layout import _build, _get, _places, _put

client = TestClient(app)


def _api(hdr, wh, method, path, **kw):
    return client.request(method, f"/api/incharge/warehouses/{wh}/layout/{path}", headers=hdr, **kw)


def _scan(hdr, wh, *codes):
    return _api(hdr, wh, "POST", "scan", json={"codes": list(codes)})


def _into(hdr, wh, to, *codes, **kw):
    return _api(hdr, wh, "POST", "scan-put", json={"codes": list(codes), "to": to, **kw})


def _stock(cli, hdr, wh, name, qty, pallet=0):
    """Registered and checked in, without a place. Returns item id, box stickers, pallet stickers."""
    from backend.models import InventoryUnit, StockItem
    from backend.services.stock_rules import make_pallets
    item = _register(cli, wh, name, quantity=qty)
    r = client.post(f"/api/incharge/stock/{item}/verify", headers=hdr, json={"verified_quantity": qty})
    assert r.status_code == 200, r.text
    db = _db()
    if pallet:
        make_pallets(db, db.get(StockItem, item), pallet)
        db.commit()
    rows = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item).order_by(InventoryUnit.box_index, InventoryUnit.id).all()
    out = item, [u.serial_or_container_no for u in rows if not u.is_group], [u.serial_or_container_no for u in rows if u.is_group]
    db.close()
    return out


def _places_of(item):
    from backend.models import InventoryUnit
    db = _db()
    out = {u.serial_or_container_no: u.bay_rack_location for u in db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item)}
    db.close()
    return out


def test_scan_pallets_into_places():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    assert _api(inc, wh, "GET", "waiting").status_code == 400          # no layout yet
    _build(inc, wh)
    tea, boxes, pallets = _stock(cli, inc, wh, "Tea", 8, pallet=4)
    assert len(pallets) == 2

    # Waiting goods: each pallet on its own line, each with a different suggested place
    rows = [r for r in _api(inc, wh, "GET", "waiting").json()["rows"] if r["item_id"] == tea]
    assert sorted(r["pallet"] for r in rows) == sorted(pallets) and all(r["units"] == 4 for r in rows)
    assert len({r["suggestion"]["code"] for r in rows}) == 2

    # Scan the pallet, then the place
    s = _scan(inc, wh, pallets[0]).json()
    assert s["units"] == 4 and s["pallets"] == [pallets[0]] and s["weight_kg"] == 100 and len(s["suggestions"]) == 3, s
    first = s["suggestions"][0]["code"]
    r = _into(inc, wh, f"KWP:{wh}:{first}", pallets[0])
    assert r.status_code == 200 and r.json()["moved"] == 4, r.text
    where = _places_of(tea)
    assert where[pallets[0]] == first and sum(v == first for v in where.values()) == 5     # the pallet and its 4 boxes
    assert _row(cli, tea)["total_quantity"] == 8

    # The next pallet is suggested in the same bay, and may not go in the taken place
    s = _scan(inc, wh, pallets[1]).json()["suggestions"][0]
    assert s["bay"] == first.rsplit("-", 2)[0] and "same goods" in s["why"] and s["code"] != first
    r = _into(inc, wh, first, pallets[1])
    assert r.status_code == 400 and "full" in r.json()["detail"]

    # Wrong codes and wrong people
    assert "whole bay" in _into(inc, wh, "A-01-01", pallets[1]).json()["detail"]
    assert "no place" in _into(inc, wh, "A-09-09-1-1", pallets[1]).json()["detail"]
    assert "not a KTM-WDC sticker" in _scan(inc, wh, "HELLO").json()["detail"]
    assert "empty" in _scan(inc, wh, "A-02-03-2-2").json()["detail"]
    assert _scan(oth, wh, pallets[1]).status_code == 403
    late = _register(cli, wh, "Late", quantity=2)                       # not checked in yet
    from backend.models import InventoryUnit
    db = _db()
    code = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == late).first().qr_code_hash
    db.close()
    assert "not checked in" in _scan(inc, wh, code).json()["detail"]

    # Everything in one place moves by scanning the old place
    r = _into(inc, wh, "A-02-03-1-1", first)
    assert r.status_code == 200 and _places_of(tea)[pallets[0]] == "A-02-03-1-1"

    # One box taken off its pallet: the pallet sticker no longer means that box
    r = _into(inc, wh, "A-02-02-1-1", boxes[0])
    assert r.status_code == 200, r.text
    assert _scan(inc, wh, pallets[0]).json()["units"] == 3
    assert _into(inc, wh, "A-02-01-1-1", pallets[0]).status_code == 200
    w = _places_of(tea)
    assert w[boxes[0]] == "A-02-02-1-1" and w[pallets[0]] == "A-02-01-1-1"

    # Loose boxes of the same client may share a place; every move is in the log
    assert _into(inc, wh, "A-02-01-1-1", boxes[0]).status_code == 200
    from backend.models import StockMovementLog
    db = _db()
    assert db.query(StockMovementLog).filter_by(stock_item_id=tea, movement_type="PUT_IN_PLACE").count() == 5
    db.close()


def test_refuses_blocked_heavy_and_other_clients():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    _build(inc, wh, max_weight_kg=60)
    tea, boxes, _p = _stock(cli, inc, wh, "Tea", 4)
    salt, salts, _p = _stock(oth, inc, wh, "Salt", 1)

    r = _into(inc, wh, "A-01-01-1-1", *boxes)                          # 4 x 25 kg
    assert r.status_code == 400 and r.json()["detail"].startswith("Too heavy")
    assert _scan(inc, wh, *boxes).json()["suggestions"] == []
    assert _into(inc, wh, "A-01-01-1-1", *boxes[:2]).status_code == 200
    assert "Too heavy" in _into(inc, wh, "A-01-01-1-1", boxes[2]).json()["detail"]        # 50 kg is already there
    assert _into(inc, wh, "A-01-01-1-1", boxes[2], weight_kg=8).status_code == 200        # weighed: only 8 kg
    assert _scan(inc, wh, boxes[2]).json()["weight_kg"] == 8

    _places(inc, wh, codes=["A-01-01-2-1"], action="BLOCK", note="bent beam")
    assert "bent beam" in _into(inc, wh, "A-01-01-2-1", boxes[3]).json()["detail"]
    assert "A-01-01-2-1" not in [s["code"] for s in _scan(inc, wh, boxes[3]).json()["suggestions"]]
    r = _into(inc, wh, "A-01-01-1-1", salts[0])
    assert r.status_code == 400 and "another client" in r.json()["detail"]
    assert "different clients" in _scan(inc, wh, salts[0], boxes[3]).json()["detail"]
    # a place typed at check-in and the map's "put" follow the same rules
    assert _put(inc, wh, salt, "A-01-01-1-1").status_code == 400
    assert client.post(f"/api/incharge/stock/{salt}/verify", headers=inc, json={"bay_rack_location": "A-01-01-1-1"}).status_code == 400


def test_leased_places_come_first():
    wid, _owner, a, b = _warehouse()
    adm = _admin()
    bid = {}
    for h, n in ((a, 2), (b, 1)):
        r = _book(h, wid, lease_unit="PLACE", unit_count=n)
        assert r.status_code == 200, r.text
        bid[n] = r.json().get("booking_id") or r.json().get("id")
        _pay_and_start(bid[n])
    from backend.models import WarehousePlace
    db = _db()
    mine = {p.code for p in db.query(WarehousePlace).filter_by(booking_id=bid[2])}
    theirs = {p.code for p in db.query(WarehousePlace).filter_by(booking_id=bid[1])}
    free = db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == wid, WarehousePlace.booking_id.is_(None)).first().code
    db.close()
    assert len(mine) == 2 and len(theirs) == 1
    _i, boxes, _p = _stock(a, adm, wid, "Tea", 2)
    s = _scan(adm, wid, *boxes).json()["suggestions"]
    assert {x["code"] for x in s} == mine and all("leased by this client" in x["why"].lower() for x in s)
    assert "leased to another client" in _into(adm, wid, theirs.pop(), *boxes).json()["detail"]
    assert "not one of this client's leased places" in _into(adm, wid, free, *boxes).json()["detail"]
    assert _into(adm, wid, s[0]["code"], *boxes).status_code == 200


def test_pick_list_oldest_first_and_count():
    ids, cli, oth, inc, _ = _setup()
    wh = ids["wh"]
    _build(inc, wh)
    tea, boxes, pallets = _stock(cli, inc, wh, "Tea", 9, pallet=3)
    for p, to in zip(pallets, ("A-01-01-1-1", "A-01-03-1-1", "A-02-01-1-1")):
        assert _into(inc, wh, to, p).status_code == 200
    from backend.models import InventoryUnit
    db = _db()                                                          # the last pallet came in first
    for u in db.query(InventoryUnit).filter(InventoryUnit.serial_or_container_no.in_(boxes[6:])):
        u.checked_in_at = datetime.utcnow() - timedelta(days=9)
    db.commit()
    db.close()
    o = client.post("/api/warehouses/send-out", headers=cli, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 4 PA 4", "driver_name": "Hari", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": tea, "quantity": 5}]})
    assert o.status_code == 200, o.text
    gp = o.json()["gate_pass_id"]

    def pick():
        return client.get(f"/api/incharge/gate-passes/{gp}/pick-list", headers=inc).json()
    d = pick()
    assert [(s["place"], s["quantity"]) for s in d["steps"]] == [("A-01-01-1-1", 2), ("A-02-01-1-1", 3)], d["steps"]
    assert d["steps"][1]["pallets"] == [pallets[2]] and d["steps"][0]["pallets"] == []
    assert (d["total_units"], d["total_left"]) == (5, 5) and len(d["lines"][0]["pick_units"]) == 5
    r = client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc, json={"code": pallets[2]}).json()
    assert r["ok"] and r["count"] == 3
    d = pick()
    assert d["total_left"] == 2 and [s["place"] for s in d["steps"]] == ["A-01-01-1-1"] and d["lines"][0]["loaded"] == 3
    for b in boxes[:2]:
        assert client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc, json={"code": b}).json()["ok"]
    assert pick()["total_left"] == 0 and pick()["steps"] == []

    # Counting: a pallet sticker counts its boxes; goods found elsewhere are written to the counted place
    def count(bay, codes, move=False):
        r = client.post("/api/incharge/stock-count", headers=inc, json={"warehouse_id": wh, "bay": bay, "codes": codes, "apply_moves": move})
        assert r.status_code == 200, r.text
        return r.json()
    plan = _api(inc, wh, "GET", "count-plan").json()
    assert len(plan) == 6 and all(b["last_counted"] is None for b in plan)
    c = count("A-01-03", [pallets[1]])
    assert (c["expected"], c["found"], c["missing"], c["extra"]) == (3, 3, [], [])
    c = count("A-02-02-1-1", [pallets[1]], move=True)
    assert len(c["extra"]) == 3 and c["moved"] == 3 and _places_of(tea)[pallets[1]] == "A-02-02-1-1"
    plan = _api(inc, wh, "GET", "count-plan").json()
    done = next(b for b in plan if b["bay"] == "A-01-03")
    assert done["last_counted"] and done["last_ok"] and plan[-1]["bay"] == "A-01-03"


def test_other_types_have_none_of_this():
    ids, cli, oth, inc, _ = _setup()
    _set_type(ids["wh"], "COVERED_GODOWN")
    assert _api(inc, ids["wh"], "GET", "waiting").status_code == 400
    assert _scan(inc, ids["wh"], "X").status_code == 400
