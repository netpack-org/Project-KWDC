"""
Test people for trying the system before go-live (admin "Add test data" button).

- Clients, property owners, fleet owners (with vehicles + drivers), independent drivers, machine owners
  (with machines + operators), independent machine operators and security agencies (with guards).
- Everyone is sent to the admin KYC queue (UNDER_REVIEW) with drawn face pictures and SAMPLE papers.
- Emails end in @example.com (a domain with no mailboxes) and mobiles start with 97000: the system never
  emails or texts them. One random password / PIN per run, shown once to the admin as a text file.
- Only works while ALLOW_DEMO_SHORTCUTS is on (turn it off at go-live). "Remove test data" deletes them.

Pictures are drawn on request (/api/demo-media/...), so nothing is stored.
"""
import hashlib
import io
import random
import re
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth_utils import get_password_hash, require_roles
from backend.config import settings
from backend.database import get_db
from backend.models import (Driver, EquipmentOperator, GuardPersonnel, HeavyEquipment, KycStatus, SecurityAgency, User,
                            UserKycProfile, UserRole, Vehicle, VehicleCategory, Warehouse)

router = APIRouter(tags=["Test data (before go-live)"])

DOMAIN = "@example.com"
TAG = "ktmtest."          # every test email starts with this
PHONE_PREFIX = "97000"

# ------------------------------------------------------------------ the people (made-up names and companies)
CLIENTS = [
    ("f", "Sita Shrestha", "Himalayan Fresh Foods Pvt. Ltd."), ("m", "Rajesh Maharjan", "Bagmati Electronics Traders"),
    ("f", "Anita Gurung", "Annapurna Pharma Distributors"), ("m", "Bikash Tamang", "Everest Garments Export"),
    ("f", "Sunita Karki", "Kantipur Paper & Stationery"), ("m", "Prakash Adhikari", "Mechi Tea Company"),
    ("f", "Rina Bajracharya", "Patan Handicraft House"), ("m", "Deepak Thapa", "Rapti Agro Products"),
]
OWNERS = [("m", "Hari Prasad Koirala"), ("f", "Laxmi Devi Pandey"), ("m", "Ram Bahadur Khadka"),
          ("f", "Gita Kumari Joshi"), ("m", "Shyam Krishna Pradhan")]
FLEETS = [("m", "Suresh Bhandari", "Sagarmatha Logistics"), ("f", "Kamala Rai", "Rai Transport Service"),
          ("m", "Nabin Shrestha", "Valley Cargo Movers"), ("f", "Pooja Lama", "Lama Freight Carriers")]
FLEET_DRIVERS = ["Ganesh Magar", "Dil Bahadur Tamang", "Krishna Thapa", "Rajan Gurung", "Bishnu Poudel", "Santosh Rai",
                 "Arjun Bista", "Mohan Shahi", "Kiran Limbu", "Dinesh Chaudhary", "Ramesh Yadav", "Sanjay Sherpa"]
FLEET_TRUCKS = [("MINI_TRUCK", "Tata Ace Gold", 750), ("MEDIUM_PICKUP", "Mahindra Bolero Pickup", 1500),
                ("SIX_WHEELER", "Eicher Pro 3015", 7000)]
SOLO_DRIVERS = [("m", "Sabin Karki", "TWO_WHEELER", "Honda Dio 110", 30), ("m", "Manish Khatri", "TWO_WHEELER", "Bajaj Pulsar 150", 30),
                ("f", "Asha Tamang", "THREE_WHEELER", "Bajaj RE Cargo (EV)", 400), ("m", "Rohit Basnet", "MINI_TRUCK", "Tata Ace EV", 600),
                ("m", "Dipendra Oli", "MEDIUM_PICKUP", "Mahindra Bolero Maxx", 1300), ("f", "Nirmala Bhattarai", "MINI_TRUCK", "Maruti Super Carry", 740)]
