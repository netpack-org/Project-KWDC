"""
Stock check-in rules (agreed 2026-12-08).

Numbers on a StockItem:
- expected_quantity : the client said these are coming. Not checked in. They can NOT go out.
- total_quantity    : checked in at the dock and free to send out.
- reserved_quantity : checked in and already on an outbound gate pass.
- dispatched_quantity: gone out.

Every box has its own QR (InventoryUnit). A box goes EXPECTED -> IN_STORAGE (scanned or counted in)
-> LOADED (scanned onto an outbound truck) -> DISPATCHED. A pallet QR (is_group) stands for the boxes on it.
"""
import random
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models import GatePass, GatePassStockLink, InventoryUnit, StockItem, StockMovementLog
from backend.services.qr_inventory_service import build_stock_qr_hash

IN_STORE = ("IN_STORAGE", "VERIFIED_IN_STORAGE")
LIVE = ("EXPECTED", "IN_STORAGE", "VERIFIED_IN_STORAGE", "LOADED")
MAX_BOXES_PER_ENTRY = 20000


def _v(x):
    return x.value if hasattr(x, "value") else str(x)


def token(gp_id: int) -> str:
    return f"GP-2083-{gp_id:04d}"


# ------------------------------------------------------------------ boxes
def _is_legacy_master(u: InventoryUnit) -> bool:
    return "-MASTER-" in (u.serial_or_container_no or "")


def box_query(db: Session, item: StockItem):
    """Real boxes of a stock entry (not pallets, not the old one-QR-for-all master sticker)."""
    return (db.query(InventoryUnit)
            .filter(InventoryUnit.stock_item_id == item.id, InventoryUnit.is_group.isnot(True),
                    ~InventoryUnit.serial_or_container_no.like("%-MASTER-%")))


def _next_index(db: Session, item: StockItem) -> int:
    last = (box_query(db, item).filter(InventoryUnit.box_index.isnot(None))
            .order_by(InventoryUnit.box_index.desc()).first())
    if last:
        return int(last.box_index) + 1
    return box_query(db, item).count() + 1


def _short_code(item: StockItem, idx: int) -> str:
    return f"STK-{item.id:04d}-{idx:03d}"


def _new_box(db: Session, item: StockItem, idx: int, status: str, wt: Optional[float] = None) -> InventoryUnit:
    serial = _short_code(item, idx)
    if db.query(InventoryUnit).filter(InventoryUnit.serial_or_container_no == serial).first():
        serial = f"{serial}-{random.randint(100, 999)}"
    u = InventoryUnit(
        stock_item_id=item.id, unit_type=item.unit_type, serial_or_container_no=serial,
        qr_code_hash=build_stock_qr_hash(serial, item.client_id, idx), gross_weight_kg=float(wt or 25.0),
        status=status, bay_rack_location=item.bay_rack_location or "Not placed yet", box_index=idx, is_group=False,
        checked_in_at=datetime.utcnow() if status in IN_STORE else None,
    )
    db.add(u)
    return u


def _check_box_cap(n: int):
    if n > MAX_BOXES_PER_ENTRY:
        raise HTTPException(status_code=400, detail=f"Too many boxes in one entry ({n}). Split it into entries of at most {MAX_BOXES_PER_ENTRY}.")


def is_lot(item: StockItem) -> bool:
    return (getattr(item, "qr_mode", None) or "BOX").upper() == "LOT"


def _q(u: InventoryUnit) -> int:
    return int(u.quantity if u.quantity is not None else 1)


def _new_lot(db: Session, item: StockItem, qty: int, status: str, wt: Optional[float] = None) -> InventoryUnit:
    """One QR that stands for `qty` units of a lot (sacks, bags...)."""
    n = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id, InventoryUnit.serial_or_container_no.like("LOT-%")).count() + 1
    serial = f"LOT-{item.id:04d}-{n:02d}"
    if db.query(InventoryUnit).filter(InventoryUnit.serial_or_container_no == serial).first():
        serial = f"{serial}-{random.randint(100, 999)}"
    u = InventoryUnit(
        stock_item_id=item.id, unit_type=item.unit_type, serial_or_container_no=serial,
        qr_code_hash=build_stock_qr_hash(serial, item.client_id, 5000 + n), gross_weight_kg=float(wt or 25.0) * max(1, int(qty)),
        status=status, bay_rack_location=item.bay_rack_location or "Not placed yet", box_index=n, is_group=False,
        quantity=int(qty), checked_in_at=datetime.utcnow() if status in IN_STORE else None,
    )
    db.add(u)
    return u


