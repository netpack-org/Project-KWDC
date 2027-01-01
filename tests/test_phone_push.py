"""Phone notifications while the app is closed: who gets them, sign-out, the SOS sound, and what happens to failed ones."""
import re

import pytest
from fastapi.testclient import TestClient

from backend.auth_utils import create_access_token, get_password_hash
from backend.database import SessionLocal
from backend.main import app
from backend.models import (EquipmentJob, EquipmentOperator, GatePass, GuardPersonnel, HeavyEquipment, PushLog, PushToken, User, UserRole,
                            Warehouse, WarehouseInchargeAssignment)
from backend.services import push_service
from tests.test_profile_photo_and_pin import admin_headers

c = TestClient(app)
S = {}


def tok(name):
    return f"ExponentPushToken[{name}]"


def user_headers(u):
    return {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "email": u.email, "role": u.role.value})}


def sign_in(phone, pin):
    r = c.post("/api/ops/login", json={"phone_number": phone, "pin": pin})
    assert r.status_code == 200, r.text
    c.cookies.clear()
    return {"Authorization": "Bearer " + r.json()["access_token"]}


class Answer:
    def __init__(self, data, code=200, text="x"):
        self.data, self.status_code, self.text = data, code, text

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


@pytest.fixture
def expo(monkeypatch):
    """Stands in for Expo: remembers what was sent; `bad` maps a token to an error, `down` counts failed calls."""
    import requests
    box = {"sent": [], "bad": {}, "down": 0, "receipts": {}, "calls": 0, "refused": 0, "really": {}}

    def post(url, json=None, **kw):
        box["calls"] += 1
        if box["down"]:
            box["down"] -= 1
            raise requests.ConnectionError("no line")
        if url.endswith("getReceipts"):
            return Answer({"data": {i: box["receipts"].get(i, {"status": "ok"}) for i in json["ids"]}})
        # like the real Expo: one request may only hold phones of one app
        s = SessionLocal()
        kinds = {box["really"].get(t.token, t.app) for t in s.query(PushToken).filter(PushToken.token.in_([m["to"] for m in json]))}
        s.close()
        if len(kinds) > 1:
            box["refused"] += 1
            return Answer({"errors": [{"code": "PUSH_TOO_MANY_EXPERIENCE_IDS"}]}, 400, '{"errors":[{"code":"PUSH_TOO_MANY_EXPERIENCE_IDS"}]}')
        out = []
        for m in json:
            err = box["bad"].get(m["to"])
            if err:
                out.append({"status": "error", "message": "no", "details": {"error": err}})
            else:
                box["sent"].append(m)
                out.append({"status": "ok", "id": f"t{len(box['sent'])}-{m['to']}"})
        return Answer({"data": out})
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(push_service, "_enabled", lambda: True)
    return box


def setup_module():
    S["adm"] = admin_headers()
    txt = c.post("/api/admin/test-data", headers=S["adm"]).json()["logins_text"]
    S["pin"] = re.search(r"PIN for every mobile login: (\d+)", txt).group(1)
    c.post("/api/admin/test-data/more", headers=S["adm"])
    c.cookies.clear()
    db = SessionLocal()
    wh = db.query(Warehouse).filter(Warehouse.owner_id.isnot(None)).first()
    g1, g2, g3 = db.query(GuardPersonnel).limit(3).all()
    for g in (g1, g2, g3):
        g.login_pin_hash, g.is_active = get_password_hash(S["pin"]), True
    g1.assigned_warehouse_id = g2.assigned_warehouse_id = wh.id
    g3.assigned_warehouse_id = db.query(Warehouse).filter(Warehouse.id != wh.id).first().id
    boss = User(email="ic_push@kwdc.com.np", phone_number="+977-9800011122", full_name="Push In-charge", role=UserRole.WAREHOUSE_INCHARGE,
                hashed_password=get_password_hash("Long-enough-9"), is_verified=True)
    db.add(boss)
    db.flush()
    db.query(WarehouseInchargeAssignment).filter(WarehouseInchargeAssignment.warehouse_id == wh.id).update({"is_active": False})
    db.add(WarehouseInchargeAssignment(warehouse_id=wh.id, incharge_id=boss.id, is_active=True))
    db.commit()
    S.update(wh=wh.id, g=[g1.id, g2.id, g3.id], phones=[g1.phone_number, g2.phone_number, g3.phone_number], boss=boss.id)
    S["h"] = [sign_in(p, S["pin"]) for p in S["phones"]]
    S["boss_h"] = user_headers(boss)
    for i, h in enumerate(S["h"]):
        r = c.post("/api/app/guard/push-token", headers=h, json={"token": tok(f"guard{i}"), "app": "ops"})
        assert r.status_code == 200, r.text
    assert c.post("/api/app/push-token", headers=S["boss_h"], json={"token": tok("boss"), "app": "ops"}).status_code == 200
    db.close()


def to(box):
    return {m["to"] for m in box["sent"]}


