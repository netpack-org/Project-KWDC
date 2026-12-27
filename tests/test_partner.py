"""
Partner warehouses (step 5, 2026-12-27): the owner's own staff run the building, private zones stay hidden from
KTM-WDC and clients, staff work only at the partner's buildings, the report has the right numbers and no client names.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_lease_units import _book, _card, _offers, _pay_and_start, _warehouse
from tests.test_put_away import _into, _stock
from tests.test_space_types import _set_type
from tests.test_stock_rework import _admin

client = TestClient(app)
LAY = "/api/incharge/warehouses/{}/layout"


def _switch(wid, on=True, hdr=None):
    return client.post(f"/api/admin/warehouses/{wid}/partner", headers=hdr or _admin(), json={"run_by_partner": on})


def _partner():
    wid, owner, a, b = _warehouse()
    assert _switch(wid).status_code == 200
    return wid, owner, a, b


def _add(owner, wids, **kw):
    r = random.randint(1000000, 9999999)
    return client.post("/api/partner/staff", headers=owner, json={"full_name": "Sita Rai", "email": f"st{r}@kwdc-app-test.com",
                                                                 "phone_number": f"980{r}", "warehouse_ids": wids, **kw})


def _staff(owner, wids, **kw):
    r = _add(owner, wids, **kw)
    assert r.status_code == 200, r.text
    d = r.json()
    t = client.post("/api/auth/login", json={"email": d["email"], "password": d["temporary_password"]})
    assert t.status_code == 200, t.text
    return d["staff_id"], {"Authorization": f"Bearer {t.json()['access_token']}"}


def _over(owner):
    r = client.get("/api/partner/overview", headers=owner)
    assert r.status_code == 200, r.text
    return r.json()


def _share(owner, wid, zid, shared):
    return client.post(f"/api/partner/warehouses/{wid}/zones/{zid}/share", headers=owner, json={"shared": shared})


def _zone(hdr, wid, code, **kw):
    return client.post(LAY.format(wid) + "/zones", headers=hdr, json={"code": code, "aisles": 1, "bays": 1, "levels": 1, "positions": 2, **kw})


def test_who_can_switch_and_who_gets_in():
    wid, owner, a, _b = _warehouse()
    assert _over(owner) == {"warehouses": [], "staff": []}
    assert _switch(wid, hdr=owner).status_code == 403 and _switch(wid, hdr=a).status_code == 403
    assert client.get(LAY.format(wid), headers=owner).status_code == 403          # an ordinary owner has no layout tools
    assert _add(owner, [wid]).status_code == 404
    assert _switch(wid).json()["run_by_partner"] is True
    assert [w["id"] for w in _over(owner)["warehouses"]] == [wid]
    v = client.get(LAY.format(wid), headers=owner).json()
    assert v["owner_view"] is True and v["utilization"]["places"] == 16
    other = _partner()
    assert client.get(LAY.format(other[0]), headers=owner).status_code == 403
    assert client.get(f"/api/partner/warehouses/{other[0]}/report", headers=owner).status_code == 404
    for bad in (a, _admin()):
        assert client.get("/api/partner/overview", headers=bad).status_code == 403
    from backend.services.official_scope import _WRITES, _hit
    p = f"/api/admin/warehouses/{wid}/partner"
    assert _hit(_WRITES["OPERATIONS"], "POST", p) and not _hit(_WRITES["LEASING"], "POST", p) and not _hit(_WRITES["FINANCE"], "POST", p)


def test_private_zones_are_hidden_and_never_leased():
    wid, owner, a, _b = _partner()
    _sid, inc = _staff(owner, [wid])
    assert "BUILDING" in _offers(wid)
    r = _zone(owner, wid, "P")
    assert r.status_code == 200 and r.json()["is_private"] is True, r.text
    zid = r.json()["zone_id"]
    assert _zone(inc, wid, "Q").json()["is_private"] is True

    # Partner and staff see it; the admin and clients do not, and it is not counted
    for h in (owner, inc):
        o = client.get(LAY.format(wid), headers=h).json()
        assert [z["code"] for z in o["zones"]] == ["A", "P", "Q"] and o["utilization"]["places"] == 16
        assert client.get(LAY.format(wid) + "/bay", headers=h, params={"code": "P-01-01"}).status_code == 200
    adm = _admin()
    o = client.get(LAY.format(wid), headers=adm).json()
    assert [z["code"] for z in o["zones"]] == ["A"] and "P-01" not in str(o)
    assert client.get(LAY.format(wid) + "/bay", headers=adm, params={"code": "P-01-01"}).status_code == 404
    assert client.delete(LAY.format(wid) + f"/zones/{zid}", headers=adm).status_code == 404
    assert client.post(LAY.format(wid) + "/places", headers=adm, json={"codes": ["P-01-01-1-1"], "action": "REMOVE"}).status_code == 404
    assert _zone(adm, wid, "P").status_code == 409
    assert _zone(adm, wid, "Z").json()["is_private"] is False
    assert client.post(f"/api/labels/places/{wid}/link", headers=adm, json={"zone": "P"}).status_code == 404
    link = client.post(f"/api/labels/places/{wid}/link", headers=adm, json={"zone": "A"}).json()["url"]
    path = link[link.index("/api/labels"):]
    assert client.get(path).status_code == 200 and client.get(path.replace("zone=A", "zone=P")).status_code == 404
    link = client.post(f"/api/labels/places/{wid}/link", headers=owner, json={"zone": "P"}).json()
    assert link["stickers"] == 2 and client.get(link["url"][link["url"].index("/api/labels"):]).status_code == 200

    # Not leased: 16 + 2 shared places are offered, never the private ones nor the whole building
    f = _offers(wid)
    assert "BUILDING" not in f
    assert _book(a, wid, lease_unit="BUILDING").status_code == 400
    assert _book(a, wid, lease_unit="PLACE", unit_count=19).status_code == 400
    r = _book(a, wid, lease_unit="PLACE", unit_count=18)
    assert r.status_code == 200, r.text
    from backend.models import WarehousePlace
    db = _db()
    booked = {p.code[0] for p in db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == wid, WarehousePlace.booking_id.isnot(None))}
    zones = {p.code[0]: p.zone_id for p in db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == wid)}
    db.close()
    assert booked == {"A", "Z"}

    # Taking back a zone with a lease (or a hold) is refused; sharing works; only the partner decides
    assert _share(owner, wid, zones["A"], False).status_code == 409
    assert _share(inc, wid, zid, True).status_code == 403 and _share(adm, wid, zid, True).status_code == 403
    assert _share(owner, wid, zid, True).status_code == 200
    assert [z["code"] for z in client.get(LAY.format(wid), headers=adm).json()["zones"]] == ["A", "P", "Z"]
    assert _share(owner, wid, zid, False).status_code == 200

    # The admin cannot take the building back while something is private
    assert _switch(wid, False).status_code == 409


def test_goods_never_go_to_a_private_zone():
    wid, owner, a, _b = _partner()
    bid = _book(a, wid, lease_unit="PLACE", unit_count=1).json()
    bid = bid.get("booking_id") or bid.get("id")
    _pay_and_start(bid)
    _sid, inc = _staff(owner, [wid])
    assert _zone(inc, wid, "P").json()["is_private"] is True
    item, boxes, _p = _stock(a, inc, wid, "Tea", 2)
    r = _into(inc, wid, "P-01-01-1-1", *boxes)
    assert r.status_code == 400 and "private zone" in r.json()["detail"]
    v = client.post(f"/api/incharge/stock/{item}/verify", headers=inc, json={"bay_rack_location": "P-01-01-1-1"})
    assert v.status_code == 400 and "private zone" in v.json()["detail"]
    s = client.post(LAY.format(wid) + "/scan", headers=inc, json={"codes": boxes}).json()["suggestions"]
    assert len(s) == 1 and _into(inc, wid, s[0]["code"], *boxes).status_code == 200

    # The staff see whose goods they are (they work with them); the partner's own page does not say it
    bay = {"code": s[0]["bay"]}
    name = client.get(LAY.format(wid) + "/bay", headers=inc, params=bay).json()
    mine = client.get(LAY.format(wid) + "/bay", headers=owner, params=bay).json()

    def who(d):
        return {g["client_name"] for p in d["places"] for g in p["goods"]} | {p["leased_to"] for p in d["places"] if p["leased_to"]}
    assert who(mine) == {"KTM-WDC client"} and "KTM-WDC client" not in who(name)
    # The partner builds the layout; goods are moved by staff
    assert client.post(LAY.format(wid) + "/scan", headers=owner, json={"codes": boxes}).status_code == 403

    # Report: this month's money and stock, without a client name
    rep = client.get(f"/api/partner/warehouses/{wid}/report", headers=owner)
    assert rep.status_code == 200, rep.text
    d = rep.json()
    assert d["space_now"]["filled"] == 1 and d["space_now"]["leased"] == 1 and len(d["leases_now"]) == 1
    m = d["money"]
    assert m["rent"] > 0 and round(m["commission"] + m["yours"], 2) == m["rent"] and m["to_come"] == m["yours"] and m["paid"] == 0
    assert next(iter(who(name))) not in rep.text
    assert client.post("/api/incharge/stock-count", headers=inc, json={"warehouse_id": wid, "bay": s[0]["code"], "codes": []}).status_code == 200
    d = client.get(f"/api/partner/warehouses/{wid}/report", headers=_admin()).json()
    assert d["counts"] == {"done": 1, "not_equal": 1}
    old = client.get(f"/api/partner/warehouses/{wid}/report", headers=owner, params={"month": "2025-01"}).json()
    assert old["money"]["rent"] == 0 and old["counts"]["done"] == 0
    assert client.get(f"/api/partner/warehouses/{wid}/report", headers=owner, params={"month": "2025-13"}).status_code == 400


def test_partner_staff_accounts():
    wid, owner, _a, _b = _partner()
    wid2, owner2, *_ = _partner()
    sid, inc = _staff(owner, [wid], login_pin="4826")
    sites = client.get("/api/incharge/assigned-warehouses", headers=inc).json()
    assert str(wid) in str(sites) and client.get(LAY.format(wid2), headers=inc).status_code == 403
    phone = _over(owner)["staff"][0]["phone_number"]
    assert client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "4826"}).status_code == 200
    assert _over(owner2)["staff"] == []

    # Another partner, or the same partner with someone else's building
    assert _add(owner, [wid2]).status_code == 404
    for method, path, body in (("PUT", "", {"is_active": False}), ("POST", "/reset-password", None), ("POST", "/pin", {"pin": "4826"})):
        assert client.request(method, f"/api/partner/staff/{sid}{path}", headers=owner2, json=body).status_code == 404
    assert client.put(f"/api/partner/staff/{sid}", headers=owner, json={"warehouse_ids": [wid2]}).status_code == 404
    # KTM-WDC's own in-charge is not the partner's to change
    adm = _admin()
    kwdc = next(i for i in client.get("/api/admin/incharges", headers=adm).json() if i["id"] != sid and not i["partner_name"]) \
        if any(not i["partner_name"] for i in client.get("/api/admin/incharges", headers=adm).json()) else None
    if kwdc:
        assert client.post(f"/api/partner/staff/{kwdc['id']}/reset-password", headers=owner).status_code == 404
    for bad in ({"full_name": "<img src=x>"}, {"full_name": "A' + x"}, {"email": "nope"}, {"phone_number": "abc"}, {"login_pin": "1111"}, {"warehouse_ids": []}):
        assert _add(owner, bad.pop("warehouse_ids", [wid]), **bad).status_code in (400, 422), bad
    assert _add(owner, [wid], phone_number=phone).status_code == 400

    # The admin sees whose staff it is, and cannot send them to somebody else's building or to inspect
    row = next(i for i in client.get("/api/admin/incharges", headers=adm).json() if i["id"] == sid)
    assert row["partner_name"]
    assert client.put(f"/api/admin/incharges/{sid}/warehouses", headers=adm, json={"warehouse_ids": [wid, wid2]}).status_code == 400
    assert client.put(f"/api/admin/incharges/{sid}/reassign", headers=adm, json={"warehouse_id": wid2}).status_code == 400
    assert client.post(f"/api/admin/warehouses/{wid}/assign-incharge", headers=adm, json={"incharge_id": sid}).status_code == 400

    # They cannot pass the inspection of their own building
    r = client.post(f"/api/incharge/warehouses/{wid}/media-details", headers=inc, json={
        "physical_audit_status": "VERIFIED_PASSED", "audit_notes": "all perfect", "has_cctv": True})
    assert r.status_code == 200, r.text
    from backend.models import Warehouse
    db = _db()
    w = db.get(Warehouse, wid)
    assert w.has_cctv and w.physical_audit_status.value != "VERIFIED_PASSED" and w.physical_audit_notes != "all perfect" and w.audited_by_incharge_id is None
    db.close()

    # Clients are given the person on site; switched off or taken off = no access at once
    assert client.put(f"/api/partner/staff/{sid}", headers=owner, json={"is_active": False}).status_code == 200
    assert client.get(LAY.format(wid), headers=inc).status_code == 401
    assert client.put(f"/api/partner/staff/{sid}", headers=owner, json={"is_active": True}).status_code == 200
    assert client.get(LAY.format(wid), headers=inc).status_code == 200
    assert "Assign an in-charge" in _switch(wid, False).json()["message"]
    assert client.get(LAY.format(wid), headers=inc).status_code == 403
    assert _over(owner) == {"warehouses": [], "staff": []}


def test_other_types_can_have_partner_staff():
    ids, _cli, _oth, _inc, _ = _setup()
    _set_type(ids["wh"], "COVERED_GODOWN")
    r = _switch(ids["wh"])
    assert r.status_code in (200, 400)         # 400 when the owner of the test building has no owner account
    wid, owner, *_ = _warehouse("COVERED_GODOWN", prices=False, layout=False)
    assert _switch(wid).status_code == 200
    sid, inc = _staff(owner, [wid])
    assert client.get(f"/api/partner/warehouses/{wid}/report", headers=owner).json()["space_now"] is None
    assert client.get(LAY.format(wid), headers=owner).status_code == 400
    assert _card(wid) is not None


def test_closing_the_partner_account_stops_the_staff():
    from backend.models import User
    from backend.routers.auth import close_account
    wid, owner, *_ = _partner()
    sid, inc = _staff(owner, [wid])
    db = _db()
    close_account(db, db.get(User, db.get(User, sid).employer_id))
    db.commit()
    db.close()
    assert client.get("/api/incharge/assigned-warehouses", headers=inc).status_code == 401