def _take_from_lots(db: Session, item: StockItem, from_statuses, to_status: str, n: int, gp_id: Optional[int] = None,
                    field: Optional[str] = None) -> int:
    """Move `n` units of a lot item from some statuses to another, splitting a lot QR when only part of it moves.
    The part that moves keeps a child record (same lot, own row) so the quantities always add up."""
    n = max(0, int(n or 0))
    moved = 0
    db.flush()  # sessions do not autoflush: without this, boxes moved a moment ago are picked again
    rows = (box_query(db, item).filter(InventoryUnit.status.in_(from_statuses))
            .order_by(InventoryUnit.id.asc()).all())
    now = datetime.utcnow()
    for u in rows:
        if moved >= n:
            break
        take = min(_q(u), n - moved)
        if take <= 0:
            continue
        if take == _q(u):
            target = u
        else:
            u.quantity = _q(u) - take
            k = db.query(InventoryUnit).filter(InventoryUnit.serial_or_container_no.like(f"{u.serial_or_container_no}/%")).count() + 1
            serial = f"{u.serial_or_container_no}/{k}"
            target = InventoryUnit(stock_item_id=item.id, unit_type=u.unit_type, serial_or_container_no=serial,
                                   qr_code_hash=f"{u.qr_code_hash}-{k}", gross_weight_kg=0.0, status=u.status,
                                   bay_rack_location=u.bay_rack_location, box_index=u.box_index, is_group=False,
                                   quantity=take, parent_unit_id=u.id, inbound_gate_pass_id=u.inbound_gate_pass_id,
                                   checked_in_at=u.checked_in_at)
            db.add(target)
        target.status = to_status
        if to_status in IN_STORE:
            target.checked_in_at = now
            if gp_id and field == "in":
                target.inbound_gate_pass_id = gp_id
        if gp_id and field == "out":
            target.outbound_gate_pass_id = gp_id
        moved += take
    return moved


def move_units(db: Session, item: StockItem, from_statuses, to_status: str, n: int, gp_id: Optional[int] = None,
               field: Optional[str] = None) -> int:
    """Box or lot, the same call: move `n` units between statuses."""
    if is_lot(item):
        return _take_from_lots(db, item, from_statuses, to_status, n, gp_id, field)
    return _set_box_status(db, item, from_statuses, to_status, n, gp_id, field)


def units_sum(db: Session, item: StockItem, statuses) -> int:
    return sum(_q(u) for u in box_query(db, item).filter(InventoryUnit.status.in_(statuses)).all())


def add_expected(db: Session, item: StockItem, qty: int, wt: Optional[float] = None) -> int:
    """The client declares more goods coming: they wait as 'expected' with one EXPECTED box QR each
    (or, for a lot item, one lot QR for the whole quantity)."""
    qty = int(qty or 0)
    if qty <= 0:
        return 0
    if is_lot(item):
        item.expected_quantity = int(item.expected_quantity or 0) + qty
        _new_lot(db, item, qty, "EXPECTED", wt)
        refresh_status(item)
        return qty
    _check_box_cap(qty)
    item.expected_quantity = int(item.expected_quantity or 0) + qty
    start = _next_index(db, item)
    for i in range(qty):
        _new_box(db, item, start + i, "EXPECTED", wt)
    refresh_status(item)
    return qty


def set_expected(db: Session, item: StockItem, new_expected: int, wt: Optional[float] = None):
    """Client edits the quantity of goods not yet checked in: add or remove EXPECTED boxes only."""
    new_expected = max(0, int(new_expected or 0))
    cur = int(item.expected_quantity or 0)
    if new_expected > cur:
        add_expected(db, item, new_expected - cur, wt)
        return
    drop = cur - new_expected
    if drop and is_lot(item):
        for u in (box_query(db, item).filter(InventoryUnit.status == "EXPECTED").order_by(InventoryUnit.id.desc()).all()):
            if drop <= 0:
                break
            take = min(_q(u), drop)
            if take == _q(u):
                db.delete(u)
            else:
                u.quantity = _q(u) - take
            drop -= take
        item.expected_quantity = new_expected
        drop = 0
    if drop:
        rows = (box_query(db, item).filter(InventoryUnit.status == "EXPECTED")
                .order_by(InventoryUnit.box_index.desc().nullslast(), InventoryUnit.id.desc()).limit(drop).all())
        for u in rows:
            db.delete(u)
        item.expected_quantity = new_expected
    refresh_status(item)


def ensure_box_units(db: Session, item: StockItem, wt: Optional[float] = None) -> int:
    """Old stock (or the old one-master-QR batches) gets one QR per box, matching its numbers. Returns boxes made.
    Entries on the new rules already have their boxes/lots (they ARE the record), so nothing is added for them."""
    if int(getattr(item, "units_version", 0) or 0) >= 1 or is_lot(item):
        return 0
    made = 0
    in_store_need = int(item.total_quantity or 0) + int(item.reserved_quantity or 0)
    have_in = box_query(db, item).filter(InventoryUnit.status.in_(IN_STORE + ("LOADED",))).count()
    exp_need = int(item.expected_quantity or 0)
    have_exp = box_query(db, item).filter(InventoryUnit.status == "EXPECTED").count()
    _check_box_cap(in_store_need + exp_need)
    idx = _next_index(db, item)
    for _ in range(max(0, in_store_need - have_in)):
        _new_box(db, item, idx, "IN_STORAGE", wt)
        idx += 1
        made += 1
    for _ in range(max(0, exp_need - have_exp)):
        _new_box(db, item, idx, "EXPECTED", wt)
        idx += 1
        made += 1
    if made:
        for m in db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id,
                                                InventoryUnit.serial_or_container_no.like("%-MASTER-%")).all():
            m.status = "VOID"
    return made


