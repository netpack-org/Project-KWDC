"""
Printable QR stickers and shareable gate-pass QR pictures (agreed 2026-12-08).

- GET  /api/labels/stock/{item_id}.pdf          one QR sticker per box (+ pallet stickers), A4 sheet or label rolls
- POST /api/labels/stock/{item_id}/link         short-lived download link (the phone opens it in the browser)
- POST /api/labels/stock/{item_id}/boxes/{n}/reprint   new QR for one damaged sticker (old one stops working)
- GET  /api/labels/gate-pass/{pass_id}.png      the gate pass QR as a picture
- POST /api/labels/gate-pass/{pass_id}/link     link to send the driver (WhatsApp / Viber), valid until the pass expires
- POST /api/labels/statement/link               short-lived link to download a stock statement (opens in Excel)
- GET  /api/labels/statement.csv                the stock statement file behind that link

Links carry a signed token `t` that only opens that one file; it cannot be used to sign in.
"""
import io
from datetime import datetime, timedelta
from typing import Optional

import jwt
import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import get_current_user
from backend.config import settings
from backend.database import get_db
from backend.models import GatePass, GatePassStockLink, InventoryUnit, StockItem, User, UserRole, Warehouse
from backend.services import stock_rules

router = APIRouter(prefix="/api/labels", tags=["QR stickers and gate pass pictures"])

MAX_STICKERS_PER_PDF = 1000
SIZES = {"a4": "A4 sheet, 24 per page", "r50": "Label roll 50 x 25 mm", "r100": "Label roll 100 x 50 mm"}