MACHINE_OWNERS = [("m", "Binod Agrawal", "Nepal Earthmovers"), ("f", "Saraswati Dahal", "Dahal Crane Service"),
                  ("m", "Ujjwal Malla", "Malla Forklift Rentals"), ("f", "Kabita Ghimire", "Ghimire Construction Equipment")]
MACHINES = [("Forklift", "Toyota 8FD30 Forklift", 3, 1200, 8000, 160000), ("Backhoe loader", "JCB 3DX Backhoe", 8, 3500, 25000, 480000),
            ("Mobile crane", "Escorts F15 Pick-n-Carry Crane", 15, 4500, 32000, 650000),
            ("Excavator", "Hyundai R210 Excavator", 21, 5000, 38000, 750000),
            ("Reach stacker", "Kalmar DRG450 Reach Stacker", 45, 9000, 65000, 1300000),
            ("Road roller", "Case 1107 Road Roller", 10, 2500, 18000, 360000),
            ("Forklift", "Godrej GX300 Electric Forklift", 3, 1100, 7500, 150000),
            ("Scissor lift", "JLG 2646 Scissor Lift", 0.5, 900, 6000, 120000)]
OPERATORS = ["Bal Krishna Shrestha", "Tek Bahadur Thapa", "Prem Gurung", "Raju Maharjan", "Suman KC", "Hem Raj Bhatt",
             "Gopal Tharu", "Narayan Rana"]
SOLO_OPERATORS = [("m", "Bhim Prasad Sapkota", 1), ("f", "Sharmila Lama", 0), ("m", "Yam Bahadur Budha", 3)]
AGENCIES = [("m", "Purna Bahadur Gurung", "Rakshak Security Services"), ("f", "Indira Shrestha", "Suraksha Guard Nepal"),
            ("m", "Lok Bahadur Rana", "Himal Watch Security")]
GUARDS = ["Tika Ram Magar", "Khem Bahadur Thapa", "Dhan Bahadur Pun", "Sarita Tamang", "Bir Bahadur Gurung",
          "Hira Lal Chaudhary", "Padam Rai", "Kumar Sunuwar", "Jit Bahadur Ale"]
FEMALE_FIRST = {"Sarita", "Sita", "Anita", "Sunita", "Rina", "Laxmi", "Gita", "Kamala", "Pooja", "Asha", "Nirmala",
                "Saraswati", "Kabita", "Sharmila", "Indira"}
BANKS = ["Nabil Bank", "Global IME Bank", "NIC Asia Bank", "Himalayan Bank", "Nepal Investment Mega Bank"]
PLACES = ["Kathmandu", "Lalitpur", "Bhaktapur", "Kirtipur", "Madhyapur Thimi"]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _face(name: str, sex: Optional[str] = None) -> str:
    sex = sex or ("f" if name.split()[0] in FEMALE_FIRST else "m")
    return f"/api/demo-media/face/{sex}-{_slug(name)}.png"


def _doc(kind: str, name: str, number: str) -> str:
    return f"/api/demo-media/doc/{kind}/{_slug(name)}--{_slug(number)}.png"


def _thing(kind: str, label: str) -> str:
    return f"/api/demo-media/{kind}/{_slug(label)}.png"


def is_test_email(email: Optional[str]) -> bool:
    e = (email or "").lower()
    return e.startswith(TAG) and e.endswith(DOMAIN)


# ------------------------------------------------------------------ pictures
def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _rng(key: str) -> random.Random:
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:12], 16))