def make_pallets(db: Session, item: StockItem, per_pallet: int) -> int:
    """Group boxes that are not on a pallet yet into pallet QRs of `per_pallet` boxes. Returns pallets made."""
    per_pallet = int(per_pallet or 0)
    if per_pallet < 2:
        return 0
    free = (box_query(db, item).filter(InventoryUnit.parent_unit_id.is_(None), InventoryUnit.status.in_(("EXPECTED",) + IN_STORE))
            .order_by(InventoryUnit.box_index.asc().nullslast(), InventoryUnit.id.asc()).all())
    made = 0
    n_existing = db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id, InventoryUnit.is_group.is_(True)).count()
    for start in range(0, len(free), per_pallet):
        chunk = free[start:start + per_pallet]
        if len(chunk) < 2:
            break
        n = n_existing + made + 1
        serial = f"PLT-{item.id:04d}-{n:02d}"
        if db.query(InventoryUnit).filter(InventoryUnit.serial_or_container_no == serial).first():
            serial = f"{serial}-{random.randint(100, 999)}"
        p = InventoryUnit(stock_item_id=item.id, unit_type=item.unit_type, serial_or_container_no=serial,
                          qr_code_hash=build_stock_qr_hash(serial, item.client_id, 9000 + n), gross_weight_kg=0.0,
                          status="IN_STORAGE", bay_rack_location=item.bay_rack_location or "Not placed yet",
                          box_index=n, is_group=True)
        db.add(p)
        db.flush()
        for b in chunk:
            b.parent_unit_id = p.id
        made += 1
    return made


def reprint_box(db: Session, item: StockItem, box_index: int) -> InventoryUnit:
    """A damaged sticker: the box gets a new QR, the old one stops working."""
    u = box_query(db, item).filter(InventoryUnit.box_index == int(box_index)).first()
    if not u:
        raise HTTPException(status_code=404, detail=f"Box {box_index} not found in this stock entry.")
    if u.status in ("DISPATCHED", "VOID"):
        raise HTTPException(status_code=400, detail=f"Box {box_index} has already gone out.")
    u.qr_code_hash = build_stock_qr_hash(u.serial_or_container_no + "-R", item.client_id, int(box_index))
    u.printed_at = None
    return u


# ------------------------------------------------------------------ numbers
def refresh_status(item: StockItem):
    on_hand = int(item.total_quantity or 0) + int(item.reserved_quantity or 0)
    st = "VERIFIED_IN_STORAGE" if on_hand > 0 or int(item.expected_quantity or 0) == 0 and int(item.dispatched_quantity or 0) > 0 \
        else "PENDING_DOCK_VERIFICATION"
    if item.verification_status != st:
        item.verification_status = st


def log(db, item, actor_id, kind, delta, gp_id=None, remarks=""):
    db.add(StockMovementLog(stock_item_id=item.id, booking_id=item.booking_id, warehouse_id=item.warehouse_id,
                            client_id=item.client_id, actor_user_id=actor_id, movement_type=kind, quantity_delta=int(delta),
                            balance_after=int(item.total_quantity or 0), gate_pass_id=gp_id, remarks=(remarks or "")[:1000]))


def _set_box_status(db, item, from_statuses, to_status, n, gp_id=None, field=None):
    if n <= 0:
        return 0
    db.flush()  # sessions do not autoflush: without this, boxes moved a moment ago are picked again
    rows = (box_query(db, item).filter(InventoryUnit.status.in_(from_statuses))
            .order_by(InventoryUnit.box_index.asc().nullslast(), InventoryUnit.id.asc()).limit(n).all())
    now = datetime.utcnow()
    for u in rows:
        u.status = to_status
        if to_status in IN_STORE:
            u.checked_in_at = now
            if gp_id and field == "in":
                u.inbound_gate_pass_id = gp_id
        if gp_id and field == "out":
            u.outbound_gate_pass_id = gp_id
    return len(rows)


def check_in(db: Session, item: StockItem, counted: int, expected_part: int, actor_id: Optional[int],
             gp_id: Optional[int] = None, note: str = "") -> int:
    """`counted` goods were counted in against `expected_part` of what the client declared.
    Counted goods become free to send out; the rest of that part is marked missing."""
    counted = max(0, int(counted or 0))
    part = min(max(0, int(expected_part or 0)), int(item.expected_quantity or 0))
    item.expected_quantity = int(item.expected_quantity or 0) - part
    item.total_quantity = int(item.total_quantity or 0) + counted
    moved = move_units(db, item, ("EXPECTED",), "IN_STORAGE", min(counted, part), gp_id, "in")
    if counted > moved:  # extra goods nobody declared: they still need a QR (each box, or one lot)
        if is_lot(item):
            u = _new_lot(db, item, counted - moved, "IN_STORAGE")
            u.inbound_gate_pass_id = gp_id
        else:
            idx = _next_index(db, item)
            for i in range(counted - moved):
                u = _new_box(db, item, idx + i, "IN_STORAGE")
                u.inbound_gate_pass_id = gp_id
    if part > counted:
        move_units(db, item, ("EXPECTED",), "MISSING", part - counted)
    refresh_status(item)
    log(db, item, actor_id, "INWARD_VERIFIED", counted, gp_id,
        note or f"Checked in {counted} of {part} expected" + (f" on {token(gp_id)}" if gp_id else "") + ".")
    return counted


