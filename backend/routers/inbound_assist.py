"""
Inbound by the warehouse in-charge.

A client who has no time to arrange an inbound can ask the in-charge of their leased warehouse to do it.
The client sends what is coming (goods, quantity, expected date, supplier, truck if known) and the papers
(invoice, challan, packing list). The in-charge accepts it and issues the INWARD gate pass for the client.

Client:     POST /api/inbound-assist            GET /api/inbound-assist/mine     POST /api/inbound-assist/{id}/cancel
In-charge:  GET  /api/inbound-assist/site       POST /{id}/accept   POST /{id}/issue-pass   POST /{id}/reject
"""
import json
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles
from backend.database import get_db
from backend.models import (
    BookingStatus, GatePass, InboundAssistRequest, InventoryUnitType, User, UserRole, Warehouse,
    WarehouseInchargeAssignment, WarehouseRequest,
)
from backend.routers.incharge import incharge_site_ids
from backend.services.notification_sla_service import create_client_notification, notify_superadmins

router = APIRouter(prefix="/api/inbound-assist", tags=["Inbound by In-charge"])

CLIENT = [UserRole.COMMERCIAL_CLIENT]
INCHARGE = [UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN]
LEASED = (BookingStatus.ACTIVE_LEASED, BookingStatus.APPROVED_CONTRACT_DISPATCHED)


class AssistDoc(BaseModel):
    name: Optional[str] = None
    url: str


class AssistCreate(BaseModel):
    warehouse_id: int
    goods_description: str = Field(..., min_length=2)
    quantity: int = Field(default=1, ge=1)
    unit_type: Optional[str] = "CARTOON"
    declared_value_npr: Optional[float] = None
    expected_date: Optional[str] = None
    supplier_name: Optional[str] = None
    supplier_phone: Optional[str] = None
    supplier_address: Optional[str] = None
    vehicle_plate: Optional[str] = None
    driver_name: Optional[str] = None
    driver_phone: Optional[str] = None
    documents: Optional[List[AssistDoc]] = None
    notes: Optional[str] = None


class IssuePass(BaseModel):
    vehicle_plate: Optional[str] = None
    driver_name: Optional[str] = None
    driver_phone: Optional[str] = None
    quantity: Optional[int] = None
    note: Optional[str] = None


class NoteBody(BaseModel):
    note: Optional[str] = None


def _clean(v):
    v = (v or "").strip()
    return v or None


def _row(r: InboundAssistRequest) -> dict:
    try:
        docs = json.loads(r.documents_json or "[]")
    except Exception:
        docs = []
    return {
        "id": r.id,
        "ref": f"INB-{r.id:04d}",
        "warehouse_id": r.warehouse_id,
        "warehouse_title": r.warehouse.title if r.warehouse else f"Warehouse #{r.warehouse_id}",
        "booking_id": r.booking_id,
        "client_id": r.client_id,
        "client_name": (r.client.company_name or r.client.full_name) if r.client else "",
        "client_phone": r.client.phone_number if r.client else None,
        "goods_description": r.goods_description,
        "quantity": r.quantity,
        "unit_type": r.unit_type,
        "unit_label": {"CARTOON": "cartons", "PALLET": "pallets", "CONTAINER": "containers"}.get(r.unit_type or "", "units"),
        "declared_value_npr": r.declared_value_npr,
        "expected_date": r.expected_date,
        "supplier_name": r.supplier_name,
        "supplier_phone": r.supplier_phone,
        "supplier_address": r.supplier_address,
        "vehicle_plate": r.vehicle_plate,
        "driver_name": r.driver_name,
        "driver_phone": r.driver_phone,
        "documents": docs,
        "notes": r.notes,
        "status": r.status,
        "incharge_note": r.incharge_note,
        "gate_pass_id": r.gate_pass_id,
        "pass_token": f"GP-2083-{r.gate_pass_id:04d}" if r.gate_pass_id else None,
        "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M") if r.updated_at else "",
    }


