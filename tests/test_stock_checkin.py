"""
Stock check-in rule: goods the client logs are only *expected* until the in-charge scans or counts them in.
Nothing can go out before that. One QR sticker per box, sticker PDF / gate pass picture downloads with signed links,
and the guard scans boxes onto the truck before letting it out.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def _item(hdr, item_id):
    rows = client.get("/api/warehouses/my-inventory", headers=hdr).json()
    rows = rows if isinstance(rows, list) else rows.get("items", rows.get("stock", []))
    return next(r for r in rows if r["id"] == item_id)


def _boxes(item_id):
    from backend.models import InventoryUnit
    db = _db()
    out = [(u.serial_or_container_no, u.qr_code_hash, u.status) for u in db.query(InventoryUnit)
           .filter(InventoryUnit.stock_item_id == item_id, InventoryUnit.is_group != True)  # noqa: E712
           .order_by(InventoryUnit.box_index).all()]
    db.close()
    return out


def _guard(inc_hdr, wh):
    phone = f"95{random.randint(10000000, 99999999)}"
    r = client.post("/api/guard/manage", headers=admin_headers(), json={"full_name": "Gate Guard", "phone_number": phone,
                                                                 "warehouse_id": wh, "pin": "7391"})
    assert r.status_code == 200, r.text
    lg = client.post("/api/guard/login", json={"phone_number": phone, "pin": "7391"})
    assert lg.status_code == 200, lg.text
    return {"Authorization": f"Bearer {lg.json()['access_token']}"}


def test_stock_waits_for_check_in_then_boxes_go_out():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    wh = ids["wh"]

    # 1. Client logs 5 boxes: they are expected, not free to send out
    r = client.post("/api/warehouses/my-inventory", headers=cli_hdr,
                    json={"warehouse_id": wh, "item_name": "Biscuits", "quantity": 5, "bay_code": "A1", "unit_value_npr": 100})
    assert r.status_code == 200, r.text
    item_id = r.json().get("id") or r.json().get("stock_item_id") or r.json()["item"]["id"]
    it = _item(cli_hdr, item_id)
    assert it["expected_quantity"] == 5 and it["total_quantity"] == 0 and it["can_send_out"] == 0
    boxes = _boxes(item_id)
    assert len(boxes) == 5 and all(b[2] == "EXPECTED" for b in boxes)

    # 2. Every way out is blocked
    d = client.post("/api/warehouses/my-inventory/dispatch", headers=cli_hdr, json={"stock_item_id": item_id, "quantity": 1})
    assert d.status_code == 400, d.text
    assert "check" in d.json()["detail"].lower()
    o = client.post("/api/incharge/gate-pass", headers=inc_hdr,
                    json={"warehouse_id": wh, "client_id": None, "pass_type": "outbound", "vehicle_plate": "BA 2 KHA 1",
                          "driver_name": "X", "linked_stock_entries": [{"stock_item_id": item_id, "quantity": 1}]})
    assert o.status_code == 400, o.text

    ins = client.post("/api/insurance/request", headers=cli_hdr, json={
        "warehouse_id": wh, "commodity_type": "Biscuits", "declared_valuation_npr": 100000,
        "covered_quantity": 100, "stock_manifest_summary": "Biscuit boxes"})
    assert ins.status_code == 200, ins.text
    # 3. Client raises an inbound pass for the 5 boxes; the in-charge lets the truck in -> still waiting
    p = client.post("/api/incharge/gate-pass", headers=cli_hdr,
                    json={"warehouse_id": wh, "pass_type": "inbound", "vehicle_plate": "BA 4 KHA 4", "driver_name": "Ram",
                          "linked_stock_entries": [{"stock_item_id": item_id, "quantity": 5}]})
    assert p.status_code == 200, p.text
    gp_id = p.json().get("id") or p.json().get("gate_pass_id") or p.json()["gate_pass"]["id"]
    a = client.post(f"/api/incharge/gate-passes/{gp_id}/arrived", headers=inc_hdr)
    assert a.status_code == 200, a.text
    prog = a.json()["progress"]
    assert prog["arrived"] and prog["quantity"] == 5 and prog["scanned"] == 0 and prog["box_scan_possible"]
    assert _item(cli_hdr, item_id)["can_send_out"] == 0

    # 4. In-charge scans boxes in: +1 each, same box twice / unknown / box not on this pass refused
    s = client.post(f"/api/incharge/gate-passes/{gp_id}/scan-box", headers=inc_hdr, json={"code": boxes[0][1]}).json()
    assert s["ok"] and s["progress"]["scanned"] == 1, s
    s = client.post(f"/api/incharge/gate-passes/{gp_id}/scan-box", headers=inc_hdr, json={"code": boxes[0][0]}).json()
    assert not s["ok"] and s["reason"] == "ALREADY"
    s = client.post(f"/api/incharge/gate-passes/{gp_id}/scan-box", headers=inc_hdr, json={"code": "NOPE-123"}).json()
    assert not s["ok"] and s["reason"] == "UNKNOWN"
    s = client.post(f"/api/incharge/gate-passes/{gp_id}/scan-box", headers=inc_hdr, json={"code": ids["qr"]}).json()
    assert not s["ok"] and s["reason"] == "NOT_ON_PASS"
    for b in boxes[1:3]:
        assert client.post(f"/api/incharge/gate-passes/{gp_id}/scan-box", headers=inc_hdr, json={"code": b[1]}).json()["ok"]
    it = _item(cli_hdr, item_id)
    assert it["total_quantity"] == 3 and it["expected_quantity"] == 2 and it["can_send_out"] == 3

    # 5. Finish the pass: 2 boxes never arrived -> marked missing, not usable
    f = client.post(f"/api/incharge/gate-passes/{gp_id}/process", headers=inc_hdr, json={"status": "COMPLETED"})
    assert f.status_code == 200, f.text
    it = _item(cli_hdr, item_id)
    assert it["total_quantity"] == 3 and it["expected_quantity"] == 0
    st = [b[2] for b in _boxes(item_id)]
    assert st.count("IN_STORAGE") == 3 and st.count("MISSING") == 2

    # 6. A typed count (no pass) also checks goods in
    r2 = client.post("/api/warehouses/my-inventory", headers=cli_hdr,
                     json={"warehouse_id": wh, "item_name": "Soap", "quantity": 4, "bay_code": "A2"})
    item2 = r2.json().get("id") or r2.json().get("stock_item_id") or r2.json()["item"]["id"]
    q = client.get("/api/incharge/stock-to-check", headers=inc_hdr).json()
    assert any(x["id"] == item2 and x["expected_quantity"] == 4 for x in q)
    v = client.post(f"/api/incharge/stock/{item2}/verify", headers=inc_hdr, json={"verified_quantity": 4})
    assert v.status_code == 200, v.text
    assert v.json()["total_quantity"] == 4 and v.json()["expected_quantity"] == 0
    assert not any(x["id"] == item2 for x in client.get("/api/incharge/stock-to-check", headers=inc_hdr).json())

    # 7. Sending out 2 boxes: the guard must scan them onto the truck
    d = client.post("/api/warehouses/my-inventory/dispatch", headers=cli_hdr,
                    json={"stock_item_id": item_id, "quantity": 2, "vehicle_plate": "BA 5 KHA 5", "driver_name": "Hari"})
    assert d.status_code == 200, d.text
    assert client.post("/api/warehouses/my-inventory/dispatch", headers=cli_hdr,
                       json={"stock_item_id": item_id, "quantity": 2}).status_code in (400, 409)   # only 1 left / locked
    db = _db()
    from backend.models import GatePass, GatePassStockLink
    out = (db.query(GatePass).join(GatePassStockLink, GatePassStockLink.gate_pass_id == GatePass.id)
           .filter(GatePassStockLink.stock_item_id == item_id, GatePass.pass_type == "OUTWARD").first())
    out_id = out.id
    db.close()
    g_hdr = _guard(inc_hdr, wh)
    bx = client.get(f"/api/guard/passes/{out_id}/boxes", headers=g_hdr).json()
    assert bx["quantity"] == 2 and bx["scanned"] == 0 and bx["box_scan_possible"]
    no = client.post(f"/api/guard/passes/{out_id}/decide", headers=g_hdr, json={"decision": "ALLOW"})
    assert no.status_code == 400 and "loading" in no.json()["detail"].lower()
    missing_code = next(b[1] for b in _boxes(item_id) if b[2] == "MISSING")
    s = client.post(f"/api/guard/passes/{out_id}/scan-box", headers=g_hdr, json={"code": missing_code}).json()
    assert not s["ok"] and s["reason"] in ("NOT_CHECKED_IN", "GONE"), s
    s = client.post(f"/api/guard/passes/{out_id}/scan-box", headers=g_hdr, json={"code": ids["qr"]}).json()
    assert not s["ok"] and s["reason"] == "NOT_ON_PASS"
    in_store = [b for b in _boxes(item_id) if b[2] == "IN_STORAGE"]
    assert client.post(f"/api/guard/passes/{out_id}/scan-box", headers=g_hdr, json={"code": in_store[0][1]}).json()["ok"]
    # Finishing loading with one box short needs a reason; the truck then leaves with what was loaded
    assert client.post(f"/api/incharge/gate-passes/{out_id}/finish-loading", headers=inc_hdr, json={}).status_code == 400
    fl = client.post(f"/api/incharge/gate-passes/{out_id}/finish-loading", headers=inc_hdr,
                     json={"short_reason": "one box left for the next truck"})
    assert fl.status_code == 200, fl.text
    ok = client.post(f"/api/guard/passes/{out_id}/decide", headers=g_hdr, json={"decision": "ALLOW"})
    assert ok.status_code == 200, ok.text and ok.json()["action"] == "LET_OUT"
    it = _item(cli_hdr, item_id)
    assert it["dispatched_quantity"] == 1 and it["total_quantity"] == 2 and it["reserved_quantity"] == 0
    assert [b[2] for b in _boxes(item_id)].count("DISPATCHED") == 1


def test_sticker_pdf_gate_pass_picture_and_signed_links():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    r = client.post("/api/warehouses/my-inventory", headers=cli_hdr,
                    json={"warehouse_id": ids["wh"], "item_name": "Oil tins", "quantity": 30, "bay_code": "B1"})
    item_id = r.json().get("id") or r.json().get("stock_item_id") or r.json()["item"]["id"]

    for size in ("a4", "r50", "r100"):
        pdf = client.get(f"/api/labels/stock/{item_id}.pdf", headers=cli_hdr, params={"size": size})
        assert pdf.status_code == 200, pdf.text
        assert pdf.content[:4] == b"%PDF" and pdf.headers["content-type"].startswith("application/pdf")
    rng = client.get(f"/api/labels/stock/{item_id}.pdf", headers=cli_hdr, params={"which": "range", "frm": 3, "to": 7})
    assert rng.status_code == 200
    plt = client.get(f"/api/labels/stock/{item_id}.pdf", headers=cli_hdr, params={"pallet_size": 10})
    assert plt.status_code == 200
    # Other clients and no-login are refused
    assert client.get(f"/api/labels/stock/{item_id}.pdf", headers=oth_hdr).status_code in (403, 404)
    assert client.get(f"/api/labels/stock/{item_id}.pdf").status_code in (401, 403)
    # In-charge of the site may print
    assert client.get(f"/api/labels/stock/{item_id}.pdf", headers=inc_hdr).status_code == 200

    # Signed link works without login (for the phone browser), a wrong one does not
    ln = client.post(f"/api/labels/stock/{item_id}/link", headers=cli_hdr, json={"size": "a4"})
    assert ln.status_code == 200, ln.text
    url = ln.json()["url"]
    path = url[url.index("/api/labels"):]
    assert client.get(path).status_code == 200
    assert client.get(f"/api/labels/stock/{item_id}.pdf?t=bad.token.here").status_code in (401, 403)
    assert client.post(f"/api/labels/stock/{item_id}/link", headers=oth_hdr, json={}).status_code in (403, 404)

    # Reprint a torn sticker: box 4 gets a new QR, the old one stops working
    old = _boxes(item_id)[3][1]
    rp = client.post(f"/api/labels/stock/{item_id}/boxes/4/reprint", headers=cli_hdr)
    assert rp.status_code == 200, rp.text
    new = _boxes(item_id)[3][1]
    assert new != old
    from backend.models import InventoryUnit
    db = _db()
    assert db.query(InventoryUnit).filter(InventoryUnit.qr_code_hash == old, InventoryUnit.status != "VOID").count() == 0
    db.close()

    # Gate pass picture + share link
    png = client.get(f"/api/labels/gate-pass/{ids['gp']}.png", headers=cli_hdr)
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    sh = client.post(f"/api/labels/gate-pass/{ids['gp']}/link", headers=cli_hdr)
    assert sh.status_code == 200, sh.text
    assert "GP-2083-" in sh.json()["share_text"] and sh.json()["pass_token"].startswith("GP-2083-")
    u = sh.json()["url"]
    assert client.get(u[u.index("/api/labels"):]).status_code == 200
    assert client.get(f"/api/labels/gate-pass/{ids['gp']}.png", headers=oth_hdr).status_code in (403, 404)
