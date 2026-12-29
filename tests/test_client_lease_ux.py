"""
Client lease UX: the catalog marks the client's own leased warehouse (with lease end date) instead of
offering Contract Space again, and feature requests skip facilities the warehouse already has or that
were already requested for the same lease.
"""
import random
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import app
from tests.papers import paper

client = TestClient(app)


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def register(role, tag):
    email = f"{tag}@kwdc-ux-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    assert client.post("/api/auth/register", json=body).status_code == 200
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def test_leased_warehouse_and_feature_requests():
    from backend.models import BookingStatus, SpaceType, User, Warehouse, WarehouseRequest
    rid = random.randint(10000, 99999)
    owner_email, _ = register("property_owner", f"own{rid}")
    cli_email, cli_hdr = register("commercial_client", f"cli{rid}")
    other_email, other_hdr = register("commercial_client", f"oth{rid}")
    db = _db()
    owner = db.query(User).filter(User.email == owner_email).first()
    cli = db.query(User).filter(User.email == cli_email).first()
    wh = Warehouse(owner_id=owner.id, title=f"UX Hub {rid}", space_type=list(SpaceType)[0], total_sqft=5000,
                   available_sqft=2500, monthly_rate_per_sqft=20, municipality="Kathmandu", neighborhood_landmark="Teku", latitude=27.70, longitude=85.30, has_cctv=True,
                   is_approved=True, is_available=True)
    db.add(wh)
    db.commit()
    end = datetime.utcnow() + timedelta(days=90)
    bk = WarehouseRequest(client_id=cli.id, warehouse_id=wh.id, requested_sqft=2500, allocated_billed_sqft=2500,
                          monthly_base_rent=50000, kwdc_margin_amount=0, vat_13_percent=0, total_monthly_bill=50000,
                          status=BookingStatus.ACTIVE_LEASED, lease_start_date=datetime.utcnow(), lease_end_date=end,
                          sla_status="CONFIRMED")
    db.add(bk)
    db.commit()
    wh_id, bk_id = wh.id, bk.id
    db.close()

    # 1. Catalog: my lease shows with end date; another client sees no lease info.
    mine = [w for w in client.get("/api/warehouses/catalog", headers=cli_hdr).json() if w["id"] == wh_id]
    assert mine and mine[0]["my_lease"]["booking_id"] == bk_id
    assert mine[0]["my_lease"]["lease_end_date"] == end.strftime("%Y-%m-%d")
    theirs = [w for w in client.get("/api/warehouses/catalog", headers=other_hdr).json() if w["id"] == wh_id]
    assert theirs and theirs[0]["my_lease"] is None

    # 2. Feature request: CCTV already there -> skipped; Security Guard accepted.
    r = client.post("/api/warehouses/feature-requests", headers=cli_hdr,
                    json={"warehouse_id": wh_id, "booking_id": bk_id, "requested_features": ["CCTV Surveillance"]})
    assert r.status_code == 400 and "already" in r.json()["detail"]
    r = client.post("/api/warehouses/feature-requests", headers=cli_hdr,
                    json={"warehouse_id": wh_id, "booking_id": bk_id,
                          "requested_features": ["CCTV Surveillance", "Security Guard"]})
    assert r.status_code == 200, r.text
    # Asking again for the same pending feature is refused.
    r = client.post("/api/warehouses/feature-requests", headers=cli_hdr,
                    json={"warehouse_id": wh_id, "booking_id": bk_id, "requested_features": ["Security Guard"]})
    assert r.status_code == 400
    rows = [x for x in client.get("/api/warehouses/feature-requests", headers=cli_hdr).json() if x["booking_id"] == bk_id]
    assert len(rows) == 1 and rows[0]["requested_features"] == ["Security Guard"]


