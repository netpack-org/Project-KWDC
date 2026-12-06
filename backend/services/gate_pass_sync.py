"""
When a carrier/driver is assigned to a KTM-WDC freight order that is linked to a warehouse gate pass
(inbound by KTM truck, or outbound dispatch), copy the truck plate and driver name onto the gate pass
so the warehouse in-charge sees who is coming and the driver can show the pass QR at the gate.
"""
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from backend.models import DispatchOrder, GatePass, Driver, Vehicle


@event.listens_for(Session, "before_flush")
def _sync_gate_pass_carrier(session, flush_context, instances):
    for obj in list(session.dirty):
        if not isinstance(obj, DispatchOrder) or not obj.id:
            continue
        st = inspect(obj)
        if not (st.attrs.driver_id.history.has_changes() or st.attrs.vehicle_id.history.has_changes()):
            continue
        with session.no_autoflush:
            drv = session.get(Driver, obj.driver_id) if obj.driver_id else None
            veh = session.get(Vehicle, obj.vehicle_id) if obj.vehicle_id else None
            for gp in session.query(GatePass).filter(GatePass.dispatch_order_id == obj.id,
                                                     GatePass.status == "PENDING").all():
                if veh and veh.license_plate:
                    gp.vehicle_plate = veh.license_plate
                if drv and drv.full_name:
                    gp.driver_name = drv.full_name
