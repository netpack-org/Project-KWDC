"""The holes found in the check of 29 December 2026 stay closed."""
import base64
import re

from fastapi.testclient import TestClient

from backend.auth_utils import get_password_hash
from backend.database import SessionLocal
from backend.main import app
from backend.models import (AuthRateLimitEvent, ClientNotification, DispatchOrder, Driver, FreightStatus, GuardPersonnel, IncidentReport,
                            InventoryUnit, KycStatus, MediaAsset, User, UserRole, VehicleCategory, Warehouse)
from tests.test_owner_fares import _login
from tests.test_profile_photo_and_pin import admin_headers

c = TestClient(app)
RL = {"x-test-rate-limit": "on"}
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 60).decode()
S = {}


def bearer(r):
    assert r.status_code == 200, r.text
    c.cookies.clear()
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def setup_module():
    S["adm"] = admin_headers()
    txt = c.post("/api/admin/test-data", headers=S["adm"]).json()["logins_text"]
    S["pw"] = re.search(r"Password for every email login: (\S+)", txt).group(1)
    S["pin"] = re.search(r"PIN for every mobile login: (\d+)", txt).group(1)
    assert c.post("/api/admin/test-data/more", headers=S["adm"]).status_code == 200
    c.cookies.clear()
    db = SessionLocal()
    db.query(User).filter(User.email.like("ktmtest.%")).update({"is_verified": True, "kyc_status": KycStatus.VERIFIED}, synchronize_session=False)
    db.query(Driver).update({"kyc_status": KycStatus.VERIFIED}, synchronize_session=False)
    db.commit()
    db.close()


def test_pins_are_hashed_and_old_sign_ins_end():
    db = SessionLocal()
    d = db.query(Driver).first()
    assert d.login_pin.startswith("$2")
    h = bearer(c.post("/api/ops/login", json={"phone_number": d.phone_number, "pin": S["pin"]}))
    assert c.get("/api/fleet/driver/earnings", headers=h).status_code == 200
    d.login_pin = "7391"
    d.sign_in_valid_from += 2
    db.commit()
    assert c.get("/api/fleet/driver/earnings", headers=h).status_code == 401
    # a PIN still stored readable works, is hashed then, and 1234 never works
    db.query(Driver).filter(Driver.id == d.id).update({"login_pin": S["pin"]})
    db.commit()
    bearer(c.post("/api/fleet/driver/login", json={"phone_number": d.phone_number, "pin": S["pin"]}))
    db.expire_all()
    assert d.login_pin.startswith("$2")
    db.query(Driver).filter(Driver.id == d.id).update({"login_pin": "1234"})
    db.commit()
    assert c.post("/api/fleet/driver/login", json={"phone_number": d.phone_number, "pin": "1234"}).status_code == 403
    d.login_pin = S["pin"]
    db.commit()
    h = _login("ktmtest.sita.shrestha@example.com", S["pw"])
    c.cookies.clear()
    r = c.post("/api/auth/change-password", headers=h, json={"current_password": S["pw"], "new_password": "Another@9876"})
    new = bearer(r)
    u = db.query(User).filter(User.email == "ktmtest.sita.shrestha@example.com").first()
    u.sign_in_valid_from += 0
    assert c.get("/api/auth/me", headers=new).status_code == 200
    db.query(User).filter(User.id == u.id).update({"sign_in_valid_from": u.sign_in_valid_from + 60})
    db.commit()
    assert c.get("/api/auth/me", headers=new).status_code == 401
    db.query(User).filter(User.id == u.id).update({"sign_in_valid_from": None, "hashed_password": get_password_hash(S["pw"])})
    db.commit()