def _png(img) -> Response:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return Response(content=buf.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


def draw_face(key: str):
    """A friendly drawn portrait (not a real person)."""
    from PIL import Image, ImageDraw
    r = _rng(key)
    female = key.startswith("f-")
    bg = r.choice([(191, 219, 254), (254, 215, 170), (187, 247, 208), (233, 213, 255), (254, 202, 202), (204, 251, 241)])
    skin = r.choice([(224, 172, 105), (198, 134, 66), (241, 194, 125), (176, 116, 64), (232, 185, 140)])
    hair = r.choice([(20, 16, 14), (38, 28, 22), (52, 38, 30), (70, 55, 45)])
    shirt = r.choice([(30, 64, 175), (180, 83, 9), (21, 128, 61), (126, 34, 206), (190, 18, 60), (15, 118, 110), (71, 85, 105)])
    S = 256
    im = Image.new("RGB", (S, S), bg)
    d = ImageDraw.Draw(im)
    if female:  # long hair behind the head
        d.rounded_rectangle((64, 70, 192, 215), radius=50, fill=hair)
    d.ellipse((38, 180, 218, 330), fill=shirt)                     # shoulders
    d.rectangle((110, 150, 146, 192), fill=skin)                    # neck
    d.ellipse((76, 58, 180, 172), fill=skin)                        # head
    d.ellipse((68, 104, 84, 128), fill=skin)                        # ears
    d.ellipse((172, 104, 188, 128), fill=skin)
    if female:
        d.chord((72, 48, 184, 130), 180, 360, fill=hair)
        d.polygon([(76, 92), (100, 70), (128, 82)], fill=hair)
    else:
        style = r.randint(0, 2)
        d.chord((74, 50, 182, 118 if style else 108), 180, 360, fill=hair)
        if style == 2:
            d.ellipse((150, 52, 178, 80), fill=hair)
    eye_y = 112
    for x in (106, 150):
        d.ellipse((x - 6, eye_y - 6, x + 6, eye_y + 6), fill=(255, 255, 255))
        d.ellipse((x - 3, eye_y - 3, x + 3, eye_y + 3), fill=(30, 20, 15))
        d.line((x - 9, eye_y - 13, x + 8, eye_y - 15), fill=hair, width=3)
    d.line((128, 118, 124, 134), fill=tuple(max(0, c - 40) for c in skin), width=3)
    d.arc((108, 128, 148, 152), 20, 160, fill=(150, 40, 40), width=4)
    if not female and r.random() < 0.35:
        d.arc((100, 126, 156, 150), 200, 340, fill=hair, width=5)   # moustache
    if female and r.random() < 0.6:
        d.ellipse((124, 90, 132, 98), fill=(200, 30, 50))           # tika
    if shirt and r.random() < 0.5:
        d.polygon([(110, 192), (128, 222), (146, 192)], fill=(255, 255, 255))  # collar
    return im


DOC_TITLES = {
    "citizenship": "CITIZENSHIP CERTIFICATE", "licence": "DRIVING LICENCE", "bluebook": "VEHICLE BLUEBOOK",
    "pan": "PAN / VAT CERTIFICATE", "company": "COMPANY REGISTRATION", "cheque": "BANK ACCOUNT PROOF",
    "agency": "SECURITY AGENCY LICENCE", "operator": "MACHINE OPERATOR CERTIFICATE",
}


def draw_doc(kind: str, key: str):
    """A sample paper with a big SAMPLE stamp: clearly not a real document."""
    from PIL import Image, ImageDraw
    name_slug, _, num = key.partition("--")
    name = " ".join(w.capitalize() for w in name_slug.split("-"))
    r = _rng(kind + key)
    W, H = 640, 400
    tint = {"citizenship": (220, 38, 38), "licence": (29, 78, 216), "bluebook": (30, 58, 138), "pan": (21, 128, 61),
            "company": (124, 58, 237), "cheque": (15, 118, 110), "agency": (180, 83, 9), "operator": (202, 138, 4)}.get(kind, (71, 85, 105))
    im = Image.new("RGB", (W, H), (250, 250, 247))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 62), fill=tint)
    d.text((20, 16), DOC_TITLES.get(kind, "DOCUMENT"), fill="white", font=_font(26))
    d.text((W - 20, 22), "TEST DATA", fill="white", font=_font(18), anchor="ra")
    if kind in ("citizenship", "licence", "operator", "agency"):
        face = draw_face(("f-" if name.split()[0] in FEMALE_FIRST else "m-") + name_slug).resize((130, 130))
        im.paste(face, (W - 160, 90))
    rows = [("Name", name), ("Number", num.upper().replace("-", "/") or "-")]
    rows += {
        "citizenship": [("District", r.choice(PLACES)), ("Issued", f"20{r.randint(60, 79)}-0{r.randint(1, 9)}-1{r.randint(0, 9)} B.S.")],
        "licence": [("Category", r.choice(["A (Motorcycle)", "B (Car / Jeep / Van)", "C (Tempo)", "E (Heavy)"])), ("Valid to", f"20{r.randint(84, 89)}-12-30 B.S.")],
        "bluebook": [("Owner", name), ("Tax paid to", "2083-03-31 B.S.")],
        "pan": [("Ward", f"{r.choice(PLACES)}-{r.randint(1, 32)}"), ("Type", "Business")],
        "company": [("Office", "Office of Company Registrar"), ("Registered", f"20{r.randint(65, 80)} B.S.")],
        "cheque": [("Bank", r.choice(BANKS)), ("Branch", r.choice(PLACES))],
        "agency": [("Issued by", "Ministry of Home Affairs (sample)"), ("Guards allowed", str(r.choice([50, 100, 200])))],
        "operator": [("Machine", r.choice(["Forklift", "Crane", "Excavator"])), ("Training", "CTEVT (sample)")],
    }.get(kind, [])
    y = 92
    for k, v in rows:
        d.text((28, y), f"{k}:", fill=(100, 116, 139), font=_font(18))
        d.text((150, y), str(v)[:34], fill=(15, 23, 42), font=_font(20))
        y += 44
    # big diagonal SAMPLE stamp
    stamp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.text((W // 2, H // 2 + 20), "SAMPLE - NOT A REAL DOCUMENT", fill=(220, 38, 38, 110), font=_font(30), anchor="mm")
    stamp = stamp.rotate(18, resample=Image.BICUBIC)
    im.paste(stamp, (0, 0), stamp)
    return im


def draw_thing(kind: str, key: str):
    """Simple picture of a vehicle or a machine with its name."""
    from PIL import Image, ImageDraw
    r = _rng(kind + key)
    W, H = 640, 400
    im = Image.new("RGB", (W, H), (226, 232, 240))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 300, W, H), fill=(148, 163, 184))
    body = r.choice([(234, 88, 12), (37, 99, 235), (22, 163, 74), (202, 138, 4), (220, 38, 38), (100, 116, 139)])
    label = " ".join(w.capitalize() for w in key.split("-"))
    if kind == "bike":
        for x in (200, 440):
            d.ellipse((x - 55, 240, x + 55, 350), outline=(30, 41, 59), width=14)
        d.polygon([(200, 290), (300, 200), (420, 200), (440, 290)], fill=body)
        d.rectangle((300, 170, 360, 205), fill=(30, 41, 59))
    elif kind == "machine":
        d.rectangle((150, 170, 450, 290), fill=(250, 204, 21) if "forklift" not in key else body)
        d.rectangle((300, 100, 420, 175), outline=(30, 41, 59), width=8)
        d.line((450, 200, 560, 110), fill=(30, 41, 59), width=16)
        d.line((560, 110, 590, 260), fill=(30, 41, 59), width=12)
        d.rectangle((140, 285, 460, 330), fill=(30, 41, 59))
    else:  # truck
        d.rectangle((90, 150, 400, 290), fill=body)
        d.rectangle((400, 190, 540, 290), fill=tuple(max(0, c - 40) for c in body))
        d.rectangle((420, 205, 500, 245), fill=(191, 219, 254))
        for x in (170, 330, 470):
            d.ellipse((x - 38, 255, x + 38, 331), fill=(30, 41, 59))
            d.ellipse((x - 14, 279, x + 14, 307), fill=(203, 213, 225))
    d.text((W // 2, 30), label[:40], fill=(15, 23, 42), font=_font(26), anchor="ma")
    d.text((W - 16, H - 16), "TEST DATA", fill=(71, 85, 105), font=_font(16), anchor="rd")
    return im


@router.get("/api/demo-media/{kind}/{key}.png")
def demo_picture(kind: str, key: str):
    if not re.fullmatch(r"[a-z0-9-]{1,120}", key):
        raise HTTPException(status_code=404, detail="Not found.")
    if kind == "face":
        return _png(draw_face(key))
    if kind in ("truck", "bike", "machine"):
        return _png(draw_thing(kind, key))
    raise HTTPException(status_code=404, detail="Not found.")


@router.get("/api/demo-media/doc/{kind}/{key}.png")
def demo_document(kind: str, key: str):
    if kind not in DOC_TITLES or not re.fullmatch(r"[a-z0-9-]{1,160}", key):
        raise HTTPException(status_code=404, detail="Not found.")
    return _png(draw_doc(kind, key))


# ------------------------------------------------------------------ add / remove
def _require_allowed():
    if not settings.ALLOW_DEMO_SHORTCUTS:
        raise HTTPException(status_code=403, detail="Test data is switched off on this server (ALLOW_DEMO_SHORTCUTS=false).")


def _make_pin() -> str:
    while True:
        p = f"{secrets.randbelow(9000) + 1000}"
        if len(set(p)) > 2 and p not in ("1234", "4321", "0123"):
            return p


class _Builder:
    def __init__(self, db: Session, password: str, pin: str):
        self.db, self.password, self.pin = db, password, pin
        self.hash = get_password_hash(password)
        self.pin_hash = get_password_hash(pin)
        self.logins = []      # (group, name, login, how)
        self.counts = {}
        self._phones = set()
        self._n = 10000 + secrets.randbelow(80000)

    def phone(self) -> str:
        while True:
            self._n += 1
            p = f"{PHONE_PREFIX}{self._n:05d}"
            if p in self._phones:
                continue
            if (self.db.query(User).filter(User.phone_number == p).first() or self.db.query(Driver).filter(Driver.phone_number == p).first()
                    or self.db.query(EquipmentOperator).filter(EquipmentOperator.phone_number == p).first()):
                continue
            self._phones.add(p)
            return p

    def count(self, k, n=1):
        self.counts[k] = self.counts.get(k, 0) + n

    def user(self, role: UserRole, sex: str, name: str, company: Optional[str], group: str, **extra) -> User:
        email = f"{TAG}{_slug(name).replace('-', '.')}{DOMAIN}"
        if self.db.query(User).filter(User.email == email).first():
            raise HTTPException(status_code=409, detail="Test data is already added. Use “Remove test data” first, then add it again.")
        u = User(email=email, phone_number=self.phone(), full_name=name, company_name=company or name,
                 operating_location=random.choice(PLACES), hashed_password=self.hash, role=role, is_active=True,
                 is_verified=True, kyc_status=KycStatus.UNDER_REVIEW, profile_photo_url=_face(name, sex), **extra)
        self.db.add(u)
        self.db.flush()
        self.logins.append((group, name + (f" ({company})" if company and company != name else ""), email, "email + password"))
        self.count(group)
        return u

    def kyc(self, u: User, **fields) -> UserKycProfile:
        now = datetime.utcnow()
        p = UserKycProfile(user_id=u.id, role=u.role.value, kyc_status=KycStatus.UNDER_REVIEW,
                           kyc_history_json='[{"at": "%s", "event": "SUBMITTED", "note": "Test data"}]' % now.strftime("%Y-%m-%d %H:%M"),
                           **fields)
        self.db.add(p)
        return p

    def person_ids(self, u: User, num: str) -> dict:
        return dict(citizenship_number=num, citizenship_front_url=_doc("citizenship", u.full_name, num),
                    citizenship_back_url=_doc("citizenship", u.full_name, num + "-back"))

    def vehicle(self, owner: User, cat: str, model: str, kg: float) -> Vehicle:
        plate = f"BA {random.randint(1, 9)} {random.choice(['KHA', 'PA', 'CHA', 'JA'])} {random.randint(1000, 9999)}"
        while self.db.query(Vehicle).filter(Vehicle.license_plate == plate).first():
            plate = f"BA {random.randint(1, 9)} KHA {random.randint(1000, 9999)}"
        bb = f"BB-{random.randint(100000, 999999)}"
        v = Vehicle(fleet_partner_id=owner.id, category=VehicleCategory(cat), model_name=model, license_plate=plate,
                    bluebook_number=bb, bluebook_photo_url=_doc("bluebook", owner.full_name, bb), payload_capacity_kg=kg,
                    volume_capacity_cft=round(kg / 8, 1), is_verified=False, is_available=True)
        self.db.add(v)
        self.db.flush()
        self.count("vehicles")
        return v

    def driver(self, owner: User, name: str, vehicle: Optional[Vehicle], phone: Optional[str] = None, group="Fleet drivers") -> Driver:
        lic = f"{random.randint(1, 7):02d}-{random.randint(1, 99):02d}-{random.randint(100000, 999999)}"
        cit = f"{random.randint(1, 77)}-{random.randint(1, 99):02d}-{random.randint(10000, 99999)}"
        d = Driver(fleet_partner_id=owner.id, assigned_vehicle_id=vehicle.id if vehicle else None, full_name=name,
                   phone_number=phone or self.phone(), license_number=lic,
                   license_category="Category B (Van / Pickup / Light 4-Wheeler)", citizenship_no=cit,
                   license_photo_url=_doc("licence", name, lic), license_photo_front_url=_doc("licence", name, lic),
                   license_photo_back_url=_doc("licence", name, lic + "-back"), citizenship_photo_url=_doc("citizenship", name, cit),
                   id_doc_front_url=_doc("citizenship", name, cit), id_doc_back_url=_doc("citizenship", name, cit + "-back"),
                   profile_photo_url=_face(name), blood_group=random.choice(["A+", "B+", "O+", "AB+", "O-"]),
                   emergency_contact_name="Family member", emergency_contact_phone=self.phone(),
                   login_pin=self.pin, kyc_status=KycStatus.UNDER_REVIEW, is_active=True)
        self.db.add(d)
        self.db.flush()
        if group:
            self.logins.append((group, f"{name} (driver of {owner.company_name})", d.phone_number, "Ops app: mobile + PIN"))
            self.count(group)
        return d

    def machine(self, owner: User, spec) -> HeavyEquipment:
        typ, model, ton, hr, day, month = spec
        reg = f"EQ-{random.randint(1000, 9999)}"
        m = HeavyEquipment(owner_id=owner.id, equipment_type=typ, model_name=model, registration_no=reg, capacity_ton=ton,
                           hourly_rate_npr=hr, daily_rate_npr=day, monthly_rate_npr=month, operator_included=True,
                           location_city=random.choice(PLACES), photo_url=_thing("machine", model), is_approved=False,
                           is_available=True)
        self.db.add(m)
        self.db.flush()
        self.count("machines")
        return m

    def operator(self, owner: User, name: str, machine: Optional[HeavyEquipment], phone: Optional[str] = None,
                 group="Machine operators") -> EquipmentOperator:
        cert = f"OPC-{random.randint(10000, 99999)}"
        o = EquipmentOperator(owner_id=owner.id, assigned_equipment_id=machine.id if machine else None, full_name=name,
                              phone_number=phone or self.phone(), certification_no=cert, profile_photo_url=_face(name),
                              login_pin=self.pin, is_active=True)
        self.db.add(o)
        self.db.flush()
        self.logins.append((group, f"{name} (operator, {owner.company_name})", o.phone_number, "Ops app: mobile + PIN"))
        self.count(group)
        return o


def build_test_data(db: Session) -> dict:
    password = f"Test-{secrets.token_hex(3)}-2026"
    pin = _make_pin()
    b = _Builder(db, password, pin)
    rnd = random.Random()

    for sex, name, company in CLIENTS:
        u = b.user(UserRole.COMMERCIAL_CLIENT, sex, name, company, "Clients")
        reg, pan = f"{rnd.randint(100000, 299999)}/{rnd.randint(70, 81)}/0{rnd.randint(76, 82)}", f"60{rnd.randint(1000000, 9999999)}"
        u.kyc_pan_vat = pan
        b.kyc(u, company_name=company, company_reg_number=reg, company_pan_vat=pan,
              company_reg_doc_url=_doc("company", company, reg), company_pan_doc_url=_doc("pan", company, pan),
              authorized_signatory_name=name, authorized_signatory_doc_url=_doc("citizenship", name, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"))

    for sex, name in OWNERS:
        u = b.user(UserRole.PROPERTY_OWNER, sex, name, None, "Property owners")
        acct, pan = f"0{rnd.randint(10000000000, 99999999999)}", f"10{rnd.randint(1000000, 9999999)}"
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(1, 99):02d}-{rnd.randint(10000, 99999)}"),
              bank_name=rnd.choice(BANKS), bank_account_number=acct, bank_account_name=name, bank_branch=rnd.choice(PLACES),
              bank_proof_doc_url=_doc("cheque", name, acct), owner_pan_number=pan, owner_pan_doc_url=_doc("pan", name, pan))

    drivers = iter(FLEET_DRIVERS)
    for sex, name, company in FLEETS:
        u = b.user(UserRole.FLEET_PARTNER, sex, name, company, "Fleet owners", fleet_operator_type="COMMERCIAL_3PL")
        reg, pan = f"TR-{rnd.randint(1000, 9999)}", f"60{rnd.randint(1000000, 9999999)}"
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"), fleet_operator_pan_vat=pan,
              fleet_operator_reg_no=reg, fleet_operator_doc_url=_doc("company", company, reg),
              company_pan_doc_url=_doc("pan", company, pan))
        for cat, model, kg in FLEET_TRUCKS:
            v = b.vehicle(u, cat, model, kg)
            b.driver(u, next(drivers), v)

    for sex, name, cat, model, kg in SOLO_DRIVERS:
        u = b.user(UserRole.FLEET_PARTNER, sex, name, name, "Independent drivers", fleet_operator_type="INDEPENDENT_OWNER")
        b.logins[-1] = ("Independent drivers", name, u.phone_number, "Ops app: mobile + PIN (website: email + password)")
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"))
        v = b.vehicle(u, cat, model, kg)
        b.driver(u, name, v, phone=u.phone_number, group=None)

    machines = iter(MACHINES)
    ops = iter(OPERATORS)
    for sex, name, company in MACHINE_OWNERS:
        u = b.user(UserRole.EQUIPMENT_OWNER, sex, name, company, "Machine owners", equipment_operator_type="COMMERCIAL_FLEET")
        reg, pan = f"{rnd.randint(100000, 299999)}/{rnd.randint(70, 81)}", f"60{rnd.randint(1000000, 9999999)}"
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"), company_name=company,
              company_reg_number=reg, company_pan_vat=pan, company_reg_doc_url=_doc("company", company, reg),
              company_pan_doc_url=_doc("pan", company, pan))
        for _ in range(2):
            m = b.machine(u, next(machines))
            b.operator(u, next(ops), m)

    for sex, name, idx in SOLO_OPERATORS:
        u = b.user(UserRole.EQUIPMENT_OWNER, sex, name, name, "Independent machine operators", equipment_operator_type="INDEPENDENT_OPERATOR")
        b.logins[-1] = ("Independent machine operators", name, u.email, "website: email + password; Ops app: mobile + PIN " + u.phone_number)
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"))
        m = b.machine(u, MACHINES[idx])
        b.operator(u, name, m, phone=u.phone_number, group="Independent machine operators")
        b.logins.pop()   # same person: keep one line
        b.count("Independent machine operators", -1)

    sites = [w.id for w in db.query(Warehouse).filter(Warehouse.is_approved == True).order_by(Warehouse.id).limit(6).all()]  # noqa: E712
    guards = iter(GUARDS)
    for i, (sex, name, company) in enumerate(AGENCIES):
        u = b.user(UserRole.SECURITY_AGENCY, sex, name, company, "Security agencies")
        lic = f"MOHA-SEC-{rnd.randint(1000, 9999)}"
        b.kyc(u, **b.person_ids(u, f"{rnd.randint(1, 77)}-{rnd.randint(10000, 99999)}"), company_name=company,
              company_reg_number=lic, company_reg_doc_url=_doc("agency", name, lic))
        ag = SecurityAgency(user_id=u.id, agency_name=company, home_ministry_license_no=lic,
                            emergency_contact_phone=u.phone_number, is_verified=False)
        db.add(ag)
        db.flush()
        for j in range(3):
            gname = next(guards)
            g = GuardPersonnel(agency_id=ag.id, guard_name=gname, phone_number=b.phone(),
                               assigned_warehouse_id=sites[(i * 3 + j) % len(sites)] if sites else None,
                               shift_type="NIGHT" if j == 2 else "DAY", is_active=True, login_pin_hash=b.pin_hash,
                               profile_photo_url=_face(gname), added_by_user_id=u.id)
            db.add(g)
            b.logins.append(("Security guards", f"{gname} ({company})" + ("" if g.assigned_warehouse_id else " - not posted yet"),
                             g.phone_number, "Ops app: mobile + PIN"))
            b.count("Security guards")

    db.commit()
    lines = ["KTM-WDC TEST ACCOUNTS (made by the admin 'Add test data' button)",
             f"Made: {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC", "",
             f"Password for every email login: {password}", f"PIN for every mobile login: {pin}", "",
             "These are made-up people. Emails (@example.com) and mobiles (97000...) never receive real messages.",
             "Delete this file after testing. Do NOT share or upload it.", ""]
    group = None
    for g, name, login, how in b.logins:
        if g != group:
            lines += ["", f"== {g} =="]
            group = g
        lines.append(f"{name:<55} {login:<42} {how}")
    return {"message": "Test data added. Download the logins file now: the password is shown only once.",
            "counts": b.counts, "logins_text": "\n".join(lines) + "\n"}