def stock_now(db: Session, gp) -> str:
    """'Stock now: 48 Rice sacks (20 on hold), 3 Tea.' for the goods on this gate pass."""
    ids = {lk.stock_item_id for lk in gp.stock_links}
    parts = []
    for s in db.query(StockItem).filter(StockItem.id.in_(ids or {-1})).order_by(StockItem.id.asc()).all():
        hold = int(s.reserved_quantity or 0)
        parts.append(f"{int(s.total_quantity or 0) + hold} {s.item_name}" + (f" ({hold} on hold to go out)" if hold else ""))
    return f"Stock now: {', '.join(parts)}." if parts else ""


def can_send_out(item: StockItem) -> int:
    return max(0, int(item.total_quantity or 0))


def assert_can_send_out(item: StockItem, qty: int):
    qty = int(qty or 0)
    free = can_send_out(item)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="Enter how many to send out.")
    if qty <= free:
        return
    exp = int(item.expected_quantity or 0)
    if free == 0 and exp > 0:
        raise HTTPException(status_code=400, detail=(
            f"{item.item_name} ({item.sku_code}) has not been checked in at the warehouse yet. "
            "You can send it out after the in-charge scans the inbound gate pass and counts the goods."))
    raise HTTPException(status_code=400, detail=(
        f"Only {free} of {item.item_name} ({item.sku_code}) are checked in and free to send out; you asked for {qty}."
        + (f" {exp} more are still waiting to be checked in." if exp else "")))


def default_inward_qty(item: StockItem) -> int:
    return int(item.expected_quantity or 0) or 1


# ------------------------------------------------------------------ gate pass box scanning
def _clean(code: str) -> str:
    raw = (code or "").strip()
    if "/scan/stock/" in raw:
        raw = raw.split("/scan/stock/")[-1].split("?")[0].strip()
    return raw


def find_unit(db: Session, code: str) -> Optional[InventoryUnit]:
    c = _clean(code)
    if not c:
        return None
    return (db.query(InventoryUnit)
            .filter((InventoryUnit.qr_code_hash == c) | (InventoryUnit.qr_code_hash == c.upper())
                    | (InventoryUnit.serial_or_container_no == c) | (InventoryUnit.serial_or_container_no == c.upper()))
            .first())


def pass_progress(db: Session, gp: GatePass) -> dict:
    inward = (gp.pass_type or "").upper() == "INWARD"
    rows = []
    for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all():
        st = lk.stock_item
        if not st:
            continue
        col = InventoryUnit.inbound_gate_pass_id if inward else InventoryUnit.outbound_gate_pass_id
        lot = is_lot(st)
        if lot:  # a lot is counted, not scanned box by box
            scanned = int(lk.actual_verified_quantity) if lk.actual_verified_quantity is not None else 0
            has_boxes = False
        else:    # boxes: the in-charge types the count; scanning stickers is a choice. A typed count is the total.
            stickers = box_query(db, st).filter(col == gp.id).count()
            scanned = max(stickers, int(lk.actual_verified_quantity or 0))
            has_boxes = box_query(db, st).filter(InventoryUnit.status.in_(LIVE)).count() > 0
        rows.append({"stock_item_id": st.id, "item_name": st.item_name, "sku_code": st.sku_code, "qr_mode": "LOT" if lot else "BOX",
                     "counted": lk.actual_verified_quantity,
                     "quantity": int(lk.linked_quantity or 0), "scanned": scanned, "has_box_stickers": has_boxes})
    need = sum(r["quantity"] for r in rows)
    done = sum(r["scanned"] for r in rows)
    return {"pass_id": gp.id, "pass_token": token(gp.id), "direction": "IN" if inward else "OUT", "status": gp.status,
            "arrived": bool(gp.arrived_at), "loaded": bool(getattr(gp, "loaded_at", None)), "items": rows, "quantity": need, "scanned": done,
            "box_scan_possible": any(r["has_box_stickers"] for r in rows), "all_scanned": need > 0 and done >= need}


