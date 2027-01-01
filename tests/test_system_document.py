"""The rules of the client's document "KTMWDC System" (2027-01-01), one test per chapter."""
import random
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup, register
from tests.test_fleet_edit_papers_and_email_code import add_driver, add_vehicle, fleet, mine
from tests.test_lease_units import _book
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)
BILL = {"invoice_urls": ["https://example.com/bill.jpg"]}


@pytest.fixture(scope="module")
def s():
    ids, cli, oth, inc, drv = _setup()
    from backend.models import User, Warehouse
    from backend.auth_utils import create_access_token
    db = _db()
    owner = db.get(User, db.get(Warehouse, ids["wh"]).owner_id)
    own = {"Authorization": "Bearer " + create_access_token({"sub": str(owner.id), "email": owner.email, "role": owner.role.value})}
    db.close()
    return dict(wh=ids["wh"], order=ids["order"], rid=ids["rid"], cli=cli, oth=oth, inc=inc, drv=drv, own=own, adm=admin_headers())


def get(h, url, **kw):
    r = client.get(url, headers=h, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def post(h, url, code=200, **body):
    r = client.post(url, headers=h, json=body)
    assert r.status_code == code, f"{r.status_code} {r.text}"
    return r.json()


def _empty_warehouse(rid, **kw):
    from backend.models import KycStatus, SpaceType, User, Warehouse
    db = _db()
    email, h = register("property_owner", f"doc{rid}")
    o = db.query(User).filter(User.email == email).first()
    w = Warehouse(owner_id=o.id, title=f"Doc Hub {rid}", space_type=SpaceType.STANDARD_GODOWN if hasattr(SpaceType, "STANDARD_GODOWN") else list(SpaceType)[0],
                  total_sqft=1000, available_sqft=1000, monthly_rate_per_sqft=100, municipality="Kathmandu", neighborhood_landmark="Kalanki", latitude=27.7, longitude=85.3,
                  is_approved=True, is_available=True, **kw)
    db.add(w)
    db.commit()
    out = w.id
    cemail, c = register("commercial_client", f"docc{rid}")
    db.query(User).filter(User.email == cemail).first().kyc_status = KycStatus.VERIFIED
    db.commit()
    db.close()
    return out, h, c


def test_lease_prices_by_length(s):
    rid = random.randint(100000, 999999)
    wid, own, cli = _empty_warehouse(rid)
    assert get(s["adm"], "/api/admin/lease-discount") == {"M3": 3.0, "M6": 5.0, "Y1": 8.0}       # longer is cheaper
    from backend.services import price_plan
    db = _db()
    assert price_plan.suggest(db, 100) == {"M3": 97.0, "M6": 95.0, "Y1": 92.0}
    db.close()
    card = [w for w in get(cli, "/api/warehouses/catalog") if w["id"] == wid][0] if isinstance(get(cli, "/api/warehouses/catalog"), list) else \
        [w for w in get(cli, "/api/warehouses/catalog")["warehouses"] if w["id"] == wid][0]
    assert [o["type"] for o in card["lease_options"]] == ["MONTHLY", "YEARLY"]                   # not shared
    assert _book(cli, wid, booking_duration_type="DAILY", duration_value=3).status_code == 400
    # the admin shares it and sets every price
    r = client.post(f"/api/admin/warehouses/{wid}/shared", headers=s["adm"], json={"is_shared": True})
    assert r.status_code == 200, r.text
    post(s["adm"], f"/api/admin/warehouses/{wid}/set-tariff", owner_rate_per_sqft=100, client_rate_per_sqft=120,
         client_rates={"D": 6, "W": 35, "M3": 118, "M6": 115, "Y1": 110})
    cards = get(cli, "/api/warehouses/catalog")
    card = [w for w in (cards if isinstance(cards, list) else cards["warehouses"]) if w["id"] == wid][0]
    opts = {o["type"]: [(c["value"], c["rate"]) for c in o["choices"]] for o in card["lease_options"]}
    assert opts == {"DAILY": [(3, 6), (7, 6)], "WEEKLY": [(2, 35), (3, 35)], "MONTHLY": [(1, 120), (3, 118), (6, 115), (12, 110)], "YEARLY": [(1, 110), (2, 110)]}

    def q(t, n, code=200):
        r = client.post("/api/warehouses/book/quote", headers=cli, json={"warehouse_id": wid, "requested_sqft": 100, "booking_duration_type": t, "duration_value": n})
        assert r.status_code == code, r.text
        return r.json()
    assert q("DAILY", 2)["charged_days"] == 3 and q("DAILY", 5)["charged_days"] == 7
    assert "month" not in q("DAILY", 2)["price_text"]
    q("DAILY", 9, 400)
    b = _book(cli, wid, requested_sqft=100, booking_duration_type="DAILY", duration_value=1).json()
    assert b["duration_days"] == 3 and b["gross_monthly_total_npr"] == 100 * 6 * 3, b
    from backend.models import BookingStatus, LeaseBill, WarehouseRequest
    from backend.services import finance_service
    db = _db()                                                                                  # the first one is on its 2-hour hold: put it away
    db.get(WarehouseRequest, b["booking_id"]).status = BookingStatus.CANCELLED
    db.commit()
    db.close()
    y = _book(cli, wid, requested_sqft=100, booking_duration_type="YEARLY", duration_value=2).json()
    assert (y["booking_duration_type"], y["duration_value"], y["duration_days"]) == ("MONTHLY", 24, 730) and y["gross_monthly_total_npr"] == 11000
    db = _db()
    lease = db.get(WarehouseRequest, y["booking_id"])
    assert lease.length_text == "2 years" and lease.vat_inclusive_rate == 110
    now = datetime.utcnow()
    lease.status, lease.lease_start_date, lease.lease_end_date = BookingStatus.ACTIVE_LEASED, now - timedelta(days=729), now + timedelta(days=1)
    db.commit()
    for _ in range(3):
        finance_service.ensure_due_bills(db)
        db.commit()
    n = db.query(LeaseBill).filter(LeaseBill.booking_id == lease.id).count()
    db.close()
    assert n <= 24, n                                                                           # two years are 24 payments, not 25


def test_owner_cannot_change_a_leased_warehouse(s):
    r = client.post(f"/api/warehouses/{s['wh']}/change-request", headers=s["own"], json={"request_type": "RATE_REVISION", "requested_rate_per_sqft": 90, "reason_note": "more rent please"})
    assert r.status_code == 409, r.text
    from backend.models import Warehouse
    r = client.post(f"/api/warehouses/{s['wh']}/request-maintenance-hold", headers=s["own"], json={"is_on_hold": True, "reason_note": "roof repair needed", "hold_reason_note": "roof repair needed"})
    assert r.status_code == 409 and "repair" in r.json()["detail"], r.text
    db = _db()
    assert not db.get(Warehouse, s["wh"]).is_on_maintenance_hold
    db.close()
    assert [w for w in get(s["own"], "/api/warehouses/my-listings") if w["id"] == s["wh"]][0]["is_leased"] is True
    wid, own, _ = _empty_warehouse(random.randint(100000, 999999))
    cr = post(own, f"/api/warehouses/{wid}/change-request", request_type="RATE_REVISION", requested_rate_per_sqft=110, requested_rates={"M3": 113, "Y1": 119}, reason_note="market prices went up")
    row = [x for x in get(s["adm"], "/api/admin/change-requests") if x["id"] == cr["request_id"]][0]
    assert row["rate_now"] == 100 and row["requested_rates"] == {"M3": 113, "Y1": 119}
    post(s["adm"], f"/api/admin/change-requests/{cr['request_id']}/process", status="APPROVED", admin_notes="ok")
    post(s["adm"], f"/api/admin/change-requests/{cr['request_id']}/process", code=409, status="REJECTED", admin_notes="late")
    db = _db()
    from backend.services.price_plan import owner_plan
    assert owner_plan(db.get(Warehouse, wid)) == {"M1": 110, "M3": 113, "M6": 110, "Y1": 119}
    db.close()


def test_guards_come_from_agencies(s):
    from backend.models import GuardPersonnel, SecurityAgency, User
    rid = random.randint(100000, 999999)
    email, ag_h = register("security_agency", f"agd{rid}")
    db = _db()
    u = db.query(User).filter(User.email == email).first()
    ag = db.query(SecurityAgency).filter(SecurityAgency.user_id == u.id).first()
    if not ag:
        ag = SecurityAgency(user_id=u.id, agency_name=f"Guard Co {rid}", home_ministry_license_no=f"SEC{rid}", emergency_contact_phone="9800000009")
        db.add(ag)
        db.flush()
    ag.is_verified = False
    g = GuardPersonnel(agency_id=ag.id, guard_name="Bir Guard", phone_number=f"95{rid}11", shift_type="DAY", is_active=True)
    db.add(g)
    db.commit()
    gid, aid = g.id, ag.id
    free = lambda: [x["id"] for x in get(s["inc"], "/api/guard/free")["guards"]]  # noqa: E731
    assert gid not in free()                                                                    # the agency is not approved yet
    post(s["inc"], f"/api/guard/manage/{gid}/assign", code=404, warehouse_id=s["wh"], shift_type="DAY")
    db.get(SecurityAgency, aid).is_verified = True
    db.commit()
    assert gid in free()
    post(s["inc"], f"/api/guard/manage/{gid}/assign", code=400, warehouse_id=s["wh"], shift_type="EVENING")
    post(s["inc"], f"/api/guard/manage/{gid}/assign", code=404, warehouse_id=s["wh"] + 9999, shift_type="DAY")
    post(s["inc"], f"/api/guard/manage/{gid}/assign", warehouse_id=s["wh"], shift_type="Night")
    assert gid not in free()
    post(s["inc"], f"/api/guard/manage/{gid}/assign", code=409, warehouse_id=s["wh"], shift_type="DAY")
    me = [x for x in get(s["inc"], "/api/guard/manage")["guards"] if x["id"] == gid][0]
    assert me["shift_type"] == "NIGHT"
    post(s["inc"], f"/api/guard/manage/{gid}/shift", shift_type="DAY")
    assert client.get("/api/guard/free", headers=s["cli"]).status_code == 403
    post(s["inc"], f"/api/guard/manage/{gid}/release")
    assert gid in free()
    db.close()
    site = [w for w in get(s["inc"], "/api/incharge/assigned-warehouses") if w["id"] == s["wh"]][0]      # both parties
    assert site["owner_name"] and site["owner_phone"] and len(site["tenants"]) == 2 and site["tenants"][0]["leases"][0]["space"]


def test_goods_in_rules_and_delivery_code(s):
    post(s["cli"], "/api/insurance/request", warehouse_id=s["wh"], commodity_type="Goods", declared_valuation_npr=900000, stock_manifest_summary="Goods")
    items = [{"item_name": "Rice", "quantity": 3, "unit_value_npr": 2000, "qr_mode": "LOT"}]
    send = lambda code=200, **t: post(s["cli"], "/api/warehouses/send-in", code, warehouse_id=s["wh"], truck=t, items=items)  # noqa: E731
    own = {"mode": "OWN", "vehicle_plate": "BA 1 PA 7", "driver_phone": "9800000001"}
    assert "invoice" in send(400, **own)["detail"]
    assert "mobile" in send(400, **{**own, "driver_phone": ""}, **BILL)["detail"]
    assert "truck number" in send(400, **{**own, "vehicle_plate": " "}, **BILL)["detail"]
    for day in ("20200101", "2020-01-01", "20991340"):
        assert "date" in send(400, **own, **BILL, expected_date=day)["detail"]
    gp = send(**own, **BILL, expected_date="20990912")["gate_pass_id"]                            # no driver name needed
    row = [x for x in get(s["inc"], "/api/incharge/gate-passes") if x["id"] == gp][0]
    assert row["invoice_urls"] == BILL["invoice_urls"] and row["driver_phone"] == "9800000001"
    assert "not given" in row["driver_name"].lower()
    from backend.models import DispatchOrder
    from backend.services.delivery_code import give_code
    db = _db()
    o = db.get(DispatchOrder, s["order"])
    give_code(db, o)
    assert len(o.delivery_otp) == 4
    first = o.delivery_otp
    give_code(db, o)
    assert o.delivery_otp == first
    from backend.models import GatePass
    db.get(GatePass, gp).dispatch_order_id = o.id                                                # goods in: the code goes away
    give_code(db, o)
    assert o.delivery_otp is None
    db.rollback()
    db.close()


def test_licences_several_vehicles_and_trip_lock():
    rid, h = fleet()
    _, other = fleet()
    small = add_vehicle(h, rid)
    big = add_vehicle(h, rid + 1, category="TEN_WHEELER", payload_capacity_kg=10000)
    d = add_driver(h, rid, f"97{rid}21", license_category="Category B (Van)", assigned_vehicle_id=small)
    bad = client.put(f"/api/fleet/drivers/{d}", headers=h, json={"more_vehicle_ids": [big]})
    assert bad.status_code == 400 and "G" in bad.json()["detail"]
    ok = client.put(f"/api/fleet/drivers/{d}", headers=h, json={"more_vehicle_ids": [big], "license_categories": ["Category B (Van)", "G"]})
    assert ok.status_code == 200, ok.text
    me = mine(h)["drivers"][0]
    assert me["more_vehicle_ids"] == [big] and me["assigned_vehicle_id"] == small and "Category G" in me["license_category"] and not me["on_trip"]
    from backend.models import DispatchOrder, Driver, FreightStatus, User, Vehicle
    from backend.routers.fleet import _driver_vehicle_ids
    db = _db()
    assert set(_driver_vehicle_ids(db, db.get(Driver, d))) == {small, big}
    o = DispatchOrder(client_id=db.query(User).first().id, fleet_partner_id=db.get(Vehicle, small).fleet_partner_id, vehicle_id=small, driver_id=d,
                      pickup_address="A", pickup_lat=27.7, pickup_lng=85.3, base_freight_tariff=1000, kwdc_margin_amount=100, vat_13_percent=0,
                      total_fare_npr=1000, status=FreightStatus.IN_TRANSIT)
    db.add(o)
    db.commit()
    oid = o.id
    assert [v["on_trip"] for v in sorted(mine(h)["vehicles"], key=lambda v: v["id"])] == [True, False] and mine(h)["drivers"][0]["on_trip"]
    for r in (client.put(f"/api/fleet/drivers/{d}", headers=h, json={"full_name": "New"}), client.delete(f"/api/fleet/drivers/{d}", headers=h),
              client.put(f"/api/fleet/vehicles/{small}", headers=h, json={"model_name": "New"}), client.delete(f"/api/fleet/vehicles/{small}", headers=h)):
        assert r.status_code == 409 and "trip" in r.json()["detail"], r.text
    assert client.put(f"/api/fleet/vehicles/{big}", headers=h, json={"model_name": "Free one"}).status_code == 200
    # cash: once marked by the owner, the driver is not asked any more
    row = [x for x in get(h, "/api/fleet/dispatch-orders") if x["id"] == oid][0]
    assert row["can_mark_cash"] is True
    own_url = f"/api/fleet/orders/{oid}/cash-collected"
    one = post(h, own_url)
    assert one["can_mark_cash"] is False
    assert "already" in post(h, own_url)["message"]
    assert [x for x in get(h, "/api/fleet/dispatch-orders") if x["id"] == oid][0]["can_mark_cash"] is False
    lg = client.post("/api/fleet/driver/login", json={"phone_number": f"97{rid}21", "pin": "5829"}).json()
    dh = {"Authorization": f"Bearer {lg['access_token']}"}
    trip = get(dh, "/api/fleet/driver/active-trip")
    assert (trip.get("trip") or trip)["can_mark_cash"] is False
    # another fleet cannot put its hands on this trip
    assert client.post(f"/api/fleet/dispatch-orders/{oid}/assign", headers=other, json={}).status_code in (403, 404, 405, 422)
    db.delete(db.get(DispatchOrder, oid))
    db.commit()
    db.close()


def test_insurance_agency_from_request_to_papers(s):
    _, _, cli = _empty_warehouse(random.randint(100000, 999999))
    rid = random.randint(1000, 9999)
    adm = s["adm"]
    a = post(adm, "/api/insurance/admin/agencies", name=f"Best {rid}", email="best@example.com", rating=4.8)["agency"]
    b = post(adm, "/api/insurance/admin/agencies", name=f"Default {rid}", email="def@example.com", rating=3.1, is_default=True)["agency"]
    assert client.post("/api/insurance/admin/agencies", headers=cli, json={"name": "X co", "email": "x@example.com"}).status_code == 403
    lst = get(cli, "/api/insurance/agencies")["agencies"]
    assert lst[0]["id"] == b["id"] and lst[1]["id"] == a["id"] and "email" not in lst[0]
    body = dict(warehouse_id=s["wh"], commodity_type="Tea", declared_valuation_npr=100000, stock_manifest_summary="Tea")
    pid = post(cli, "/api/insurance/request", **body, agency_id=a["id"])["policy_id"]
    pol = lambda: [p for p in get(cli, "/api/insurance/my-policies") if p["id"] == pid][0]  # noqa: E731
    adm_row = lambda: [p for p in get(adm, "/api/insurance/admin/requests") if p["id"] == pid][0]  # noqa: E731
    assert pol()["step"]["key"] == "PRICING" and not pol()["can_pay"] and not pol()["can_claim"] and "agency_link" not in pol()
    link = adm_row()["agency_link"]
    assert client.get(link.split(".app")[-1] if ".app" in link else "/insurance/agency/" + link.split("/")[-1]).status_code == 200
    api = "/api/insurance/agency/" + link.split("/")[-1]
    assert client.get("/api/insurance/agency/" + "x" * 32).status_code == 404 and client.get("/api/insurance/agency/short").status_code == 404
    post(cli, f"/api/insurance/{pid}/pay-premium", code=400, payment_method="BANK", payment_ref="EARLY1")
    post(None, api + "/decline", reason="Too much tea")
    assert pol()["can_change_agency"] and pol()["step"]["key"] == "DECLINED"
    post(s["oth"], f"/api/insurance/{pid}/agency", code=404, agency_id=b["id"])
    post(cli, f"/api/insurance/{pid}/agency", agency_id=b["id"])
    assert client.get(api).status_code == 404                                                    # the first agency's link is dead
    api = "/api/insurance/agency/" + adm_row()["agency_link"].split("/")[-1]
    post(None, api + "/issue", code=409, policy_number="P-1", start="2027-01-01", end="2099-01-01")
    d = post(None, api + "/price", premium_npr=1000, note="Fire and flood")
    assert d["total_npr"] == 1130 and d["stage"] == "WAITING"
    assert pol()["status"] == "QUOTED" and pol()["can_pay"] and pol()["total_payable_npr"] == 1130
    post(cli, f"/api/insurance/{pid}/pay-premium", payment_method="BANK", payment_ref="TXN123")
    post(None, api + "/price", code=409, premium_npr=9999)                                       # paid: the price is fixed
    assert client.post(api + "/file", files={"file": ("p.pdf", b"%PDF-1.4 x", "application/pdf")}).status_code == 409
    from backend.models import StockInsurancePolicy
    from backend.services import finance_service
    db = _db()
    finance_service.confirm_premium(db, db.get(StockInsurancePolicy, pid), method="BANK", reference="TXN123")
    db.commit()
    db.close()
    assert not pol()["can_claim"] and pol()["step"]["key"] == "ISSUING"
    day = lambda n: (datetime.utcnow() + timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    post(None, api + "/issue", code=400, policy_number=f"POL-{rid}", start=day(0), end=day(365))    # no paper yet
    assert client.post(api + "/file", files={"file": ("x.html", b"<script>", "text/html")}).status_code == 400
    f = client.post(api + "/file", files={"file": ("policy.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert f.status_code == 200 and "?k=" in f.json()["documents"][0]["url"], f.text
    post(None, api + "/issue", code=400, policy_number=f"POL-{rid}", start=day(5), end=day(1))
    done = post(None, api + "/issue", policy_number=f"POL-{rid}", start=day(0), end=day(365))
    assert done["stage"] == "DONE" and "wa.me" in (done["whatsapp"] or "wa.me")
    p = pol()
    assert p["can_claim"] and p["documents"][0]["name"] == "policy.pdf" and client.get(p["documents"][0]["url"]).status_code == 200
    # active but not paid (arranged by the admin): no claim yet
    pid2 = post(cli, "/api/insurance/request", **body, agency_id=b["id"])["policy_id"]
    post(adm, f"/api/insurance/admin/{pid2}/process", status="ACTIVE_INSURED", underwriter_name="Neco", premium_rate_percent=0.25)
    post(cli, f"/api/insurance/{pid2}/claim", code=400, incident_type="FIRE", incident_date="2027-01-01", claim_amount_npr=10, description="burnt goods")
    for x in (a, b):
        post(adm, f"/api/insurance/admin/agencies/{x['id']}", name=x["name"], email=x["email"], rating=x["rating"], is_active=False)
    assert get(cli, "/api/insurance/agencies")["agencies"] == [] or all(x["id"] not in (a["id"], b["id"]) for x in get(cli, "/api/insurance/agencies")["agencies"])


def test_admin_sees_everything_and_freight_money(s):
    rows = get(s["adm"], "/api/admin/activity")["rows"]
    assert rows and all(r["at"] and "to" in r for r in rows)
    assert any(r["area"] == "INSURANCE" for r in get(s["adm"], "/api/admin/activity", params={"area": "INSURANCE"})["rows"])
    assert all("guard" not in r["title"].lower() for r in get(s["adm"], "/api/admin/activity", params={"q": "%_%"})["rows"])
    assert client.get("/api/admin/activity", headers=s["cli"]).status_code == 403
    led = get(s["adm"], "/api/admin/freight-ledger")
    t = led["total"]
    assert t["trips"] >= 3 and round(t["cash"] + t["digital"] + t["unpaid"], 2) == t["fare"]
    assert round(t["commission"] + t["partner_share"], 2) == t["fare"]
    me = [x for x in led["trips"] if x["id"] == s["order"]][0]
    assert me["fare"] == 1800 and me["commission"] == 180 and me["partner_share"] == 1620
    csv = client.get("/api/admin/freight-ledger?export=true", headers=s["adm"])
    assert csv.headers["content-type"].startswith("text/csv") and "FRT-2083-" in csv.text
    assert client.get("/api/admin/freight-ledger?start=bad", headers=s["adm"]).status_code == 400
    assert client.get("/api/admin/freight-ledger", headers=s["own"]).status_code == 403


def test_every_page_opens():
    """A page with a broken template still passes the script checks, so open each one."""
    for p in ("/", "/client", "/owner", "/incharge", "/fleet", "/driver", "/equipment", "/security", "/admin", "/invoice", "/privacy"):
        assert client.get(p).status_code == 200, p
