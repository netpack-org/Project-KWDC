"""
Booking only after KYC, warehouses leased whole, all payments shown before booking, favourites, KYC without a company
registration number, and the insurance form filled in from the client's stock (2026-12-28).
"""
from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db
from tests.test_lease_units import _admin, _book, _card, _modify, _pay_and_start, _tariff, _warehouse

client = TestClient(app)


def _quote(hdr, wid, **kw):
    return client.post("/api/warehouses/book/quote", headers=hdr, json={"warehouse_id": wid, "duration_value": 3, **kw})


def _save(hdr, wid, **kw):
    return client.post("/api/warehouses/saved", headers=hdr, json={"warehouse_id": wid, **kw})


def _kyc(hdr, status):
    from backend.models import User
    db = _db()
    me = client.get("/api/auth/me", headers=hdr).json()
    db.query(User).filter(User.email == me["email"]).update({"kyc_status": status})
    db.commit()
    db.close()


def _shared(wid, on):
    return client.post(f"/api/admin/warehouses/{wid}/shared", headers=_admin(), json={"is_shared": on})


def test_kyc_comes_before_booking():
    wid, _, a, _ = _warehouse("COVERED_GODOWN", prices=False, layout=False, shared=True)
    for status in ("PENDING_SUBMISSION", "UNDER_REVIEW", "REJECTED"):
        _kyc(a, status)
        assert _card(wid, a) is not None                                    # they can look
        q = _quote(a, wid, requested_sqft=1000)
        assert q.status_code == 200 and q.json()["kyc_verified"] is False   # and see what it costs
        r = _book(a, wid, requested_sqft=1000)
        assert r.status_code == 403 and "KYC" in r.json()["detail"], r.text
    r = client.post("/api/warehouses/schedule-requests", headers=a, json={"required_sqft": 1000, "location_preference": "Balaju", "goods_type": "Rice"})
    match = lambda: client.post(f"/api/admin/schedule-requests/{r.json()['request_id']}/match-book", headers=_admin(), json={"warehouse_id": wid, "requested_sqft": 1000})
    assert match().status_code == 400 and "KYC" in match().json()["detail"]
    _kyc(a, "VERIFIED")
    assert match().status_code == 200


def test_registration_number_is_optional():
    _, _, a, _ = _warehouse("COVERED_GODOWN", prices=False, layout=False)
    r = client.post("/api/auth/submit-kyc", headers=a, json={"contact_phone": "9841000111", "company_pan_vat": "601289410", "authorized_signatory_name": "Hari"})
    assert r.status_code == 200, r.text
    # a number that was typed by mistake can be taken out again
    client.post("/api/auth/submit-kyc", headers=a, json={"contact_phone": "9841000111", "company_reg_number": "OCR-1"})
    client.post("/api/auth/submit-kyc", headers=a, json={"contact_phone": "9841000111", "company_reg_number": ""})
    assert not client.get("/api/auth/kyc-profile", headers=a).json()["profile"]["company_reg_number"]


def test_not_shared_is_leased_whole():
    wid, _, a, b = _warehouse("COVERED_GODOWN", prices=False, layout=False)     # nobody said: only racked ones are shared
    card = _card(wid)
    assert card["is_shared"] is False and card["is_full"] is False and card["available_sqft"] == 10000
    r = _book(a, wid, requested_sqft=2000)                                       # an old app must not get a client billed for 5 times the size
    assert r.status_code == 400 and "10,000 sq ft for Rs. 250,000" in r.json()["detail"]
    q = _quote(a, wid).json()
    assert (q["space_text"], q["rent_npr"], q["security_deposit_npr"], q["pay_now_npr"]) == ("10,000 sq ft", 250000, 250000, 500000)
    r = _book(a, wid)
    assert r.status_code == 200 and r.json()["allocated_billed_sqft"] == 10000 and r.json()["initial_payable_npr"] == q["pay_now_npr"]
    bid = r.json()["booking_id"]
    assert _book(b, wid).status_code == 409                                       # on hold
    _save(b, wid)
    _pay_and_start(bid)
    assert _card(wid, a) is None and _card(wid, b)["is_full"] is True             # full now; a favourite stays in the list
    assert _book(b, wid).status_code == 400
    for act in ("EXPAND", "DOWNSIZE"):
        assert _modify(a, bid, act, delta_sqft=500).status_code == 400
    assert _modify(a, bid, "RENEW", extra_duration_value=1).status_code == 200


def test_admin_and_owner_choose_shared():
    wid, owner, a, b = _warehouse("COVERED_GODOWN", prices=False, layout=False)
    assert client.post(f"/api/admin/warehouses/{wid}/shared", headers=owner, json={"is_shared": True}).status_code == 403
    assert _shared(wid, True).status_code == 200 and _card(wid)["is_shared"] is True
    r = _book(a, wid, requested_sqft=2000)
    assert r.status_code == 200 and r.json()["allocated_billed_sqft"] == 2000
    _pay_and_start(r.json()["booking_id"])
    r = _book(b, wid, requested_sqft=2000)
    _pay_and_start(r.json()["booking_id"])
    assert _shared(wid, False).status_code == 409                                 # two clients are in it
    listed = client.get("/api/warehouses/my-listings", headers=owner).json()
    assert next(w for w in listed if w["id"] == wid)["is_shared"] is True

    rack, _, a, b = _warehouse(prices=False)
    assert _card(rack)["is_shared"] is True
    assert _shared(rack, False).status_code == 400                                # needs a price for the building
    _tariff(rack, price_per_place=900, price_whole_building=200000)
    assert _shared(rack, False).status_code == 200
    assert [o["unit"] for o in _card(rack)["offers"]] == ["BUILDING"]
    assert _book(a, rack, lease_unit="PLACE", unit_count=2).status_code == 400 and _book(a, rack, requested_sqft=500).status_code == 400
    r = _book(a, rack, lease_unit="BUILDING")
    assert r.status_code == 200 and r.json()["gross_monthly_total_npr"] == 200000


