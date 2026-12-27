"""Loading and unloading charges: price list per warehouse, one charge per gate pass. Rules: services/handling.py"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.auth_utils import require_roles, require_user
from backend.database import get_db
from backend.models import GatePass, HandlingCharge, HandlingRate, User, UserRole, Warehouse
from backend.services import handling

router = APIRouter(prefix="/api/handling", tags=["Loading and unloading charges"])
SITE = [UserRole.WAREHOUSE_INCHARGE, UserRole.SUPERADMIN]
SETTERS = [UserRole.PROPERTY_OWNER, UserRole.SUPERADMIN]
_PRICE = dict(default=None, ge=0, le=handling.MAX_PRICE, allow_inf_nan=False)


class RatesIn(BaseModel):
    in_box: Optional[float] = Field(**_PRICE)
    in_pallet: Optional[float] = Field(**_PRICE)
    in_container: Optional[float] = Field(**_PRICE)
    out_box: Optional[float] = Field(**_PRICE)
    out_pallet: Optional[float] = Field(**_PRICE)
    out_container: Optional[float] = Field(**_PRICE)


@router.get("/warehouses")
def my_warehouses(current_user: User = Depends(require_roles(SETTERS)), db: Session = Depends(get_db)):
    """The buildings whose prices this person sets (the admin sees every building)."""
    q = db.query(Warehouse)
    if current_user.role != UserRole.SUPERADMIN:
        q = q.filter(Warehouse.owner_id == current_user.id)
    rows = {r.warehouse_id: r for r in db.query(HandlingRate).all()}
    out = []
    for w in q.order_by(Warehouse.id).all():
        r = rows.get(w.id)
        rt = {f"{s}_{k}": (getattr(r, f"{s}_{k}") if r else None) for s in ("in", "out") for k in handling.KINDS}
        out.append({"id": w.id, "title": w.title, "rates": rt, "has_prices": handling.has_prices(rt),
                    "ktm_own": not w.owner or w.owner.role == UserRole.SUPERADMIN})
    return out


@router.get("/warehouses/{warehouse_id}/rates")
def get_rates(warehouse_id: int, current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    if not db.query(Warehouse.id).filter(Warehouse.id == warehouse_id).first():
        raise HTTPException(status_code=404, detail="Warehouse not found.")
    rt = handling.rates(db, warehouse_id)
    return {"warehouse_id": warehouse_id, "rates": rt, "has_prices": handling.has_prices(rt),
            "charges_in": handling.has_prices(rt, "in"), "charges_out": handling.has_prices(rt, "out")}


@router.put("/warehouses/{warehouse_id}/rates")
def put_rates(warehouse_id: int, payload: RatesIn, current_user: User = Depends(require_roles(SETTERS)), db: Session = Depends(get_db)):
    wh = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not wh or (current_user.role != UserRole.SUPERADMIN and wh.owner_id != current_user.id):
        raise HTTPException(status_code=404, detail="This is not one of your warehouses.")
    rt = handling.set_rates(db, wh, payload.model_dump(), current_user)
    db.commit()
    return {"message": f"Prices saved for {wh.title}. Trucks already booked keep the old price." if handling.has_prices(rt)
            else f"Loading and unloading at {wh.title} is free now.", "rates": rt}


@router.get("/charges")
def list_charges(status: Optional[str] = None, warehouse_id: Optional[int] = None,
                 current_user: User = Depends(require_user), db: Session = Depends(get_db)):
    from backend.routers.incharge import incharge_site_ids
    q = db.query(HandlingCharge)
    role = current_user.role
    if role == UserRole.COMMERCIAL_CLIENT:
        q = q.filter(HandlingCharge.client_id == current_user.id)
    elif role == UserRole.WAREHOUSE_INCHARGE:
        q = q.filter(HandlingCharge.warehouse_id.in_(incharge_site_ids(db, current_user) or [-1]))
    elif role == UserRole.PROPERTY_OWNER:
        q = q.join(Warehouse, Warehouse.id == HandlingCharge.warehouse_id).filter(Warehouse.owner_id == current_user.id)
    elif role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=403, detail="Not allowed.")
    if warehouse_id:
        q = q.filter(HandlingCharge.warehouse_id == warehouse_id)
    sums = dict(q.with_entities(HandlingCharge.status, func.sum(HandlingCharge.amount_npr)).group_by(HandlingCharge.status).all())
    q = q.filter(HandlingCharge.status == status.upper()) if status else q.filter(HandlingCharge.status != "CANCELLED")
    # An owner never sees who the clients are (same rule as on every owner page)
    show = role != UserRole.PROPERTY_OWNER
    return {"rows": [handling.row(db, c, show) for c in q.order_by(HandlingCharge.id.desc()).limit(200).all()],
            "paid_npr": round(float(sums.get("PAID") or 0), 2), "due_npr": round(float(sums.get("DUE") or 0), 2)}


def _info(db: Session, gp: GatePass) -> dict:
    ch = handling.charge_of(db, gp)
    rt = handling._rates_for(db, gp)
    return {"gate_pass_id": gp.id, "pass_token": handling.token(gp.id), "handling_by": gp.handling_by, "rates": rt,
            "charges": handling.has_prices(rt, handling._side(gp)) and gp.client_id != gp.warehouse.owner_id,
            "charge": handling.row(db, ch) if ch and ch.status != "CANCELLED" else None}


@router.get("/passes/{pass_id}")
def pass_info(pass_id: int, current_user: User = Depends(require_roles(SITE)), db: Session = Depends(get_db)):
    from backend.routers.incharge import _site_pass
    return _info(db, _site_pass(db, current_user, pass_id))


class WorkerIn(BaseModel):
    handling_by: str


@router.post("/passes/{pass_id}/worker")
def who_did_it(pass_id: int, payload: WorkerIn, current_user: User = Depends(require_roles(SITE)), db: Session = Depends(get_db)):
    """The in-charge corrects who did the work, until it is paid."""
    from backend.routers.incharge import _site_pass
    gp = _site_pass(db, current_user, pass_id)
    st, inward = (gp.status or "").upper(), handling._side(gp) == "in"
    if not (st == "COMPLETED" if inward else (st == "PENDING" and gp.loaded_at)):
        raise HTTPException(status_code=400, detail="Finish counting the goods first." if st == "PENDING" else "This truck has already left or was refused.")
    if not payload.handling_by.strip():
        raise HTTPException(status_code=400, detail="Choose who did the work.")
    ch = handling.ensure_charge(db, gp, payload.handling_by, current_user)
    db.commit()
    return {"message": f"Take Rs. {ch.amount_npr:,.0f} before the truck leaves." if ch else "Nothing to pay for this truck.", **_info(db, gp)}


class PayIn(BaseModel):
    method: str = "CASH"
    reference: Optional[str] = Field(None, max_length=120)


@router.post("/passes/{pass_id}/pay")
def take_payment(pass_id: int, payload: PayIn, current_user: User = Depends(require_roles(SITE)), db: Session = Depends(get_db)):
    from backend.routers.incharge import _site_pass
    gp = _site_pass(db, current_user, pass_id)
    ch = handling.pay(db, gp, payload.method, payload.reference, current_user)
    db.commit()
    return {"message": f"Rs. {ch.amount_npr:,.0f} received. The truck can leave now.", **_info(db, gp)}


@router.post("/passes/{pass_id}/give-back")
def money_given_back(pass_id: int, current_user: User = Depends(require_roles(SITE)), db: Session = Depends(get_db)):
    from backend.routers.incharge import _site_pass
    gp = _site_pass(db, current_user, pass_id)
    ch = handling.charge_of(db, gp)
    if not ch:
        raise HTTPException(status_code=404, detail="Nothing was paid for this truck.")
    handling.give_back(db, ch, current_user)
    db.commit()
    return {"message": "Saved. The client was told the money was given back."}