def swap_back_counted(db: Session, u: InventoryUnit, avoid=()) -> bool:
    """When a truck is loaded by count, nobody knows which stickers left, so the first ones are marked as gone.
    If such a box is then scanned in the warehouse, it never left: it changes places with another box of the same goods.
    A box that was really scanned onto a truck is not touched (that would be a copied sticker)."""
    st = u.stock_item
    if u.is_group or u.status != "DISPATCHED" or not u.outbound_gate_pass_id or is_lot(st):
        return False
    names = [f"Box {u.serial_or_container_no or ''} loaded"]
    if u.parent_unit_id:
        p = db.query(InventoryUnit).filter(InventoryUnit.id == u.parent_unit_id).first()
        names.append(f"Pallet {p.serial_or_container_no or ''} loaded" if p else names[0])
    for lg in db.query(StockMovementLog).filter(StockMovementLog.stock_item_id == st.id, StockMovementLog.movement_type == "UNIT_LOADED",
                                                StockMovementLog.gate_pass_id == u.outbound_gate_pass_id).all():
        if any((lg.remarks or "").startswith(x) for x in names):
            return False
    other = (box_query(db, st).filter(InventoryUnit.status.in_(IN_STORE), InventoryUnit.id.notin_(list(avoid) or [-1]))
             .order_by(InventoryUnit.box_index.desc(), InventoryUnit.id.desc()).first())
    if not other:
        return False
    u.status, other.status = other.status, "DISPATCHED"
    u.outbound_gate_pass_id, other.outbound_gate_pass_id = None, u.outbound_gate_pass_id
    u.bay_rack_location, other.bay_rack_location = other.bay_rack_location, u.bay_rack_location
    db.flush()
    return True


def scan_box_for_pass(db: Session, gp: GatePass, code: str, actor_id: Optional[int], who: str = "") -> dict:
    """Scan one box (or a pallet) for a gate pass.
    IN : an EXPECTED box of an item on this pass is checked in now (+1 in storage).
    OUT: a checked-in box of an item on this pass is loaded on the truck.
    Anything else is refused with a reason the guard can act on."""
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"{token(gp.id)} is {str(gp.status).lower()}. Scanning is closed.")
    inward = (gp.pass_type or "").upper() == "INWARD"
    u = find_unit(db, code)
    if not u or not u.stock_item:
        return {"ok": False, "reason": "UNKNOWN", "message": "This is not a KTM-WDC box sticker."}
    st = u.stock_item
    label = ("Pallet " if u.is_group else "Box ") + (u.serial_or_container_no or "")
    if st.warehouse_id != gp.warehouse_id:
        return {"ok": False, "reason": "OTHER_SITE", "code": label, "message": "This box belongs to another warehouse."}
    if not inward:
        from backend.services.handling import not_after_paid
        not_after_paid(db, gp)
    links = {lk.stock_item_id: lk for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all()}
    if st.id not in links:
        owner_note = "another client" if st.client_id != gp.client_id else "a different stock entry"
        return {"ok": False, "reason": "NOT_ON_PASS", "code": label,
                "message": f"This box is {owner_note}'s ({st.item_name}). It is not on {token(gp.id)}. "
                           + ("Put it aside and tell the driver." if inward else "Take it off the truck.")}
    if u.status == "VOID":
        return {"ok": False, "reason": "VOID", "code": label, "message": "This sticker was replaced by a reprint. Use the new sticker."}
    if is_lot(st):
        lk0 = links[st.id]
        return {"ok": True, "lot": True, "stock_item_id": st.id, "code": "Lot " + (u.serial_or_container_no or ""),
                "count": 0, "quantity": int(lk0.linked_quantity or 0),
                "message": f"Lot of {st.item_name} found. Now enter how many {'came in' if inward else 'go on the truck'}.",
                "progress": pass_progress(db, gp)}
    boxes = (db.query(InventoryUnit).filter(InventoryUnit.parent_unit_id == u.id).all() if u.is_group else [u])
    lk = links[st.id]
    if inward:
        todo = [b for b in boxes if b.status == "EXPECTED"]
        if not todo:
            already = any(b.inbound_gate_pass_id == gp.id for b in boxes)
            return {"ok": False, "reason": "ALREADY", "code": label,
                    "message": "Already scanned. Not counted twice." if already else "This box is already checked in."}
        left = int(lk.linked_quantity or 0) - box_query(db, st).filter(InventoryUnit.inbound_gate_pass_id == gp.id).count()
        if left <= 0:
            return {"ok": False, "reason": "OVER", "code": label,
                    "message": f"All {int(lk.linked_quantity or 0)} boxes on this pass are already scanned. This one is extra: tell the client."}
        todo = todo[:left]
        now = datetime.utcnow()
        for b in todo:
            b.status, b.checked_in_at, b.inbound_gate_pass_id = "IN_STORAGE", now, gp.id
        st.expected_quantity = max(0, int(st.expected_quantity or 0) - len(todo))
        st.total_quantity = int(st.total_quantity or 0) + len(todo)
        refresh_status(st)
        log(db, st, actor_id, "UNIT_CHECKED_IN", len(todo), gp.id, f"{label} scanned in on {token(gp.id)}{(' by ' + who) if who else ''}.")
        msg = f"{len(todo)} box{'es' if len(todo) > 1 else ''} checked in."
    else:
        if all(b.status == "EXPECTED" for b in boxes):
            return {"ok": False, "reason": "NOT_CHECKED_IN", "code": label,
                    "message": "This box was never checked in at the warehouse, so it cannot go out. Take it off and call the in-charge."}
        swap_back_counted(db, u)
        todo = [b for b in boxes if b.status in IN_STORE]
        if not todo:
            already = any(b.outbound_gate_pass_id == gp.id for b in boxes)
            return {"ok": False, "reason": "ALREADY" if already else "GONE", "code": label,
                    "message": "Already scanned onto this truck." if already else "This box has already gone out or is on another truck."}
        left = int(lk.linked_quantity or 0) - box_query(db, st).filter(InventoryUnit.outbound_gate_pass_id == gp.id).count()
        if left <= 0:
            return {"ok": False, "reason": "OVER", "code": label,
                    "message": f"The pass allows {int(lk.linked_quantity or 0)} boxes and all are already loaded. Take this one off."}
        todo = todo[:left]
        for b in todo:
            b.status, b.outbound_gate_pass_id = "LOADED", gp.id
        log(db, st, actor_id, "UNIT_LOADED", 0, gp.id, f"{label} loaded on {token(gp.id)}{(' by ' + who) if who else ''}.")
        msg = f"{len(todo)} box{'es' if len(todo) > 1 else ''} loaded."
    db.flush()
    return {"ok": True, "code": label, "count": len(todo), "message": msg, "progress": pass_progress(db, gp)}