# ------------------------------------------------------------------ access
def _sign(kind: str, obj_id: int, minutes: int, extra: Optional[dict] = None) -> str:
    body = {"dl": kind, "id": int(obj_id), "exp": datetime.utcnow() + timedelta(minutes=max(1, minutes))}
    body.update(extra or {})
    return jwt.encode(body, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _token_ok(t: Optional[str], kind: str, obj_id: int) -> bool:
    if not t:
        return False
    try:
        d = jwt.decode(t, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        return False
    return d.get("dl") == kind and int(d.get("id", -1)) == int(obj_id)


def _site_ids(db: Session, user: User) -> list:
    from backend.routers.incharge import incharge_site_ids
    return incharge_site_ids(db, user)


def _may_see_warehouse_item(db: Session, user: Optional[User], client_id: int, warehouse_id: int) -> bool:
    if not user:
        return False
    if user.role == UserRole.SUPERADMIN or user.id == client_id:
        return True
    if user.role == UserRole.WAREHOUSE_INCHARGE and warehouse_id in _site_ids(db, user):
        return True
    return False


def _stock_for(db: Session, item_id: int, user: Optional[User], t: Optional[str] = None) -> StockItem:
    item = db.query(StockItem).filter(StockItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Stock entry not found.")
    if not (_token_ok(t, "stock", item_id) or _may_see_warehouse_item(db, user, item.client_id, item.warehouse_id)):
        raise HTTPException(status_code=403, detail="Sign in again, or ask for a new download link.")
    return item


def _pass_for(db: Session, pass_id: int, user: Optional[User], t: Optional[str] = None) -> GatePass:
    gp = db.query(GatePass).filter(GatePass.id == pass_id).first()
    if not gp:
        raise HTTPException(status_code=404, detail="Gate pass not found.")
    if not (_token_ok(t, "pass", pass_id) or _may_see_warehouse_item(db, user, gp.client_id, gp.warehouse_id)):
        raise HTTPException(status_code=403, detail="This link has expired. Ask for the gate pass again.")
    return gp


# ------------------------------------------------------------------ sticker PDF
def _qr_png(text: str, box: int = 8) -> bytes:
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box, border=1)
    q.add_data(text)
    q.make(fit=True)
    buf = io.BytesIO()
    q.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return buf.getvalue()


def _select_units(db: Session, item: StockItem, which: str, frm: Optional[int], to: Optional[int], box: Optional[int],
                  pallet_size: int):
    if stock_rules.ensure_box_units(db, item):
        db.flush()
    if pallet_size and which in ("all", "new"):
        stock_rules.make_pallets(db, item, pallet_size)
        db.flush()
    q = stock_rules.box_query(db, item).filter(InventoryUnit.status.in_(stock_rules.LIVE))
    if which == "new":
        q = q.filter(InventoryUnit.printed_at.is_(None))
    elif which == "range":
        if not frm or not to or to < frm:
            raise HTTPException(status_code=400, detail="Give the first and last box number (for example 1 to 100).")
        q = q.filter(InventoryUnit.box_index >= frm, InventoryUnit.box_index <= to)
    elif which == "one":
        if not box:
            raise HTTPException(status_code=400, detail="Give the box number to print.")
        q = q.filter(InventoryUnit.box_index == box)
    boxes = q.order_by(InventoryUnit.box_index.asc(), InventoryUnit.id.asc()).all()
    pallets = []
    if which in ("all", "new"):
        pq = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id, InventoryUnit.is_group.is_(True),
                                            InventoryUnit.status != "VOID")
        if which == "new":
            pq = pq.filter(InventoryUnit.printed_at.is_(None))
        pallets = pq.order_by(InventoryUnit.box_index.asc()).all()
    if len(boxes) + len(pallets) > MAX_STICKERS_PER_PDF:
        raise HTTPException(status_code=400, detail=(
            f"That is {len(boxes) + len(pallets)} stickers. Print at most {MAX_STICKERS_PER_PDF} at a time: choose a range "
            f"(for example boxes 1 to {MAX_STICKERS_PER_PDF})."))
    return boxes, pallets


def _pallet_range(db: Session, p: InventoryUnit) -> str:
    kids = db.query(InventoryUnit.box_index).filter(InventoryUnit.parent_unit_id == p.id).all()
    idx = sorted(k[0] for k in kids if k[0] is not None)
    return f"Boxes {idx[0]}-{idx[-1]} ({len(idx)})" if idx else "Pallet"


def build_sticker_pdf(db: Session, item: StockItem, boxes, pallets, size: str, base_url: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    wh = db.query(Warehouse).filter(Warehouse.id == item.warehouse_id).first()
    owner = db.query(User).filter(User.id == item.client_id).first()
    client = ((owner.company_name or owner.full_name) if owner else "")[:28]
    wh_name = (wh.title if wh else "")[:30]
    bay = item.place[:22]
    total = stock_rules.box_query(db, item).filter(InventoryUnit.status.in_(stock_rules.LIVE + ("DISPATCHED",))).count()
    date_in = (item.inward_date or datetime.utcnow()).strftime("%d %b %Y")
    stickers = []
    for p in pallets:
        stickers.append({"code": p.serial_or_container_no, "qr": f"{base_url}/scan/stock/{p.qr_code_hash}",
                         "big": f"PALLET {p.box_index or ''}".strip(), "line": _pallet_range(db, p), "unit": p})
    for b in boxes:
        serial = b.serial_or_container_no or ""
        if "/" in serial:  # part of a lot that was split when some of it moved: the lot keeps its one sticker
            continue
        if serial.startswith("LOT-"):
            stickers.append({"code": serial, "qr": f"{base_url}/scan/stock/{b.qr_code_hash}",
                             "big": f"LOT {b.box_index or ''} · {int(b.quantity or 1)} {('units')}".strip(), "line": "One QR for the lot. Count when scanned.", "unit": b})
            continue
        stickers.append({"code": serial, "qr": f"{base_url}/scan/stock/{b.qr_code_hash}",
                         "big": f"BOX {b.box_index or '?'} / {total}", "line": None, "unit": b})
    if not stickers:
        raise HTTPException(status_code=400, detail="Nothing to print. All stickers for this entry are already printed (choose 'All boxes').")

    buf = io.BytesIO()
    name = (item.item_name or "")[:30]

    def draw(c, x, y, w, h, s, scale):
        pad = 1.6 * mm * scale
        qr_side = h - 2 * pad
        c.setLineWidth(0.3)
        c.setDash(2, 2)
        c.rect(x, y, w, h)
        c.setDash()
        c.drawImage(ImageReader(io.BytesIO(_qr_png(s["qr"]))), x + pad, y + pad, qr_side, qr_side)
        tx = x + pad * 2 + qr_side
        lines = [("Helvetica-Bold", 7.5, "KTM-WDC"), ("Helvetica-Bold", 8.5, s["big"]), ("Helvetica-Bold", 6.5, client),
                 ("Helvetica", 6.3, s["line"] or name), ("Helvetica", 6, f"{wh_name}"), ("Helvetica", 6, f"{bay} . In {date_in}"),
                 ("Courier-Bold", 7.5, s["code"])]
        if scale < 1:  # 50 x 25 mm roll: fewer lines
            lines = [lines[0], lines[1], lines[2], lines[6]]
        step = (h - 2 * pad) / (len(lines) + 0.2)
        cy = y + h - pad - step * 0.8
        for font, fs, txt in lines:
            c.setFont(font, fs * (1.45 if scale > 1.2 else 1.0))
            c.drawString(tx, cy, str(txt)[: int((x + w - tx) / (fs * 0.45)) if fs else 30])
            cy -= step

    if size == "a4":
        c = canvas.Canvas(buf, pagesize=A4)
        pw, ph = A4
        margin, cols, rows = 7 * mm, 3, 8
        w, h = (pw - 2 * margin) / cols, (ph - 2 * margin - 6 * mm) / rows
        pages = (len(stickers) + 23) // 24
        for pi in range(pages):
            c.setFont("Helvetica", 7)
            c.drawString(margin, ph - margin + 1 * mm,
                         f"KTM-WDC . {client} . {name} . {SIZES['a4']} . page {pi + 1} of {pages}")
            for k, s in enumerate(stickers[pi * 24:(pi + 1) * 24]):
                col, row = k % cols, k // cols
                draw(c, margin + col * w, ph - margin - 6 * mm - (row + 1) * h, w, h, s, 1.0)
            c.showPage()
    else:
        w, h = ((50 * mm, 25 * mm) if size == "r50" else (100 * mm, 50 * mm))
        c = canvas.Canvas(buf, pagesize=(w, h))
        for s in stickers:
            draw(c, 0, 0, w, h, s, 0.8 if size == "r50" else 1.6)
            c.showPage()
    c.save()
    now = datetime.utcnow()
    for s in stickers:
        s["unit"].printed_at = now
    return buf.getvalue()


def _base(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if proto == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    return base


@router.get("/stock/{item_id}.pdf")
def stock_stickers_pdf(item_id: int, request: Request, which: str = "all", size: str = "a4",
                       frm: Optional[int] = None, to: Optional[int] = None, box: Optional[int] = None,
                       pallet_size: int = 0, t: Optional[str] = None,
                       user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    """Download the QR stickers of one stock entry as a PDF to print."""
    item = _stock_for(db, item_id, user, t)
    which = (which or "all").lower()
    size = (size or "a4").lower()
    if which not in ("all", "new", "range", "one"):
        raise HTTPException(status_code=400, detail="which must be all, new, range or one.")
    if size not in SIZES:
        raise HTTPException(status_code=400, detail="size must be a4, r50 or r100.")
    boxes, pallets = _select_units(db, item, which, frm, to, box, max(0, min(500, int(pallet_size or 0))))
    pdf = build_sticker_pdf(db, item, boxes, pallets, size, _base(request))
    db.commit()
    fname = f"KTM-WDC-stickers-{item.sku_code}-{which}.pdf".replace(" ", "_")
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{fname}"', "Cache-Control": "no-store"})


class StickerLinkIn(BaseModel):
    which: str = "all"
    size: str = "a4"
    frm: Optional[int] = None
    to: Optional[int] = None
    box: Optional[int] = None
    pallet_size: int = Field(0, ge=0, le=500)


@router.post("/stock/{item_id}/link")
def stock_stickers_link(item_id: int, payload: StickerLinkIn, request: Request,
                        user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    """A link (valid 15 minutes) the phone can open in the browser to download / print the stickers."""
    item = _stock_for(db, item_id, user)
    from urllib.parse import urlencode
    q = {"which": payload.which, "size": payload.size, "pallet_size": payload.pallet_size, "t": _sign("stock", item.id, 15)}
    for k in ("frm", "to", "box"):
        if getattr(payload, k):
            q[k] = getattr(payload, k)
    return {"url": f"{_base(request)}/api/labels/stock/{item.id}.pdf?{urlencode(q)}", "valid_minutes": 15}


@router.post("/stock/{item_id}/boxes/{box_index}/reprint")
def reprint_one_box(item_id: int, box_index: int, request: Request,
                    user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    item = _stock_for(db, item_id, user)
    u = stock_rules.reprint_box(db, item, box_index)
    db.commit()
    return {"message": f"Box {box_index} has a new QR. Print it and throw the old sticker away; the old QR no longer works.",
            "serial": u.serial_or_container_no, "box_index": u.box_index}


# ------------------------------------------------------------------ gate pass picture
def gate_pass_png(db: Session, gp: GatePass) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    code = stock_rules.token(gp.id)
    qr_img = Image.open(io.BytesIO(_qr_png(code, box=10))).convert("RGB")
    W = max(qr_img.width + 60, 520)
    H = qr_img.height + 230
    img = Image.new("RGB", (W, H), "white")
    img.paste(qr_img, ((W - qr_img.width) // 2, 70))
    d = ImageDraw.Draw(img)

    def font(sz):
        try:
            return ImageFont.load_default(size=sz)
        except TypeError:
            return ImageFont.load_default()
    inward = (gp.pass_type or "").upper() == "INWARD"
    wh = db.query(Warehouse).filter(Warehouse.id == gp.warehouse_id).first()
    qty = sum(int(lk.linked_quantity or 0) for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all()) \
        or int(gp.scanned_units_count or 0)
    d.text((20, 18), "KTM-WDC GATE PASS", fill="black", font=font(26))
    d.text((W - 20, 22), "IN" if inward else "OUT", fill="black", font=font(26), anchor="ra")
    y = 70 + qr_img.height + 14
    for txt, sz in ((code, 30), (f"Truck {gp.vehicle_plate or '-'} . Driver {gp.driver_name or '-'}", 18),
                    (f"{'Goods coming in' if inward else 'Goods going out'}: {qty} units . {(wh.title if wh else '')[:34]}", 18),
                    (f"Valid until {gp.expires_at.strftime('%d %b %Y %H:%M') if gp.expires_at else '-'} (UTC)", 16),
                    ("Show this QR to the guard at the gate.", 16)):
        d.text((W // 2, y), txt, fill="black", font=font(sz), anchor="ma")
        y += sz + 12
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@router.get("/gate-pass/{pass_id}.png")
def gate_pass_picture(pass_id: int, t: Optional[str] = None,
                      user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    gp = _pass_for(db, pass_id, user, t)
    return Response(content=gate_pass_png(db, gp), media_type="image/png",
                    headers={"Content-Disposition": f'inline; filename="{stock_rules.token(gp.id)}.png"', "Cache-Control": "no-store"})


@router.post("/gate-pass/{pass_id}/link")
def gate_pass_link(pass_id: int, request: Request, user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    """A link to send the driver. It shows the gate pass QR and works until the pass expires (at most 7 days)."""
    gp = _pass_for(db, pass_id, user)
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"{stock_rules.token(gp.id)} is {str(gp.status).lower()}; nothing to share.")
    mins = 7 * 24 * 60
    if gp.expires_at:
        mins = max(10, min(mins, int((gp.expires_at - datetime.utcnow()).total_seconds() // 60) + 60))
    url = f"{_base(request)}/api/labels/gate-pass/{gp.id}.png?t={_sign('pass', gp.id, mins)}"
    inward = (gp.pass_type or "").upper() == "INWARD"
    text = (f"KTM-WDC gate pass {stock_rules.token(gp.id)} ({'goods coming in' if inward else 'goods going out'}), "
            f"truck {gp.vehicle_plate or '-'}. Show this QR at the gate: {url}")
    return {"url": url, "share_text": text, "pass_token": stock_rules.token(gp.id)}


# ------------------------------------------------------------------ stock statement download
class StatementLinkIn(BaseModel):
    warehouse_id: Optional[int] = None
    client_id: Optional[int] = None
    stock_item_id: Optional[int] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None


def _cell(v):
    """Names typed by people must not run as formulas when the file is opened in Excel."""
    s = "" if v is None else str(v)
    return "'" + s if isinstance(v, str) and s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


# ------------------------------------------------------------------ stickers for the racks
def _places_for(db: Session, warehouse_id: int, zone: Optional[str], aisle: Optional[int], bay: Optional[str], private: bool):
    from backend.models import WarehousePlace, WarehouseZone
    from backend.services.layout import private_zones
    q = db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == warehouse_id)
    if not private:
        q = q.filter(WarehousePlace.zone_id.notin_(private_zones(db, warehouse_id)))
    if zone:
        q = q.join(WarehouseZone, WarehouseZone.id == WarehousePlace.zone_id).filter(WarehouseZone.code == zone.strip().upper())
    if aisle:
        q = q.filter(WarehousePlace.aisle == aisle)
    if bay:
        q = q.filter(WarehousePlace.bay_code == bay.strip().upper())
    rows = q.order_by(WarehousePlace.zone_id, WarehousePlace.aisle, WarehousePlace.bay, WarehousePlace.level, WarehousePlace.position).all()
    if not rows:
        raise HTTPException(status_code=404, detail="No places to print.")
    if len(rows) > MAX_STICKERS_PER_PDF:
        raise HTTPException(status_code=400, detail=f"That is {len(rows)} stickers. Print at most {MAX_STICKERS_PER_PDF} at a time: choose one zone or aisle.")
    return rows


def _place_access(db: Session, warehouse_id: int, user: Optional[User]) -> bool:
    """Who may print. True: also the places of a partner's private zones."""
    from backend.services import partner
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if user and wh and partner.is_partner_of(user, wh):
        return True
    if not user or not (user.role == UserRole.SUPERADMIN or (user.role == UserRole.WAREHOUSE_INCHARGE and warehouse_id in _site_ids(db, user))):
        raise HTTPException(status_code=403, detail="Only the in-charge of this warehouse or an admin can print these stickers.")
    return bool(wh and partner.sees_private(user, wh))


class PlaceLinkIn(BaseModel):
    size: str = "a4"
    zone: Optional[str] = None
    aisle: Optional[int] = None
    bay: Optional[str] = None


@router.post("/places/{warehouse_id}/link")
def place_stickers_link(warehouse_id: int, payload: PlaceLinkIn, request: Request,
                        user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    from urllib.parse import urlencode
    private = _place_access(db, warehouse_id, user)
    if payload.size not in SIZES:
        raise HTTPException(status_code=400, detail="size must be a4, r50 or r100.")
    n = len(_places_for(db, warehouse_id, payload.zone, payload.aisle, payload.bay, private))
    q = {k: v for k, v in payload.model_dump().items() if v}
    q["t"] = _sign("places_all" if private else "places", warehouse_id, 15)
    return {"url": f"{_base(request)}/api/labels/places/{warehouse_id}.pdf?{urlencode(q)}", "stickers": n, "valid_minutes": 15}


@router.get("/places/{warehouse_id}.pdf")
def place_stickers_pdf(warehouse_id: int, size: str = "a4", zone: Optional[str] = None, aisle: Optional[int] = None,
                       bay: Optional[str] = None, t: Optional[str] = None,
                       user: Optional[User] = Depends(get_current_user), db: Session = Depends(get_db)):
    """One sticker per place: big code, QR, level and the most weight it may hold."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas
    from backend.services.layout import scan_text
    private = _token_ok(t, "places_all", warehouse_id)
    if not private and not _token_ok(t, "places", warehouse_id):
        private = _place_access(db, warehouse_id, user)
    if size not in SIZES:
        raise HTTPException(status_code=400, detail="size must be a4, r50 or r100.")
    places = _places_for(db, warehouse_id, zone, aisle, bay, bool(private))
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()

    def draw(c, x, y, w, h, p):
        pad = h * 0.06
        side = h - 2 * pad
        c.setLineWidth(0.3)
        c.setDash(2, 2)
        c.rect(x, y, w, h)
        c.setDash()
        c.drawImage(ImageReader(io.BytesIO(_qr_png(scan_text(warehouse_id, p.code)))), x + pad, y + pad, side, side)
        tx, room = x + side + 2 * pad, w - side - 3 * pad
        fs = min(h * 0.26, 10 * room / stringWidth(p.code, "Helvetica-Bold", 10))
        c.setFont("Helvetica-Bold", fs)
        c.drawString(tx, y + h * 0.56, p.code)
        small = h * 0.1
        c.setFont("Helvetica", small)
        c.drawString(tx, y + h * 0.36, f"Level {p.level}" if p.aisle else "Floor spot")
        if p.max_weight_kg:
            c.setFont("Helvetica-Bold", small)
            c.drawString(tx, y + h * 0.22, f"Max {p.max_weight_kg:,.0f} kg")
        c.setFont("Helvetica", small * 0.8)
        c.drawString(tx, y + h * 0.08, (wh.title or "")[: max(8, int(room / (small * 0.42)))])

    buf = io.BytesIO()
    if size == "a4":
        c = canvas.Canvas(buf, pagesize=A4)
        margin = 7 * mm
        w, h = (A4[0] - 2 * margin) / 3, (A4[1] - 2 * margin) / 8
        for i, p in enumerate(places):
            if i and i % 24 == 0:
                c.showPage()
            k = i % 24
            draw(c, margin + (k % 3) * w, A4[1] - margin - (k // 3 + 1) * h, w, h, p)
        c.showPage()
    else:
        w, h = ((50 * mm, 25 * mm) if size == "r50" else (100 * mm, 50 * mm))
        c = canvas.Canvas(buf, pagesize=(w, h))
        for p in places:
            draw(c, 0, 0, w, h, p)
            c.showPage()
    c.save()
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="KTM-WDC-places-{warehouse_id}.pdf"', "Cache-Control": "no-store"})


@router.post("/statement/link")
def statement_link(payload: StatementLinkIn, request: Request, user: Optional[User] = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    from backend.routers.stock_flow import stock_statement
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in.")
    q = payload.model_dump()
    stock_statement(**q, current_user=user, db=db)  # same access rules and date checks as on screen
    return {"url": f"{_base(request)}/api/labels/statement.csv?t={_sign('statement', user.id, 15, {'q': q})}"}


@router.get("/statement.csv")
def statement_csv(t: str, db: Session = Depends(get_db)):
    import csv
    from backend.routers.stock_flow import stock_statement
    try:
        d = jwt.decode(t, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        d = {}
    user = db.query(User).filter(User.id == int(d.get("id", -1))).first() if d.get("dl") == "statement" else None
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail="This download link has expired. Please ask for a new one.")
    st = stock_statement(**d["q"], current_user=user, db=db)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["KTM-WDC stock statement", f"From {st['date_from'] or 'the start'}", f"To {st['date_to'] or 'today'}"])
    w.writerow(["Warehouse", "Client", "Item", "Stock no.", "Unit", "Date (UTC)", "What", "Gate pass", "Before", "In", "Out", "After", "Note"])
    for i in st["items"]:
        head = [_cell(i["warehouse_title"]), _cell(i["client_name"]), _cell(i["item_name"]), _cell(i["sku_code"]), i["unit_type"]]
        w.writerow(head + ["", "Opening", "", "", "", "", i["opening"], ""])
        for ln in i["lines"]:
            w.writerow(head + [ln["date"], ln["kind"], ln["gate_pass"] or "", ln["before"], ln["in"] or "", ln["out"] or "", ln["after"], _cell(ln["note"])])
        w.writerow(head + ["", "Closing", "", "", i["total_in"], i["total_out"], i["closing"], ""])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=stock-statement.csv", "Cache-Control": "no-store"})
