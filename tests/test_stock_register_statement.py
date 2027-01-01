"""
Stock in three steps (2026-12-19): Register stock -> Insurance (from the registered value) -> Send goods in,
and the stock statement (before -> +in / -out -> after) on every check-in and every truck out.
"""
from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _setup
from tests.test_stock_checkin import _guard
from tests.test_stock_rework import _row, _units

client = TestClient(app)


def test_register_then_send_in_and_statement():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    wh = ids["wh"]

    # Step 1: register two items, no truck yet
    bad = client.post("/api/warehouses/stock/register", headers=cli_hdr, json={
        "warehouse_id": wh, "items": [{"item_name": "Soap", "quantity": 4}]})
    assert bad.status_code == 400 and "value" in bad.json()["detail"], bad.text
    r = client.post("/api/warehouses/stock/register", headers=cli_hdr, json={
        "warehouse_id": wh, "items": [{"item_name": "Soap cartons", "quantity": 4, "unit_value_npr": 500, "qr_mode": "BOX"},
                                      {"item_name": "Sugar sacks", "quantity": 10, "unit_value_npr": 3000, "qr_mode": "LOT"}]})
    assert r.status_code == 200, r.text
    j = r.json()
    soap, sugar = j["items"][0]["stock_item_id"], j["items"][1]["stock_item_id"]
    assert j["registered_quantity"] >= 14 and j["registered_value_npr"] >= 32000
    assert j["next"] in ("INSURANCE", "SEND_IN") and "insurance" in j
    assert [u[2] for u in _units(soap)] == ["EXPECTED"] * 4          # stickers ready
    assert _row(cli_hdr, soap)["is_registered"] is True

    # Waiting list per warehouse, with the insurance position worked out from the registered value
    lst = client.get("/api/warehouses/stock/registered", headers=cli_hdr).json()["warehouses"]
    w = next(x for x in lst if x["warehouse_id"] == wh)
    assert {i["stock_item_id"] for i in w["items"]} >= {soap, sugar}
    assert w["insurance"]["stored_value_npr"] >= 32000
    assert client.get("/api/warehouses/stock/registered", headers=oth_hdr).json()["warehouses"] == [] or \
        all(i["stock_item_id"] not in (soap, sugar) for x in client.get("/api/warehouses/stock/registered", headers=oth_hdr).json()["warehouses"] for i in x["items"])

    assert w["suggested_cover"]["needed"] and w["suggested_cover"]["value_npr"] >= 32000

    # Step 2: insurance request (pre-filled amounts come from the list above)
    ins = client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh, "commodity_type": "FMCG", "declared_valuation_npr": w["registered_value_npr"],
        "covered_quantity": w["registered_quantity"], "stock_manifest_summary": "Soap and sugar"})
    assert ins.status_code == 200, ins.text

    # Step 3: send the registered goods in (the quantity comes from the registration)
    s = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 5 PA 5", "driver_name": "Sita", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": soap, "use_registered": True, "quantity": 1},
                  {"stock_item_id": sugar, "use_registered": True, "quantity": 1}]})
    assert s.status_code == 200, s.text
    gp = s.json()["gate_pass_id"]
    assert {i["stock_item_id"]: i["quantity"] for i in s.json()["items"]} == {soap: 4, sugar: 10}
    assert len(_units(soap)) == 4                                     # no extra stickers were made
    assert _row(cli_hdr, soap)["is_registered"] is False
    again = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 5 PA 6", "driver_name": "Sita", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": soap, "use_registered": True, "quantity": 4}]})
    assert again.status_code == 409, again.text                       # already on a pass

    # Check in: 4 soap boxes scanned, sugar lot counted 9 of 10
    g_hdr = _guard(inc_hdr, wh)
    assert client.post(f"/api/guard/passes/{gp}/decide", headers=g_hdr, json={"decision": "ALLOW"}).status_code == 200
    for u in _units(soap):
        assert client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc_hdr, json={"code": u[1]}).json()["ok"]
    lot = _units(sugar)[0][1]
    assert client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc_hdr, json={"code": lot}).json()["ok"]
    assert client.post(f"/api/incharge/gate-passes/{gp}/lot-count", headers=inc_hdr, json={"stock_item_id": sugar, "counted": 9}).status_code == 200
    done = client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc_hdr, json={"status": "COMPLETED"})
    assert done.status_code == 200 and "Stock now: 4 Soap cartons, 9 Sugar sacks." in done.json()["message"], done.text

    # Send out 3 sugar
    o = client.post("/api/warehouses/send-out", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 6 PA 6", "driver_name": "Hari", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": sugar, "quantity": 3}]})
    assert o.status_code == 200, o.text
    gp_out = o.json()["gate_pass_id"]
    assert client.post(f"/api/incharge/gate-passes/{gp_out}/lot-count", headers=inc_hdr, json={"stock_item_id": sugar, "counted": 3}).status_code == 200
    assert client.post(f"/api/incharge/gate-passes/{gp_out}/finish-loading", headers=inc_hdr, json={}).status_code == 200
    assert client.post(f"/api/guard/passes/{gp_out}/decide", headers=g_hdr, json={"decision": "ALLOW"}).status_code == 200

    # Statement: sugar 0 -> +9 -> 9 -> -3 -> 6
    st = client.get("/api/stock/statement", headers=cli_hdr, params={"stock_item_id": sugar}).json()
    it = st["items"][0]
    assert (it["opening"], it["total_in"], it["total_out"], it["closing"]) == (0, 9, 3, 6), it
    assert [(ln["kind"], ln["before"], ln["in"], ln["out"], ln["after"]) for ln in it["lines"]] == [("In", 0, 9, 0, 9), ("Out", 9, 0, 3, 6)]
    assert it["lines"][1]["gate_pass"]
    soap_st = client.get("/api/stock/statement", headers=cli_hdr, params={"stock_item_id": soap}).json()["items"][0]
    assert (soap_st["total_in"], soap_st["closing"]) == (4, 4)

    # The in-charge sees the same statement for their warehouse; another client and a driver do not
    inc = client.get("/api/stock/statement", headers=inc_hdr, params={"stock_item_id": sugar})
    assert inc.status_code == 200 and inc.json()["items"][0]["closing"] == 6
    assert client.get("/api/stock/statement", headers=oth_hdr, params={"stock_item_id": sugar}).status_code == 404
    assert client.get("/api/stock/statement", headers=drv_hdr).status_code in (401, 403)
    # Download: the link carries its own short-lived key, and an expired or made-up one is refused
    link = client.post("/api/labels/statement/link", headers=cli_hdr, json={"stock_item_id": sugar})
    assert link.status_code == 200, link.text
    csv_url = link.json()["url"]
    csv = client.get(csv_url[csv_url.index("/api/labels"):])
    assert csv.status_code == 200 and "Sugar sacks" in csv.text and "Closing" in csv.text
    assert client.get("/api/labels/statement.csv?t=nonsense").status_code == 403
    assert client.post("/api/labels/statement/link", json={"stock_item_id": sugar}).status_code == 401
    assert client.post("/api/labels/statement/link", headers=oth_hdr, json={"stock_item_id": sugar}).status_code == 404
    # A period after everything happened: opening = closing = 6, nothing in or out
    later = client.get("/api/stock/statement", headers=cli_hdr, params={"stock_item_id": sugar, "date_from": "2099-01-01"}).json()["items"][0]
    assert (later["opening"], later["total_in"], later["total_out"], later["closing"]) == (6, 0, 0, 6)
    assert client.get("/api/stock/statement", headers=cli_hdr, params={"date_from": "19-12-2026"}).status_code == 400


