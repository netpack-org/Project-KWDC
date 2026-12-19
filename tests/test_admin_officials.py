"""
Admin officials (small set of 4): Super Admin + Leasing, Operations and Finance officials. Officials may look at admin
pages, but may change only what their job covers; officials are created and managed only by the Super Admin.
"""
import random

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.official_scope import may
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)
DENIED = "Not part of your role"


def _login(email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()


def _blocked(res):
    return res.status_code == 403 and DENIED in res.text


def test_official_rules_table():
    class U:  # a plain stand-in for a user row
        def __init__(self, scope):
            self.admin_scope = scope
    lea, ops, fin, sup = U("LEASING"), U("OPERATIONS"), U("FINANCE"), U(None)
    # everyone may look; the Super Admin may do anything
    assert may(lea, "GET", "/api/admin/bookings") and may(sup, "POST", "/api/admin/fare-config")
    # leasing
    assert may(lea, "POST", "/api/admin/schedule-requests/5/match-book")
    assert may(lea, "POST", "/api/admin/bookings/7/activate")
    assert not may(lea, "POST", "/api/finance/verify")
    assert not may(lea, "POST", "/api/admin/warehouses/3/approve")
    # operations (with KYC and trucks)
    assert may(ops, "POST", "/api/admin/warehouses/3/approve")
    assert may(ops, "POST", "/api/admin/users/9/kyc-verify")
    assert may(ops, "PUT", "/api/admin/incharges/4/warehouses")
    assert may(ops, "POST", "/api/admin/vehicles/2/verify")
    assert not may(ops, "POST", "/api/admin/payouts/1/disburse")
    assert not may(ops, "POST", "/api/admin/fare-config")
    # finance (with stock, insurance and lien)
    assert may(fin, "POST", "/api/finance/verify")
    assert may(fin, "POST", "/api/admin/stock-problems/3/decide")
    assert may(fin, "POST", "/api/insurance/admin/claims/2/process")
    assert not may(fin, "POST", "/api/admin/bookings/7/activate")
    # nobody but the Super Admin: officials, users on/off, margin, test data, go-live page
    for u in (lea, ops, fin):
        assert not may(u, "POST", "/api/admin/officials")
        assert not may(u, "GET", "/api/admin/officials")
        assert not may(u, "POST", "/api/admin/users/9/status")
        assert not may(u, "POST", "/api/admin/fare-config")
        assert not may(u, "DELETE", "/api/admin/test-data")
        assert not may(u, "GET", "/api/admin/go-live-readiness")
        assert may(u, "POST", "/api/auth/change-password")
        assert may(u, "POST", "/api/admin/notifications/read-all")


def test_officials_end_to_end():
    ah = admin_headers()
    rid = random.randint(10000, 99999)
    made = {}
    for scope in ("LEASING", "OPERATIONS", "FINANCE"):
        r = client.post("/api/admin/officials", headers=ah, json={
            "full_name": f"{scope.title()} Officer", "email": f"{scope.lower()}{rid}@kwdc-test.com",
            "phone_number": f"97{random.randint(10000000, 99999999)}", "scope": scope})
        assert r.status_code == 200, r.text
        assert r.json()["temporary_password"]
        made[scope] = r.json()
    assert client.post("/api/admin/officials", headers=ah, json={
        "full_name": "X", "email": f"x{rid}@kwdc-test.com", "phone_number": "9711111111", "scope": "BOSS"}).status_code == 400

    heads = {}
    for scope, o in made.items():
        h, tok = _login(o["email"], o["temporary_password"])
        assert tok["user_role"] == "superadmin" and tok["admin_scope"] == scope
        assert client.get("/api/auth/me", headers=h).json()["admin_scope"] == scope
        heads[scope] = h

    lea, ops, fin = heads["LEASING"], heads["OPERATIONS"], heads["FINANCE"]
    # they can all look at admin lists
    for h in (lea, ops, fin):
        assert client.get("/api/admin/warehouses", headers=h).status_code == 200
        assert client.get("/api/admin/incharges", headers=h).status_code == 200
        # but not the officials list, go-live page or test data, and they cannot make officials
        assert client.get("/api/admin/officials", headers=h).status_code == 403
        assert client.get("/api/admin/go-live-readiness", headers=h).status_code == 403
        assert client.post("/api/admin/officials", headers=h, json={
            "full_name": "Y", "email": f"y{rid}@kwdc-test.com", "phone_number": "9722222222", "scope": "FINANCE"}).status_code == 403

    # each job: allowed things get past the role check (404 = no such item); others are refused
    assert not _blocked(client.post("/api/admin/schedule-requests/999999/process", headers=lea, json={"action": "REJECT"}))
    assert _blocked(client.post("/api/finance/run-billing", headers=lea))
    assert _blocked(client.post("/api/admin/vehicles/999999/verify", headers=lea))

    assert not _blocked(client.post("/api/admin/vehicles/999999/verify", headers=ops))
    assert _blocked(client.post("/api/finance/run-billing", headers=ops))
    assert _blocked(client.post("/api/admin/bookings/999999/activate", headers=ops))

    assert client.post("/api/finance/run-billing", headers=fin).status_code == 200
    assert _blocked(client.post("/api/admin/incharges", headers=fin, json={
        "full_name": "Z", "email": f"z{rid}@kwdc-test.com", "phone_number": "9733333333"}))
    assert _blocked(client.post("/api/admin/schedule-requests/999999/match-book", headers=fin, json={}))

    # the Super Admin changes a job, suspends and resets
    oid = made["LEASING"]["id"]
    assert client.put(f"/api/admin/officials/{oid}", headers=ah, json={"scope": "FINANCE"}).json()["scope"] == "FINANCE"
    assert client.post("/api/finance/run-billing", headers=lea).status_code == 200
    assert client.put(f"/api/admin/officials/{oid}", headers=ah, json={"is_active": False}).status_code == 200
    assert client.get("/api/admin/warehouses", headers=lea).status_code == 401
    new_pw = client.post(f"/api/admin/officials/{made['OPERATIONS']['id']}/reset-password", headers=ah).json()["temporary_password"]
    _login(made["OPERATIONS"]["email"], new_pw)

    lst = client.get("/api/admin/officials", headers=ah).json()
    assert {o["scope"] for o in lst["officials"]} >= {"FINANCE", "OPERATIONS"}
    assert any(o["scope"] is None for o in lst["officials"])          # the Super Admin is listed too
    # the Super Admin account itself cannot be changed through the officials page
    sup_id = next(o["id"] for o in lst["officials"] if o["scope"] is None)
    assert client.put(f"/api/admin/officials/{sup_id}", headers=ah, json={"is_active": False}).status_code == 404
