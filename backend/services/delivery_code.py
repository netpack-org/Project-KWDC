"""
The delivery code the receiver gives to the driver (client's rule, 2027-01-01).

Goods out and pickup & drop: the code is made when the client places the order, and the driver needs it to finish.
Goods in: no code. The truck goes to our own gate, where the in-charge and the guard check it with the gate pass.
"""
import secrets

from sqlalchemy.orm import Session

from backend.models import DispatchOrder, GatePass


def is_goods_in(db: Session, order: DispatchOrder) -> bool:
    return db.query(GatePass.id).filter(GatePass.dispatch_order_id == order.id, GatePass.pass_type == "INWARD").first() is not None


def give_code(db: Session, order: DispatchOrder) -> None:
    """Call after the gate pass (if any) is linked to the order. The caller commits."""
    db.flush()
    if is_goods_in(db, order):
        order.delivery_otp = None
    elif not order.delivery_otp:
        order.delivery_otp = f"{1000 + secrets.randbelow(9000)}"
