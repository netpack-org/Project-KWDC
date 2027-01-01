"""
Stock rework (2026-12-12): one record of the truth (boxes/lots), one "Send goods in" / "Send goods out" form,
delete before the truck arrives, lot QR with a count, loading finished before the guard lets a truck out,
"Report a problem" approved by admin, insurance per item, admin stock health clean-up.
"""
from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_stock_checkin import _guard

client = TestClient(app)


def _admin():
    r = client.post("/api/auth/login", json={"email": "admin@kwdc.com.np", "password": "Admin@123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _row(hdr, item_id):
    rows = client.get("/api/warehouses/my-inventory", headers=hdr).json()
    rows = rows if isinstance(rows, list) else rows.get("items", rows.get("stock", []))
    return next(r for r in rows if r["id"] == item_id)


def _units(item_id):
    from backend.models import InventoryUnit
    db = _db()
    out = [(u.serial_or_container_no, u.qr_code_hash, u.status, int(u.quantity or 1))
           for u in db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item_id).order_by(InventoryUnit.id).all()]
    db.close()
    return out


def _pass(gp_id):
    from backend.models import GatePass
    db = _db()
    gp = db.query(GatePass).filter(GatePass.id == gp_id).first()
    out = {"status": gp.status, "links": {lk.stock_item_id: lk.linked_quantity for lk in gp.stock_links}}
    db.close()
    return out


def test_send_in_delete_receive_send_out_problem_and_health():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    wh = ids["wh"]
    adm = _admin()

    # Value per unit is required
    bad = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 1 PA 1", "driver_name": "Ram", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"item_name": "Tea", "quantity": 3}]})
    assert bad.status_code == 400 and "value" in bad.json()["detail"], bad.text
    ins = client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh, "commodity_type": "Groceries", "declared_valuation_npr": 50000,
        "covered_quantity": 1000, "stock_manifest_summary": "Tea and rice"})
    assert ins.status_code == 200, ins.text

    # 1. One form: 3 tea boxes (sticker on each) + 50 rice sacks (one lot QR), own truck -> one inbound pass
    r = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "ba 1 pa 1", "driver_name": "Ram", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"], "arriving": "Today 2-4 pm"},
        "items": [{"item_name": "Tea", "quantity": 3, "unit_value_npr": 1000, "qr_mode": "BOX"},
                  {"item_name": "Rice sacks", "quantity": 50, "unit_value_npr": 2000, "qr_mode": "LOT"}]})
    assert r.status_code == 200, r.text
    gp1 = r.json()["gate_pass_id"]
    tea, rice = r.json()["items"][0]["stock_item_id"], r.json()["items"][1]["stock_item_id"]
    assert _pass(gp1)["links"] == {tea: 3, rice: 50}
    assert [u[2] for u in _units(tea)] == ["EXPECTED"] * 3
    assert [(u[2], u[3]) for u in _units(rice)] == [("EXPECTED", 50)]
    j = client.get(f"/api/stock/{rice}/journey", headers=cli_hdr).json()
    assert j["at"] == "ON_TRUCK" and j["can_delete"] and j["qr_mode"] == "LOT" and j["insurance"]["state"] == "AFTER_CHECKIN"
    assert client.get(f"/api/stock/{rice}/journey", headers=oth_hdr).status_code == 404

    # 2. Delete before arrival: rice comes off the pass; the pass stays for tea
    d = client.delete(f"/api/warehouses/my-inventory/{rice}", headers=cli_hdr)
    assert d.status_code == 200, d.text
    assert _pass(gp1) == {"status": "PENDING", "links": {tea: 3}}
    # A pass whose only entry is deleted is cancelled
    r = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 2 PA 2", "driver_name": "Shyam", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"item_name": "Wrong entry", "quantity": 2, "unit_value_npr": 10}]})
    wrong, gpw = r.json()["items"][0]["stock_item_id"], r.json()["gate_pass_id"]
    d = client.delete(f"/api/warehouses/my-inventory/{wrong}", headers=cli_hdr)
    assert d.status_code == 200 and "cancelled" in d.json()["message"], d.text
    assert _pass(gpw)["status"] == "CANCELLED"
    from backend.models import StockDeletionLog
    db = _db()
    assert db.query(StockDeletionLog).filter(StockDeletionLog.sku_code.isnot(None)).count() >= 2
    db.close()

    # 3. Rice again on its own pass; after the guard lets the truck in, it can no longer be deleted
    r = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 3 PA 3", "driver_name": "Gopal", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"item_name": "Rice sacks", "quantity": 50, "unit_value_npr": 2000, "qr_mode": "LOT"}]})
    rice, gp2 = r.json()["items"][0]["stock_item_id"], r.json()["gate_pass_id"]
    g_hdr = _guard(inc_hdr, wh)
    assert client.post(f"/api/guard/passes/{gp2}/decide", headers=g_hdr, json={"decision": "ALLOW"}).status_code == 200
    d = client.delete(f"/api/warehouses/my-inventory/{rice}", headers=cli_hdr)
    assert d.status_code == 409 and "arrived" in d.json()["detail"], d.text
    assert _row(cli_hdr, rice)["can_delete"] is False

    # 4. Receive: tea boxes scanned, rice lot counted (48 of 50)
    for u in _units(tea):
        s = client.post(f"/api/incharge/gate-passes/{gp1}/scan-box", headers=inc_hdr, json={"code": u[1]}).json()
        assert s["ok"], s
    assert client.post(f"/api/incharge/gate-passes/{gp1}/process", headers=inc_hdr, json={"status": "COMPLETED"}).status_code == 200
    lot_code = _units(rice)[0][1]
    s = client.post(f"/api/incharge/gate-passes/{gp2}/scan-box", headers=inc_hdr, json={"code": lot_code}).json()
    assert s["ok"] and s.get("lot"), s
    c = client.post(f"/api/incharge/gate-passes/{gp2}/lot-count", headers=inc_hdr, json={"stock_item_id": rice, "counted": 48})
    assert c.status_code == 200, c.text
    assert client.post(f"/api/incharge/gate-passes/{gp2}/process", headers=inc_hdr, json={"status": "COMPLETED"}).status_code == 200
    t, rr = _row(cli_hdr, tea), _row(cli_hdr, rice)
    assert (t["total_quantity"], t["expected_quantity"]) == (3, 0)
    assert (rr["total_quantity"], rr["expected_quantity"]) == (48, 0)
    assert sorted((u[2], u[3]) for u in _units(rice)) == [("IN_STORAGE", 48), ("MISSING", 2)]
    # Insurance per item, oldest first: 50,000 cover; the client's older stock (Noodles/Rice, 780,000) uses it up
    assert rr["insurance"]["state"] in ("INSURED", "PARTLY", "NOT_INSURED")
    assert rr["warehouse_insurance"]["state"] == "PARTLY"

    # 5. Send out: 2 tea + 20 rice on one pass. Guard cannot let it out before loading is finished.
    o = client.post("/api/warehouses/send-out", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 4 PA 4", "driver_name": "Hari", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": tea, "quantity": 2}, {"stock_item_id": rice, "quantity": 20}]})
    assert o.status_code == 200, o.text
    gp3 = o.json()["gate_pass_id"]
    assert _row(cli_hdr, rice)["reserved_quantity"] == 20 and _row(cli_hdr, rice)["total_quantity"] == 28
    gate = client.get("/api/guard/gate", headers=g_hdr).json()
    card = next(x for x in gate["going_out"] if x["id"] == gp3)
    assert card["loaded"] is False and card["action"] is None
    no = client.post(f"/api/guard/passes/{gp3}/decide", headers=g_hdr, json={"decision": "ALLOW"})
    assert no.status_code == 400 and "loading" in no.json()["detail"], no.text
    in_tea = [u for u in _units(tea) if u[2] == "IN_STORAGE"]
    for u in in_tea[:2]:
        assert client.post(f"/api/incharge/gate-passes/{gp3}/scan-box", headers=inc_hdr, json={"code": u[1]}).json()["ok"]
    early = client.post(f"/api/incharge/gate-passes/{gp3}/finish-loading", headers=inc_hdr, json={})
    assert early.status_code == 400, early.text          # rice not counted yet
    assert client.post(f"/api/incharge/gate-passes/{gp3}/lot-count", headers=inc_hdr,
                       json={"stock_item_id": rice, "counted": 25}).status_code == 400  # more than the pass allows
    assert client.post(f"/api/incharge/gate-passes/{gp3}/lot-count", headers=inc_hdr,
                       json={"stock_item_id": rice, "counted": 20}).status_code == 200
    fl = client.post(f"/api/incharge/gate-passes/{gp3}/finish-loading", headers=inc_hdr, json={})
    assert fl.status_code == 200, fl.text
    ok = client.post(f"/api/guard/passes/{gp3}/decide", headers=g_hdr, json={"decision": "ALLOW"})
    assert ok.status_code == 200 and ok.json()["action"] == "LET_OUT", ok.text
    t, rr = _row(cli_hdr, tea), _row(cli_hdr, rice)
    assert (t["total_quantity"], t["reserved_quantity"], t["dispatched_quantity"]) == (1, 0, 2)
    assert (rr["total_quantity"], rr["reserved_quantity"], rr["dispatched_quantity"]) == (28, 0, 20)
    assert sorted((u[2], u[3]) for u in _units(rice) if u[2] != "MISSING") == [("DISPATCHED", 20), ("IN_STORAGE", 28)]

    # 6. No shortcuts left: a box cannot be marked gone without a pass; "damaged" becomes a report
    box = next(u for u in _units(tea) if u[2] == "IN_STORAGE")
    sh = client.post(f"/api/incharge/units/{box[1]}/verify", headers=inc_hdr, json={"status": "DISPATCHED"})
    assert sh.status_code == 400, sh.text
    dm = client.post(f"/api/incharge/units/{box[1]}/verify", headers=inc_hdr, json={"status": "DAMAGED", "remarks": "wet"})
    assert dm.status_code == 200 and dm.json()["problem"]["status"] == "OPEN", dm.text
    assert _row(cli_hdr, tea)["total_quantity"] == 1                      # nothing changes yet
    pid = dm.json()["problem"]["id"]
    mine = client.get("/api/stock-problems", headers=cli_hdr).json()
    assert any(p["id"] == pid for p in mine)
    assert not any(p["id"] == pid for p in client.get("/api/stock-problems", headers=oth_hdr).json())
    assert client.post(f"/api/admin/stock-problems/{pid}/decide", headers=cli_hdr, json={"approve": True}).status_code == 403
    ap = client.post(f"/api/admin/stock-problems/{pid}/decide", headers=adm, json={"approve": True})
    assert ap.status_code == 200, ap.text
    assert _row(cli_hdr, tea)["total_quantity"] == 0
    assert [u[2] for u in _units(tea)].count("DAMAGED") == 1
    # A client-reported missing count, rejected: nothing changes
    rp = client.post("/api/stock-problems", headers=cli_hdr, json={"stock_item_id": rice, "kind": "MISSING", "quantity": 3})
    assert rp.status_code == 200, rp.text
    rj = client.post(f"/api/admin/stock-problems/{rp.json()['problem']['id']}/decide", headers=adm, json={"approve": False})
    assert rj.status_code == 200 and _row(cli_hdr, rice)["total_quantity"] == 28
    # Checked-in goods cannot be deleted
    assert client.delete(f"/api/warehouses/my-inventory/{rice}", headers=cli_hdr).status_code == 409

    # 7. Journey shows the history
    j = client.get(f"/api/stock/{rice}/journey", headers=cli_hdr).json()
    assert j["at"] == "IN_STORAGE" and j["missing"] == 2 and not j["can_delete"]
    assert any(e["kind"] == "OUTWARD_DISPATCHED" for e in j["events"])

    # 8. Admin health: new entries match; old entries (made before the rework) are moved to the new rules
    h = client.get("/api/admin/stock-health", headers=adm).json()
    assert not any(x["stock_item_id"] in (tea, rice) for x in h["to_fix"])
    assert any(x["item_name"] == "Noodles" for x in h["to_fix"])
    fx = client.post("/api/admin/stock-health/fix", headers=adm, json={})
    assert fx.status_code == 200, fx.text
    h2 = client.get("/api/admin/stock-health", headers=adm).json()
    assert h2["mismatched"] == 0
    noodles = next(r for r in client.get("/api/warehouses/my-inventory", headers=cli_hdr).json()["items"]
                   if r["item_name"] == "Noodles") if isinstance(client.get("/api/warehouses/my-inventory", headers=cli_hdr).json(), dict) else None
    if noodles:
        assert noodles["total_quantity"] == 120