def finish_inward_link(db: Session, gp: GatePass, lk: GatePassStockLink, actor_id: Optional[int]) -> int:
    """Close the inward check for one stock entry on a completed pass. A typed count is the total, scanned boxes included."""
    st = lk.stock_item
    linked = int(lk.linked_quantity or 0)
    scanned = 0 if is_lot(st) else box_query(db, st).filter(InventoryUnit.inbound_gate_pass_id == gp.id).count()
    typed = lk.actual_verified_quantity
    if scanned and typed is not None and int(typed) > scanned:    # some stickers scanned, the rest only counted
        check_in(db, st, int(typed) - scanned, max(0, linked - scanned), actor_id, gp.id,
                 f"{token(gp.id)} completed: {int(typed)} counted in of {linked} ({scanned} of them scanned).")
        return int(typed)
    if scanned:
        missing = max(0, linked - scanned)
        part = min(missing, int(st.expected_quantity or 0))
        st.expected_quantity = int(st.expected_quantity or 0) - part
        _set_box_status(db, st, ("EXPECTED",), "MISSING", part)
        refresh_status(st)
        log(db, st, actor_id, "INWARD_VERIFIED", 0, gp.id,
            f"{token(gp.id)} closed: {scanned} boxes scanned in" + (f", {missing} missing." if missing else "."))
        lk.actual_verified_quantity = scanned
        return scanned
    actual = int(lk.actual_verified_quantity if lk.actual_verified_quantity is not None else linked)
    check_in(db, st, actual, linked, actor_id, gp.id, f"{token(gp.id)} completed: {actual} counted in of {linked}.")
    lk.actual_verified_quantity = actual
    return actual


def finish_outward_link(db: Session, gp: GatePass, lk: GatePassStockLink, actor_id: Optional[int]) -> int:
    st = lk.stock_item
    linked = int(lk.linked_quantity or 0)
    if is_lot(st):
        actual = int(lk.actual_verified_quantity if lk.actual_verified_quantity is not None else linked)
        move_units(db, st, ("LOADED",) + IN_STORE, "DISPATCHED", actual, gp.id, "out")
        reserved = int(st.reserved_quantity or 0)
        take = min(reserved, linked)
        st.reserved_quantity = reserved - take
        if actual > take:
            st.total_quantity = max(0, int(st.total_quantity or 0) - (actual - take))
        elif take > actual:
            st.total_quantity = int(st.total_quantity or 0) + (take - actual)
        st.dispatched_quantity = int(st.dispatched_quantity or 0) + actual
        refresh_status(st)
        lk.actual_verified_quantity = actual
        log(db, st, actor_id, "OUTWARD_DISPATCHED", -actual, gp.id, f"{token(gp.id)} let out: {actual} of {linked}.")
        return actual
    loaded = box_query(db, st).filter(InventoryUnit.outbound_gate_pass_id == gp.id, InventoryUnit.status == "LOADED").all()
    # The pass is the record of what left; box scans are the check. Boxes let out without a scan
    # (guard wrote a reason) still left the building.
    actual = int(lk.actual_verified_quantity if lk.actual_verified_quantity is not None else linked)
    actual = max(actual, len(loaded))
    for b in loaded:
        b.status = "DISPATCHED"
    if actual > len(loaded):
        _set_box_status(db, st, IN_STORE, "DISPATCHED", actual - len(loaded), gp.id, "out")
    reserved = int(st.reserved_quantity or 0)
    take = min(reserved, linked)
    st.reserved_quantity = reserved - take
    if actual > take:  # more went out than was reserved (in-charge stamp without a reservation)
        st.total_quantity = max(0, int(st.total_quantity or 0) - (actual - take))
    elif take > actual:  # fewer went out: the rest is free again
        st.total_quantity = int(st.total_quantity or 0) + (take - actual)
    st.dispatched_quantity = int(st.dispatched_quantity or 0) + actual
    refresh_status(st)
    lk.actual_verified_quantity = actual
    log(db, st, actor_id, "OUTWARD_DISPATCHED", -actual, gp.id, f"{token(gp.id)} let out: {actual} of {linked}.")
    return actual


