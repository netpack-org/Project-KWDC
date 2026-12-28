"""
Ops app: one sign-in with mobile number + PIN. The server works out whether the person is a driver,
machine operator, warehouse in-charge or security guard; there is no role button any more.
"""
import re

from fastapi.testclient import TestClient

from backend.auth_utils import get_password_hash
from backend.database import SessionLocal
from backend.main import app
from backend.models import Driver, EquipmentOperator, GuardPersonnel, User, UserRole
from tests.test_profile_photo_and_pin import admin_headers

client = TestClient(app)


def test_one_sign_in_finds_the_role():
    adm = admin_headers()
    r = client.post("/api/admin/test-data", headers=adm)
    assert r.status_code in (200, 409), r.text
    if r.status_code == 409:
        client.request("DELETE", "/api/admin/test-data", headers=adm)
        r = client.post("/api/admin/test-data", headers=adm)
    pin = re.search(r"PIN for every mobile login: (\d+)", r.json()["logins_text"]).group(1)

    db = SessionLocal()
    drv = db.query(Driver).filter(Driver.full_name == "Ganesh Magar").first().phone_number
    op = db.query(EquipmentOperator).filter(EquipmentOperator.full_name == "Prem Gurung").first().phone_number
    gd = db.query(GuardPersonnel).filter(GuardPersonnel.guard_name == "Sarita Tamang").first().phone_number
    ic = db.query(User).filter(User.role == UserRole.WAREHOUSE_INCHARGE).first()
    if not ic:
        ic = User(full_name="Ops Login Incharge", email="ops.login.incharge@example.com", phone_number="9811100099",
                  role=UserRole.WAREHOUSE_INCHARGE, hashed_password=get_password_hash("x-Long-Pass-1"), is_active=True,
                  is_verified=True)
        db.add(ic)
    ic.login_pin_hash = get_password_hash("4826")
    db.commit()
    ic_phone = ic.phone_number
    db.close()

    for phone, p, kind in ((drv, pin, "driver"), (op, pin, "operator"), (gd, pin, "guard"), (ic_phone, "4826", "incharge")):
        d = client.post("/api/ops/login", json={"phone_number": phone, "pin": p})
        assert d.status_code == 200, (kind, d.text)
        assert d.json()["kind"] == kind and d.json()["access_token"], kind

    # Wrong PIN: one plain message, nothing about which role the number has
    bad = client.post("/api/ops/login", json={"phone_number": drv, "pin": "0000" if pin != "0000" else "1111"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Wrong mobile number or PIN."

    # An independent driver is also a fleet-partner user with the same number: still just "driver"
    db = SessionLocal()
    solo = db.query(Driver).filter(Driver.full_name == "Asha Tamang").first().phone_number
    db.close()
    s = client.post("/api/ops/login", json={"phone_number": solo, "pin": pin})
    assert s.status_code in (200, 403), s.text  # 403 = sign-up code not entered yet, which the app handles
    if s.status_code == 200:
        assert s.json()["kind"] == "driver"

    # Same number + PIN on two accounts: the app is asked to pick once, then signs in with the pick
    db = SessionLocal()
    g = db.query(GuardPersonnel).filter(GuardPersonnel.guard_name == "Padam Rai").first()
    g.phone_number = drv
    db.commit()
    db.close()
    two = client.post("/api/ops/login", json={"phone_number": drv, "pin": pin}).json()
    assert sorted(c["kind"] for c in two["choices"]) == ["driver", "guard"]
    pick = client.post("/api/ops/login", json={"phone_number": drv, "pin": pin, "kind": "guard"})
    assert pick.status_code == 200 and pick.json()["kind"] == "guard"

    # Forgot PIN works out the role too; guards / in-charges are told who resets theirs
    f = client.post("/api/ops/forgot-pin", json={"phone_number": op})
    assert f.status_code == 200 and f.json()["kind"] == "operator", f.text
    fg = client.post("/api/ops/forgot-pin", json={"phone_number": gd})
    assert fg.status_code == 400 and "supervisor" in fg.json()["detail"]
    assert client.post("/api/ops/forgot-pin", json={"phone_number": "9700099999"}).status_code == 404

    client.request("DELETE", "/api/admin/test-data", headers=adm)


def test_incharge_signs_in_when_a_client_has_the_same_number():
    """Real case: the number was already on a client account, written as +977-..., so the in-charge was never found."""
    import random
    from backend.auth_utils import get_password_hash
    from backend.database import SessionLocal
    from backend.models import User, UserRole
    n = f"98{random.randint(10000000, 99999999)}"
    db = SessionLocal()
    for i, (role, phone, pin) in enumerate([(UserRole.COMMERCIAL_CLIENT, f"+977-{n}", None), (UserRole.PROPERTY_OWNER, f"{n[:5]} {n[5:]}", None),
                                            (UserRole.WAREHOUSE_INCHARGE, n, "739152")]):
        db.add(User(full_name=f"Same {i}", email=f"same{i}{n}@kwdc-test.com", phone_number=phone, hashed_password="x", role=role, is_active=True,
                    is_verified=True, login_pin_hash=get_password_hash(pin) if pin else None))
    db.commit()
    db.close()
    for typed in (n, f"+977-{n}", f"+977 {n[:3]} {n[3:]}"):
        r = client.post("/api/ops/login", json={"phone_number": typed, "pin": "739152"})
        assert r.status_code == 200 and r.json()["kind"] == "incharge", (typed, r.text)
    assert client.post("/api/ops/login", json={"phone_number": n, "pin": "111222"}).status_code == 401
    f = client.post("/api/ops/forgot-pin", json={"phone_number": n})
    assert f.status_code == 400 and "ask the KTM-WDC admin" in f.json()["detail"]