def test_match_and_book_gives_the_whole_warehouse():
    wid, _, a, _ = _warehouse("COVERED_GODOWN", prices=False, layout=False)
    rid = client.post("/api/warehouses/schedule-requests", headers=a, json={
        "required_sqft": 9500, "location_preference": "Balaju", "goods_type": "Rice"}).json()["request_id"]
    rows = client.get(f"/api/admin/schedule-requests/{rid}/matches", headers=_admin()).json()["matches"]
    row = next(m for m in rows if m["warehouse_id"] == wid)
    assert row["label"] == "Best match" and row["can_give"] == 10000 and row["is_shared"] is False
    r = client.post(f"/api/admin/schedule-requests/{rid}/match-book", headers=_admin(), json={"warehouse_id": wid, "requested_sqft": row["can_give"]})
    assert r.status_code == 200, r.text


def test_every_payment_is_shown_first():
    wid, _, a, _ = _warehouse()
    q = _quote(a, wid, lease_unit="PLACE", unit_count=5).json()
    assert q["space_text"] == "5 pallet places" and q["rent_npr"] == 4500 and q["later_payments"] == 2 and q["total_rent_npr"] == 13500
    assert round(q["rent_before_vat_npr"] + q["vat_13_percent_npr"], 2) == 4500 and q["pay_now_npr"] == 9000 and q["duration_text"] == "3 months"
    d = _quote(a, wid, requested_sqft=1000, booking_duration_type="DAILY", duration_value=2).json()
    assert d["security_deposit_npr"] == 0 and d["later_payments"] == 0 and d["pay_now_npr"] == d["total_rent_npr"]
    assert _quote(a, wid, lease_unit="PLACE", unit_count=99).status_code == 400
    assert _card(wid)["sla_hold_active"] is False                                 # looking at the price holds nothing
    r = _book(a, wid, lease_unit="PLACE", unit_count=5)
    assert r.json()["initial_payable_npr"] == q["pay_now_npr"]


def test_favourites():
    wid, _, a, b = _warehouse()
    assert _card(wid, a)["saved"] is False and _save({}, wid).status_code == 401
    assert _save(a, wid).status_code == 200 and _save(a, wid).status_code == 200     # twice is fine
    assert _card(wid, a)["saved"] is True and _card(wid, a)["saved_plan"] is None
    assert _card(wid, b)["saved"] is False and _card(wid)["saved"] is False
    _save(a, wid, lease_unit="PLACE", amount=5, booking_duration_type="MONTHLY", duration_value=6)
    assert _card(wid, a)["saved_plan"] == {"lease_unit": "PLACE", "amount": 5, "booking_duration_type": "MONTHLY", "duration_value": 6}
    _save(a, wid)                                                                     # marking it again keeps the plan
    assert _card(wid, a)["saved_plan"]["amount"] == 5
    assert _save(a, wid, saved=False).status_code == 200 and _card(wid, a)["saved"] is False
    assert _save(a, 99999999).status_code == 404


def test_insurance_form_fills_itself():
    wid, _, a, b = _warehouse("COVERED_GODOWN", prices=False, layout=False)
    bid = _book(a, wid).json()["booking_id"]
    _pay_and_start(bid)
    fill = lambda h=a: client.get(f"/api/insurance/prefill?warehouse_id={wid}", headers=h).json()
    assert fill()["has_goods"] is False and fill()["value_npr"] == 0
    r = client.post("/api/warehouses/stock/register", headers=a, json={"warehouse_id": wid, "booking_id": bid, "items": [
        {"item_name": "Basmati rice", "quantity": 10, "unit_value_npr": 2000, "unit_type": "PALLET"},
        {"item_name": "Lentils", "quantity": 5, "unit_value_npr": 1000, "unit_type": "CARTOON"}]})
    assert r.status_code == 200, r.text
    d = fill()
    assert d["needed"] and d["value_npr"] == 25000 and d["quantity"] == 15 and d["commodity_type"] == "Basmati rice, Lentils"
    assert d["summary"] == "10 Basmati rice, 5 Lentils"
    assert fill(b)["has_goods"] is False                                              # another client sees nothing of it
    r = client.post("/api/insurance/request", headers=a, json={
        "warehouse_id": wid, "booking_id": bid, "commodity_type": d["commodity_type"], "declared_valuation_npr": d["value_npr"], "covered_quantity": d["quantity"],
        "stock_manifest_summary": d["summary"], "invoice_document_ref": "/api/media/1", "packing_list_doc_url": "/api/media/2"})
    assert r.status_code == 200, r.text
    row = next(p for p in client.get("/api/insurance/admin/requests", headers=_admin()).json() if p["id"] == r.json()["policy_id"])
    assert (row["invoice_document_ref"], row["packing_list_doc_url"]) == ("/api/media/1", "/api/media/2")
    assert fill()["needed"] is False and fill()["value_npr"] == 0                    # already asked for: nothing more to insure
