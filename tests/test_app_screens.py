"""
Phone app "game-changer" screens: client Today feed, live tracker, space map, driver scores and
the in-charge universal scan lookup (/api/app/...).
"""
import random
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def register(role, tag):
    email = f"{tag}@kwdc-app-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    assert client.post("/api/auth/register", json=body).status_code == 200
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def _setup():
    from backend.auth_utils import get_password_hash
    from backend.models import (BookingStatus, DeliveryStop, DispatchOrder, Driver, FreightStatus, GatePass, InventoryUnit,
                                LeaseBill, SpaceType, StockItem, User, UserRole, Vehicle, Warehouse, WarehouseBay,
                                WarehouseInchargeAssignment, WarehouseRequest)
    rid = random.randint(10000, 99999)
    owner_email, _ = register("property_owner", f"own{rid}")
    cli_email, cli_hdr = register("commercial_client", f"cli{rid}")
    oth_email, oth_hdr = register("commercial_client", f"oth{rid}")
    fleet_email, _ = register("fleet_partner", f"flt{rid}")
    db = _db()
    owner = db.query(User).filter(User.email == owner_email).first()
    cli = db.query(User).filter(User.email == cli_email).first()
    oth = db.query(User).filter(User.email == oth_email).first()
    fleet = db.query(User).filter(User.email == fleet_email).first()
    wh = Warehouse(owner_id=owner.id, title=f"APP Hub {rid}", space_type=SpaceType.RACKED_WAREHOUSE, total_sqft=5000,
                   available_sqft=1000, monthly_rate_per_sqft=20, municipality="Kathmandu", neighborhood_landmark="Balaju",
                   latitude=27.73, longitude=85.30, is_approved=True, is_available=True)
    db.add(wh)
    db.commit()
    now = datetime.utcnow()
    bk = WarehouseRequest(client_id=cli.id, warehouse_id=wh.id, requested_sqft=2500, allocated_billed_sqft=2500,
                          monthly_base_rent=50000, kwdc_margin_amount=0, vat_13_percent=0, total_monthly_bill=50000,
                          status=BookingStatus.ACTIVE_LEASED, lease_start_date=now - timedelta(days=60),
                          lease_end_date=now + timedelta(days=12), sla_status="CONFIRMED")
    bk2 = WarehouseRequest(client_id=oth.id, warehouse_id=wh.id, requested_sqft=500, allocated_billed_sqft=500,
                           monthly_base_rent=10000, kwdc_margin_amount=0, vat_13_percent=0, total_monthly_bill=10000,
                           status=BookingStatus.ACTIVE_LEASED, sla_status="CONFIRMED")
    db.add_all([bk, bk2])
    db.commit()
    db.add(LeaseBill(bill_number=f"BILL-{rid}", booking_id=bk.id, client_id=cli.id, cycle_no=1,
                     period_start=now, period_end=now + timedelta(days=30), due_date=now + timedelta(days=5),
                     amount_npr=56500, status="DUE"))
    db.add_all([WarehouseBay(warehouse_id=wh.id, code="A1", capacity_units=200),
                WarehouseBay(warehouse_id=wh.id, code="A2", capacity_units=200),
                WarehouseBay(warehouse_id=wh.id, code="B1", capacity_units=200)])
    s_new = StockItem(client_id=cli.id, warehouse_id=wh.id, booking_id=bk.id, sku_code=f"SKU-N-{rid}", item_name="Noodles",
                      total_quantity=120, unit_value_npr=5000, bay_code="A1", bay_rack_location="A1",
                      inward_date=now - timedelta(days=3))
    s_old = StockItem(client_id=cli.id, warehouse_id=wh.id, booking_id=bk.id, sku_code=f"SKU-O-{rid}", item_name="Rice",
                      total_quantity=60, unit_value_npr=3000, bay_code="A2", bay_rack_location="A2",
                      inward_date=now - timedelta(days=120))
    s_oth = StockItem(client_id=oth.id, warehouse_id=wh.id, booking_id=bk2.id, sku_code=f"SKU-X-{rid}", item_name="Secret goods",
                      total_quantity=10, bay_code="B1", bay_rack_location="B1")
    db.add_all([s_new, s_old, s_oth])
    db.commit()
    unit = InventoryUnit(stock_item_id=s_new.id, serial_or_container_no=f"BOX-{rid}", qr_code_hash=f"QR{rid}HASH",
                         status="IN_STORAGE", bay_rack_location="A1")
    db.add(unit)
    # Freight on the road, with a driver of a fleet company.
    veh = Vehicle(fleet_partner_id=fleet.id, model_name="Tata Ace", license_plate=f"BA 3 KHA {rid}",
                  bluebook_number=f"BB{rid}", payload_capacity_kg=1000)
    db.add(veh)
    db.commit()
    pin = "5566"
    drv = Driver(fleet_partner_id=fleet.id, assigned_vehicle_id=veh.id, full_name="Hari Driver", phone_number=f"97{rid}111",
                 license_number=f"LIC{rid}", citizenship_no=f"CIT{rid}", login_pin=pin)
    db.add(drv)
    db.commit()
    order = DispatchOrder(client_id=cli.id, fleet_partner_id=fleet.id, vehicle_id=veh.id, driver_id=drv.id,
                          cargo_description="300 cartons noodles", pickup_address="Kalanki", pickup_lat=27.69, pickup_lng=85.28,
                          base_freight_tariff=1800, kwdc_margin_amount=180, vat_13_percent=0, total_fare_npr=1980,
                          status=FreightStatus.IN_TRANSIT, live_lat=27.71, live_lng=85.29, last_telemetry_at=now)
    db.add(order)
    db.commit()
    db.add(DeliveryStop(dispatch_order_id=order.id, stop_sequence=1, consignee_name="Pawan", consignee_phone="9800000000",
                        destination_address="Balaju", dest_lat=27.73, dest_lng=85.30))
    # Two earlier deliveries: yesterday and today (Nepal time) -> streak 2.
    for days_ago in (0, 1):
        o = DispatchOrder(client_id=cli.id, fleet_partner_id=fleet.id, vehicle_id=veh.id, driver_id=drv.id,
                          cargo_description="old trip", pickup_address="Teku", pickup_lat=27.69, pickup_lng=85.30,
                          base_freight_tariff=1000, kwdc_margin_amount=100, vat_13_percent=0, total_fare_npr=1100,
                          status=FreightStatus.DELIVERED, delivered_at=now - timedelta(days=days_ago, minutes=5))
        db.add(o)
    gp = GatePass(warehouse_id=wh.id, client_id=cli.id, pass_type="INWARD", vehicle_plate=f"BA 1 PA {rid}",
                  driver_name="Shyam", scanned_units_count=40, status="PENDING")
    db.add(gp)
    phone = f"96{random.randint(10000000, 99999999)}"
    inc = User(email=f"inc{rid}@kwdc-app-test.com", phone_number=phone, full_name="Incharge App",
               hashed_password=get_password_hash("Pass@2026"), role=UserRole.WAREHOUSE_INCHARGE, is_verified=True,
               login_pin_hash=get_password_hash("4826"))
    db.add(inc)
    db.commit()
    db.add(WarehouseInchargeAssignment(incharge_id=inc.id, warehouse_id=wh.id))
    db.commit()
    ids = dict(wh=wh.id, order=order.id, gp=gp.id, plate=gp.vehicle_plate, qr=unit.qr_code_hash, rid=rid)
    drv_phone = drv.phone_number
    db.close()
    inc_hdr = {"Authorization": "Bearer " + client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "4826"}).json()["access_token"]}
    d = client.post("/api/fleet/driver/login", json={"phone_number": drv_phone, "pin": pin})
    assert d.status_code == 200, d.text
    drv_hdr = {"Authorization": f"Bearer {d.json()['access_token']}"}
    return ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr


