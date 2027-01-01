"""
Leasing a Racked Warehouse by pallet place, bay, floor area or as a whole (step 3, 2026-12-28): prices, booking,
places held and given back, contract, invoice, owner's share, Match & Book, and no change for other warehouse types.
"""
import random
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, register
from tests.test_space_types import _register, _set_type
from tests.test_stock_rework import _admin

client = TestClient(app)


def _warehouse(kind="RACKED_WAREHOUSE", prices=True, layout=True, shared=None):
    """10,000 sq ft, 6,000 of it under racks; 4 bays with 4 places each."""
    from backend.models import SpaceType, User, Warehouse
    rid = random.randint(100000, 999999)
    owner_email, owner = register("property_owner", f"luo{rid}")
    a = register("commercial_client", f"lua{rid}")[1]
    b = register("commercial_client", f"lub{rid}")[1]
    db = _db()
    db.query(User).filter(User.email.like(f"lu_{rid}@%")).update({"kyc_status": "VERIFIED"}, synchronize_session=False)
    w = Warehouse(is_shared=shared, owner_id=db.query(User).filter(User.email == owner_email).first().id, title=f"Rack Hub {rid}", space_type=SpaceType(kind),
                  total_sqft=10000, available_sqft=10000, monthly_rate_per_sqft=20, client_rate_per_sqft=25, municipality="Kathmandu",
                  neighborhood_landmark="Balaju", latitude=27.734, longitude=85.302, is_approved=True, is_available=True)
    db.add(w)
    db.commit()
    wid = w.id
    db.close()
    if layout:
        r = client.post(f"/api/incharge/warehouses/{wid}/layout/zones", headers=_admin(),
                        json={"code": "A", "aisles": 2, "bays": 2, "levels": 2, "positions": 2, "max_weight_kg": 1000})
        assert r.json()["added"] == 16, r.text
    if prices:
        assert _tariff(wid, price_per_place=900, price_per_bay=3200, price_whole_building=200000, rack_area_sqft=6000).status_code == 200
    return wid, owner, a, b


def _tariff(wid, **kw):
    return client.post(f"/api/admin/warehouses/{wid}/set-tariff", headers=_admin(), json={"client_rate_per_sqft": 25, **kw})


def _book(hdr, wid, **kw):
    return client.post("/api/warehouses/book", headers=hdr, json={"warehouse_id": wid, "accepted_terms": True, "duration_value": 3, **kw})


def _pay_and_start(bid):
    from backend.models import WarehouseRequest
    from backend.services import finance_service
    db = _db()
    finance_service.confirm_booking_payment(db, db.get(WarehouseRequest, bid), method="BANK", reference=f"T{bid}")
    db.commit()
    db.close()
    r = client.post(f"/api/admin/bookings/{bid}/assign-warehouse", headers=_admin())
    assert r.status_code == 200 and r.json()["status"] == "ACTIVE_LEASED", r.text


def _mine(hdr, bid):
    return next(b for b in client.get("/api/warehouses/my-bookings", headers=hdr).json() if b["id"] == bid)


def _card(wid, hdr=None):
    return next((w for w in client.get("/api/warehouses/catalog", headers=hdr or {}).json() if w["id"] == wid), None)


def _offers(wid, hdr=None):
    return {o["unit"]: o["free"] for o in _card(wid, hdr)["offers"]}


def _modify(hdr, bid, action, **kw):
    return client.post(f"/api/warehouses/bookings/{bid}/modify", headers=hdr, json={"action": action, **kw})


def test_prices_decide_what_is_offered():
    wid, _, a, _ = _warehouse(prices=False)
    assert _offers(wid) == {"AREA": 10000}                       # no price yet: only by the sq ft, as before
    assert _book(a, wid, lease_unit="PLACE", unit_count=2).status_code == 400
    assert _tariff(wid, price_per_place=900, rack_area_sqft=6000).status_code == 200
    assert _offers(wid) == {"AREA": 4000, "PLACE": 16} and _card(wid)["available_sqft"] == 4000
    assert _tariff(wid).status_code == 200                       # saving the sq ft price keeps the others
    assert _offers(wid)["PLACE"] == 16
    assert _tariff(wid, price_per_place=0).status_code == 200
    assert "PLACE" not in _offers(wid)
    assert _tariff(wid, rack_area_sqft=10001).status_code == 400
    assert _tariff(wid, price_per_place=-5).status_code == 422
    assert client.post(f"/api/admin/warehouses/{wid}/set-tariff", headers=a, json={"client_rate_per_sqft": 25}).status_code == 403