def _site_incharges(db: Session, warehouse_id: int) -> list:
    ids = {a.incharge_id for a in db.query(WarehouseInchargeAssignment).filter(
        WarehouseInchargeAssignment.warehouse_id == warehouse_id,
        WarehouseInchargeAssignment.is_active == True,  # noqa: E712
    ).all()}
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if wh and wh.audited_by_incharge_id:
        ids.add(wh.audited_by_incharge_id)
    return sorted(ids)


def _for_incharge(db: Session, user: User, req_id: int) -> InboundAssistRequest:
    r = db.query(InboundAssistRequest).filter(InboundAssistRequest.id == req_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Request not found.")
    if user.role != UserRole.SUPERADMIN and r.warehouse_id not in incharge_site_ids(db, user):
        raise HTTPException(status_code=403, detail="This request is for a warehouse you do not look after.")
    return r


# ---------------------------------------------------------------- client
@router.post("")
def create_request(payload: AssistCreate, current_user: User = Depends(require_roles(CLIENT)),
                   db: Session = Depends(get_db)):
    lease = (db.query(WarehouseRequest)
             .filter(WarehouseRequest.client_id == current_user.id,
                     WarehouseRequest.warehouse_id == payload.warehouse_id,
                     WarehouseRequest.status.in_(LEASED))
             .order_by(WarehouseRequest.id.desc()).first())
    if not lease:
        raise HTTPException(status_code=400, detail="You can ask the in-charge only for a warehouse you have leased.")
    # Same insurance rule as any inbound: the first goods need an insurance request first.
    from backend.services.insurance_cover import check_inbound
    warning = check_inbound(db, current_user.id, payload.warehouse_id, payload.quantity, payload.declared_value_npr or 0)

    docs = [{"name": (d.name or "Document").strip()[:120], "url": d.url.strip()} for d in (payload.documents or []) if d.url and d.url.strip()]
    unit = (payload.unit_type or "CARTOON").upper()
    if unit not in {u.value for u in InventoryUnitType}:
        unit = "CARTOON"
    r = InboundAssistRequest(
        client_id=current_user.id, warehouse_id=payload.warehouse_id, booking_id=lease.id,
        goods_description=payload.goods_description.strip()[:2000], quantity=payload.quantity, unit_type=unit,
        declared_value_npr=payload.declared_value_npr, expected_date=_clean(payload.expected_date),
        supplier_name=_clean(payload.supplier_name), supplier_phone=_clean(payload.supplier_phone),
        supplier_address=_clean(payload.supplier_address), vehicle_plate=(_clean(payload.vehicle_plate) or "").upper() or None,
        driver_name=_clean(payload.driver_name), driver_phone=_clean(payload.driver_phone),
        documents_json=json.dumps(docs), notes=_clean(payload.notes), status="REQUESTED",
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    wh_title = r.warehouse.title if r.warehouse else "your warehouse"
    who = current_user.company_name or current_user.full_name
    incharges = _site_incharges(db, r.warehouse_id)
    for uid in incharges:
        create_client_notification(
            db, user_id=uid, event_type="INBOUND_ASSIST",
            title=f"Inbound request INB-{r.id:04d} from {who}",
            message=f"{r.quantity} {unit.lower()}(s): {r.goods_description[:120]}. Expected {r.expected_date or 'soon'} at {wh_title}. "
                    f"{len(docs)} document(s) attached. Please arrange the gate pass.",
            related_type="INBOUND_ASSIST", related_id=r.id,
        )
    if not incharges:
        notify_superadmins(db, event_type="ADMIN_INBOUND_ASSIST", title=f"Inbound request INB-{r.id:04d}: no in-charge at {wh_title}",
                           message=f"{who} asked for help with an inbound, but {wh_title} has no in-charge assigned.",
                           related_type="INBOUND_ASSIST", related_id=r.id)
    create_client_notification(
        db, user_id=current_user.id, event_type="INBOUND_ASSIST",
        title=f"Sent to the in-charge: INB-{r.id:04d}",
        message=f"The in-charge of {wh_title} will arrange the inbound gate pass and tell you when it is ready.",
        related_type="INBOUND_ASSIST", related_id=r.id,
    )
    db.commit()
    return {"message": f"Request INB-{r.id:04d} sent to the warehouse in-charge.", "request": _row(r),
            "insurance_warning": warning}


@router.get("/mine")
def my_requests(current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    rows = (db.query(InboundAssistRequest).filter(InboundAssistRequest.client_id == current_user.id)
            .order_by(InboundAssistRequest.id.desc()).limit(100).all())
    return [_row(r) for r in rows]


@router.post("/{req_id}/cancel")
def cancel_request(req_id: int, current_user: User = Depends(require_roles(CLIENT)), db: Session = Depends(get_db)):
    r = db.query(InboundAssistRequest).filter(InboundAssistRequest.id == req_id,
                                              InboundAssistRequest.client_id == current_user.id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Request not found.")
    if r.status not in ("REQUESTED", "ACCEPTED"):
        raise HTTPException(status_code=400, detail="This request can no longer be cancelled.")
    r.status = "CANCELLED"
    r.updated_at = datetime.utcnow()
    if r.incharge_id:
        create_client_notification(db, user_id=r.incharge_id, event_type="INBOUND_ASSIST",
                                   title=f"Inbound request INB-{r.id:04d} cancelled",
                                   message="The client cancelled this inbound request.",
                                   related_type="INBOUND_ASSIST", related_id=r.id)
    db.commit()
    return {"message": f"INB-{r.id:04d} cancelled."}


# ---------------------------------------------------------------- in-charge
@router.get("/site")
def site_requests(status: Optional[str] = None, current_user: User = Depends(require_roles(INCHARGE)),
                  db: Session = Depends(get_db)):
    q = db.query(InboundAssistRequest)
    if current_user.role != UserRole.SUPERADMIN:
        q = q.filter(InboundAssistRequest.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    if status == "OPEN":
        q = q.filter(InboundAssistRequest.status.in_(["REQUESTED", "ACCEPTED"]))
    elif status:
        q = q.filter(InboundAssistRequest.status == status.upper())
    return [_row(r) for r in q.order_by(InboundAssistRequest.id.desc()).limit(200).all()]


@router.post("/{req_id}/accept")
def accept_request(req_id: int, body: NoteBody = NoteBody(), current_user: User = Depends(require_roles(INCHARGE)),
                   db: Session = Depends(get_db)):
    r = _for_incharge(db, current_user, req_id)
    if r.status != "REQUESTED":
        raise HTTPException(status_code=400, detail=f"Request is already {r.status.lower().replace('_', ' ')}.")
    r.status = "ACCEPTED"
    r.incharge_id = current_user.id
    r.incharge_note = _clean(body.note) or r.incharge_note
    r.updated_at = datetime.utcnow()
    create_client_notification(db, user_id=r.client_id, event_type="INBOUND_ASSIST",
                               title=f"In-charge is arranging INB-{r.id:04d}",
                               message=f"{current_user.full_name} ({current_user.phone_number or ''}) accepted your inbound request."
                                       + (f" Note: {r.incharge_note}" if r.incharge_note else ""),
                               related_type="INBOUND_ASSIST", related_id=r.id)
    db.commit()
    return {"message": f"INB-{r.id:04d} accepted.", "request": _row(r)}


@router.post("/{req_id}/issue-pass")
def issue_pass(req_id: int, body: IssuePass, current_user: User = Depends(require_roles(INCHARGE)),
               db: Session = Depends(get_db)):
    r = _for_incharge(db, current_user, req_id)
    if r.status not in ("REQUESTED", "ACCEPTED"):
        raise HTTPException(status_code=400, detail=f"Request is already {r.status.lower().replace('_', ' ')}.")
    plate = (_clean(body.vehicle_plate) or r.vehicle_plate or "TO BE CONFIRMED").upper()
    driver = _clean(body.driver_name) or r.driver_name or "Supplier driver"
    phone = _clean(body.driver_phone) or r.driver_phone or r.supplier_phone
    qty = int(body.quantity or r.quantity or 1)
    gp = GatePass(
        warehouse_id=r.warehouse_id, client_id=r.client_id, incharge_id=current_user.id, booking_id=r.booking_id,
        pass_type="INWARD", vehicle_plate=plate[:50], driver_name=driver[:255], driver_phone=phone,
        unit_type=InventoryUnitType(r.unit_type) if r.unit_type in {u.value for u in InventoryUnitType} else InventoryUnitType.CARTOON,
        invoice_urls_json=json.dumps([d["url"] for d in json.loads(r.documents_json or "[]") if d.get("url")]) or None,
        scanned_units_count=max(1, qty), status="PENDING", expires_at=datetime.utcnow() + timedelta(hours=72),
        remarks=(f"INBOUND ARRANGED BY IN-CHARGE (INB-{r.id:04d}): {r.goods_description}"
                 + (f" | Supplier: {r.supplier_name} {r.supplier_phone or ''}" if r.supplier_name else ""))[:500],
    )
    db.add(gp)
    db.commit()
    db.refresh(gp)
    # Goods the client listed with "Send goods in" go on this pass, so the in-charge can receive them box by box.
    try:
        ids = json.loads(r.stock_item_ids_json or "[]")
    except Exception:
        ids = []
    if ids:
        from backend.models import GatePassStockLink, StockItem
        for st in db.query(StockItem).filter(StockItem.id.in_(ids), StockItem.client_id == r.client_id).all():
            if int(st.expected_quantity or 0) > 0:
                db.add(GatePassStockLink(gate_pass_id=gp.id, stock_item_id=st.id, direction="INWARD",
                                         linked_quantity=int(st.expected_quantity or 0), lock_active=True))
        db.commit()
    r.status = "PASS_ISSUED"
    r.incharge_id = r.incharge_id or current_user.id
    r.gate_pass_id = gp.id
    r.vehicle_plate, r.driver_name, r.driver_phone = plate, driver, phone
    if _clean(body.note):
        r.incharge_note = body.note.strip()
    r.updated_at = datetime.utcnow()
    create_client_notification(db, user_id=r.client_id, event_type="GATE_PASS_UPDATE",
                               title=f"Inbound gate pass ready: GP-2083-{gp.id:04d}",
                               message=f"The in-charge issued the inbound gate pass for INB-{r.id:04d} ({qty} units, vehicle {plate}). "
                                       "Share the QR with the driver if needed.",
                               related_type="GATE_PASS", related_id=gp.id)
    db.commit()
    return {"message": f"Gate pass GP-2083-{gp.id:04d} issued for INB-{r.id:04d}.", "gate_pass_id": gp.id,
            "pass_token": f"GP-2083-{gp.id:04d}", "request": _row(r)}


@router.post("/{req_id}/reject")
def reject_request(req_id: int, body: NoteBody, current_user: User = Depends(require_roles(INCHARGE)),
                   db: Session = Depends(get_db)):
    r = _for_incharge(db, current_user, req_id)
    if r.status not in ("REQUESTED", "ACCEPTED"):
        raise HTTPException(status_code=400, detail=f"Request is already {r.status.lower().replace('_', ' ')}.")
    note = _clean(body.note)
    if not note:
        raise HTTPException(status_code=400, detail="Tell the client why (e.g. papers missing).")
    r.status = "REJECTED"
    r.incharge_id = r.incharge_id or current_user.id
    r.incharge_note = note
    r.updated_at = datetime.utcnow()
    create_client_notification(db, user_id=r.client_id, event_type="INBOUND_ASSIST",
                               title=f"In-charge could not arrange INB-{r.id:04d}",
                               message=f"Reason: {note}", related_type="INBOUND_ASSIST", related_id=r.id)
    db.commit()
    return {"message": f"INB-{r.id:04d} returned to the client.", "request": _row(r)}