def test_short_delivery_typed_count_keeps_boxes_and_totals_equal():
    """4 of 5 boxes arrive and the in-charge types 4: 4 in storage, 1 missing, nothing still coming."""
    ids, cli_hdr, _, inc_hdr, _ = _setup()
    wh = ids["wh"]
    r = client.post("/api/warehouses/stock/register", headers=cli_hdr, json={
        "warehouse_id": wh, "items": [{"item_name": "Tea cartons", "quantity": 5, "unit_value_npr": 700, "qr_mode": "BOX"}]})
    tea = r.json()["items"][0]["stock_item_id"]
    assert client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh, "commodity_type": "FMCG", "declared_valuation_npr": 800000, "stock_manifest_summary": "Tea"}).status_code == 200
    s = client.post("/api/warehouses/send-in", headers=cli_hdr, json={
        "warehouse_id": wh, "truck": {"mode": "OWN", "vehicle_plate": "BA 7 PA 7", "driver_name": "Ram", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]},
        "items": [{"stock_item_id": tea, "use_registered": True, "quantity": 5}]})
    assert s.status_code == 200, s.text
    done = client.post(f"/api/incharge/gate-passes/{s.json()['gate_pass_id']}/process", headers=inc_hdr, json={
        "status": "COMPLETED", "verified_links": [{"stock_item_id": tea, "quantity": 4}]})
    assert done.status_code == 200 and "Stock now: 4 Tea cartons." in done.json()["message"], done.text
    assert sorted(u[2] for u in _units(tea)) == ["IN_STORAGE"] * 4 + ["MISSING"]
    it = client.get("/api/stock/statement", headers=cli_hdr, params={"stock_item_id": tea}).json()["items"][0]
    assert (it["opening"], it["total_in"], it["closing"], it["now_in_warehouse"], it["coming_in"]) == (0, 4, 4, 4, 0), it