def test_lease_by_pallet_place_from_booking_to_close():
    wid, owner, a, b = _warehouse()
    assert _offers(wid) == {"AREA": 4000, "PLACE": 16, "BAY": 4, "BUILDING": 1}
    r = _book(a, wid, lease_unit="PLACE", unit_count=5)
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["space_text"], d["gross_monthly_total_npr"], d["security_deposit_npr"], d["allocated_billed_sqft"]) == ("5 pallet places", 4500, 4500, 0)
    assert len(d["place_codes"]) == 5 and all(c in d["contract_text"] for c in d["place_codes"])
    assert "Rs. 900 / pallet place / month" in d["contract_text"] and "sq ft" not in d["contract_text"]
    bid = d["booking_id"]

    # On hold: those 5 are gone, but another client can still book (and never the same places)
    assert _offers(wid, b) == {"AREA": 4000, "PLACE": 11, "BAY": 2} and _card(wid, b)["sla_hold_active"] is False
    assert _book(b, wid, lease_unit="PLACE", unit_count=12).status_code == 400
    r2 = _book(b, wid, lease_unit="PLACE", unit_count=11)
    assert r2.status_code == 200 and not set(r2.json()["place_codes"]) & set(d["place_codes"])
    assert client.post(f"/api/admin/bookings/{r2.json()['booking_id']}/reject", headers=_admin()).status_code == 200
    assert _offers(wid, b)["PLACE"] == 11                        # a refused booking gives its places back

    _pay_and_start(bid)
    m = _mine(a, bid)
    assert (m["status"], m["space_text"], m["price_text"]) == ("ACTIVE_LEASED", "5 pallet places", "Rs. 900 / pallet place / month")
    assert m["place_codes"] == sorted(d["place_codes"])
    card = _card(wid, a)
    assert card["my_lease"]["space_text"] == "5 pallet places" and card["available_sqft"] == 4000

    # The first invoice, the owner's 90 % and the owner's page (which never names the client)
    from backend.models import OwnerPayout, TaxInvoice, WarehouseRequest
    from backend.services.finance_service import tax_invoice_pdf
    db = _db()
    bk = db.get(WarehouseRequest, bid)
    assert db.query(TaxInvoice).filter(TaxInvoice.storage_booking_id == bid).one().gross_total_npr == 4500
    assert db.query(OwnerPayout).filter(OwnerPayout.booking_id == bid).one().amount_npr == round(4500 / 1.13 * 0.9, 2)
    assert tax_invoice_pdf(db, bk.invoice)[:4] == b"%PDF"
    db.close()
    lease = next(x for x in client.get("/api/warehouses/owner-leases", headers=owner).json() if x["booking_id"] == bid)
    assert lease["space_text"] == "5 pallet places" and "client" not in str(lease).lower()
    mine = next(w for w in client.get("/api/warehouses/my-listings", headers=owner).json() if w["id"] == wid)
    assert (mine["places"]["places_leased"], mine["places"]["places"]) == (5, 16)
    assert mine["realized_monthly_yield_npr"] == round(4500 / 1.13 * 0.9, 2)

    # The in-charge sees who leases a place, and cannot remove or block it
    o = client.get(f"/api/incharge/warehouses/{wid}/layout", headers=_admin()).json()
    assert o["utilization"]["leased"] == 5
    code = d["place_codes"][0]
    places = lambda **kw: client.post(f"/api/incharge/warehouses/{wid}/layout/places", headers=_admin(), json=kw).status_code
    assert places(codes=[code], action="REMOVE") == 409 and places(codes=[code], action="BLOCK") == 409
    assert places(codes=[code], action="WEIGHT", max_weight_kg=900) == 200
    bay = client.get(f"/api/incharge/warehouses/{wid}/layout/bay", headers=_admin(), params={"code": code.rsplit("-", 2)[0]}).json()
    assert next(p for p in bay["places"] if p["code"] == code)["leased_to"]
    assert client.delete(f"/api/incharge/warehouses/{wid}/layout/zones/{o['zones'][0]['id']}", headers=_admin()).status_code == 409
    assert _set_type(wid, "COVERED_GODOWN").status_code == 409

    # Closing the lease frees the places
    r = client.post(f"/api/finance/leases/{bid}/close", headers=_admin(), json={})
    assert r.status_code == 200, r.text
    assert _offers(wid) == {"AREA": 4000, "PLACE": 16, "BAY": 4, "BUILDING": 1}
    assert places(codes=[code], action="BLOCK") == 200 and _offers(wid)["PLACE"] == 15


