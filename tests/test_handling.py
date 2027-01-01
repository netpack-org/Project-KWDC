"""
Loading and unloading charges (2026-12-27): the owner sets the prices, counted per box and full pallet from what was
really handled, the in-charge takes the money, and no truck leaves before it is paid. Own workers = free.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_partner import _partner, _staff
from tests.test_put_away import _stock
from tests.test_stock_rework import _admin

client = TestClient(app)
PRICES = {"in_box": 5, "in_pallet": 12, "out_box": 4, "out_pallet": 10}
TRUCK = {"mode": "OWN", "vehicle_plate": "BA 4 PA 4", "driver_name": "Hari", "driver_phone": "9800000001", "invoice_urls": ["https://example.com/bill.jpg"]}


def _prices(hdr, wh, **kw):
    return client.put(f"/api/handling/warehouses/{wh}/rates", headers=hdr, json={**PRICES, **kw})


def _site():
    """Returns warehouse, client, another client, in-charge."""
    ids, cli, oth, inc, _ = _setup()
    assert _prices(_admin(), ids["wh"]).status_code == 200
    return ids["wh"], cli, oth, inc


def _out(cli, wh, item, qty, by="WAREHOUSE"):
    r = client.post("/api/warehouses/send-out", headers=cli, json={
        "warehouse_id": wh, "truck": TRUCK, "items": [{"stock_item_id": item, "quantity": qty}], **({"handling_by": by} if by else {})})
    assert r.status_code == 200, r.text
    return r.json()["gate_pass_id"]


def _load(inc, gp, codes, **kw):
    for c in codes:
        r = client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc, json={"code": c})
        assert r.status_code == 200 and r.json()["ok"], r.text
    r = client.post(f"/api/incharge/gate-passes/{gp}/finish-loading", headers=inc, json=kw)
    assert r.status_code == 200, r.text
    return r.json()


def _leave(inc, gp):
    return client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc, json={"status": "COMPLETED"})


def _info(inc, gp):
    r = client.get(f"/api/handling/passes/{gp}", headers=inc)
    assert r.status_code == 200, r.text
    return r.json()


def _pay(inc, gp, method="CASH", **kw):
    return client.post(f"/api/handling/passes/{gp}/pay", headers=inc, json={"method": method, **kw})


def _send_in(cli, wh, qty, by, **kw):
    reg = client.post("/api/warehouses/stock/register", headers=cli, json={
        "warehouse_id": wh, "items": [{"item_name": f"In {random.randint(1, 99999)}", "quantity": qty, "unit_value_npr": 100, **kw}]})
    assert reg.status_code == 200, reg.text
    item = reg.json()["items"][0]["stock_item_id"]
    r = client.post("/api/warehouses/send-in", headers=cli, json={
        "warehouse_id": wh, "truck": {**TRUCK, "vehicle_plate": f"BA {random.randint(1, 99)} KHA {random.randint(1000, 9999)}"},
        "items": [{"stock_item_id": item, "use_registered": True, "quantity": qty}], "handling_by": by})
    return item, r


def test_who_sets_the_prices():
    wid, owner, a, b = _partner()
    _sid, staff = _staff(owner, [wid])
    assert _prices(owner, wid).json()["rates"]["in_box"] == 5
    for bad in (a, b, staff):
        assert _prices(bad, wid).status_code == 403
    assert _prices(_partner()[1], wid).status_code == 404            # another owner
    assert _prices(owner, wid, in_box=-1).status_code == 422 and _prices(owner, wid, in_box=10 ** 7).status_code == 422
    seen = client.get(f"/api/handling/warehouses/{wid}/rates", headers=a).json()
    assert seen["charges_in"] and seen["charges_out"] and seen["rates"]["out_pallet"] == 10 and seen["rates"]["in_container"] is None
    assert [w["id"] for w in client.get("/api/handling/warehouses", headers=owner).json()] == [wid]
    off = client.put(f"/api/handling/warehouses/{wid}/rates", headers=owner, json={})
    assert "free" in off.json()["message"]
    assert client.get(f"/api/handling/warehouses/{wid}/rates", headers=a).json()["has_prices"] is False


def test_loading_must_be_paid_before_the_truck_leaves():
    wh, cli, oth, inc = _site()
    item, boxes, pallets = _stock(cli, inc, wh, "Tea", 12, pallet=4)
    gp = _out(cli, wh, item, 6)
    # A later price change does not touch this truck
    assert _prices(_admin(), wh, out_box=99, out_pallet=99).status_code == 200
    assert _pay(inc, gp).status_code == 400                             # not loaded yet
    r = _load(inc, gp, [pallets[0], boxes[4], boxes[5]])
    assert r["handling_due_npr"] == 18 and "Rs. 18" in r["message"]     # 1 full pallet x 10 + 2 boxes x 4
    ch = _info(inc, gp)["charge"]
    assert [(x["kind"], x["count"], x["amount"]) for x in ch["lines"]] == [("box", 2, 8.0), ("pallet", 1, 10.0)] and ch["status"] == "DUE"
    no = _leave(inc, gp)
    assert no.status_code == 400 and "not paid" in no.json()["detail"]
    # Only the site's in-charge takes the money; the client and strangers cannot
    assert _pay(cli, gp).status_code == 403
    assert _pay(_setup()[3], gp).status_code == 404
    assert _pay(inc, gp, "ESEWA").status_code == 400                    # needs a reference
    assert _pay(inc, gp, "BITCOIN").status_code == 400
    ok = _pay(inc, gp, "ESEWA", reference="ESW-1")
    assert ok.status_code == 200 and ok.json()["charge"]["status"] == "PAID" and ok.json()["charge"]["receipt"].startswith("HC-")
    assert _pay(inc, gp).status_code == 409                             # never twice
    again = client.post(f"/api/incharge/gate-passes/{gp}/finish-loading", headers=inc, json={})
    assert again.status_code == 400 and "already paid" in again.json()["detail"]
    assert client.post(f"/api/handling/passes/{gp}/worker", headers=inc, json={"handling_by": "OWN"}).status_code == 400
    assert _leave(inc, gp).status_code == 200
    mine = client.get("/api/handling/charges", headers=cli).json()
    assert mine["paid_npr"] == 18 and mine["due_npr"] == 0 and mine["rows"][0]["method"] == "ESEWA"
    assert client.get("/api/handling/charges", headers=oth).json()["rows"] == []


def test_own_workers_and_old_apps_are_free_and_the_incharge_can_correct_it():
    wh, cli, _oth, inc = _site()
    item, boxes, _ = _stock(cli, inc, wh, "Salt", 9)
    for i, by in enumerate(("OWN", None)):
        gp = _out(cli, wh, item, 2, by)
        assert _load(inc, gp, boxes[i * 2:i * 2 + 2])["handling_due_npr"] == 0
        assert _info(inc, gp)["charge"] is None and _pay(inc, gp).status_code == 400
        assert _leave(inc, gp).status_code == 200
    # The client said own workers, but the warehouse workers did it - and the other way round
    gp = _out(cli, wh, item, 2, "OWN")
    assert _load(inc, gp, boxes[4:6], handling_by="WAREHOUSE")["handling_due_npr"] == 8
    r = client.post(f"/api/handling/passes/{gp}/worker", headers=inc, json={"handling_by": "OWN"})
    assert r.status_code == 200 and r.json()["charge"] is None
    r = client.post(f"/api/handling/passes/{gp}/worker", headers=inc, json={"handling_by": "WAREHOUSE"})
    assert r.json()["charge"]["amount_npr"] == 8
    assert client.post(f"/api/handling/passes/{gp}/worker", headers=inc, json={"handling_by": "ROBOT"}).status_code == 400
    assert client.post(f"/api/handling/passes/{gp}/worker", headers=cli, json={"handling_by": "OWN"}).status_code == 403
    r = client.post("/api/warehouses/send-out", headers=cli, json={"warehouse_id": wh, "truck": TRUCK, "handling_by": "ROBOT",
                                                                  "items": [{"stock_item_id": item, "quantity": 1}]})
    assert r.status_code == 400


def test_unloading_is_counted_from_what_arrived_and_blocks_the_next_truck():
    wh, cli, _oth, inc = _site()
    old, boxes, _ = _stock(cli, inc, wh, "Old", 3)
    item, r = _send_in(cli, wh, 10, "WAREHOUSE")
    assert r.status_code == 200, r.text
    gp = r.json()["gate_pass_id"]
    done = client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc, json={
        "status": "COMPLETED", "verified_links": [{"stock_item_id": item, "quantity": 8}]})
    assert done.status_code == 200, done.text
    assert done.json()["handling_due_npr"] == 40 and "Take Rs. 40" in done.json()["message"]      # 8 arrived, not 10
    # The client's next truck with free loading is stopped by the unpaid unloading
    out = _out(cli, wh, old, 1, "OWN")
    _load(inc, out, boxes[:1])
    no = _leave(inc, out)
    assert no.status_code == 400 and "Rs. 40" in no.json()["detail"]
    row = next(g for g in client.get("/api/incharge/gate-passes", headers=inc).json() if g["id"] == gp)
    assert row["handling"]["status"] == "DUE" and row["handling_by"] == "WAREHOUSE"
    assert _pay(inc, gp).status_code == 200 and _leave(inc, out).status_code == 200


def test_guard_waits_for_the_payment():
    from backend.auth_utils import create_access_token
    from backend.models import GuardPersonnel, SecurityAgency, User
    wh, cli, _oth, inc = _site()
    item, boxes, _ = _stock(cli, inc, wh, "Rice", 4)
    db = _db()
    ag = SecurityAgency(user_id=db.query(User.id).first()[0], agency_name=f"Kiran guards {random.random()}", home_ministry_license_no=str(random.random()), emergency_contact_phone="9800000000")
    db.add(ag)
    db.flush()
    g = GuardPersonnel(agency_id=ag.id, guard_name="Kiran", phone_number=f"981{random.randint(1000000, 9999999)}", assigned_warehouse_id=wh)
    db.add(g)
    db.commit()
    hdr = {"Authorization": "Bearer " + create_access_token({"sub": f"guard_{g.id}", "guard_id": g.id, "kind": "guard"})}
    _i, r = _send_in(cli, wh, 2, "WAREHOUSE")
    inn = r.json()["gate_pass_id"]
    assert client.post(f"/api/incharge/gate-passes/{inn}/process", headers=inc, json={"status": "COMPLETED"}).status_code == 200
    assert [h["amount_npr"] for h in client.get("/api/guard/gate", headers=hdr).json()["hold"]] == [10]
    assert _pay(inc, inn).status_code == 200
    gp = _out(cli, wh, item, 4)
    for c in boxes:                                                   # everything scanned, nobody tapped Finish loading
        client.post(f"/api/incharge/gate-passes/{gp}/scan-box", headers=inc, json={"code": c})
    say = lambda: client.post(f"/api/guard/passes/{gp}/decide", headers=hdr, json={"decision": "ALLOW"})
    assert say().status_code == 400 and "not paid" in say().json()["detail"]
    _load(inc, gp, [])
    gate = client.get("/api/guard/gate", headers=hdr).json()
    assert gate["hold"] == [] and gate["going_out"][0]["action"] is None and "not paid" in gate["going_out"][0]["wait_reason"]
    assert _pay(inc, gp).status_code == 200
    assert client.get("/api/guard/gate", headers=hdr).json()["going_out"][0]["action"]
    assert say().status_code == 200


def test_cancelled_after_payment_and_what_the_owner_sees():
    from backend.models import FinanceEntry
    wid, owner, a, _b = _partner()
    from tests.test_lease_units import _book, _pay_and_start
    bk = _book(a, wid, lease_unit="PLACE", unit_count=3).json()
    _pay_and_start(bk.get("booking_id") or bk.get("id"))
    _sid, inc = _staff(owner, [wid])
    assert _prices(owner, wid).status_code == 200
    item, boxes, _ = _stock(a, inc, wid, "Soap", 5)
    gp = _out(a, wid, item, 5)
    _load(inc, gp, boxes)
    assert _pay(inc, gp).status_code == 200
    r = client.get("/api/handling/charges", headers=owner).json()
    assert r["paid_npr"] == 20 and r["rows"][0]["client_name"] is None and r["rows"][0]["vehicle_plate"] is None
    db = _db()
    assert not db.query(FinanceEntry).filter(FinanceEntry.category == "HANDLING_CHARGE", FinanceEntry.related_id == r["rows"][0]["id"]).count()
    # Refused after the money was taken: it goes back
    assert client.post(f"/api/handling/passes/{gp}/give-back", headers=inc).status_code == 400
    assert client.post(f"/api/incharge/gate-passes/{gp}/process", headers=inc, json={"status": "REJECTED", "remarks": "Wrong truck"}).status_code == 200
    assert _info(inc, gp)["charge"]["status"] == "RETURN_DUE"
    assert client.post(f"/api/handling/passes/{gp}/give-back", headers=inc).status_code == 200
    assert client.post(f"/api/handling/passes/{gp}/give-back", headers=inc).status_code == 400
    assert client.get("/api/handling/charges", headers=owner).json()["paid_npr"] == 0
    from backend.services.official_scope import _WRITES, _hit
    p = f"/api/handling/warehouses/{wid}/rates"
    assert _hit(_WRITES["OPERATIONS"], "PUT", p) and not _hit(_WRITES["FINANCE"], "PUT", p)