def test_app_screens():
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()

    # --- Today feed
    r = client.get("/api/app/today", headers=cli_hdr)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["rent"]["amount_npr"] == 56500 and 4 <= t["rent"]["days_left"] <= 5
    kinds = {w["kind"] for w in t["warnings"]}
    assert "LEASE_ENDING" in kinds and "INSURANCE" in kinds        # stock worth Rs 7,80,000, no insurance
    live = {(x["kind"], x["id"]) for x in t["live"]}
    assert ("freight", ids["order"]) in live and ("pass", ids["gp"]) in live
    fr = next(x for x in t["live"] if x["kind"] == "freight" and x["id"] == ids["order"])
    assert fr["step"] == 4 and fr["driver_name"] == "Hari Driver" and fr["live"]["lat"] == 27.71
    sp = next(x for x in t["spaces"] if x["warehouse_id"] == ids["wh"])
    assert sp["units_stored"] == 180
    assert client.get("/api/app/today", headers=inc_hdr).status_code == 403

    # --- Tracker: own order yes, another client's no
    assert client.get(f"/api/app/track?kind=freight&id={ids['order']}", headers=cli_hdr).json()["ref"].startswith("FRT-2083-")
    assert client.get(f"/api/app/track?kind=freight&id={ids['order']}", headers=oth_hdr).status_code == 404
    assert client.get(f"/api/app/track?kind=bogus&id=1", headers=cli_hdr).status_code == 400

    # --- Space map: my bays coloured by age, other client's goods hidden
    m = client.get(f"/api/app/space-map?warehouse_id={ids['wh']}", headers=cli_hdr)
    assert m.status_code == 200, m.text
    bays = {b["code"]: b for b in m.json()["bays"]}
    assert bays["A1"]["state"] == "MINE" and bays["A1"]["age_band"] == "NEW"
    assert bays["A2"]["age_band"] == "OLD"
    assert bays["B1"]["state"] == "OTHER" and bays["B1"]["items"] == []
    assert "Secret goods" not in m.text
    other_view = client.get(f"/api/app/space-map?warehouse_id={ids['wh']}", headers=oth_hdr).json()
    assert {b["code"]: b["state"] for b in other_view["bays"]}["A1"] == "OTHER"

    # --- Driver scores
    s = client.get("/api/app/driver/scores", headers=drv_hdr)
    assert s.status_code == 200, s.text
    sc = s.json()
    assert sc["trips_total"] == 2 and sc["streak_days"] == 2 and sc["delivered_today"] == 1
    assert sc["badges"][0]["earned"] is True and sc["next_badge"]["at"] == 10

    # --- Universal scan (in-charge)
    g = client.get(f"/api/app/scan-lookup?code=GP-2083-{ids['gp']:04d}", headers=inc_hdr).json()
    assert g["kind"] == "GATE_PASS" and g["action"]["kind"] == "approve_pass"
    p = client.get("/api/app/scan-lookup", params={"code": ids["plate"].replace(" ", "").lower()}, headers=inc_hdr).json()
    assert p["kind"] == "GATE_PASS" and p["matched_by"] == "plate" and p["id"] == ids["gp"]
    u = client.get("/api/app/scan-lookup", params={"code": f"https://x/scan/stock/{ids['qr']}"}, headers=inc_hdr).json()
    assert u["kind"] == "STOCK_UNIT" and u["item_name"] == "Noodles" and u["action"]["kind"] == "verify_unit"
    tr = client.get("/api/app/scan-lookup", params={"code": "BA 9 CHA 0072"}, headers=inc_hdr).json()
    assert tr["kind"] == "TRUCK"
    assert client.get("/api/app/scan-lookup", params={"code": "??"}, headers=inc_hdr).status_code == 404
    assert client.get("/api/app/scan-lookup", params={"code": "GP-2083-999999"}, headers=inc_hdr).status_code == 404