def remove_test_data(db: Session) -> dict:
    """Delete every test account and what hangs off it. Records that later got real activity are switched off instead."""
    users = [u for u in db.query(User).filter(User.email.like(f"{TAG}%{DOMAIN}")).all() if is_test_email(u.email)]
    removed = kept = 0
    for u in users:
        sp = db.begin_nested()
        try:
            for ag in db.query(SecurityAgency).filter(SecurityAgency.user_id == u.id).all():
                db.query(GuardPersonnel).filter(GuardPersonnel.agency_id == ag.id).delete(synchronize_session=False)
                db.delete(ag)
            db.query(EquipmentOperator).filter(EquipmentOperator.owner_id == u.id).delete(synchronize_session=False)
            db.query(HeavyEquipment).filter(HeavyEquipment.owner_id == u.id).delete(synchronize_session=False)
            db.query(Driver).filter(Driver.fleet_partner_id == u.id).delete(synchronize_session=False)
            db.query(Vehicle).filter(Vehicle.fleet_partner_id == u.id).delete(synchronize_session=False)
            db.query(UserKycProfile).filter(UserKycProfile.user_id == u.id).delete(synchronize_session=False)
            db.delete(u)
            db.flush()
            sp.commit()
            removed += 1
        except Exception:
            sp.rollback()
            u.is_active = False   # it has bookings / trips etc. now: just switch it off
            kept += 1
    db.commit()
    msg = f"Removed {removed} test accounts."
    if kept:
        msg += f" {kept} had real activity (bookings, trips...) and were switched off instead."
    return {"message": msg, "removed": removed, "switched_off": kept}


@router.get("/api/admin/test-data")
def test_data_status(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    n = db.query(User).filter(User.email.like(f"{TAG}%{DOMAIN}")).count()
    return {"allowed": bool(settings.ALLOW_DEMO_SHORTCUTS), "test_accounts": n}


@router.post("/api/admin/test-data")
def add_test_data(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    _require_allowed()
    return build_test_data(db)


@router.delete("/api/admin/test-data")
def delete_test_data(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    return remove_test_data(db)