def test_send_in_ktm_truck_and_ask_incharge():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    wh = ids["wh"]
    client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh, "commodity_type": "Goods", "declared_valuation_npr": 900000, "stock_manifest_summary": "Goods"})
    # KTM-WDC truck: the pass is made and the app is told to pick a truck
    r = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"invoice_urls": ["https://example.com/bill.jpg"], "mode": "KTM"},
        "items": [{"item_name": "Cement", "quantity": 10, "unit_value_npr": 800, "qr_mode": "LOT"}]})
    assert r.status_code == 200, r.text
    assert r.json()["next"]["pick_vehicle"] and r.json()["next"]["gate_pass_id"] == r.json()["gate_pass_id"]
    # Ask the in-charge: stickers are made now, the pass when the in-charge issues it, with the stock linked
    r = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"invoice_urls": ["https://example.com/bill.jpg"], "mode": "ASSIST", "supplier_name": "Shree Traders", "supplier_phone": "9800000000",
                                      "expected_date": "20991220"},
        "items": [{"item_name": "Sugar", "quantity": 4, "unit_value_npr": 3000}]})
    assert r.status_code == 200, r.text
    req, sugar = r.json()["assist_request_id"], r.json()["items"][0]["stock_item_id"]
    ip = client.post(f"/api/inbound-assist/{req}/issue-pass", headers=inc_hdr, json={"vehicle_plate": "BA 9 PA 9"})
    assert ip.status_code == 200, ip.text
    assert _pass(ip.json()["gate_pass_id"])["links"] == {sugar: 4}
    # Send-out of goods not checked in is refused
    o = client.post("/api/warehouses/send-out", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 1", "driver_name": "X", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": sugar, "quantity": 1}]})
    assert o.status_code in (400, 409), o.text
