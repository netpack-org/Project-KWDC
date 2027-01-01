"""
Stock rework (agreed with the business owner 2026-12-12).

- "Send goods in": one form makes the stock entries AND the inbound gate pass (own truck, KTM-WDC truck or ask the in-charge).
- "Send goods out": one form makes one outbound gate pass for several items.
- Journey of one stock entry, with insurance cover and whether it can still be deleted.
- "Report a problem" (damaged / missing / extra): stock changes only when admin approves.
- In-charge: count a lot, finish loading (only then may the guard let the truck out).
- Admin: stock health check and one-time clean-up to the new rules.
"""
import json
import re
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, require_user
from backend.database import get_db
from backend.models import (
    GatePass, GatePassStockLink, InboundAssistRequest, InventoryUnit, InventoryUnitType, StockDeletionLog, StockItem,
    StockMovementLog, StockProblem, User, UserRole, Warehouse, WarehouseInchargeAssignment,
)
from backend.services import handling
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(tags=["Stock flow"])

CLIENT = [UserRole.COMMERCIAL_CLIENT]
INCHARGE = [UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN]
DEAD = ("REJECTED", "CANCELLED", "EXPIRED")


def _tok(gp_id: int) -> str:
    return f"GP-2083-{gp_id:04d}"


def _role(u: User) -> str:
    return u.role.value if hasattr(u.role, "value") else str(u.role)


def _site_incharges(db: Session, warehouse_id: int) -> list:
    return [a.incharge_id for a in db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.warehouse_id == warehouse_id, WarehouseInchargeAssignment.is_active == True).all()]  # noqa: E712


def _can_see_item(db: Session, user: User, item: StockItem) -> bool:
    if user.role == UserRole.SUPERADMIN:
        return True
    if user.role == UserRole.COMMERCIAL_CLIENT:
        return item.client_id == user.id
    if user.role == UserRole.WAREHOUSE_INCHARGE:
        from backend.routers.incharge import incharge_site_ids
        return item.warehouse_id in incharge_site_ids(db, user)
    return False


# ---------------------------------------------------------------------------------------------
# Delete rule
# ---------------------------------------------------------------------------------------------
def delete_check(db: Session, item: StockItem) -> dict:
    """A client may delete or correct an entry until the truck arrives or anything is checked in."""
    live = (db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id,
                                           ~InventoryUnit.status.in_(("EXPECTED", "VOID"))).first())
    if live or int(item.total_quantity or 0) or int(item.reserved_quantity or 0) or int(item.dispatched_quantity or 0):
        return {"can_delete": False, "reason": "These goods are checked in. Use Report a problem if something is wrong.", "drop_links": []}
    drop = []
    for lk in db.query(GatePassStockLink).filter(GatePassStockLink.stock_item_id == item.id).all():
        gp = lk.gate_pass
        st = (gp.status or "PENDING").upper() if gp else "CANCELLED"
        if st in DEAD:
            continue
        if gp and st == "PENDING" and (gp.pass_type or "").upper() == "INWARD" and not gp.arrived_at:
            drop.append(lk)
            continue
        return {"can_delete": False, "reason": f"The truck on {_tok(gp.id)} has already arrived. Use Report a problem instead.",
                "drop_links": []}
    return {"can_delete": True, "reason": "", "drop_links": drop}


def delete_stock_entry(db: Session, item: StockItem, actor: User) -> dict:
    chk = delete_check(db, item)
    if not chk["can_delete"]:
        raise HTTPException(status_code=409, detail=chk["reason"])
    cancelled = []
    for lk in chk["drop_links"]:
        gp = lk.gate_pass
        db.delete(lk)
        db.flush()
        if gp and not db.query(GatePassStockLink).filter(GatePassStockLink.gate_pass_id == gp.id).first():
            gp.status = "CANCELLED"
            gp.remarks = f"{gp.remarks or ''} | Cancelled: its only stock entry was deleted by the client".strip(" |")[:1000]
            cancelled.append(_tok(gp.id))
    snap = {"sku_code": item.sku_code, "item_name": item.item_name, "expected_quantity": int(item.expected_quantity or 0),
            "unit_value_npr": item.unit_value_npr, "qr_mode": getattr(item, "qr_mode", "BOX"),
            "inward_date": item.inward_date.isoformat() if item.inward_date else None, "cancelled_passes": cancelled,
            "deleted_by": actor.id}
    db.add(StockDeletionLog(client_id=item.client_id, warehouse_id=item.warehouse_id, sku_code=item.sku_code,
                            item_name=item.item_name, snapshot_json=json.dumps(snap)))
    for r in db.query(InboundAssistRequest).filter(InboundAssistRequest.client_id == item.client_id,
                                                   InboundAssistRequest.stock_item_ids_json.isnot(None)).all():
        try:
            ids = [i for i in json.loads(r.stock_item_ids_json or "[]") if i != item.id]
            r.stock_item_ids_json = json.dumps(ids)
        except Exception:
            pass
    db.query(StockProblem).filter(StockProblem.stock_item_id == item.id).delete()
    db.query(StockMovementLog).filter(StockMovementLog.stock_item_id == item.id).delete()
    db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id).delete()
    sku = item.sku_code
    db.delete(item)
    db.commit()
    msg = f"Stock entry {sku} deleted."
    if cancelled:
        msg += f" Gate pass {', '.join(cancelled)} was cancelled because nothing is left on it."
    return {"message": msg, "cancelled_passes": cancelled}


# ---------------------------------------------------------------------------------------------
# Send goods in
# ---------------------------------------------------------------------------------------------
NO_NAME = "Name not given"


class SendInItem(BaseModel):
    stock_item_id: Optional[int] = None       # add more of an entry that is not on a pass yet
    use_registered: bool = False              # send in goods registered earlier (Register stock), as they are
    item_name: Optional[str] = None
    category: Optional[str] = "General Merchandise"
    unit_type: InventoryUnitType = InventoryUnitType.CARTOON
    quantity: int = Field(..., gt=0)
    unit_value_npr: Optional[float] = Field(None, gt=0)  # needed so insurance cover can be worked out
    qr_mode: str = "BOX"                      # BOX or LOT
    gross_weight_kg: Optional[float] = 25.0
    bay_code: Optional[str] = None