def test_ratings_push_tokens_and_trip_progress():
    from backend.models import ClientNotification, DispatchOrder, FreightStatus, PushToken
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()

    # Push tokens: only real Expo tokens are kept; a phone follows whoever signed in last.
    tok = f"ExponentPushToken[test{ids['rid']}]"
    assert client.post("/api/app/push-token", json={"token": "not-a-token-value"}, headers=cli_hdr).status_code == 400
    assert client.post("/api/app/push-token", json={"token": tok, "app": "client"}, headers=cli_hdr).status_code == 200
    assert client.post("/api/app/driver/push-token", json={"token": tok, "app": "ops"}, headers=drv_hdr).status_code == 200
    db = _db()
    row = db.query(PushToken).filter(PushToken.token == tok).first()
    assert row.driver_id and row.user_id is None
    db.close()

    # Trip progress: the client is told when the truck moves to the next step (in-app + push).
    db = _db()
    o = db.query(DispatchOrder).filter(DispatchOrder.id == ids["order"]).first()
    client_id = o.client_id
    o.status = FreightStatus.DELIVERED
    o.delivered_at = datetime.utcnow()
    db.commit()
    n = (db.query(ClientNotification).filter(ClientNotification.user_id == client_id, ClientNotification.related_type == "FREIGHT",
                                             ClientNotification.related_id == ids["order"]).all())
    assert any(x.event_type == "FREIGHT_DELIVERED" and "▓▓▓▓▓" in x.message for x in n)
    db.close()

    # Rating: only the client, only after delivery, only once; the driver sees the average.
    tr = client.get(f"/api/app/track?kind=freight&id={ids['order']}", headers=cli_hdr).json()
    assert tr["can_rate"] is True
    assert client.post(f"/api/app/freight/{ids['order']}/rate", json={"stars": 6}, headers=cli_hdr).status_code == 422
    assert client.post(f"/api/app/freight/{ids['order']}/rate", json={"stars": 5}, headers=oth_hdr).status_code == 404
    r = client.post(f"/api/app/freight/{ids['order']}/rate", json={"stars": 4, "note": "On time, careful"}, headers=cli_hdr)
    assert r.status_code == 200, r.text
    assert client.post(f"/api/app/freight/{ids['order']}/rate", json={"stars": 5}, headers=cli_hdr).status_code == 400
    sc = client.get("/api/app/driver/scores", headers=drv_hdr).json()
    assert sc["rating_avg"] == 4.0 and sc["ratings_count"] == 1 and sc["recent_comments"][0]["note"] == "On time, careful"
