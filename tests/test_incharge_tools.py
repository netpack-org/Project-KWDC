"""
Warehouse in-charge tools (Ops app round 3): offline sync, arrival problems, arrivals list with truck distance,
call numbers, bay stock count, pick list, bay map, temperature, SOS, visitors, checklist, shifts + handover,
repairs to the owner, and the owner's site-activity view.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)
PHOTO = "https://example.com/p.jpg"


def _db():
    from backend.database import SessionLocal
    return SessionLocal()


def register(role, tag):
    email = f"{tag}@kwdc-r3-test.com"
    body = {"role": role, "full_name": f"Name {tag}", "email": email,
            "phone_number": f"98{random.randint(10000000, 99999999)}", "operating_location": "Kathmandu",
            "company_name": f"Company {tag}", "password": "Pass@2026", "confirm_password": "Pass@2026"}
    assert client.post("/api/auth/register", json=body).status_code == 200
    v = client.post("/api/auth/verify-otp", json={"email": email, "otp_code": "123456"})
    assert v.status_code == 200, v.text
    return email, {"Authorization": f"Bearer {v.json()['access_token']}"}


def make_incharge(db, rid, tag):
    from backend.models import User, UserRole
    from backend.auth_utils import get_password_hash
    phone = f"96{random.randint(10000000, 99999999)}"
    u = User(email=f"inc{tag}{rid}@kwdc-r3-test.com", phone_number=phone, full_name=f"Incharge {tag}{rid}",
             hashed_password=get_password_hash("Pass@2026"), role=UserRole.WAREHOUSE_INCHARGE, is_verified=True,
             login_pin_hash=get_password_hash("4826"))
    db.add(u)
    db.commit()
    return u.id, phone


def pin_login(phone):
    r = client.post("/api/incharge/pin-login", json={"phone_number": phone, "pin": "4826"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def setup_site():
    """Owner + cold-storage warehouse + 2 in-charges (one assigned) + client stock with 3 stickers in BAY-A."""
    from backend.models import (User, Warehouse, SpaceType, WarehouseInchargeAssignment, StockItem, InventoryUnit,
                                GatePass, GatePassStockLink)
    rid = random.randint(10000, 99999)
    owner_email, owner_hdr = register("property_owner", f"own{rid}")
    cli_email, cli_hdr = register("commercial_client", f"cli{rid}")
    db = _db()
    owner = db.query(User).filter(User.email == owner_email).first()
    cli = db.query(User).filter(User.email == cli_email).first()
    wh = Warehouse(owner_id=owner.id, title=f"R3 Cold Hub {rid}", space_type=SpaceType.RACKED_WAREHOUSE, total_sqft=5000,
                   available_sqft=5000, monthly_rate_per_sqft=20, municipality="Kathmandu", neighborhood_landmark="Balaju",
                   latitude=27.7300, longitude=85.3000, has_cold_storage=True)
    other = Warehouse(owner_id=owner.id, title=f"R3 Other {rid}", space_type=list(SpaceType)[0], total_sqft=100,
                      available_sqft=100, monthly_rate_per_sqft=20, municipality="Lalitpur", neighborhood_landmark="Patan",
                      latitude=27.67, longitude=85.32)
    db.add_all([wh, other])
    db.commit()
    inc1, phone1 = make_incharge(db, rid, "a")
    inc2, phone2 = make_incharge(db, rid, "b")
    db.add_all([WarehouseInchargeAssignment(incharge_id=inc1, warehouse_id=wh.id),
                WarehouseInchargeAssignment(incharge_id=inc2, warehouse_id=wh.id)])
    st = StockItem(client_id=cli.id, warehouse_id=wh.id, sku_code=f"R3-SKU-{rid}", item_name="Frozen peas",
                   total_quantity=3, bay_rack_location="BAY-A", bay_code="BAY-A", verification_status="VERIFIED_IN_STORAGE")
    db.add(st)
    db.commit()
    for i in range(3):
        db.add(InventoryUnit(stock_item_id=st.id, serial_or_container_no=f"R3-{rid}-{i}", qr_code_hash=f"R3HASH{rid}{i}",
                             status="IN_STORAGE", bay_rack_location="BAY-A"))
    # A 4th sticker from another bay (will show as "extra" when scanned in BAY-A)
    db.add(InventoryUnit(stock_item_id=st.id, serial_or_container_no=f"R3-{rid}-X", qr_code_hash=f"R3HASH{rid}X",
                         status="IN_STORAGE", bay_rack_location="BAY-B"))
    gp_in = GatePass(warehouse_id=wh.id, client_id=cli.id, pass_type="INWARD", vehicle_plate="BA 2 KHA 1111",
                     driver_name="Ram", driver_phone="9841000001", scanned_units_count=10, status="PENDING")
    gp_out = GatePass(warehouse_id=wh.id, client_id=cli.id, pass_type="OUTWARD", vehicle_plate="BA 3 KHA 2222",
                      driver_name="Shyam", scanned_units_count=2, status="PENDING")
    gp_other = GatePass(warehouse_id=other.id, client_id=cli.id, pass_type="INWARD", vehicle_plate="LU 1 PA 3",
                        driver_name="Hari", scanned_units_count=1, status="PENDING")
    db.add_all([gp_in, gp_out, gp_other])
    db.commit()
    db.add(GatePassStockLink(gate_pass_id=gp_out.id, stock_item_id=st.id, direction="OUTWARD", linked_quantity=2, lock_active=True))
    db.commit()
    ctx = dict(rid=rid, wh=wh.id, other=other.id, cli_id=cli.id, owner_hdr=owner_hdr, cli_hdr=cli_hdr,
               inc1=inc1, inc2=inc2, h1=pin_login(phone1), h2=pin_login(phone2),
               gp_in=gp_in.id, gp_out=gp_out.id, gp_other=gp_other.id)
    db.close()
    return ctx


def test_gate_tools_offline_discrepancy_arrivals_picklist():
    c = setup_site()
    h1 = c["h1"]

    # 4. gate-pass list only shows own warehouse, with phone numbers
    lst = client.get("/api/incharge/gate-passes", headers=h1).json()
    ids = {g["id"] for g in lst}
    assert c["gp_in"] in ids and c["gp_other"] not in ids
    gin = next(g for g in lst if g["id"] == c["gp_in"])
    assert gin["driver_phone"] == "9841000001" and gin["client_phone"]

    # 3. arrivals today
    arr = client.get("/api/incharge/arrivals-today", headers=h1).json()
    assert {a["id"] for a in arr} >= {c["gp_in"], c["gp_out"]} and c["gp_other"] not in {a["id"] for a in arr}

    # 6. pick list for the outgoing pass
    pl = client.get(f"/api/incharge/gate-passes/{c['gp_out']}/pick-list", headers=h1).json()
    assert pl["total_units"] == 2 and pl["lines"][0]["location"] == "BAY-A" and len(pl["lines"][0]["pick_units"]) == 2
    assert client.get(f"/api/incharge/gate-passes/{c['gp_other']}/pick-list", headers=h1).status_code == 403

    # 2. short + damaged on arrival -> client is told and can reply
    bad = client.post(f"/api/incharge/gate-passes/{c['gp_in']}/discrepancy", headers=h1, json={"received_qty": 10})
    assert bad.status_code == 400  # nothing wrong
    nophoto = client.post(f"/api/incharge/gate-passes/{c['gp_in']}/discrepancy", headers=h1,
                          json={"received_qty": 8, "damaged_qty": 1})
    assert nophoto.status_code == 400
    d = client.post(f"/api/incharge/gate-passes/{c['gp_in']}/discrepancy", headers=h1,
                    json={"received_qty": 8, "damaged_qty": 1, "notes": "2 cartons missing, 1 wet", "photo_urls": [PHOTO]})
    assert d.status_code == 200, d.text
    assert d.json()["discrepancy"]["kind"] == "SHORT_AND_DAMAGED"
    mine = client.get("/api/incharge/discrepancies", headers=c["cli_hdr"]).json()
    assert mine and mine[0]["expected_qty"] == 10 and mine[0]["photos"] == [PHOTO]
    notes = client.get("/api/warehouses/client/notifications", headers=c["cli_hdr"])
    if notes.status_code == 200:
        assert "arriving" in notes.text.lower()
    ack = client.post(f"/api/incharge/discrepancies/{mine[0]['id']}/acknowledge", headers=c["cli_hdr"], json={"note": "OK, will claim"})
    assert ack.status_code == 200 and ack.json()["discrepancy"]["status"] == "ACKNOWLEDGED"
    gin = next(g for g in client.get("/api/incharge/gate-passes", headers=h1).json() if g["id"] == c["gp_in"])
    assert gin["discrepancy"]["client_note"] == "OK, will claim"

    # 1. offline sync: approve twice (same ref) -> applied once; unknown pass -> failed, not crashed
    ref = f"off-{c['rid']}-1"
    acts = {"actions": [
        {"ref": ref, "type": "gate_decision", "payload": {"pass_id": c["gp_in"], "status": "COMPLETED"}, "at": "2026-12-06 10:00"},
        {"ref": f"off-{c['rid']}-2", "type": "gate_decision", "payload": {"pass_id": 99999999, "status": "COMPLETED"}},
        {"ref": f"off-{c['rid']}-3", "type": "unit_scan", "payload": {"code": f"R3HASH{c['rid']}0"}},
    ]}
    r = client.post("/api/incharge/offline-sync", headers=h1, json=acts)
    assert r.status_code == 200, r.text
    res = r.json()["results"]
    assert res[0]["ok"] and not res[1]["ok"] and res[2]["ok"]
    again = client.post("/api/incharge/offline-sync", headers=h1, json={"actions": acts["actions"][:1]}).json()
    assert again["results"][0]["duplicate"] is True
    db = _db()
    from backend.models import GatePass
    assert db.query(GatePass).get(c["gp_in"]).status == "COMPLETED"
    db.close()
    # other warehouse's pass can't be approved offline either
    r = client.post("/api/incharge/offline-sync", headers=h1, json={"actions": [
        {"ref": f"off-{c['rid']}-4", "type": "gate_decision", "payload": {"pass_id": c["gp_other"], "status": "COMPLETED"}}]})
    assert r.json()["results"][0]["ok"] is False


def test_stock_count_bay_map_temperature_checklist_visitors():
    c = setup_site()
    h1, rid, wh = c["h1"], c["rid"], c["wh"]

    # 5. count BAY-A: scan 2 of 3 + one from BAY-B + junk
    codes = [f"R3HASH{rid}0", f"https://x/scan/stock/R3HASH{rid}1", f"R3HASH{rid}X", "NOT-A-STICKER", f"R3HASH{rid}0"]
    r = client.post("/api/incharge/stock-count", headers=h1, json={"warehouse_id": wh, "bay": "bay-a", "codes": codes, "apply_moves": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["expected"] == 3 and out["found"] == 2 and len(out["missing"]) == 1 and len(out["extra"]) == 1
    assert out["unknown"] == ["NOT-A-STICKER"] and out["moved"] == 1
    assert len(client.get(f"/api/incharge/warehouses/{wh}/bay-units", headers=h1, params={"bay": "BAY-A"}).json()) == 4
    assert client.get("/api/incharge/stock-count", headers=h1, params={"warehouse_id": wh}).json()[0]["missing"] == 1
    assert client.post("/api/incharge/stock-count", headers=h1, json={"warehouse_id": c["other"], "bay": "X", "codes": []}).status_code == 403

    # 7. bay map with a capacity
    assert client.post(f"/api/incharge/warehouses/{wh}/bays", headers=h1, json={"code": "BAY-A", "capacity_units": 4}).status_code == 200
    client.post(f"/api/incharge/warehouses/{wh}/bays", headers=h1, json={"code": "BAY-C", "capacity_units": 50})
    bm = client.get(f"/api/incharge/warehouses/{wh}/bay-map", headers=h1).json()
    bays = {b["code"]: b for b in bm["bays"]}
    assert bays["BAY-A"]["status"] == "PARTLY_FULL" or bays["BAY-A"]["status"] == "ALMOST_FULL"
    assert bays["BAY-C"]["status"] == "EMPTY"
    assert client.delete(f"/api/incharge/warehouses/{wh}/bays/{bays['BAY-C']['id']}", headers=h1).status_code == 200

    # 8. temperature (cold storage default 2-8 C)
    ok = client.post("/api/incharge/temperature", headers=h1, json={"warehouse_id": wh, "temp_c": 4.5}).json()
    assert ok["out_of_range"] is False
    hot = client.post("/api/incharge/temperature", headers=h1, json={"warehouse_id": wh, "temp_c": 12, "notes": "door open"}).json()
    assert hot["out_of_range"] is True
    th = client.get("/api/incharge/temperature", headers=h1, params={"warehouse_id": wh}).json()
    assert th["min_c"] == 2.0 and len(th["readings"]) == 2

    # 11. checklist: template has the cold-room item; failures alert the owner
    tpl = client.get("/api/incharge/checklist/template", headers=h1, params={"warehouse_id": wh}).json()
    keys = [i["key"] for i in tpl["items"]]
    assert "cold" in keys and tpl["done_today"] is False
    items = [{"key": k, "ok": k != "cctv", "note": "Camera 2 dead" if k == "cctv" else None} for k in keys]
    r = client.post("/api/incharge/checklist", headers=h1, json={"warehouse_id": wh, "items": items})
    assert r.status_code == 200 and r.json()["failed"] == 1
    assert client.get("/api/incharge/checklist/template", headers=h1, params={"warehouse_id": wh}).json()["done_today"] is True

    # 10. visitors
    v = client.post("/api/incharge/visitors", headers=h1, json={"warehouse_id": wh, "name": "Surveyor Sita", "purpose": "Insurance survey", "phone": "9800000000"})
    assert v.status_code == 200, v.text
    vid = v.json()["visitor"]["id"]
    assert client.get("/api/incharge/visitors", headers=h1, params={"warehouse_id": wh}).json()[0]["inside"] is True
    assert client.post(f"/api/incharge/visitors/{vid}/out", headers=h1).status_code == 200
    assert client.post(f"/api/incharge/visitors/{vid}/out", headers=h1).status_code == 400

    # owner sees it all
    sa = client.get("/api/incharge/site-activity", headers=c["owner_hdr"]).json()
    assert sa["visitors"] and sa["checklists"][0]["failed"] == 1 and any(t["out_of_range"] for t in sa["temperatures"])
    assert client.get("/api/incharge/site-activity", headers=c["cli_hdr"]).status_code == 403


def test_sos_shift_handover_repairs():
    c = setup_site()
    h1, h2, wh = c["h1"], c["h2"], c["wh"]

    # 9. SOS
    s = client.post("/api/incharge/sos", headers=h1, json={"warehouse_id": wh, "kind": "fire", "lat": 27.73, "lng": 85.30})
    assert s.status_code == 200, s.text
    assert any(n["number"] == "101" for n in s.json()["emergency_numbers"])
    assert client.post("/api/incharge/sos", headers=h1, json={"warehouse_id": c["other"]}).status_code == 403

    # 12. shift: needs selfie; on site vs away
    assert client.post("/api/incharge/shift/check-in", headers=h1, json={"warehouse_id": wh, "lat": 27.73, "lng": 85.30}).status_code == 422
    ci = client.post("/api/incharge/shift/check-in", headers=h1, json={"warehouse_id": wh, "lat": 27.7301, "lng": 85.3001, "selfie_url": PHOTO})
    assert ci.status_code == 200 and ci.json()["away_from_site"] is False
    assert client.post("/api/incharge/shift/check-in", headers=h1, json={"warehouse_id": wh, "lat": 27.73, "lng": 85.30, "selfie_url": PHOTO}).status_code == 400
    assert client.get("/api/incharge/shift/current", headers=h1).json()["shift"]["open"] is True

    # 13. check out with a handover note -> the other in-charge sees it unread, then reads it
    co = client.post("/api/incharge/shift/check-out", headers=h1, json={"lat": 27.80, "lng": 85.40, "selfie_url": PHOTO,
                                                                         "handover_note": "Truck BA 2 KHA 1111 comes 7am", "open_items": "Bay C leak bucket"})
    assert co.status_code == 200 and co.json()["shift"]["out_on_site"] is False
    cur2 = client.get("/api/incharge/shift/current", headers=h2).json()
    assert cur2["shift"] is None and cur2["unread_handovers"][0]["notes"].startswith("Truck")
    hid = cur2["unread_handovers"][0]["id"]
    assert client.post(f"/api/incharge/handovers/{hid}/read", headers=h2).json()["handover"]["read_by"]
    assert client.get("/api/incharge/shift/current", headers=h2).json()["unread_handovers"] == []
    away = client.post("/api/incharge/shift/check-in", headers=h2, json={"warehouse_id": wh, "lat": 27.70, "lng": 85.33, "selfie_url": PHOTO})
    assert away.json()["away_from_site"] is True
    assert client.post("/api/incharge/handovers", headers=h2, json={"warehouse_id": wh, "notes": "All quiet"}).status_code == 200
    assert len(client.get("/api/incharge/handovers", headers=h1, params={"warehouse_id": wh}).json()) == 2

    # 14. repair: in-charge -> owner acknowledges/fixes -> in-charge confirms
    r = client.post("/api/incharge/repairs", headers=h1, json={"warehouse_id": wh, "title": "Roof leaking in bay B", "urgency": "urgent", "photo_url": PHOTO})
    assert r.status_code == 200, r.text
    rid_ = r.json()["repair"]["id"]
    own = client.get("/api/incharge/repairs", headers=c["owner_hdr"]).json()
    assert own[0]["id"] == rid_ and own[0]["urgency"] == "URGENT"
    assert client.put(f"/api/incharge/repairs/{rid_}", headers=h1, json={"status": "CLOSED"}).status_code == 400   # not fixed yet
    assert client.put(f"/api/incharge/repairs/{rid_}", headers=h1, json={"status": "FIXED"}).status_code == 403    # owner's step
    assert client.put(f"/api/incharge/repairs/{rid_}", headers=c["owner_hdr"], json={"status": "ACKNOWLEDGED", "note": "Plumber Monday"}).status_code == 200
    assert client.put(f"/api/incharge/repairs/{rid_}", headers=c["owner_hdr"], json={"status": "FIXED", "photo_url": PHOTO}).status_code == 200
    assert client.put(f"/api/incharge/repairs/{rid_}", headers=c["owner_hdr"], json={"status": "CLOSED"}).status_code == 403
    done = client.put(f"/api/incharge/repairs/{rid_}", headers=h1, json={"status": "CLOSED"})
    assert done.status_code == 200 and done.json()["repair"]["status"] == "CLOSED"
    assert client.get("/api/incharge/repairs", headers=c["cli_hdr"]).status_code == 403

    sa = client.get("/api/incharge/site-activity", headers=c["owner_hdr"], params={"warehouse_id": wh}).json()
    assert len(sa["shifts"]) == 2 and sa["repairs"][0]["status"] == "CLOSED"
    assert client.get("/api/incharge/site-activity", headers=c["owner_hdr"], params={"warehouse_id": 99999999}).status_code == 403