class SendTruck(BaseModel):
    invoice_urls: Optional[List[str]] = None  # the bill of the goods: needed for every goods in
    mode: str = "OWN"                         # OWN, KTM (KTM-WDC truck), ASSIST (ask the in-charge; in only)
    vehicle_plate: Optional[str] = None
    driver_name: Optional[str] = None
    driver_phone: Optional[str] = None
    arriving: Optional[str] = None            # e.g. "Today, 2-4 pm"
    expected_date: Optional[str] = None
    supplier_name: Optional[str] = None
    supplier_phone: Optional[str] = None
    supplier_address: Optional[str] = None
    notes: Optional[str] = None
    documents: Optional[List[dict]] = None    # [{"name", "url"}] invoice / challan photos (Ask the in-charge)


class SendIn(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    items: List[SendInItem] = Field(..., min_length=1, max_length=30)
    truck: SendTruck
    handling_by: Optional[str] = None         # who unloads: WAREHOUSE or OWN


def _truck_mode(t: SendTruck, allowed) -> str:
    m = (t.mode or "OWN").upper()
    if m in ("KTM_FREIGHT", "KTM-WDC"):
        m = "KTM"
    if m not in allowed:
        raise HTTPException(status_code=400, detail=f"Truck must be one of: {', '.join(allowed)}.")
    return m


def _own_truck(t: SendTruck) -> None:
    """Own truck: the number and the driver's mobile are needed, the name is not."""
    if not (t.vehicle_plate or "").strip():
        raise HTTPException(status_code=400, detail="Enter the truck number.")
    if len(re.sub(r"\D", "", t.driver_phone or "")) < 7:
        raise HTTPException(status_code=400, detail="Enter the driver's mobile number.")


def _not_past(day: Optional[str]) -> Optional[str]:
    """The expected date as YYYY-MM-DD (also typed as 20270112). Not a day before today in Nepal. Other words are kept."""
    v = (day or "").strip()
    d = re.fullmatch(r"(\d{4})[-/. ]?(\d{2})[-/. ]?(\d{2})", v)
    if not d:
        return v or None
    v = "-".join(d.groups())
    try:
        when = datetime.strptime(v, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{v} is not a correct date.")
    if when < (datetime.utcnow() + timedelta(hours=5, minutes=45)).date():
        raise HTTPException(status_code=400, detail="The date cannot be before today.")
    return v


def _invoices(t: SendTruck) -> list:
    """An app that sends the bills as documents is fine too."""
    return need_invoices(list(t.invoice_urls or []) + [str(d.get("url") or "") for d in (t.documents or [])])


def need_invoices(urls: Optional[list]) -> list:
    """Links to the photos or PDFs of the bill. Refuses when there is none."""
    from backend.auth_utils import clean_paper_url
    urls = list(dict.fromkeys(u for u in (clean_paper_url(x) for x in urls or [] if x) if u))[:10]
    if not urls:
        raise HTTPException(status_code=400, detail="Add a photo or PDF of the invoice (bill) for these goods. Goods cannot come in without it.")
    return urls


def _clean(v: Optional[str]) -> Optional[str]:
    v = (v or "").strip()
    return v or None


@router.post("/api/warehouses/send-in")
def send_goods_in(payload: SendIn, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    from backend.routers.warehouses import create_multi_vehicle_gate_pass, log_client_inventory_stock, _get_stock_lock_info
    from backend.schemas import GatePassStockLinkInput, GatePassVehicleItem, MultiVehicleGatePassCreate, StockItemCreate
    from backend.services.insurance_cover import check_inbound
    from backend.services.stock_rules import add_expected

    handling.clean_choice(payload.handling_by)
    mode = _truck_mode(payload.truck, ("OWN", "KTM", "ASSIST"))
    t = payload.truck
    if mode == "OWN":
        _own_truck(t)
    t.expected_date = _not_past(t.expected_date)
    invoices = _invoices(t)
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    waiting = {s.id: s for s in registered_items(db, current_user.id, wh.id)}
    for it in payload.items:
        if it.use_registered:
            reg = waiting.get(it.stock_item_id)
            if not reg:
                raise HTTPException(status_code=409, detail="That registered item is already on a gate pass, or was not found. Pull down to refresh.")
            it.quantity = int(reg.expected_quantity or 0)
            it.unit_value_npr = float(reg.unit_value_npr or 0) or it.unit_value_npr
            continue
        if not it.stock_item_id and len((it.item_name or "").strip()) < 2:
            raise HTTPException(status_code=400, detail="Give every item a name.")
        if not it.unit_value_npr:
            raise HTTPException(status_code=400, detail="Enter the value of one unit for every item (needed for insurance).")
        if (it.qr_mode or "BOX").upper() not in ("BOX", "LOT"):
            raise HTTPException(status_code=400, detail="Sticker type must be BOX (every box) or LOT (one per lot).")

    total_qty = sum(int(i.quantity) for i in payload.items)
    total_value = round(sum(int(i.quantity) * float(i.unit_value_npr or 0) for i in payload.items), 2)
    insurance_warning = check_inbound(db, current_user.id, wh.id, total_qty, total_value)  # 409 for a first inbound with no insurance

    made, created_ids = [], []
    try:
        for it in payload.items:
            if it.use_registered:
                item = waiting[it.stock_item_id]
            elif it.stock_item_id:
                item = db.query(StockItem).filter(StockItem.id == it.stock_item_id, StockItem.client_id == current_user.id,
                                                  StockItem.warehouse_id == wh.id).first()
                if not item:
                    raise HTTPException(status_code=404, detail=f"Stock entry #{it.stock_item_id} not found in this warehouse.")
                if _get_stock_lock_info(db, item)["has_active_lock"]:
                    raise HTTPException(status_code=409, detail=f"{item.item_name} is already on an open gate pass. Add it as a new line instead.")
                item.unit_value_npr = it.unit_value_npr
                add_expected(db, item, int(it.quantity), it.gross_weight_kg or 25.0)
                db.commit()
            else:
                res = log_client_inventory_stock(StockItemCreate(
                    warehouse_id=wh.id, booking_id=payload.booking_id, item_name=it.item_name.strip(), category=it.category,
                    unit_type=it.unit_type, quantity=int(it.quantity), gross_weight_kg=it.gross_weight_kg or 25.0,
                    bay_code=_clean(it.bay_code), unit_value_npr=it.unit_value_npr, qr_mode=(it.qr_mode or "BOX").upper(),
                ), current_user=current_user, db=db)
                item = db.query(StockItem).filter(StockItem.id == res["stock_item_id"]).first()
                created_ids.append(item.id)
            made.append((item, int(it.quantity)))

        names = ", ".join(f"{q} {i.item_name}" for i, q in made)[:480]
        out = {"items": [{"stock_item_id": i.id, "sku_code": i.sku_code, "item_name": i.item_name, "quantity": q,
                          "qr_mode": getattr(i, "qr_mode", "BOX")} for i, q in made],
               "insurance_warning": insurance_warning}
        if mode == "ASSIST":
            from backend.routers.inbound_assist import AssistCreate, AssistDoc, create_request
            res = create_request(AssistCreate(
                warehouse_id=wh.id, goods_description=names, quantity=total_qty, unit_type=made[0][0].unit_type.value,
                declared_value_npr=total_value, expected_date=_clean(t.expected_date), supplier_name=_clean(t.supplier_name),
                supplier_phone=_clean(t.supplier_phone), supplier_address=_clean(t.supplier_address),
                vehicle_plate=_clean(t.vehicle_plate), driver_name=_clean(t.driver_name), driver_phone=_clean(t.driver_phone),
                notes=_clean(t.notes) or _clean(t.arriving),
                documents=[AssistDoc(name=str(d.get("name") or "Document"), url=str(d.get("url") or "")) for d in (t.documents or []) if d.get("url")]
                or [AssistDoc(name="Invoice", url=u) for u in invoices]),
                current_user=current_user, db=db)
            r = db.query(InboundAssistRequest).filter(InboundAssistRequest.id == res["request"]["id"]).first()
            r.stock_item_ids_json = json.dumps([i.id for i, _ in made])
            db.commit()
            return {**out, "message": f"Sent to the in-charge (INB-{r.id:04d}). They will make the gate pass; "
                                      f"stickers are ready for {len(made)} item(s).", "assist_request_id": r.id, "gate_pass_id": None}

        plate = "KTM-FREIGHT" if mode == "KTM" else t.vehicle_plate.strip().upper()
        driver = "Pending Driver" if mode == "KTM" else _clean(t.driver_name) or NO_NAME
        res = create_multi_vehicle_gate_pass(MultiVehicleGatePassCreate(
            warehouse_id=wh.id, booking_id=payload.booking_id, movement_type="INWARD", expires_hours=72, invoice_urls=invoices,
            vehicles=[GatePassVehicleItem(vehicle_plate=plate, driver_name=driver, pallet_count=total_qty,
                                          unit_type=made[0][0].unit_type, cargo_manifest=f"Send goods in: {names}",
                                          linked_stock_entries=[GatePassStockLinkInput(stock_item_id=i.id, quantity=q) for i, q in made])],
        ), current_user=current_user, db=db)
        gp_id = res["passes"][0]["gate_pass_id"]
        gp = db.query(GatePass).filter(GatePass.id == gp_id).first()
        gp.driver_phone = _clean(t.driver_phone)
        handling.choose(db, gp, payload.handling_by)
        if _clean(t.arriving):
            gp.remarks = f"{gp.remarks or ''} | Arriving: {t.arriving.strip()}".strip(" |")[:1000]
        db.commit()
        out.update({"gate_pass_id": gp_id, "pass_token": _tok(gp_id), "insurance_warning": insurance_warning or res.get("insurance_warning")})
        if mode == "KTM":
            weight = sum(q * float((it.gross_weight_kg or 25.0)) for (i, q), it in zip(made, payload.items))
            out["message"] = f"Gate pass {_tok(gp_id)} is ready. Now pick a KTM-WDC truck and its price."
            out["next"] = {"pick_vehicle": True, "gate_pass_id": gp_id, "direction": "IN", "destination_address": f"{wh.title}, {wh.municipality or ''}".strip(", "),
                           "dest_lat": wh.latitude, "dest_lng": wh.longitude, "cargo_weight_kg": round(weight, 1), "cargo_description": names}
        else:
            out["message"] = f"Gate pass {_tok(gp_id)} is ready with stickers for {len(made)} item(s). Share the pass with the driver."
        return out
    except Exception:
        db.rollback()
        for sid in created_ids:  # nothing half-made is left behind
            it = db.query(StockItem).filter(StockItem.id == sid).first()
            if it:
                db.query(StockMovementLog).filter(StockMovementLog.stock_item_id == sid).delete()
                db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == sid).delete()
                db.query(GatePassStockLink).filter(GatePassStockLink.stock_item_id == sid).delete()
                db.delete(it)
        db.commit()
        raise


# ---------------------------------------------------------------------------------------------
# Send goods out
# ---------------------------------------------------------------------------------------------
class SendOutItem(BaseModel):
    stock_item_id: int
    quantity: int = Field(..., gt=0)


class SendOut(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    items: List[SendOutItem] = Field(..., min_length=1, max_length=30)
    truck: SendTruck
    handling_by: Optional[str] = None         # who loads: WAREHOUSE or OWN
    destination_address: Optional[str] = None
    consignee_name: Optional[str] = None
    consignee_phone: Optional[str] = None
    remarks: Optional[str] = None


@router.post("/api/warehouses/send-out")
def send_goods_out(payload: SendOut, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    from backend.routers.warehouses import create_multi_vehicle_gate_pass
    from backend.schemas import GatePassStockLinkInput, GatePassVehicleItem, MultiVehicleGatePassCreate

    handling.clean_choice(payload.handling_by)
    mode = _truck_mode(payload.truck, ("OWN", "KTM"))
    t = payload.truck
    if mode == "OWN":
        _own_truck(t)
    ids = [i.stock_item_id for i in payload.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Each item can be listed only once.")
    items = []
    for i in payload.items:
        st = db.query(StockItem).filter(StockItem.id == i.stock_item_id, StockItem.client_id == current_user.id,
                                        StockItem.warehouse_id == payload.warehouse_id).first()
        if not st:
            raise HTTPException(status_code=404, detail=f"Stock entry #{i.stock_item_id} not found in this warehouse.")
        items.append((st, int(i.quantity)))
    names = ", ".join(f"{q} {s.item_name}" for s, q in items)[:480]
    dest = _clean(payload.destination_address)
    manifest = f"Send goods out: {names}" + (f" | To: {dest}" if dest else "") + (f" | {payload.remarks.strip()}" if _clean(payload.remarks) else "")
    res = create_multi_vehicle_gate_pass(MultiVehicleGatePassCreate(
        warehouse_id=payload.warehouse_id, booking_id=payload.booking_id, movement_type="OUTWARD", expires_hours=72,
        vehicles=[GatePassVehicleItem(
            vehicle_plate="KTM-FREIGHT" if mode == "KTM" else t.vehicle_plate.strip().upper(),
            driver_name="Pending Driver" if mode == "KTM" else _clean(t.driver_name) or NO_NAME,
            pallet_count=sum(q for _, q in items), unit_type=items[0][0].unit_type, cargo_manifest=manifest[:1000],
            linked_stock_entries=[GatePassStockLinkInput(stock_item_id=s.id, quantity=q) for s, q in items])],
    ), current_user=current_user, db=db)
    gp_id = res["passes"][0]["gate_pass_id"]
    gp = db.query(GatePass).filter(GatePass.id == gp_id).first()
    gp.driver_phone = _clean(t.driver_phone)
    handling.choose(db, gp, payload.handling_by)
    db.commit()
    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    out = {"gate_pass_id": gp_id, "pass_token": _tok(gp_id),
           "items": [{"stock_item_id": s.id, "item_name": s.item_name, "quantity": q} for s, q in items],
           "message": (f"{_tok(gp_id)} made. The goods are on hold now. They leave when the in-charge has loaded them "
                       "and the guard lets the truck out.")}
    if mode == "KTM":
        weight = sum(q * 25.0 for _, q in items)
        out["message"] = f"{_tok(gp_id)} made and the goods are on hold. Now pick a KTM-WDC truck and its price."
        out["next"] = {"pick_vehicle": True, "gate_pass_id": gp_id, "direction": "OUT",
                       "pickup_address": f"{wh.title}, {wh.municipality or ''}".strip(", ") if wh else "",
                       "pickup_lat": wh.latitude if wh else None, "pickup_lng": wh.longitude if wh else None,
                       "destination_address": dest, "consignee_name": _clean(payload.consignee_name),
                       "consignee_phone": _clean(payload.consignee_phone), "cargo_weight_kg": weight, "cargo_description": names}
    return out


# ---------------------------------------------------------------------------------------------
# Journey of one stock entry
# ---------------------------------------------------------------------------------------------
KIND_TEXT = {
    "INWARD_LOGGED": "Expected", "INWARD_VERIFIED": "Checked in", "UNIT_CHECKED_IN": "Checked in", "LOT_COUNTED": "Counted",
    "OUTWARD_RESERVED": "On hold", "UNIT_LOADED": "Loaded", "LOADING_FINISHED": "Loading finished",
    "OUTWARD_DISPATCHED": "Gone out", "OUTWARD_CANCELLED": "Hold released", "PROBLEM_APPROVED": "Problem fixed", "PUT_IN_PLACE": "Put in its place",
}


@router.get("/api/stock/{item_id}/journey")
def stock_journey(item_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    from backend.services.insurance_cover import unit_cover
    from backend.services.stock_rules import units_sum, IN_STORE
    item = db.query(StockItem).filter(StockItem.id == item_id).first()
    if not item or not _can_see_item(db, current_user, item):
        raise HTTPException(status_code=404, detail="Stock entry not found.")
    in_pass, out_pass = [], []
    for lk in db.query(GatePassStockLink).filter(GatePassStockLink.stock_item_id == item.id).all():
        gp = lk.gate_pass
        if not gp or (gp.status or "").upper() != "PENDING":
            continue
        row = {"gate_pass_id": gp.id, "pass_token": _tok(gp.id), "quantity": int(lk.linked_quantity or 0),
               "vehicle_plate": gp.vehicle_plate, "arrived": bool(gp.arrived_at), "loaded": bool(gp.loaded_at)}
        (in_pass if (gp.pass_type or "").upper() == "INWARD" else out_pass).append(row)
    missing = units_sum(db, item, ("MISSING",))
    damaged = units_sum(db, item, ("DAMAGED",))
    on_truck = sum(p["quantity"] for p in in_pass)
    steps = [
        {"key": "EXPECTED", "label": "Expected", "quantity": int(item.expected_quantity or 0)},
        {"key": "ON_TRUCK", "label": "On truck", "quantity": on_truck, "passes": in_pass},
        {"key": "IN_STORAGE", "label": "In storage", "quantity": int(item.total_quantity or 0) + int(item.reserved_quantity or 0)},
        {"key": "ON_HOLD", "label": "On hold", "quantity": int(item.reserved_quantity or 0), "passes": out_pass},
        {"key": "GONE_OUT", "label": "Gone out", "quantity": int(item.dispatched_quantity or 0)},
    ]
    if int(item.reserved_quantity or 0):
        at = "ON_HOLD"
    elif int(item.total_quantity or 0):
        at = "IN_STORAGE"
    elif on_truck:
        at = "ON_TRUCK"
    elif int(item.expected_quantity or 0):
        at = "EXPECTED"
    else:
        at = "GONE_OUT" if int(item.dispatched_quantity or 0) else "EXPECTED"
    events = []
    for m in (db.query(StockMovementLog).filter(StockMovementLog.stock_item_id == item.id)
              .order_by(StockMovementLog.id.desc()).limit(60).all()):
        who = db.query(User).filter(User.id == m.actor_user_id).first() if m.actor_user_id else None
        events.append({"time": (m.created_at.strftime("%Y-%m-%d %H:%M") if m.created_at else ""), "kind": m.movement_type,
                       "label": KIND_TEXT.get(m.movement_type, m.movement_type.replace("_", " ").title()),
                       "quantity": int(m.quantity_delta or 0), "text": m.remarks or "",
                       "by": (who.full_name if who else None), "pass_token": _tok(m.gate_pass_id) if m.gate_pass_id else None})
    chk = delete_check(db, item)
    problems = [{"id": p.id, "kind": p.kind, "quantity": p.quantity, "status": p.status, "note": p.note,
                 "created": p.created_at.strftime("%Y-%m-%d") if p.created_at else ""}
                for p in db.query(StockProblem).filter(StockProblem.stock_item_id == item.id).order_by(StockProblem.id.desc()).limit(20).all()]
    wh = db.query(Warehouse).filter(Warehouse.id == item.warehouse_id).first()
    return {
        "id": item.id, "sku_code": item.sku_code, "item_name": item.item_name, "warehouse_title": wh.title if wh else "",
        "bay": (item.bay_code or item.place) if item.in_bays else item.place, "uses_bays": item.in_bays, "qr_mode": getattr(item, "qr_mode", None) or "BOX",
        "unit_type": item.unit_type.value if hasattr(item.unit_type, "value") else str(item.unit_type),
        "unit_value_npr": item.unit_value_npr, "steps": steps, "at": at, "missing": missing, "damaged": damaged,
        "insurance": unit_cover(db, item), "can_delete": chk["can_delete"], "delete_reason": chk["reason"],
        "events": events, "problems": problems,
    }


# ---------------------------------------------------------------------------------------------
# Report a problem
# ---------------------------------------------------------------------------------------------
class ProblemIn(BaseModel):
    code: Optional[str] = None            # a scanned box / lot sticker
    stock_item_id: Optional[int] = None
    kind: str                             # DAMAGED, MISSING, EXTRA
    quantity: int = Field(default=1, ge=1, le=20000)
    note: Optional[str] = Field(None, max_length=1000)
    photo_url: Optional[str] = Field(None, max_length=500)


def _problem_row(db: Session, p: StockProblem) -> dict:
    st = p.stock_item
    wh = db.query(Warehouse).filter(Warehouse.id == p.warehouse_id).first()
    cl = db.query(User).filter(User.id == p.client_id).first()
    unit = db.query(InventoryUnit).filter(InventoryUnit.id == p.unit_id).first() if p.unit_id else None
    return {"id": p.id, "kind": p.kind, "quantity": p.quantity, "note": p.note, "photo_url": p.photo_url, "status": p.status,
            "stock_item_id": p.stock_item_id, "item_name": st.item_name if st else "", "sku_code": st.sku_code if st else "",
            "box": unit.serial_or_container_no if unit else None, "warehouse_title": wh.title if wh else "",
            "client_name": (cl.company_name or cl.full_name) if cl else "", "reported_by": p.reported_by_name,
            "reported_by_role": p.reported_by_role, "decision_note": p.decision_note,
            "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
            "decided_at": p.decided_at.strftime("%Y-%m-%d %H:%M") if p.decided_at else None}


@router.post("/api/stock-problems")
def report_problem(payload: ProblemIn, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    from backend.services.stock_rules import find_unit
    kind = (payload.kind or "").upper()
    if kind not in ("DAMAGED", "MISSING", "EXTRA"):
        raise HTTPException(status_code=400, detail="Pick Damaged, Missing or Extra.")
    unit = find_unit(db, payload.code) if payload.code else None
    item = unit.stock_item if unit else (db.query(StockItem).filter(StockItem.id == payload.stock_item_id).first()
                                         if payload.stock_item_id else None)
    if not item or not _can_see_item(db, current_user, item):
        raise HTTPException(status_code=404, detail="Stock entry not found.")
    qty = int(payload.quantity or 1)
    if unit and not unit.is_group and int(unit.quantity or 1) == 1:
        qty = 1
    p = StockProblem(stock_item_id=item.id, unit_id=unit.id if unit else None, client_id=item.client_id,
                     warehouse_id=item.warehouse_id, kind=kind, quantity=qty, note=(payload.note or "").strip() or None,
                     photo_url=(payload.photo_url or "").strip() or None, reported_by_user_id=current_user.id,
                     reported_by_name=current_user.full_name, reported_by_role=_role(current_user), status="OPEN")
    db.add(p)
    db.flush()
    what = f"{kind.lower()}: {qty} x {item.item_name} ({item.sku_code})" + (f", {unit.serial_or_container_no}" if unit else "")
    if current_user.id != item.client_id:
        create_client_notification(db, item.client_id, "STOCK_PROBLEM", f"Problem reported on your stock (#{p.id})",
                                   f"{current_user.full_name} reported {what}. Admin will check it; your stock changes only if approved.",
                                   "STOCK_PROBLEM", p.id)
    else:
        for uid in _site_incharges(db, item.warehouse_id):
            create_client_notification(db, uid, "STOCK_PROBLEM", f"Client reported a stock problem (#{p.id})",
                                       f"{what}. Please check it at the warehouse.", "STOCK_PROBLEM", p.id)
    notify_superadmins(db, "ADMIN_STOCK_PROBLEM", f"Stock problem #{p.id} to approve", f"{what}. Reported by {current_user.full_name}.",
                       "STOCK_PROBLEM", p.id)
    db.commit()
    return {"message": "Report sent. The client and admin are told. Stock changes only after admin approves.", "problem": _problem_row(db, p)}


@router.get("/api/stock-problems")
def list_problems(status: Optional[str] = None, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    q = db.query(StockProblem)
    if current_user.role == UserRole.COMMERCIAL_CLIENT:
        q = q.filter(StockProblem.client_id == current_user.id)
    elif current_user.role == UserRole.WAREHOUSE_INCHARGE:
        from backend.routers.incharge import incharge_site_ids
        q = q.filter(StockProblem.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    elif current_user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Not allowed.")
    if status:
        q = q.filter(StockProblem.status == status.upper())
    return [_problem_row(db, p) for p in q.order_by(StockProblem.id.desc()).limit(200).all()]


class DecideIn(BaseModel):
    approve: bool
    note: Optional[str] = Field(None, max_length=1000)


def _apply_problem(db: Session, p: StockProblem, actor_id: int):
    from backend.services.stock_rules import IN_STORE, _new_box, _new_lot, _next_index, is_lot, log, move_units
    item = p.stock_item
    qty = int(p.quantity or 1)
    unit = db.query(InventoryUnit).filter(InventoryUnit.id == p.unit_id).first() if p.unit_id else None
    new_rules = int(getattr(item, "units_version", 0) or 0) >= 1
    if p.kind in ("DAMAGED", "MISSING"):
        to = p.kind
        if unit and not is_lot(item) and not unit.is_group and unit.status in IN_STORE:
            unit.status = to
            moved = 1
        else:
            moved = move_units(db, item, IN_STORE, to, qty)
        if not new_rules:  # old entry: keep its numbers in step by hand
            item.total_quantity = max(0, int(item.total_quantity or 0) - moved)
        log(db, item, actor_id, "PROBLEM_APPROVED", -moved, None, f"Problem #{p.id} approved: {moved} {to.lower()}.")
    else:
        if is_lot(item):
            _new_lot(db, item, qty, "IN_STORAGE")
        else:
            idx = _next_index(db, item)
            for i in range(qty):
                _new_box(db, item, idx + i, "IN_STORAGE")
        if not new_rules:
            item.total_quantity = int(item.total_quantity or 0) + qty
        log(db, item, actor_id, "PROBLEM_APPROVED", qty, None, f"Problem #{p.id} approved: {qty} extra added to storage.")


@router.post("/api/admin/stock-problems/{problem_id}/decide")
def decide_problem(problem_id: int, payload: DecideIn, current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
                   db: Session = Depends(get_db)):
    p = db.query(StockProblem).filter(StockProblem.id == problem_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Report not found.")
    if p.status != "OPEN":
        raise HTTPException(status_code=400, detail=f"This report is already {p.status.lower()}.")
    if payload.approve:
        _apply_problem(db, p, current_user.id)
    p.status = "APPROVED" if payload.approve else "REJECTED"
    p.decided_by_user_id, p.decided_at = current_user.id, datetime.utcnow()
    p.decision_note = (payload.note or "").strip() or None
    item = p.stock_item
    txt = (f"Problem #{p.id} ({p.kind.lower()}, {p.quantity} x {item.item_name}) was "
           + ("approved and your stock was updated." if payload.approve else "not approved.")
           + (f" Note: {p.decision_note}" if p.decision_note else ""))
    create_client_notification(db, p.client_id, "STOCK_PROBLEM", f"Stock problem #{p.id} {p.status.lower()}", txt, "STOCK_PROBLEM", p.id)
    if p.reported_by_user_id and p.reported_by_user_id != p.client_id:
        create_client_notification(db, p.reported_by_user_id, "STOCK_PROBLEM", f"Stock problem #{p.id} {p.status.lower()}", txt,
                                   "STOCK_PROBLEM", p.id)
    db.commit()
    return {"message": f"Report #{p.id} {p.status.lower()}.", "problem": _problem_row(db, p)}


# ---------------------------------------------------------------------------------------------
# In-charge: count a lot, finish loading
# ---------------------------------------------------------------------------------------------
class LotCountIn(BaseModel):
    stock_item_id: int
    counted: int = Field(..., ge=0)


@router.post("/api/incharge/gate-passes/{pass_id}/lot-count")
def incharge_lot_count(pass_id: int, payload: LotCountIn, current_user: User = Depends(require_roles(INCHARGE)),
                       db: Session = Depends(get_db)):
    from backend.routers.incharge import _site_pass
    from backend.services.stock_rules import lot_count
    gp = _site_pass(db, current_user, pass_id)
    if (gp.pass_type or "").upper() == "INWARD" and not gp.arrived_at:
        gp.arrived_at = datetime.utcnow()
    res = lot_count(db, gp, payload.stock_item_id, payload.counted, current_user.id, current_user.full_name)
    db.commit()
    return res


class FinishLoadingIn(BaseModel):
    short_reason: Optional[str] = Field(None, max_length=300)
    handling_by: Optional[str] = None         # who really loaded, WAREHOUSE or OWN


@router.post("/api/incharge/gate-passes/{pass_id}/finish-loading")
def incharge_finish_loading(pass_id: int, payload: FinishLoadingIn = FinishLoadingIn(),
                            current_user: User = Depends(require_roles(INCHARGE)), db: Session = Depends(get_db)):
    from backend.routers.incharge import _site_pass
    from backend.services.stock_rules import finish_loading
    gp = _site_pass(db, current_user, pass_id)
    res = finish_loading(db, gp, current_user.id, payload.short_reason or "", current_user.full_name)
    charge = handling.ensure_charge(db, gp, payload.handling_by, current_user)
    due = charge.amount_npr if charge and charge.status == "DUE" else 0
    if due:
        res["message"] = f"Loading finished. Take Rs. {due:,.0f} before the truck leaves."
    res["handling_due_npr"] = due
    create_client_notification(db, gp.client_id, "GATE_PASS_UPDATE", f"{_tok(gp.id)} loaded",
                               f"Your goods on {_tok(gp.id)} are loaded on truck {gp.vehicle_plate}. "
                               + ("Pay the loading charge and the truck can leave." if due else "The guard will let it out."),
                               "GATE_PASS", gp.id)
    db.commit()
    from backend.services.stock_rules import stock_now
    now = stock_now(db, gp)
    if now and isinstance(res, dict):
        res["message"] = f"{res.get('message') or 'Loading finished.'} {now}"
    return res


# ---------------------------------------------------------------------------------------------
# Admin: stock health and one-time clean-up
# ---------------------------------------------------------------------------------------------
@router.get("/api/admin/stock-health")
def stock_health(current_user: User = Depends(require_roles([UserRole.SUPERADMIN])), db: Session = Depends(get_db)):
    from backend.services.stock_rules import health
    rows = [health(db, s) for s in db.query(StockItem).order_by(StockItem.id.asc()).all()]
    bad = [r for r in rows if not r["ok"] or not r["on_new_rules"]]
    for r in bad:
        wh = db.query(Warehouse).filter(Warehouse.id == r["warehouse_id"]).first()
        cl = db.query(User).filter(User.id == r["client_id"]).first()
        r["warehouse_title"] = wh.title if wh else ""
        r["client_name"] = (cl.company_name or cl.full_name) if cl else ""
    return {"checked": len(rows), "on_new_rules": sum(1 for r in rows if r["on_new_rules"]),
            "mismatched": sum(1 for r in rows if not r["ok"]), "to_fix": bad[:300]}


class FixIn(BaseModel):
    stock_item_ids: Optional[List[int]] = None


@router.post("/api/admin/stock-health/fix")
def stock_health_fix(payload: FixIn = FixIn(), current_user: User = Depends(require_roles([UserRole.SUPERADMIN])),
                     db: Session = Depends(get_db)):
    from backend.services.stock_rules import fix_to_new_rules
    q = db.query(StockItem)
    if payload.stock_item_ids:
        q = q.filter(StockItem.id.in_(payload.stock_item_ids))
    else:
        q = q.filter((StockItem.units_version.is_(None)) | (StockItem.units_version < 1))
    done, changed = 0, []
    for s in q.order_by(StockItem.id.asc()).limit(150).all():
        r = fix_to_new_rules(db, s)
        done += 1
        if not r["before"]["ok"]:
            changed.append({"stock_item_id": s.id, "sku_code": s.sku_code, "item_name": s.item_name,
                            "before": r["before"]["boxes"], "after": r["after"]["boxes"]})
    db.commit()
    left = db.query(StockItem).filter((StockItem.units_version.is_(None)) | (StockItem.units_version < 1)).count()
    return {"message": f"{done} stock entr{'y' if done == 1 else 'ies'} moved to the new rules" + (f"; {left} left, run again." if left else "."),
            "done": done, "left": left, "boxes_fixed": changed}


# ---------------------------------------------------------------------------------------------
# Step 1 of bringing goods in: register stock (2026-12-19)
# Register stock -> Insurance (worked out from the registered value) -> Send goods in (pick a truck).
# Registered goods wait as EXPECTED with their stickers ready; they are not on any gate pass yet.
# ---------------------------------------------------------------------------------------------
OPEN_ASSIST = ("REQUESTED", "ACCEPTED")


def _assist_item_ids(db: Session, client_id: int) -> set:
    ids = set()
    for r in db.query(InboundAssistRequest).filter(InboundAssistRequest.client_id == client_id,
                                                   InboundAssistRequest.status.in_(OPEN_ASSIST),
                                                   InboundAssistRequest.stock_item_ids_json.isnot(None)).all():
        try:
            ids.update(int(i) for i in json.loads(r.stock_item_ids_json or "[]"))
        except Exception:
            pass
    return ids


def registered_items(db: Session, client_id: int, warehouse_id: Optional[int] = None) -> list:
    """Stock the client registered that is not on a truck / gate pass yet."""
    from backend.routers.warehouses import _get_stock_lock_info
    q = db.query(StockItem).filter(StockItem.client_id == client_id, StockItem.expected_quantity > 0)
    if warehouse_id:
        q = q.filter(StockItem.warehouse_id == warehouse_id)
    busy = _assist_item_ids(db, client_id)
    return [s for s in q.order_by(StockItem.id.asc()).all()
            if s.id not in busy and not _get_stock_lock_info(db, s)["has_active_lock"]]


def registered_totals(db: Session, client_id: int, warehouse_id: int) -> dict:
    rows = registered_items(db, client_id, warehouse_id)
    qty = sum(int(s.expected_quantity or 0) for s in rows)
    value = round(sum(int(s.expected_quantity or 0) * float(s.unit_value_npr or 0) for s in rows), 2)
    return {"registered_items": len(rows), "registered_quantity": qty, "registered_value_npr": value}


def suggested_cover(cover: dict, reg_qty: int, reg_value: float) -> dict:
    """How much more insurance to ask for: stored + registered goods, less what is already covered.
    `cover` is cover_status() called with the registered goods as the extra."""
    value = max(0.0, float(cover["stored_value_npr"] or 0) - float(cover["covered_value_npr"] or 0))
    known = cover["covered_quantity"] is not None
    qty = max(0, int(cover["stored_quantity"] or 0) - int(cover["covered_quantity"] or 0)) if known or not cover["has_insurance_request"] else 0
    if value <= 0 and qty <= 0:
        return {"needed": False, "value_npr": 0, "quantity": 0}
    return {"needed": True, "value_npr": round(value or reg_value, 2), "quantity": qty or reg_qty}


class RegisterIn(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    items: List[SendInItem] = Field(..., min_length=1, max_length=30)


@router.post("/api/warehouses/stock/register")
def register_stock(payload: RegisterIn, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    from backend.routers.warehouses import log_client_inventory_stock
    from backend.schemas import StockItemCreate
    from backend.services.insurance_cover import cover_status

    wh = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not wh:
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    for it in payload.items:
        if len((it.item_name or "").strip()) < 2:
            raise HTTPException(status_code=400, detail="Give every item a name.")
        if not it.unit_value_npr:
            raise HTTPException(status_code=400, detail="Enter the value of one unit for every item (needed for insurance).")
        if (it.qr_mode or "BOX").upper() not in ("BOX", "LOT"):
            raise HTTPException(status_code=400, detail="Sticker type must be BOX (every box) or LOT (one per lot).")
    created = []
    try:
        for it in payload.items:
            res = log_client_inventory_stock(StockItemCreate(
                warehouse_id=wh.id, booking_id=payload.booking_id, item_name=it.item_name.strip(), category=it.category,
                unit_type=it.unit_type, quantity=int(it.quantity), gross_weight_kg=it.gross_weight_kg or 25.0,
                bay_code=_clean(it.bay_code), unit_value_npr=it.unit_value_npr, qr_mode=(it.qr_mode or "BOX").upper(),
            ), current_user=current_user, db=db)
            created.append(db.query(StockItem).filter(StockItem.id == res["stock_item_id"]).first())
    except Exception:
        db.rollback()
        for item in created:
            db.query(StockMovementLog).filter(StockMovementLog.stock_item_id == item.id).delete()
            db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id).delete()
            db.delete(item)
        db.commit()
        raise

    reg = registered_totals(db, current_user.id, wh.id)
    cover = cover_status(db, current_user.id, wh.id, reg["registered_quantity"], reg["registered_value_npr"])
    ask = suggested_cover(cover, reg["registered_quantity"], reg["registered_value_npr"])
    needs_insurance = bool(cover["needs_first_insurance_request"] or ask["needed"])
    names = ", ".join(f"{int(i.expected_quantity or 0)} {i.item_name}" for i in created)[:300]
    return {
        "message": f"Registered: {names}. Stickers are ready. "
                   + ("Next: insurance for these goods." if needs_insurance else "Next: send the goods in."),
        "items": [{"stock_item_id": i.id, "sku_code": i.sku_code, "item_name": i.item_name, "quantity": int(i.expected_quantity or 0),
                   "qr_mode": getattr(i, "qr_mode", "BOX")} for i in created],
        "warehouse_id": wh.id, **reg,
        "insurance": cover, "suggested_cover": ask,
        "insurance_required": bool(cover["needs_first_insurance_request"]),
        "next": "INSURANCE" if needs_insurance else "SEND_IN",
    }


@router.get("/api/warehouses/stock/registered")
def list_registered(warehouse_id: Optional[int] = None, current_user: User = Depends(require_roles(CLIENT)),
                    db: Session = Depends(get_db)):
    """Registered goods waiting for a truck, per warehouse, with the insurance position."""
    from backend.services.insurance_cover import cover_status
    rows = registered_items(db, current_user.id, warehouse_id)
    out = {}
    for s in rows:
        w = out.setdefault(s.warehouse_id, {"warehouse_id": s.warehouse_id,
                                            "warehouse_title": s.warehouse.title if s.warehouse else f"Warehouse #{s.warehouse_id}",
                                            "items": []})
        w["items"].append({"stock_item_id": s.id, "sku_code": s.sku_code, "item_name": s.item_name,
                           "quantity": int(s.expected_quantity or 0), "unit_type": s.unit_type.value if hasattr(s.unit_type, "value") else str(s.unit_type),
                           "unit_value_npr": float(s.unit_value_npr or 0), "value_npr": round(int(s.expected_quantity or 0) * float(s.unit_value_npr or 0), 2),
                           "qr_mode": getattr(s, "qr_mode", None) or "BOX"})
    for w in out.values():
        qty = sum(i["quantity"] for i in w["items"])
        value = round(sum(i["value_npr"] for i in w["items"]), 2)
        cover = cover_status(db, current_user.id, w["warehouse_id"], qty, value)
        w.update({"registered_quantity": qty, "registered_value_npr": value, "insurance": cover,
                  "suggested_cover": suggested_cover(cover, qty, value)})
    return {"warehouses": list(out.values())}


# ---------------------------------------------------------------------------------------------
# Stock statement: before -> +in / -out -> after for every check-in and every truck going out
# The balance is the goods physically in the warehouse (free + on hold). It is worked out
# backwards from today's numbers, so it always ends on what is really there now.
# ---------------------------------------------------------------------------------------------
IN_KINDS = ("INWARD_VERIFIED", "UNIT_CHECKED_IN")
OUT_KINDS = ("OUTWARD_DISPATCHED",)
FIX_KINDS = ("PROBLEM_APPROVED",)
KIND_LABEL = {"INWARD_VERIFIED": "In", "UNIT_CHECKED_IN": "In", "OUTWARD_DISPATCHED": "Out", "PROBLEM_APPROVED": "Correction"}


def _day(s: Optional[str], end=False):
    if not s:
        return None
    try:
        d = datetime.strptime(s.strip()[:10], "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must look like 2026-12-19.")
    return d.replace(hour=23, minute=59, second=59) if end else d


def _physical_moves(db: Session, item_ids: list) -> dict:
    out = {i: [] for i in item_ids}
    for m in (db.query(StockMovementLog).filter(StockMovementLog.stock_item_id.in_(item_ids or [-1]),
                                                StockMovementLog.movement_type.in_(IN_KINDS + OUT_KINDS + FIX_KINDS),
                                                StockMovementLog.quantity_delta != 0)
              .order_by(StockMovementLog.created_at.asc(), StockMovementLog.id.asc()).all()):
        out[m.stock_item_id].append(m)
    return out


def item_statement(item: StockItem, moves: list, d_from=None, d_to=None) -> dict:
    now_qty = int(item.total_quantity or 0) + int(item.reserved_quantity or 0)
    bal, lines = now_qty, []
    for m in reversed(moves):
        after = bal
        before = after - int(m.quantity_delta)
        lines.append({"id": m.id, "date": m.created_at.strftime("%Y-%m-%d %H:%M") if m.created_at else "",
                      "kind": KIND_LABEL.get(m.movement_type, "Change"), "before": before,
                      "in": int(m.quantity_delta) if m.quantity_delta > 0 else 0,
                      "out": -int(m.quantity_delta) if m.quantity_delta < 0 else 0, "after": after,
                      "gate_pass": _tok(m.gate_pass_id) if m.gate_pass_id else None, "note": m.remarks or "",
                      "_at": m.created_at})
        bal = before
    lines.reverse()
    in_period = [ln for ln in lines if (not d_from or (ln["_at"] and ln["_at"] >= d_from)) and (not d_to or (ln["_at"] and ln["_at"] <= d_to))]
    after_from = [ln for ln in lines if not d_from or (ln["_at"] and ln["_at"] >= d_from)]
    opening = after_from[0]["before"] if after_from else now_qty
    after_to = [ln for ln in lines if d_to and ln["_at"] and ln["_at"] > d_to]
    closing = after_to[0]["before"] if after_to else now_qty
    for ln in lines:
        ln.pop("_at", None)
    unit = item.unit_type.value if hasattr(item.unit_type, "value") else str(item.unit_type)
    return {"stock_item_id": item.id, "sku_code": item.sku_code, "item_name": item.item_name, "unit_type": unit,
            "warehouse_id": item.warehouse_id, "warehouse_title": item.warehouse.title if item.warehouse else "",
            "client_id": item.client_id, "opening": opening, "total_in": sum(ln["in"] for ln in in_period),
            "total_out": sum(ln["out"] for ln in in_period), "closing": closing, "now_in_warehouse": now_qty,
            "on_hold": int(item.reserved_quantity or 0), "free_to_send_out": int(item.total_quantity or 0),
            "coming_in": int(item.expected_quantity or 0), "unit_value_npr": float(item.unit_value_npr or 0),
            "starts_at_zero": bal == 0, "lines": in_period}


@router.get("/api/stock/statement")
def stock_statement(warehouse_id: Optional[int] = None, client_id: Optional[int] = None, stock_item_id: Optional[int] = None,
                    date_from: Optional[str] = None, date_to: Optional[str] = None,
                    current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Stock statement per item: opening, every check-in and truck out (before / +in / -out / after), closing.
    Clients see their own goods, in-charges their warehouses, admin everything."""
    role = current_user.role
    if role not in (UserRole.COMMERCIAL_CLIENT, UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN):
        raise HTTPException(status_code=403, detail="Stock statements are for clients, in-charges and admin.")
    q = db.query(StockItem)
    if role == UserRole.COMMERCIAL_CLIENT:
        q = q.filter(StockItem.client_id == current_user.id)
    elif role == UserRole.WAREHOUSE_INCHARGE:
        from backend.routers.incharge import incharge_site_ids
        q = q.filter(StockItem.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    if client_id and role != UserRole.COMMERCIAL_CLIENT:
        q = q.filter(StockItem.client_id == client_id)
    if warehouse_id:
        q = q.filter(StockItem.warehouse_id == warehouse_id)
    if stock_item_id:
        q = q.filter(StockItem.id == stock_item_id)
    d_from, d_to = _day(date_from), _day(date_to, end=True)
    rows = q.order_by(StockItem.warehouse_id.asc(), StockItem.item_name.asc()).limit(501).all()
    more, rows = len(rows) > 500, rows[:500]
    moves = _physical_moves(db, [s.id for s in rows])
    items = [item_statement(s, moves[s.id], d_from, d_to) for s in rows]
    if stock_item_id and not items:
        raise HTTPException(status_code=404, detail="Stock entry not found.")
    if not (stock_item_id or date_from or date_to):  # leave out entries that never had goods in and have none coming
        items = [i for i in items if i["lines"] or i["now_in_warehouse"] or i["coming_in"]]
    clients = {}
    for c in db.query(User).filter(User.id.in_({i["client_id"] for i in items} or {-1})).all():
        clients[c.id] = c.company_name or c.full_name
    for i in items:
        i["client_name"] = clients.get(i["client_id"], "")
    return {"date_from": date_from, "date_to": date_to, "items": items, "more": more,
            "totals": {"opening": sum(i["opening"] for i in items), "in": sum(i["total_in"] for i in items),
                       "out": sum(i["total_out"] for i in items), "closing": sum(i["closing"] for i in items),
                       "value_now_npr": round(sum(i["now_in_warehouse"] * i["unit_value_npr"] for i in items), 2)}}