def test_private_files():
    db = SessionLocal()
    r = c.post("/api/uploads/image", files={"file": ("x.html", b"<script>1</script>", "text/html")}, data={"category": "KYC"})
    assert r.status_code == 401
    body = {"filename": "a.png", "content_type": "image/png", "category": "KYC", "data_base64": PNG}
    r = c.post("/api/uploads/image-base64", json=body)                    # sign-up papers of a new driver
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert "?k=" in url and c.get(url).status_code == 200
    bare = url.split("?")[0]
    assert c.get(bare).status_code == 403
    assert c.get(bare + "?k=99999." + "0" * 32).status_code == 403
    h = _login("ktmtest.sita.shrestha@example.com", S["pw"])
    c.cookies.clear()
    r = c.post("/api/uploads/image-base64", json={**body, "filename": "a.html", "content_type": "text/html"}, headers=h)
    assert r.status_code == 400
    # naming somebody else's file is refused, also when it is hidden; a link the server gave is fine and stored without the key
    for bad in (bare, "\\/api\\/uploads\\/media\\/" + bare.rsplit("/", 1)[1], "/api/uploads/media/999999"):
        assert c.put("/api/auth/profile", headers=h, json={"profile_photo_url": bad}).status_code in (400, 404, 405), bad
    from backend.services.private_files import BadFileLink, clean_value
    for bad in (bare, bare.replace("/", "\\/"), [bare], {"a": [bare + "?k=1.2"]}):
        try:
            clean_value(bad)
            raise AssertionError(bad)
        except BadFileLink:
            pass
    assert clean_value({"u": url})["u"] == bare
    assert clean_value({"n": "<img onerror=1>", "p": "5 < 6"}) == {"n": "‹img onerror=1>", "p": "5 < 6"}
    assert clean_value({"password": "a<b"}) == {"password": "a<b"}
    # a warehouse photo stays public
    r = c.post("/api/uploads/image-base64", json={**body, "category": "WAREHOUSE_PHOTO"}, headers=h).json()["url"]
    assert "?" not in r and c.get(r).status_code == 200
    # an old upload that is a web page is only ever downloaded
    a = MediaAsset(filename="old.html", content_type="text/html", category="WAREHOUSE_PHOTO", data_base64=base64.b64encode(b"<script>").decode())
    db.add(a)
    db.commit()
    r = c.get(f"/api/uploads/media/{a.id}")
    assert r.headers["content-disposition"].startswith("attachment") and "html" not in r.headers["content-type"]


def test_only_the_driver_of_a_trip_may_touch_it():
    db = SessionLocal()
    ds = [x for x in db.query(Driver).filter(Driver.assigned_vehicle_id.isnot(None)).all() if x.is_active]
    a = ds[0]
    b = next(x for x in ds if x.fleet_partner_id != a.fleet_partner_id)
    o = db.query(DispatchOrder).first()
    if not o:
        o = DispatchOrder(client_id=db.query(User).filter(User.email == "ktmtest.sita.shrestha@example.com").first().id)
        for col in DispatchOrder.__table__.columns:
            if not col.nullable and col.default is None and not col.primary_key and getattr(o, col.key, None) is None:
                t = col.type.python_type
                setattr(o, col.key, 1 if t is int else 1.0 if t is float else VehicleCategory.MINI_TRUCK if "vehicle" in col.key else "x")
        db.add(o)
    o.driver_id, o.vehicle_id, o.fleet_partner_id, o.status, o.delivery_otp = a.id, a.assigned_vehicle_id, a.fleet_partner_id, FreightStatus.IN_TRANSIT, "8642"
    db.commit()
    hb = bearer(c.post("/api/fleet/driver/login", json={"phone_number": b.phone_number, "pin": S["pin"]}))
    for path, body in (("start", {}), ("location", {"lat": 1, "lng": 1}), ("complete", {"delivery_otp": "8642"})):
        assert c.post(f"/api/fleet/driver/trips/{o.id}/{path}", json=body, headers=hb).status_code == 404, path
    ha = bearer(c.post("/api/fleet/driver/login", json={"phone_number": a.phone_number, "pin": S["pin"]}))
    assert c.post(f"/api/fleet/driver/trips/{o.id}/complete", json={"delivery_otp": "1111"}, headers=ha).status_code == 400
    r = c.post(f"/api/fleet/driver/trips/{o.id}/complete", json={"delivery_otp": "8642"}, headers=ha)
    assert r.status_code == 200, r.text