def unload_pass(db: Session, gp: GatePass):
    """An outbound pass was refused or cancelled: boxes already scanned onto the truck go back to storage."""
    for b in db.query(InventoryUnit).filter(InventoryUnit.outbound_gate_pass_id == gp.id, InventoryUnit.status == "LOADED").all():
        b.status, b.outbound_gate_pass_id = "IN_STORAGE", None


# ------------------------------------------------------------------ lots, loading
def lot_count(db: Session, gp: GatePass, stock_item_id: int, counted: int, actor_id: Optional[int], who: str = "") -> dict:
    """The in-charge typed how many came in (inbound) or went on the truck (outbound), for a lot or for boxes."""
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"{token(gp.id)} is {str(gp.status).lower()}. Counting is closed.")
    lk = db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id,
                                            GatePassStockLink.stock_item_id == int(stock_item_id)).first()
    if not lk or not lk.stock_item:
        raise HTTPException(status_code=404, detail="This item is not on the gate pass.")
    counted = int(counted)
    if counted < 0:
        raise HTTPException(status_code=400, detail="The count cannot be below zero.")
    inward = (gp.pass_type or "").upper() == "INWARD"
    if not inward:
        from backend.services.handling import not_after_paid
        not_after_paid(db, gp)
        if counted > int(lk.linked_quantity or 0):
            raise HTTPException(status_code=400, detail=f"The pass allows {int(lk.linked_quantity or 0)}. Take the extra off the truck.")
    if not is_lot(lk.stock_item):
        col = InventoryUnit.inbound_gate_pass_id if inward else InventoryUnit.outbound_gate_pass_id
        stickers = box_query(db, lk.stock_item).filter(col == gp.id).count()
        if counted < stickers:
            raise HTTPException(status_code=400, detail=f"{stickers} boxes of {lk.stock_item.item_name} are already scanned. Type the total, with the scanned ones.")
    lk.actual_verified_quantity = counted
    log(db, lk.stock_item, actor_id, "LOT_COUNTED", 0, gp.id,
        f"{counted} of {int(lk.linked_quantity or 0)} counted {'in' if inward else 'onto the truck'} on {token(gp.id)}{(' by ' + who) if who else ''}.")
    db.flush()
    return {"ok": True, "message": f"Counted {counted}.", "progress": pass_progress(db, gp)}


def ready_to_leave(db: Session, gp: GatePass) -> Optional[str]:
    """None when an outbound truck may leave; otherwise what is still missing.
    Loading must be finished by the in-charge. Everything already loaded (or old goods without any stickers) counts as finished."""
    if getattr(gp, "loaded_at", None):
        return None
    prog = pass_progress(db, gp)
    needs = [r for r in prog["items"] if r["has_box_stickers"] or r.get("qr_mode") == "LOT"]
    if not needs or all(r["scanned"] >= r["quantity"] for r in needs):
        gp.loaded_at = datetime.utcnow()
        return None
    left = sum(max(0, r["quantity"] - r["scanned"]) for r in needs)
    return f"The in-charge has not finished loading {token(gp.id)} ({left} still to load)."


def finish_loading(db: Session, gp: GatePass, actor_id: Optional[int], short_reason: str = "", who: str = "") -> dict:
    """Outbound: the in-charge says loading is finished. Only then may the guard let the truck out.
    If fewer were loaded than the pass says, a reason is needed and the pass is reduced to what was loaded."""
    if (gp.pass_type or "").upper() != "OUTWARD":
        raise HTTPException(status_code=400, detail="Only a going-out pass is loaded.")
    if (gp.status or "").upper() != "PENDING":
        raise HTTPException(status_code=400, detail=f"{token(gp.id)} is already {str(gp.status).lower()}.")
    from backend.services.handling import not_after_paid
    not_after_paid(db, gp)
    prog = pass_progress(db, gp)
    short = [r for r in prog["items"] if r["scanned"] < r["quantity"]]
    reason = (short_reason or "").strip()
    if short and len(reason) < 3:
        left = sum(r["quantity"] - r["scanned"] for r in short)
        raise HTTPException(status_code=400, detail=(
            f"{left} still to load. Load them, or write why the truck leaves with fewer."))
    for r in short:  # the truck leaves with what was loaded; the rest stays free in storage
        lk = db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id,
                                                GatePassStockLink.stock_item_id == r["stock_item_id"]).first()
        if lk:
            lk.actual_verified_quantity = r["scanned"]
            lk.linked_quantity = r["scanned"]
    gp.loaded_at = datetime.utcnow()
    note = f"Loading finished on {token(gp.id)}{(' by ' + who) if who else ''}" + (f" with fewer: {reason}" if short else "")
    gp.remarks = f"{gp.remarks or ''} | {note}".strip(" |")[:1000]
    for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all():
        if lk.stock_item:
            log(db, lk.stock_item, actor_id, "LOADING_FINISHED", 0, gp.id, note + ".")
    from backend.services.push_service import queue_push
    queue_push(db, f"{token(gp.id)}: loading finished", f"{gp.vehicle_plate} may leave. Check it and let it out.",
               site_id=gp.warehouse_id, data={"kind": "pass", "id": gp.id})
    db.flush()
    return {"message": "Loading finished. The guard can let the truck out now.", "progress": pass_progress(db, gp)}


