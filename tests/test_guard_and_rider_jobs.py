"""
Security guards in the Ops app (PIN sign-in, gate list, scan, let in / out, sticker check, SOS, managers)
and the independent rider's job feed (vehicle sizes, explanation when empty, skipped jobs back).
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from tests.test_app_screens import _db, _setup
from tests.test_profile_photo_and_pin import PHOTO, admin_headers, register

client = TestClient(app)


def test_guard_gate_scan_decide_sos_and_management():
    from backend.models import GatePass, GuardGateLog, IncidentReport, ClientNotification as Notification
    ids, cli_hdr, oth_hdr, inc_hdr, drv_hdr = _setup()
    rid = ids["rid"]
    phone = f"95{random.randint(10000000, 99999999)}"

    # The in-charge adds an in-house guard at their warehouse (weak PIN and other sites refused)
    body = {"full_name": "Ram Guard", "phone_number": phone, "warehouse_id": ids["wh"], "pin": "1234"}
    assert client.post("/api/guard/manage", headers=inc_hdr, json={**body, "pin": "7391"}).status_code == 403     # only agencies and the admin add guards
    assert client.post("/api/guard/manage", headers=admin_headers(), json=body).status_code == 400
    assert client.post("/api/guard/manage", headers=admin_headers(), json={**body, "pin": "7391", "warehouse_id": 999999}).status_code in (403, 404)
    r = client.post("/api/guard/manage", headers=admin_headers(), json={**body, "pin": "7391"})
    assert r.status_code == 200, r.text
    gid = r.json()["guard"]["id"]
    assert client.post("/api/guard/manage", headers=admin_headers(), json={**body, "pin": "7391"}).status_code == 400   # same phone again
    lst = client.get("/api/guard/manage", headers=inc_hdr).json()["guards"]
    assert any(g["id"] == gid and g["has_pin"] for g in lst)
    # Clients cannot manage guards
    assert client.get("/api/guard/manage", headers=cli_hdr).status_code == 403

    # Guard signs in (wrong PIN refused), user tokens do not work on guard screens and vice versa
    assert client.post("/api/guard/login", json={"phone_number": phone, "pin": "0000"}).status_code == 401
    lg = client.post("/api/guard/login", json={"phone_number": "+977-" + phone, "pin": "7391"})
    assert lg.status_code == 200, lg.text
    g_hdr = {"Authorization": f"Bearer {lg.json()['access_token']}"}
    assert lg.json()["guard"]["warehouse"]["id"] == ids["wh"] and lg.json()["guard"]["incharges"]
    assert client.get("/api/guard/gate", headers=cli_hdr).status_code == 401
    assert client.get("/api/incharge/gate-passes", headers=g_hdr).status_code == 401
    assert client.get("/api/fleet/client-orders", headers=drv_hdr).status_code == 401   # no fake client account from a driver token
    from backend.models import User as _U
    _d = _db()
    assert _d.query(_U).filter(_U.email.like("user_guard_%")).count() == 0 and _d.query(_U).filter(_U.email.like("user_driver_%")).count() == 0
    _d.close()

    # Gate list shows the truck coming in
    gate = client.get("/api/guard/gate", headers=g_hdr).json()
    assert any(p["id"] == ids["gp"] for p in gate["coming_in"])

    # Scan: pass QR, plate, sticker, unknown truck
    s = client.get("/api/guard/scan", headers=g_hdr, params={"code": f"GP-2083-{ids['gp']:04d}"}).json()
    assert s["kind"] == "GATE_PASS" and s["direction"] == "IN" and s["action"]["kind"] == "approve_pass"
    s = client.get("/api/guard/scan", headers=g_hdr, params={"code": ids["plate"].lower()}).json()
    assert s["kind"] == "GATE_PASS" and s["matched_by"] == "plate"
    st = client.get("/api/guard/scan", headers=g_hdr, params={"code": ids["qr"]}).json()
    assert st["kind"] == "STOCK_UNIT" and st["item_name"] == "Noodles" and st["warning"]   # no going-out pass
    tr = client.get("/api/guard/scan", headers=g_hdr, params={"code": "BA 9 KHA 9999"}).json()
    assert tr["kind"] == "TRUCK" and tr["action"] is None
    assert client.post("/api/guard/sticker-check", headers=g_hdr, json={"code": ids["qr"]}).status_code == 200

    # Refuse needs a reason; allow lets the truck in and tells the in-charge
    assert client.post(f"/api/guard/passes/{ids['gp']}/decide", headers=g_hdr, json={"decision": "REFUSE"}).status_code == 400
    ok = client.post(f"/api/guard/passes/{ids['gp']}/decide", headers=g_hdr, json={"decision": "ALLOW"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["action"] == "LET_IN"
    assert client.post(f"/api/guard/passes/{ids['gp']}/decide", headers=g_hdr, json={"decision": "ALLOW"}).status_code == 400
    db = _db()
    gp = db.query(GatePass).filter(GatePass.id == ids["gp"]).first()
    # Letting the truck in does not check the goods in: the pass waits for the in-charge to count them
    assert gp.status == "PENDING" and gp.arrived_at is not None and "Ram Guard" in (gp.remarks or "")
    assert db.query(Notification).filter(Notification.event_type == "GUARD_GATE").count() >= 1
    # A pass at another warehouse cannot be touched
    other = GatePass(warehouse_id=ids["wh"] + 100000, client_id=gp.client_id, pass_type="OUTWARD", vehicle_plate="X", driver_name="Y", status="PENDING")
    db.add(other)
    db.commit()
    other_id = other.id
    db.close()
    assert client.post(f"/api/guard/passes/{other_id}/decide", headers=g_hdr, json={"decision": "ALLOW"}).status_code == 404

    # SOS
    sos = client.post("/api/guard/sos", headers=g_hdr, json={"kind": "THEFT", "note": "Shutter broken"})
    assert sos.status_code == 200, sos.text
    db = _db()
    rep = db.query(IncidentReport).filter(IncidentReport.id == sos.json()["incident_id"]).first()
    assert rep.guard_id == gid and rep.incident_category == "SOS_THEFT"
    actions = [r.action for r in db.query(GuardGateLog).filter(GuardGateLog.guard_id == gid).all()]
    assert {"LET_IN", "STICKER_OK", "SOS"} <= set(actions)
    db.close()
    me = client.get("/api/guard/me", headers=g_hdr).json()
    assert me["today"]["let_in"] == 1 and me["today"]["stickers"] == 1
    assert len(client.get("/api/guard/log", headers=g_hdr).json()["items"]) >= 3

    # New PIN, then switched off -> cannot sign in
    assert client.post(f"/api/guard/manage/{gid}/pin", headers=inc_hdr, json={"pin": "5829"}).status_code == 200
    assert client.post("/api/guard/login", json={"phone_number": phone, "pin": "5829"}).status_code == 200
    assert client.post(f"/api/guard/manage/{gid}/active", headers=inc_hdr, json={"is_active": False}).status_code == 200
    assert client.post("/api/guard/login", json={"phone_number": phone, "pin": "5829"}).status_code == 403
    assert client.get("/api/guard/gate", headers=g_hdr).status_code == 403
    # Admin sees every guard
    assert any(g["id"] == gid for g in client.get("/api/guard/manage", headers=admin_headers()).json()["guards"])


def _rider(vehicle):
    rid = random.randint(10000, 99999)
    phone = f"97{random.randint(10000000, 99999999)}"
    r = client.post("/api/fleet/independent/signup", json={
        "full_name": f"Rider {rid}", "phone_number": phone, "email": f"rider{rid}@kwdc-guard-test.com", "pin": "4826",
        "license_number": f"LIC-{rid}", "citizenship_no": f"CIT-{rid}", "license_photo_front_url": PHOTO,
        "id_doc_front_url": PHOTO, "vehicle_category": vehicle, "vehicle_license_plate": f"BA 2 PA {rid}",
        "vehicle_model_name": "Honda", "bluebook_number": f"BB-{rid}", "bluebook_photo_url": PHOTO})
    assert r.status_code == 200, r.text
    v = client.post("/api/fleet/independent/verify", json={"phone_number": phone, "otp_code": "123456", "pin": "4826"})
    assert v.status_code == 200, v.text
    return phone, {"Authorization": f"Bearer {v.json()['access_token']}"}


def _order(hdr, vehicle, weight=None):
    o = client.post("/api/fleet/client-orders", headers=hdr, json={
        "cargo_description": "Parcel", "cargo_weight_kg": weight, "required_vehicle_category": vehicle,
        "pickup_address": "Balaju", "pickup_contact_name": "A", "pickup_contact_phone": "9800000000",
        "destination_address": "Baneshwor", "consignee_name": "B", "consignee_phone": "9811111111", "estimated_distance_km": 5})
    assert o.status_code == 200, o.text
    return o.json()["order_id"]


def test_rider_job_feed_sizes_and_explanations():
    from backend.models import User
    rid = random.randint(10000, 99999)
    phone, r_hdr = _rider("THREE_WHEELER")
    _, c_hdr = register("commercial_client", f"rc{rid}")
    bike = _order(c_hdr, "TWO_WHEELER", 20)
    tempo = _order(c_hdr, "THREE_WHEELER", 300)
    truck = _order(c_hdr, "SIX_WHEELER", 5000)

    # Before approval: friendly message and the open jobs are counted
    feed = client.get("/api/fleet/driver/available-jobs", headers=r_hdr).json()
    assert feed["kyc_required"] and "checking" in feed["message"] and feed["other_open"]

    db = _db()
    uid = db.query(User).filter(User.phone_number == phone).first().id
    db.close()
    assert client.post(f"/api/admin/users/{uid}/kyc-verify", headers=admin_headers(), json={"kyc_status": "VERIFIED"}).status_code == 200

    feed = client.get("/api/fleet/driver/available-jobs", headers=r_hdr).json()
    ids = [j["id"] for j in feed["jobs"]]
    assert tempo in ids and bike in ids and truck not in ids        # own type + one size smaller
    assert ids.index(tempo) < ids.index(bike)                         # own type first
    assert any(x["vehicle_category"] == "SIX_WHEELER" for x in feed["other_open"])
    # A tempo cannot take a 6-wheeler job
    assert client.post(f"/api/fleet/driver/jobs/{truck}/accept", headers=r_hdr).status_code == 400

    # Skip, then bring skipped jobs back
    assert client.post(f"/api/fleet/driver/jobs/{bike}/decline", headers=r_hdr).status_code == 200
    feed = client.get("/api/fleet/driver/available-jobs", headers=r_hdr).json()
    assert bike not in [j["id"] for j in feed["jobs"]] and feed["skipped_count"] >= 1
    assert client.post("/api/fleet/driver/jobs/unskip-all", headers=r_hdr).status_code == 200
    feed = client.get("/api/fleet/driver/available-jobs", headers=r_hdr).json()
    assert bike in [j["id"] for j in feed["jobs"]]
    ok = client.post(f"/api/fleet/driver/jobs/{tempo}/accept", headers=r_hdr)
    assert ok.status_code == 200, ok.text