def test_reset_codes_are_for_the_super_admin():
    db = SessionLocal()
    db.add(User(email="off.audit@example.com", phone_number="9811111199", full_name="Off", hashed_password=get_password_hash("Practice@123"),
                role=UserRole.SUPERADMIN, admin_scope="FINANCE", is_active=True, is_verified=True, kyc_status=KycStatus.VERIFIED))
    db.commit()
    hf = _login("off.audit@example.com", "Practice@123")
    assert c.get("/api/admin/sms-outbox", headers=hf).status_code == 403
    assert c.get("/api/admin/sms-outbox", headers=S["adm"]).status_code == 200


def test_qr_page_and_headers():
    db = SessionLocal()
    c.cookies.clear()
    u = db.query(InventoryUnit).first()
    assert u
    if u:
        assert c.get("/api/warehouses/qr/inspect", params={"code": u.serial_or_container_no}).status_code == 401
        r = c.get("/api/warehouses/qr/inspect", params={"code": u.qr_code_hash})
        assert r.status_code == 200 and r.json()["client_name"] == "KTM-WDC client", r.text
    r = c.get("/")
    assert r.headers["x-content-type-options"] == "nosniff" and "frame-ancestors" in r.headers["content-security-policy"]


def test_sos_always_reaches_somebody():
    db = SessionLocal()
    g = db.query(GuardPersonnel).first()
    g.login_pin_hash = get_password_hash(S["pin"])
    g.assigned_warehouse_id = g.assigned_warehouse_id or db.query(Warehouse).first().id
    db.commit()
    h = bearer(c.post("/api/ops/login", json={"phone_number": g.phone_number, "pin": S["pin"]}))
    r = c.post("/api/guard/sos", headers=h, json={"kind": "OTHER"})                 # no position given
    assert r.status_code == 200, r.text
    assert db.query(IncidentReport).filter(IncidentReport.id == r.json()["incident_id"]).count() == 1
    owner = db.get(Warehouse, g.assigned_warehouse_id).owner_id
    assert db.query(ClientNotification).filter(ClientNotification.user_id == owner, ClientNotification.event_type == "SOS").count()
    o = db.get(User, owner)
    from backend.auth_utils import create_access_token
    ho = {"Authorization": "Bearer " + create_access_token({"sub": str(o.id), "email": o.email, "role": o.role.value})}
    r2 = c.get("/api/warehouses/owner-facility-health", headers=ho)          # the owner's page shows it
    assert r2.status_code == 200 and r2.json()["incidents"][0]["category"] == "SOS_OTHER", r2.text
    # a guard without a warehouse is not left alone
    site, g.assigned_warehouse_id = g.assigned_warehouse_id, None
    db.commit()
    boss = db.query(User).filter(User.role == UserRole.SUPERADMIN, User.admin_scope.is_(None)).first().id
    q = db.query(ClientNotification).filter(ClientNotification.user_id == boss, ClientNotification.event_type == "SOS")
    n = q.count()
    r = c.post("/api/guard/sos", headers=h, json={"kind": "OTHER", "lat": 27.7, "lng": 85.3})
    assert r.status_code == 200 and r.json()["incident_id"] is None and q.count() == n + 1, r.text
    g.assigned_warehouse_id = site
    db.commit()


def test_wrong_tries_are_limited():
    db = SessionLocal()
    d = db.query(Driver).first()
    wrong = {"phone_number": d.phone_number, "pin": "0007"}
    for path, body in (("/api/ops/login", wrong), ("/api/guard/login", wrong),
                       ("/api/ops/reset-pin", {"phone_number": d.phone_number, "otp_code": "000000", "new_pin": "7391", "confirm_pin": "7391"})):
        db.query(AuthRateLimitEvent).delete()
        db.commit()
        assert 429 in [c.post(path, json=body, headers=RL).status_code for _ in range(12)], path
    # the same account from many phones
    db.query(AuthRateLimitEvent).delete()
    db.commit()
    codes = [c.post("/api/ops/login", json=wrong, headers={**RL, "x-forwarded-for": f"10.0.0.{i}"}).status_code for i in range(12)]
    assert codes[-1] == 429 and codes[0] != 429, codes
    db.query(AuthRateLimitEvent).delete()
    db.commit()