# ------------------------------------------------------------------ one record of the truth
def sync_totals(db: Session, item: StockItem):
    """Work the totals out from the boxes/lots and the open going-out passes, so they can never disagree.
    Only for entries on the new rules (units_version >= 1); old entries wait for the admin clean-up."""
    if int(getattr(item, "units_version", 0) or 0) < 1:
        return
    rows = box_query(db, item).all()
    exp = sum(_q(u) for u in rows if u.status == "EXPECTED")
    on_hand = sum(_q(u) for u in rows if u.status in IN_STORE + ("LOADED",))
    gone = sum(_q(u) for u in rows if u.status == "DISPATCHED")
    reserved = 0
    for lk in (db.query(GatePassStockLink).join(GatePass, GatePassStockLink.gate_pass_id == GatePass.id)
               .filter(GatePassStockLink.stock_item_id == item.id, GatePass.pass_type == "OUTWARD", GatePass.status == "PENDING").all()):
        reserved += int(lk.linked_quantity or 0)
    reserved = min(reserved, on_hand)
    vals = {"expected_quantity": exp, "reserved_quantity": reserved, "total_quantity": on_hand - reserved, "dispatched_quantity": gone}
    for k, v in vals.items():
        if int(getattr(item, k) or 0) != v:
            setattr(item, k, v)
    refresh_status(item)


def health(db: Session, item: StockItem) -> dict:
    """Do the totals match the boxes/lots? Used by the admin clean-up."""
    rows = box_query(db, item).all()
    exp = sum(_q(u) for u in rows if u.status == "EXPECTED")
    on_hand = sum(_q(u) for u in rows if u.status in IN_STORE + ("LOADED",))
    gone = sum(_q(u) for u in rows if u.status == "DISPATCHED")
    t_on_hand = int(item.total_quantity or 0) + int(item.reserved_quantity or 0)
    ok = exp == int(item.expected_quantity or 0) and on_hand == t_on_hand and gone == int(item.dispatched_quantity or 0)
    return {"stock_item_id": item.id, "sku_code": item.sku_code, "item_name": item.item_name, "client_id": item.client_id,
            "warehouse_id": item.warehouse_id, "ok": ok, "on_new_rules": int(getattr(item, "units_version", 0) or 0) >= 1,
            "totals": {"expected": int(item.expected_quantity or 0), "in_storage": t_on_hand, "gone_out": int(item.dispatched_quantity or 0)},
            "boxes": {"expected": exp, "in_storage": on_hand, "gone_out": gone}}


def fix_to_new_rules(db: Session, item: StockItem) -> dict:
    """One-time clean-up: trust the current totals once, make the boxes match them, then switch the entry to the
    new rules so from now on the totals are worked out from the boxes."""
    before = health(db, item)
    ensure_box_units(db, item)
    db.flush()
    # boxes beyond what the totals say: extra in-storage boxes become MISSING, extra expected ones are removed
    on_hand_need = int(item.total_quantity or 0) + int(item.reserved_quantity or 0)
    extra_in = units_sum(db, item, IN_STORE) + units_sum(db, item, ("LOADED",)) - on_hand_need
    if extra_in > 0:
        move_units(db, item, IN_STORE, "MISSING", extra_in)
    extra_exp = units_sum(db, item, ("EXPECTED",)) - int(item.expected_quantity or 0)
    if extra_exp > 0:
        want = int(item.expected_quantity or 0)
        item.expected_quantity = want + extra_exp  # the number as the boxes say, then drop the extra boxes
        set_expected(db, item, want)
    item.units_version = 1
    db.flush()
    sync_totals(db, item)
    return {"before": before, "after": health(db, item)}


def _register_sync_hook():
    from sqlalchemy import event
    from sqlalchemy.orm import Session as _S

    @event.listens_for(_S, "before_flush")
    def _collect(session, ctx, instances):
        if session.info.get("stock_syncing"):
            return
        ids = session.info.setdefault("stock_sync_ids", set())
        dirty = [o for o in session.dirty if session.is_modified(o, include_collections=False)]
        for obj in list(session.new) + dirty + list(session.deleted):
            if isinstance(obj, StockItem) and obj.id:
                ids.add(obj.id)
            elif isinstance(obj, (InventoryUnit, GatePassStockLink)) and getattr(obj, "stock_item_id", None):
                ids.add(obj.stock_item_id)
            elif isinstance(obj, GatePass) and obj.id:
                with session.no_autoflush:
                    for lk in session.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == obj.id).all():
                        ids.add(lk.stock_item_id)

    @event.listens_for(_S, "after_flush_postexec")
    def _sync(session, ctx):
        ids = session.info.pop("stock_sync_ids", set())
        if not ids or session.info.get("stock_syncing"):
            return
        session.info["stock_syncing"] = True
        try:
            for sid in ids:
                item = session.get(StockItem, sid)
                if item is not None and item not in session.deleted and int(getattr(item, "units_version", 0) or 0) >= 1:
                    with session.no_autoflush:
                        sync_totals(session, item)
        finally:
            session.info["stock_syncing"] = False


_register_sync_hook()