def test_more_and_fewer_places_and_goods_stay_apart():
    wid, _, a, b = _warehouse()
    bid = _book(a, wid, lease_unit="PLACE", unit_count=3).json()["booking_id"]
    assert _modify(a, bid, "EXPAND", delta_units=1).status_code == 400       # not active yet
    _pay_and_start(bid)
    assert _modify(a, bid, "EXPAND", delta_sqft=500).status_code == 400      # an old app sends sq ft: refused, nothing changed
    r = _modify(a, bid, "EXPAND", delta_units=2)
    assert r.status_code == 200 and (r.json()["space_text"], r.json()["total_monthly_bill"]) == ("5 pallet places", 4500)
    assert _modify(a, bid, "EXPAND", delta_units=12).status_code == 400
    assert _modify(b, bid, "EXPAND", delta_units=1).status_code == 403

    # A client's goods cannot go to a place that another client leases
    bb = _book(b, wid, lease_unit="PLACE", unit_count=2).json()
    _pay_and_start(bb["booking_id"])
    tea, code = _register(a, wid, "Tea"), _mine(a, bid)["place_codes"][0]
    from backend.models import StockItem
    db = _db()
    s = db.get(StockItem, tea)
    s.total_quantity, s.reserved_quantity = 3, 0
    db.commit()
    from backend.services.layout import check_code
    from fastapi import HTTPException
    assert check_code(db, wid, code, s.client_id) == code
    try:
        check_code(db, wid, bb["place_codes"][0], s.client_id)
        raise AssertionError("another client's place was accepted")
    except HTTPException as e:
        assert "another client" in e.detail
    s.put_in_bay(code)
    s.units_version = 0
    db.commit()
    db.close()

    # Only empty places can be given back: 4 of 5 are empty
    assert _modify(a, bid, "DOWNSIZE", delta_units=5).status_code == 400
    r = _modify(a, bid, "DOWNSIZE", delta_units=4)
    assert r.status_code == 200 and r.json()["total_monthly_bill"] == 900, r.text
    assert _mine(a, bid)["place_codes"] == [code] and _offers(wid, b)["PLACE"] == 13

    # Extending in time keeps the agreed price; more places cost today's price
    assert _tariff(wid, price_per_place=1000).status_code == 200
    assert _modify(a, bid, "RENEW", extra_duration_value=1).json()["total_monthly_bill"] == 900
    assert _modify(a, bid, "EXPAND", delta_units=1).json()["total_monthly_bill"] == 2000


def test_bays_floor_area_and_whole_building():
    wid, _, a, b = _warehouse()
    r = _book(a, wid, lease_unit="BAY", unit_count=2, booking_duration_type="WEEKLY", duration_value=2)
    assert r.status_code == 200 and r.json()["space_text"] == "2 bays" and r.json()["gross_monthly_total_npr"] == 2 * 2 * 880, r.text
    assert r.json()["place_codes"] == ["A-01-01", "A-01-02"]
    assert _offers(wid, b) == {"AREA": 4000, "PLACE": 8, "BAY": 2}
    assert _book(b, wid, lease_unit="BUILDING").status_code == 409       # someone else is already here
    assert _book(b, wid, requested_sqft=4500).status_code == 400         # the floor under the racks is not for lease
    r = _book(b, wid, requested_sqft=1500)
    assert r.status_code == 200 and r.json()["space_text"] == "1,500 sq ft" and "1,500 sq ft" in r.json()["contract_text"]
    assert _book(a, wid, requested_sqft=100).status_code == 409          # floor area still waits for the hold, as always
    assert _book(a, wid, lease_unit="PLACE", unit_count=1).status_code == 200
    # one place taken from a bay that was whole: no longer a whole bay
    assert _offers(wid, b)["BAY"] == 1

    # The 2 hours pass: everything is free again
    from backend.models import WarehouseRequest
    db = _db()
    db.query(WarehouseRequest).filter(WarehouseRequest.warehouse_id == wid).update({"sla_expires_at": datetime.utcnow() - timedelta(minutes=1)})
    db.commit()
    db.close()
    assert _offers(wid) == {"AREA": 4000, "PLACE": 16, "BAY": 4, "BUILDING": 1}

    r = _book(a, wid, lease_unit="BUILDING")
    assert r.status_code == 200 and r.json()["gross_monthly_total_npr"] == 200000 and r.json()["space_text"] == "Whole building (10,000 sq ft)", r.text
    assert _card(wid, b)["sla_hold_active"] is True
    for kw in ({"lease_unit": "PLACE", "unit_count": 1}, {"requested_sqft": 100}, {"lease_unit": "BAY", "unit_count": 1}):
        assert _book(b, wid, **kw).status_code == 409, kw
    bid = r.json()["booking_id"]
    _pay_and_start(bid)
    assert _card(wid, b) is None                                         # nothing left to lease
    assert _modify(a, bid, "EXPAND", delta_units=1).status_code == 400
    client.post(f"/api/incharge/warehouses/{wid}/layout/zones", headers=_admin(), json={"code": "F", "kind": "FLOOR", "spots": 3})
    u = client.get(f"/api/incharge/warehouses/{wid}/layout", headers=_admin()).json()["utilization"]
    assert u["leased"] == u["places"] == 19                              # new places belong to the same client