def test_inbound_handled_by_incharge():
    from backend.auth_utils import get_password_hash
    from backend.models import (BookingStatus, GatePass, SpaceType, StockInsurancePolicy, User, UserRole, Warehouse,
                                WarehouseInchargeAssignment, WarehouseRequest)
    rid = random.randint(10000, 99999)
    owner_email, _ = register("property_owner", f"own2{rid}")
    cli_email, cli_hdr = register("commercial_client", f"cli2{rid}")
    db = _db()
    owner = db.query(User).filter(User.email == owner_email).first()
    cli = db.query(User).filter(User.email == cli_email).first()
    wh = Warehouse(owner_id=owner.id, title=f"INB Hub {rid}", space_type=list(SpaceType)[0], total_sqft=4000,
                   available_sqft=4000, monthly_rate_per_sqft=20, municipality="Lalitpur", neighborhood_landmark="Imadol",
                   latitude=27.66, longitude=85.34, is_approved=True, is_available=True)
    other = Warehouse(owner_id=owner.id, title=f"INB Other {rid}", space_type=list(SpaceType)[0], total_sqft=100,
                      available_sqft=100, monthly_rate_per_sqft=20, municipality="Lalitpur", neighborhood_landmark="Patan",
                      latitude=27.67, longitude=85.32, is_approved=True, is_available=True)
    db.add_all([wh, other])
    db.commit()
    db.add(WarehouseRequest(client_id=cli.id, warehouse_id=wh.id, requested_sqft=500, allocated_billed_sqft=500,
                            monthly_base_rent=10000, kwdc_margin_amount=0, vat_13_percent=0, total_monthly_bill=10000,
                            status=BookingStatus.ACTIVE_LEASED, sla_status="CONFIRMED"))
    phone = f"96{random.randint(10000000, 99999999)}"
    inc = User(email=f"incx{rid}@kwdc-ux-test.com", phone_number=phone, full_name="Incharge X",
               hashed_password=get_password_hash("Pass@2026"), role=UserRole.WAREHOUSE_INCHARGE, is_verified=True,
               login_pin_hash=get_password_hash("4826"))
    db.add(inc)
    db.commit()
    db.add(WarehouseInchargeAssignment(incharge_id=inc.id, warehouse_id=wh.id))
    db.commit()
    wh_id, other_id, cli_id = wh.id, other.id, cli.id
    db.close()
    inc_hdr = {"Authorization": "Bearer " + client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "4826"}).json()["access_token"]}

    body = {"warehouse_id": wh_id, "goods_description": "300 cartons noodles", "quantity": 300, "expected_date": "2026-12-10",
            "supplier_name": "CG Foods", "supplier_phone": "9800000001",
            "documents": [{"name": "Invoice", "url": paper(1)}]}
    # Not leased -> refused; first inbound without insurance -> refused.
    assert client.post("/api/inbound-assist", headers=cli_hdr, json={**body, "warehouse_id": other_id}).status_code == 400
    assert client.post("/api/inbound-assist", headers=cli_hdr, json=body).status_code == 409
    db = _db()
    db.add(StockInsurancePolicy(client_id=cli_id, warehouse_id=wh_id, commodity_type="FMCG", declared_valuation_npr=500000,
                                stock_manifest_summary="noodles", status="REQUESTED"))
    db.commit()
    db.close()
    r = client.post("/api/inbound-assist", headers=cli_hdr, json=body)
    assert r.status_code == 200, r.text
    req_id = r.json()["request"]["id"]

    site = client.get("/api/inbound-assist/site?status=OPEN", headers=inc_hdr).json()
    assert [x["id"] for x in site] == [req_id] and site[0]["documents"][0]["name"] == "Invoice"
    notes = client.get("/api/warehouses/notifications", headers=inc_hdr).json()
    rows = notes.get("notifications", notes) if isinstance(notes, dict) else notes
    assert any(n["event_type"] == "INBOUND_ASSIST" for n in rows)

    assert client.post(f"/api/inbound-assist/{req_id}/accept", headers=inc_hdr, json={}).status_code == 200
    r = client.post(f"/api/inbound-assist/{req_id}/issue-pass", headers=inc_hdr,
                    json={"vehicle_plate": "ba 3 kha 1234", "driver_name": "Hari"})
    assert r.status_code == 200, r.text
    gp_id = r.json()["gate_pass_id"]
    db = _db()
    gp = db.query(GatePass).filter(GatePass.id == gp_id).first()
    assert gp.client_id == cli_id and gp.pass_type == "INWARD" and gp.vehicle_plate == "BA 3 KHA 1234" and gp.scanned_units_count == 300
    db.close()
    mine = client.get("/api/inbound-assist/mine", headers=cli_hdr).json()
    assert mine[0]["status"] == "PASS_ISSUED" and mine[0]["pass_token"]
    # Done requests cannot be cancelled.
    assert client.post(f"/api/inbound-assist/{req_id}/cancel", headers=cli_hdr).status_code == 400