def test_security_page_and_privacy_page():
    c.cookies.clear()
    r = c.get("/api/admin/security-overview", headers=S["adm"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert any(w["guards"] for w in d["warehouses"]) and d["sos"]
    assert "pin" not in {k for w in d["warehouses"] for g in w["guards"] for k in g}
    hc = _login("ktmtest.sita.shrestha@example.com", S["pw"])
    assert c.get("/api/admin/security-overview", headers=hc).status_code == 403
    c.cookies.clear()
    assert "Delete your account" in c.get("/privacy").text


def test_backup_can_be_put_back(tmp_path):
    from sqlalchemy import create_engine, func, select
    from backend.database import Base
    from backend.services import backup
    db = SessionLocal()
    packed, counts = backup.dump(db)
    assert counts["users"] > 5 and b"data_base64" not in packed
    other = create_engine(f"sqlite:///{tmp_path / 'back.db'}")
    assert backup.restore(packed, other) == counts
    with other.connect() as con:
        for t in Base.metadata.sorted_tables:
            cols = [x for x in t.columns if (t.name, x.name) not in backup.SKIP_COLUMNS]
            key = list(t.primary_key.columns)
            assert con.execute(select(*cols).order_by(*key)).all() == db.execute(select(*cols).order_by(*key)).all(), t.name
        assert con.execute(select(func.count()).select_from(Base.metadata.tables["users"])).scalar() == counts["users"]
    try:
        backup.restore(packed, other)
        raise AssertionError("a filled database was accepted")
    except SystemExit:
        pass
    assert c.post("/api/admin/backups", headers=S["adm"]).status_code == 400       # no file storage on the practice server
    assert c.get("/api/admin/backups", headers=S["adm"]).json()["ready"] is False


def test_old_papers_move_to_the_private_folder(monkeypatch):
    from backend.config import settings
    from backend.services import backup, cloud_storage as cs
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://x.supabase.co")
    db = SessionLocal()
    a = MediaAsset(filename="id.jpg", content_type="image/jpeg", category="KYC", storage_provider="SUPABASE_STORAGE", storage_path="kyc/1_id.jpg")
    w = MediaAsset(filename="w.jpg", content_type="image/jpeg", category="WAREHOUSE_PHOTO", storage_provider="SUPABASE_STORAGE", storage_path="w/1.jpg")
    a.cloud_url, w.cloud_url = cs.build_public_object_url(a.storage_path), cs.build_public_object_url(w.storage_path)
    u = db.query(User).filter(User.email == "ktmtest.sita.shrestha@example.com").first()
    u.citizenship_front_url = a.cloud_url if hasattr(u, "citizenship_front_url") else None
    u.profile_photo_url = a.cloud_url
    db.add_all([a, w])
    db.commit()
    store, gone = {}, []

    class R:
        status_code = 200

        def __init__(self, content):
            self.content = content
    monkeypatch.setattr(backup.requests, "get", lambda url, **k: R(b"JPG" if "public" in url else store.get(url, b"")))
    monkeypatch.setattr(cs, "put_private", lambda path, raw, ct: store.update({f"signed:{path}": raw}))
    monkeypatch.setattr(cs, "private_open_url", lambda path, *k, **kw: f"signed:{path}")
    monkeypatch.setattr(cs, "delete_object", lambda b, p: gone.append((b, p)))
    assert backup.lock_old_files(db) == {"moved": 1, "failed": 0}
    db.expire_all()
    assert a.storage_provider == "SUPABASE_PRIVATE" and a.cloud_url is None and w.cloud_url
    assert u.profile_photo_url == f"/api/uploads/media/{a.id}"
    assert gone == [(settings.SUPABASE_STORAGE_BUCKET, "kyc/1_id.jpg")]
