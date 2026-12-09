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
        status=status, bay_rack_location=item.bay_rack_location or "Zone A / Bay-1", box_index=idx, is_group=False,
        checked_in_at=datetime.utcnow() if status in IN_STORE else None,
    )
    db.add(u)
    return u


def _check_box_cap(n: int):
    if n > MAX_BOXES_PER_ENTRY:
        raise HTTPException(status_code=400, detail=f"Too many boxes in one entry ({n}). Split it into entries of at most {MAX_BOXES_PER_ENTRY}.")


def add_expected(db: Session, item: StockItem, qty: int, wt: Optional[float] = None) -> int:
    """The client declares more goods coming: they wait as 'expected' with one EXPECTED box QR each."""
    qty = int(qty or 0)
    if qty <= 0:
        return 0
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
    if drop:
        rows = (box_query(db, item).filter(InventoryUnit.status == "EXPECTED")
                .order_by(InventoryUnit.box_index.desc().nullslast(), InventoryUnit.id.desc()).limit(drop).all())
        for u in rows:
            db.delete(u)
        item.expected_quantity = new_expected
    refresh_status(item)


def ensure_box_units(db: Session, item: StockItem, wt: Optional[float] = None) -> int:
    """Old stock (or the old one-master-QR batches) gets one QR per box, matching its numbers. Returns boxes made."""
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
                          status="IN_STORAGE", bay_rack_location=item.bay_rack_location or "Zone A / Bay-1",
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
    item.verification_status = "VERIFIED_IN_STORAGE" if on_hand > 0 or int(item.expected_quantity or 0) == 0 and int(item.dispatched_quantity or 0) > 0 \
        else "PENDING_DOCK_VERIFICATION"


def log(db, item, actor_id, kind, delta, gp_id=None, remarks=""):
    db.add(StockMovementLog(stock_item_id=item.id, booking_id=item.booking_id, warehouse_id=item.warehouse_id,
                            client_id=item.client_id, actor_user_id=actor_id, movement_type=kind, quantity_delta=int(delta),
                            balance_after=int(item.total_quantity or 0), gate_pass_id=gp_id, remarks=(remarks or "")[:1000]))


def _set_box_status(db, item, from_statuses, to_status, n, gp_id=None, field=None):
    if n <= 0:
        return 0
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
    moved = _set_box_status(db, item, ("EXPECTED",), "IN_STORAGE", min(counted, part), gp_id, "in")
    if counted > moved:  # extra goods nobody declared: they still need a QR each
        idx = _next_index(db, item)
        for i in range(counted - moved):
            u = _new_box(db, item, idx + i, "IN_STORAGE")
            u.inbound_gate_pass_id = gp_id
    if part > counted:
        _set_box_status(db, item, ("EXPECTED",), "MISSING", part - counted)
    refresh_status(item)
    log(db, item, actor_id, "INWARD_VERIFIED", counted, gp_id,
        note or f"Checked in {counted} of {part} expected" + (f" on {token(gp_id)}" if gp_id else "") + ".")
    return counted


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
        scanned = box_query(db, st).filter(col == gp.id).count()
        has_boxes = box_query(db, st).filter(InventoryUnit.status.in_(LIVE)).count() > 0
        rows.append({"stock_item_id": st.id, "item_name": st.item_name, "sku_code": st.sku_code,
                     "quantity": int(lk.linked_quantity or 0), "scanned": scanned, "has_box_stickers": has_boxes})
    need = sum(r["quantity"] for r in rows)
    done = sum(r["scanned"] for r in rows)
    return {"pass_id": gp.id, "pass_token": token(gp.id), "direction": "IN" if inward else "OUT", "status": gp.status,
            "arrived": bool(gp.arrived_at), "items": rows, "quantity": need, "scanned": done,
            "box_scan_possible": any(r["has_box_stickers"] for r in rows), "all_scanned": need > 0 and done >= need}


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
    links = {lk.stock_item_id: lk for lk in db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).all()}
    if st.id not in links:
        owner_note = "another client" if st.client_id != gp.client_id else "a different stock entry"
        return {"ok": False, "reason": "NOT_ON_PASS", "code": label,
                "message": f"This box is {owner_note}'s ({st.item_name}). It is not on {token(gp.id)}. "
                           + ("Put it aside and tell the driver." if inward else "Take it off the truck.")}
    if u.status == "VOID":
        return {"ok": False, "reason": "VOID", "code": label, "message": "This sticker was replaced by a reprint. Use the new sticker."}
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
    """Close the inward check for one stock entry on a completed pass. Box scans win over typed counts."""
    st = lk.stock_item
    linked = int(lk.linked_quantity or 0)
    scanned = box_query(db, st).filter(InventoryUnit.inbound_gate_pass_id == gp.id).count()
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