def test_sos_rings_with_the_alarm_sound_and_is_tried_twice(expo):
    expo["down"] = 1                                                    # Expo does not answer the first time
    r = c.post("/api/guard/sos", headers=S["h"][0], json={"kind": "FIRE"})
    assert r.status_code == 200, r.text
    assert {tok("boss"), tok("guard1")} <= to(expo)                     # the in-charge and the other guard here
    assert not {tok("guard0"), tok("guard2")} & to(expo)                # not the sender, not a guard somewhere else
    assert all(m["channelId"] == "sos" and m["sound"] == "sos_alarm.wav" for m in expo["sent"])
    expo["sent"].clear()                                                # the details afterwards are a normal message
    assert c.post(f"/api/guard/sos/{r.json()['incident_id']}/details", headers=S["h"][0], json={"kind": "FIRE", "note": "gate"}).status_code == 200
    assert tok("boss") in to(expo) and all(m["channelId"] == "default" for m in expo["sent"])


def test_sos_reaches_people_on_both_apps(expo):
    """31 Dec 2026, live: the owner (Client app) and the in-charge (Ops app) were in one request and nobody was told."""
    db = SessionLocal()
    owner = db.get(Warehouse, S["wh"]).owner_id
    push_service.save_token(db, tok("owner"), user_id=owner, app="client")
    r = c.post("/api/guard/sos", headers=S["h"][0], json={"kind": "THEFT"})
    assert r.status_code == 200, r.text
    assert {tok("owner"), tok("boss"), tok("guard1")} <= to(expo) and expo["refused"] == 0
    last = db.query(PushLog).order_by(PushLog.id.desc()).limit(3).all()
    assert {x.status for x in last} == {"SENT"}
    # phones saved without the app's name: sent one by one, and each result lands on the right phone
    expo["sent"].clear()
    push_service.save_token(db, tok("owner"), user_id=owner, app=None)
    push_service.save_token(db, tok("boss"), user_id=S["boss"], app=None)
    expo["really"].update({tok("owner"): "client", tok("boss"): "ops"})
    expo["bad"][tok("boss")] = "InvalidCredentials"
    push_service.queue_push(db, "SOS", "x", user_ids=[owner, S["boss"]], channel="sos")
    db.commit()
    assert expo["refused"] == 1 and to(expo) == {tok("owner")}
    got = {x.who: x.status for x in db.query(PushLog).filter(PushLog.title == "SOS").order_by(PushLog.id.desc()).limit(2)}
    assert got == {f"user {owner}": "SENT", f"user {S['boss']}": "FAILED"}
    push_service.save_token(db, tok("boss"), user_id=S["boss"], app="ops")
    push_service.forget_token(db, tok("owner"))
    db.close()


def test_guards_hear_about_trucks_and_new_duty(expo):
    db = SessionLocal()
    cl = db.query(User).filter(User.role == UserRole.COMMERCIAL_CLIENT).first()
    gp = GatePass(warehouse_id=S["wh"], client_id=cl.id, pass_type="OUTWARD", vehicle_plate="Ba 1 Pa 11", driver_name="Hari", scanned_units_count=0)
    db.add(gp)
    db.commit()
    assert to(expo) == {tok("guard0"), tok("guard1")} and "take goods out" in expo["sent"][0]["title"] and "Ba 1 Pa 11" in expo["sent"][0]["body"]
    expo["sent"].clear()
    from backend.services.stock_rules import finish_loading
    finish_loading(db, gp, None)
    db.rollback()
    assert not expo["sent"]                                             # nothing goes out for work that was not saved
    finish_loading(db, gp, None)
    db.commit()
    assert to(expo) == {tok("guard0"), tok("guard1")} and "loading finished" in expo["sent"][0]["title"]
    expo["sent"].clear()
    path = next(x for x in _paths("/api/security/guards/") if "patrol" not in x[1] and "{" in x[1])
    r = c.request(path[0], re.sub(r"\{.*?\}", str(S["g"][2]), path[1]), headers=S["adm"], json={"warehouse_id": S["wh"]})
    assert r.status_code == 200, r.text
    assert to(expo) == {tok("guard2")} and "place of duty" in expo["sent"][0]["title"]
    db.close()


def _paths(prefix):
    for p, ops in app.openapi()["paths"].items():
        if p.startswith(prefix):
            for m in ops:
                yield m.upper(), p