def test_other_types_lease_only_by_sqft():
    wid, _, a, b = _warehouse("COVERED_GODOWN", prices=False, layout=False, shared=True)
    card = _card(wid)
    assert card["offers"] == [] and card["uses_bays"] is False and card["available_sqft"] == 10000
    for u in ("PLACE", "BAY", "BUILDING", "ROOF"):
        assert _book(a, wid, lease_unit=u, unit_count=1).status_code == 400
    assert _tariff(wid, price_per_place=900).status_code == 400
    assert _book(a, wid).status_code == 400                              # no size given
    r = _book(a, wid, requested_sqft=2000)                               # what the phone app sends
    assert r.status_code == 200 and r.json()["gross_monthly_total_npr"] == 50000 and r.json()["space_text"] == "2,000 sq ft"
    assert _book(b, wid, requested_sqft=100).status_code == 409
    _pay_and_start(r.json()["booking_id"])
    assert _card(wid)["available_sqft"] == 8000
    r = _modify(a, r.json()["booking_id"], "EXPAND", delta_sqft=500)
    assert r.status_code == 200 and r.json()["total_monthly_bill"] == 62500


def test_request_and_match_book_by_places():
    wid, _, a, _ = _warehouse()
    plain, *_ = _warehouse("COVERED_GODOWN", prices=False, layout=False, shared=True)
    ask = lambda **kw: client.post("/api/warehouses/schedule-requests", headers=a, json={
        "location_preference": "Balaju", "goods_type": "Rice", "duration_value": 2, **kw})
    assert ask().status_code == 400 and ask(lease_unit="PLACE").status_code == 400
    rid = ask(lease_unit="PLACE", unit_count=6).json()["request_id"]
    assert next(r for r in client.get("/api/warehouses/schedule-requests", headers=a).json() if r["id"] == rid)["space_text"] == "6 pallet places"

    d = client.get(f"/api/admin/schedule-requests/{rid}/matches", headers=_admin()).json()
    row = next(m for m in d["matches"] if m["warehouse_id"] == wid)
    assert (row["label"], row["free_text"], row["price"], row["can_give"]) == ("Best match", "16 pallet places", 900, 6)
    assert plain not in [m["warehouse_id"] for m in d["matches"]]        # no pallet places there

    book = lambda i, **kw: client.post(f"/api/admin/schedule-requests/{i}/match-book", headers=_admin(), json={"warehouse_id": wid, "duration_value": 2, **kw})
    assert book(rid, lease_unit="PLACE", unit_count=17).status_code == 400
    r = book(rid, lease_unit="PLACE", unit_count=6)
    assert r.status_code == 200, r.text
    m = _mine(a, r.json()["booking_id"])
    assert (m["space_text"], m["total_monthly_bill"], len(m["place_codes"])) == ("6 pallet places", 5400, 6)

    rid = ask(required_sqft=2000).json()["request_id"]                   # by the sq ft, as always
    row = next(x for x in client.get(f"/api/admin/schedule-requests/{rid}/matches", headers=_admin()).json()["matches"] if x["warehouse_id"] == wid)
    assert (row["available_sqft"], row["can_allocate_sqft"]) == (4000, 2000)
    assert book(rid, requested_sqft=2000).status_code == 200