def test_machine_operators_hear_about_jobs(expo):
    db = SessionLocal()
    op = db.query(EquipmentOperator).filter(EquipmentOperator.assigned_equipment_id.isnot(None)).first()
    if op is None:
        op = db.query(EquipmentOperator).first()
        op.assigned_equipment_id = db.query(HeavyEquipment).filter(HeavyEquipment.owner_id == op.owner_id).first().id
    op.is_active = True
    eq = db.get(HeavyEquipment, op.assigned_equipment_id)
    eq.is_approved = eq.is_available = True
    db.commit()
    h = sign_in(op.phone_number, S["pin"])
    assert c.post("/api/app/operator/push-token", headers=h, json={"token": tok("op"), "app": "ops"}).status_code == 200
    own = db.get(User, eq.owner_id)
    oh = user_headers(own)
    assert c.post("/api/app/push-token", headers=oh, json={"token": tok("own"), "app": "client"}).status_code == 200
    cl = db.query(User).filter(User.role == UserRole.COMMERCIAL_CLIENT).first()
    r = c.post("/api/equipment/book", headers=user_headers(cl), json={"equipment_id": eq.id, "duration_type": "DAILY", "duration_units": 2, "site_address": "Kalanki"})
    assert r.status_code == 200, r.text
    assert to(expo) == {tok("op"), tok("own")}
    job = r.json()["job_id"]
    expo["sent"].clear()
    assert c.post(f"/api/equipment/jobs/{job}/assign-operator", headers=oh, json={"operator_id": op.id}).status_code == 200
    assert c.post(f"/api/equipment/jobs/{job}/status", params={"status_str": "CANCELLED"}, headers=oh).status_code == 200
    assert [m["title"] for m in expo["sent"] if m["to"] == tok("op")] == ["New machine job for you", "Machine job cancelled"]
    assert db.get(EquipmentJob, job).status == "CANCELLED"
    db.close()


def test_a_phone_stops_ringing(expo):
    db = SessionLocal()

    def ring():
        expo["sent"].clear()
        push_service.queue_push(db, "Hello", "x", site_id=S["wh"])
        db.commit()
        return to(expo)
    assert tok("guard1") in ring()
    # signed out: also without a sign-in, because it may have just ended
    assert c.post("/api/app/push-token/forget", json={"token": tok("guard1")}).status_code == 200
    assert tok("guard1") not in ring() and tok("guard0") in ring()
    # a new PIN ends the old sign-in, so a lost phone stops too
    g = db.get(GuardPersonnel, S["g"][0])
    g.login_pin_hash = get_password_hash("8264")
    g.sign_in_valid_from += 5
    db.commit()
    assert tok("guard0") not in ring()
    g.sign_in_valid_from -= 60
    db.commit()
    assert tok("guard0") in ring()
    g.is_active = False                                                  # switched off
    db.commit()
    assert tok("guard0") not in ring()
    g.is_active = True
    db.commit()
    # the next person who signs in on that phone takes it over
    assert c.post("/api/app/push-token", headers=S["boss_h"], json={"token": tok("guard0"), "app": "ops"}).status_code == 200
    assert tok("guard0") not in ring()
    row = db.query(PushToken).filter(PushToken.token == tok("guard0")).one()
    assert row.user_id == S["boss"] and row.guard_id is None
    db.close()


def test_failures_are_kept_and_shown_to_the_admin(expo):
    db = SessionLocal()

    def ring():
        push_service.queue_push(db, "Hi", "x", user_ids=[S["boss"]])
        db.commit()
    db.query(PushToken).filter(PushToken.user_id == S["boss"], PushToken.token != tok("boss")).delete()
    db.commit()
    expo["down"] = 1                                                     # a normal message is tried once, and never breaks the request
    ring()
    last = lambda: db.query(PushLog).order_by(PushLog.id.desc()).first()  # noqa: E731
    assert last().status == "FAILED" and "did not answer" in last().error
    ring()
    db.expire_all()
    assert last().status == "SENT"
    expo["receipts"][last().ticket_id] = {"status": "error", "message": "bad key", "details": {"error": "InvalidCredentials"}}
    r = c.get("/api/admin/phone-notifications", headers=S["adm"])
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["status"] == "FAILED" and "InvalidCredentials" in r.json()["rows"][0]["error"]
    assert r.json()["phones"]["ops"] >= 1
    # the test button
    t = "/api/admin/phone-notifications/test"
    expo["sent"].clear()
    assert c.post(t, headers=S["adm"], json={"phone_number": "9800011122", "sos": True}).status_code == 200
    assert to(expo) == {tok("boss")} and expo["sent"][0]["channelId"] == "sos" and "TEST" in expo["sent"][0]["title"]
    assert c.post(t, headers=S["adm"], json={"phone_number": "9811199999"}).status_code == 404
    assert c.post(t, headers=S["boss_h"], json={"phone_number": "9800011122"}).status_code == 403
    # the app was removed from the phone: forget it
    expo["bad"][tok("boss")] = "DeviceNotRegistered"
    ring()
    assert db.query(PushToken).filter(PushToken.token == tok("boss")).count() == 0
    assert c.post(t, headers=S["adm"], json={"phone_number": "9800011122"}).status_code == 409
    db.close()


def test_only_the_super_admin_sees_them():
    from backend.services.official_scope import may
    u = User(role=UserRole.SUPERADMIN, admin_scope="OPERATIONS")
    assert not may(u, "GET", "/api/admin/phone-notifications") and not may(u, "POST", "/api/admin/phone-notifications/test")
    assert may(u, "POST", "/api/app/push-token/forget")
