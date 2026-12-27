"""
Daily work in a Racked Warehouse with a layout (step 4 of the racked-warehouse plan, 2026-12-27).

One place holds one pallet, or loose boxes of one client. The rules are in one function, `Site.refusal`, used for the
suggestions, for scanning goods into a place, for moving them and for typing a place at check-in:
    blocked / leased to another client / not one of the client's own leased places / another client's goods there /
    already taken (a pallet needs an empty place, boxes may join boxes of the same client) / too heavy
"""
import re
from collections import defaultdict
from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload

from backend.models import (GatePass, InventoryUnit, StockCountSession, StockItem, StockMovementLog, User, Warehouse, WarehousePlace,
                            WarehouseRequest, WarehouseZone)
from backend.services import layout, lease_units
from backend.services.space_types import AREA, NOT_PLACED
from backend.services.stock_rules import IN_STORE, ensure_box_units, find_unit

HEAVY_KG = 500          # from this weight, low levels come first


def _qty(u: InventoryUnit) -> int:
    return int(u.quantity if u.quantity is not None else 1)


def _boxes(n: int) -> str:
    return f"{n:,} box{'es' if n != 1 else ''}"


class Load:
    """What is being put away together: boxes / lots of one client, and which whole pallets they make."""

    def __init__(self, client_id: int, units=(), pallets=(), item_ids=()):
        self.client_id, self.units, self.pallets = client_id, list(units), list(pallets)
        self.item_ids = {u.stock_item_id for u in self.units} | set(item_ids)
        self.kg = round(sum(float(u.gross_weight_kg or 0) for u in self.units), 1)
        self.count = sum(_qty(u) for u in self.units)
        self.weighed = False

    def weigh(self, kg: Optional[float]):
        """The in-charge typed the real weight of the whole load (the recorded one is often only a default per box)."""
        if kg:
            self.kg, self.weighed = round(float(kg), 1), True


class Site:
    """The places of one warehouse with what is in them now (without the goods that are being moved)."""

    def __init__(self, db: Session, wh: Warehouse, moving: Optional[Load] = None):
        self.db, self.wh = db, wh
        self.places = (db.query(WarehousePlace).join(WarehouseZone, WarehouseZone.id == WarehousePlace.zone_id)
                       .filter(WarehousePlace.warehouse_id == wh.id)
                       .order_by(WarehouseZone.code, WarehousePlace.aisle, WarehousePlace.bay, WarehousePlace.level, WarehousePlace.position).all())
        self.by_code = {p.code: p for p in self.places}
        self.private = layout.private_zones(db, wh.id)
        self.goods = layout.goods_by_location(db, wh.id)
        self.taken = lease_units.taken_places(db, wh.id)
        self.own = defaultdict(set)
        for pid, (_b, cid) in self.taken.items():
            self.own[cid].add(pid)
        self.by_area = {c for (c,) in db.query(WarehouseRequest.client_id).filter(
            WarehouseRequest.warehouse_id == wh.id, lease_units.ALIVE,
            (WarehouseRequest.lease_unit.is_(None)) | (WarehouseRequest.lease_unit == AREA)).distinct()}
        for u in (moving.units if moving else []):
            self._take_out(u)
        self.bay_items, self.bay_clients = defaultdict(set), defaultdict(set)
        bay_of = {p.code: p.bay_code for p in self.places}
        for loc, lines in self.goods.items():
            for g in lines:
                self.bay_items[bay_of.get(loc, loc)].add(g["item_id"])
                self.bay_clients[bay_of.get(loc, loc)].add(g["client_id"])

    def _take_out(self, u: InventoryUnit):
        loc = layout.key(u.place)
        for g in self.goods.get(loc, []):
            if g["item_id"] == u.stock_item_id:
                g["units"] -= _qty(u)
                g["weight_kg"] = round(max(0.0, g["weight_kg"] - float(u.gross_weight_kg or 0)), 1)
        self.goods[loc] = [g for g in self.goods.get(loc, []) if g["units"] > 0]
        if not self.goods[loc]:
            del self.goods[loc]

    def refusal(self, p: WarehousePlace, load: Load) -> Optional[str]:
        """Why this load may not go to this place (None = it may)."""
        if p.zone_id in self.private:
            return f"{p.code} is in a private zone that is not shared with KTM-WDC. Choose another place."
        if p.is_blocked:
            return f"{p.code} is blocked{f' ({p.note})' if p.note else ''}. Choose another place."
        lease = self.taken.get(p.id)
        if lease and lease[1] != load.client_id:
            return f"{p.code} is leased to another client. Choose another place."
        if not lease and self.own.get(load.client_id) and load.client_id not in self.by_area:
            return f"{p.code} is not one of this client's leased places."
        here = self.goods.get(p.code, [])
        if any(g["client_id"] != load.client_id for g in here):
            return f"{p.code} has another client's goods. Choose another place."
        if here and load.pallets:
            return f"{p.code} is full: {here[0]['item_name']} is there. A pallet needs an empty place."
        if len(load.pallets) > 1:
            return "One place holds one pallet. Scan and put the pallets one by one."
        kg = round(sum(g["weight_kg"] for g in here) + load.kg, 1)
        if p.max_weight_kg and load.kg and kg > p.max_weight_kg:
            return f"Too heavy for {p.code}: it would hold {kg:,.0f} kg, the most is {p.max_weight_kg:,.0f} kg."
        return None

    def suggest(self, load: Load, n: int = 3) -> List[dict]:
        """The best free places, each with the reason in plain words."""
        heavy, found = load.kg >= HEAVY_KG, []
        own = self.own.get(load.client_id, set())
        for i, p in enumerate(self.places):
            here = self.goods.get(p.code, [])
            same = bool(here) and not load.pallets and any(g["item_id"] in load.item_ids for g in here)
            if (here and not same) or self.refusal(p, load):
                continue
            near = 0 if self.bay_items[p.bay_code] & load.item_ids else 1 if load.client_id in self.bay_clients[p.bay_code] else 2 if not self.bay_clients[p.bay_code] else 3
            found.append(((p.id not in own, not same, p.level if heavy else 0, near, p.level, i), p, same, near))
        found.sort(key=lambda x: x[0])
        out = []
        for _k, p, same, near in found[:n]:
            why = ["the same goods are already here"] if same else ["next to the same goods"] if near == 0 else ["near this client's goods"] if near == 1 else []
            if p.id in own:
                why.insert(0, "leased by this client")
            if heavy and p.level == 1:
                why.append("ground level for a heavy load")
            out.append({"code": p.code, "bay": p.bay_code, "level": p.level, "max_weight_kg": p.max_weight_kg,
                        "why": (", ".join(why) or "free place").capitalize()})
        return out

    def reserve(self, code: str, load: Load):
        """Marks a suggested place as used, so the next suggestion in the same list is another place."""
        bay = self.by_code[code].bay_code
        for i in load.item_ids:
            self.goods.setdefault(code, []).append({"item_id": i, "client_id": load.client_id, "item_name": "", "units": load.count, "weight_kg": load.kg})
            self.bay_items[bay].add(i)
        self.bay_clients[bay].add(load.client_id)


def check_typed_place(db: Session, item: StockItem, code: str) -> None:
    """A place typed at check-in follows the same rules; the weight is not known yet."""
    p = db.query(WarehousePlace).filter(WarehousePlace.warehouse_id == item.warehouse_id, WarehousePlace.code == code).first()
    if p:
        why = Site(db, item.warehouse).refusal(p, Load(item.client_id, item_ids=[item.id]))
        if why:
            raise HTTPException(status_code=400, detail=why)


# ------------------------------------------------------------------ scanning
def _in_store_boxes(db: Session, u: InventoryUnit) -> list:
    if not u.is_group:
        return [u] if u.status in IN_STORE else []
    return db.query(InventoryUnit).filter(InventoryUnit.parent_unit_id == u.id, InventoryUnit.status.in_(IN_STORE)).all()


def whole_pallets(db: Session, units) -> list:
    """Pallets of which every box in the warehouse is among these units."""
    ids, parents = {u.id for u in units}, {u.parent_unit_id for u in units if u.parent_unit_id}
    if not parents:
        return []
    groups = db.query(InventoryUnit).filter(InventoryUnit.id.in_(parents), InventoryUnit.is_group.is_(True)).all()
    left = defaultdict(set)
    for bid, pid in db.query(InventoryUnit.id, InventoryUnit.parent_unit_id).filter(
            InventoryUnit.parent_unit_id.in_([g.id for g in groups] or [-1]), InventoryUnit.status.in_(IN_STORE)):
        left[pid].add(bid)
    return [g for g in groups if left[g.id] and left[g.id] <= ids]


def read_scans(db: Session, wh: Warehouse, codes: List[str]) -> Load:
    """Stickers of pallets, boxes or lots, or the sticker of a place (= everything in it). All must be one client's."""
    units, bad = {}, []
    for raw in dict.fromkeys(c.strip() for c in codes if c and c.strip()):
        u = find_unit(db, raw)
        if u and u.stock_item:
            if u.stock_item.warehouse_id != wh.id:
                bad.append(f"{u.serial_or_container_no} belongs to another warehouse.")
                continue
            boxes = _in_store_boxes(db, u)
            if not boxes:
                bad.append(f"{u.serial_or_container_no} was replaced by a new sticker." if u.status == "VOID" else
                           f"{u.serial_or_container_no} is not checked in, or has already gone out.")
            units.update({b.id: b for b in boxes})
            continue
        try:
            code = layout.clean_code(wh.id, raw)
        except HTTPException as e:
            bad.append(str(e.detail))
            continue
        if db.query(WarehousePlace.id).filter(WarehousePlace.warehouse_id == wh.id, WarehousePlace.code == code).first():
            there = [b for b in (db.query(InventoryUnit).join(StockItem, InventoryUnit.stock_item_id == StockItem.id)
                                 .filter(StockItem.warehouse_id == wh.id, InventoryUnit.status.in_(IN_STORE), InventoryUnit.is_group.isnot(True),
                                         InventoryUnit.bay_rack_location == code)) if b.stock_item.in_bays]
            if not there:
                bad.append(f"{code} is empty.")
            units.update({b.id: b for b in there})
        else:
            bad.append(f"{raw[:60]} is not a KTM-WDC sticker.")
    if bad:
        raise HTTPException(status_code=400, detail=" ".join(bad[:5]))
    if not units:
        raise HTTPException(status_code=400, detail="Scan the sticker of a pallet or box first.")
    rows = list(units.values())
    clients = {u.stock_item.client_id for u in rows}
    if len(clients) > 1:
        raise HTTPException(status_code=400, detail="These boxes belong to different clients. Put them away one client at a time.")
    if any(not u.stock_item.in_bays for u in rows):
        raise HTTPException(status_code=400, detail="This client stores in their own whole space here, not in the racks.")
    return Load(clients.pop(), rows, whole_pallets(db, rows))


def describe(db: Session, load: Load) -> dict:
    lines = {}
    for u in load.units:
        k = (u.stock_item_id, u.place)
        ln = lines.setdefault(k, {"item_id": u.stock_item_id, "item_name": u.stock_item.item_name, "sku_code": u.stock_item.sku_code,
                                  "place": u.place, "units": 0})
        ln["units"] += _qty(u)
    c = db.get(User, load.client_id)
    return {"client_name": (c.company_name or c.full_name) if c else "", "units": load.count, "weight_kg": load.kg,
            "pallets": [p.serial_or_container_no for p in load.pallets], "lines": list(lines.values())}


def put(db: Session, wh: Warehouse, load: Load, code: str, actor_id: int) -> dict:
    """Puts the load in one place, after all the checks. The counts of the goods do not change."""
    lease_units.lock(db, wh)        # two people putting goods in one place at the same moment go one after the other
    site = Site(db, wh, load)
    code = layout.clean_code(wh.id, code)
    p = site.by_code.get(code)
    if not p:
        bay = any(x.bay_code == code for x in site.places)
        raise HTTPException(status_code=400, detail=(f"{code} is a whole bay. Scan the sticker of one place in it." if bay else
                                                     f"There is no place {code} in this warehouse. Check the sticker on the rack."))
    why = site.refusal(p, load)
    if why:
        raise HTTPException(status_code=400, detail=why)
    if load.weighed:
        for u in load.units:
            u.gross_weight_kg = round(load.kg * _qty(u) / max(1, load.count), 3)
    from_places = defaultdict(lambda: defaultdict(int))
    for u in load.units:
        from_places[u.stock_item_id][u.place] += _qty(u)
    whole = {g.id for g in load.pallets}
    groups = {i for (i,) in db.query(InventoryUnit.id).filter(
        InventoryUnit.id.in_({u.parent_unit_id for u in load.units if u.parent_unit_id} or [-1]), InventoryUnit.is_group.is_(True))}
    for u in load.units:
        u.bay_rack_location = code
        if u.parent_unit_id in groups and u.parent_unit_id not in whole:
            u.parent_unit_id = None         # taken off its pallet, so scanning that pallet no longer means this box
    for g in load.pallets:
        g.bay_rack_location = code
    for item in {u.stock_item_id: u.stock_item for u in load.units}.values():
        item.bay_rack_location, item.bay_code, item.rack_code = code, None, None
        src = from_places[item.id]
        db.add(StockMovementLog(stock_item_id=item.id, booking_id=item.booking_id, warehouse_id=wh.id, client_id=item.client_id,
                                actor_user_id=actor_id, movement_type="PUT_IN_PLACE", quantity_delta=0, balance_after=int(item.total_quantity or 0),
                                remarks=f"{sum(src.values())} moved to {code} from {', '.join(sorted(src))[:300]}."))
    what = (f"Pallet {load.pallets[0].serial_or_container_no} ({_boxes(load.count)})" if load.pallets else
            f"{load.count:,} {load.units[0].stock_item.item_name if len(load.item_ids) == 1 else 'boxes'}")
    return {"message": f"{what} put in {code}.", "moved": load.count, "place": code}


def waiting(db: Session, wh: Warehouse, most: int = 30) -> dict:
    """Checked-in goods that have no exact place yet: pallets one by one, loose boxes per stock entry, each with a suggestion."""
    site = Site(db, wh)
    rows = (db.query(InventoryUnit).join(StockItem, InventoryUnit.stock_item_id == StockItem.id)
            .options(joinedload(InventoryUnit.stock_item))
            .filter(StockItem.warehouse_id == wh.id, InventoryUnit.status.in_(IN_STORE), InventoryUnit.is_group.isnot(True))
            .order_by(InventoryUnit.checked_in_at, InventoryUnit.id).all())
    todo = [u for u in rows if u.stock_item.in_bays and layout.key(u.place) not in site.by_code]
    pallets = {g.id: g for g in whole_pallets(db, todo)}
    groups = {}
    for u in todo:
        g = u.parent_unit_id if u.parent_unit_id in pallets else None
        groups.setdefault((g, u.stock_item_id if g is None else 0), []).append(u)
    names = {u.id: (u.company_name or u.full_name) for u in db.query(User).filter(User.id.in_({x.stock_item.client_id for x in todo} or [-1]))}
    out = []
    for (g, _i), units in list(groups.items())[:most]:
        s = units[0].stock_item
        load = Load(s.client_id, units, [pallets[g]] if g else [])
        best = site.suggest(load, 1)
        if best:
            site.reserve(best[0]["code"], load)
        out.append({"item_id": s.id, "item_name": s.item_name, "sku_code": s.sku_code, "client_name": names.get(s.client_id, ""),
                    "pallet": pallets[g].serial_or_container_no if g else None, "units": load.count, "weight_kg": load.kg,
                    "where": units[0].place, "codes": [pallets[g].serial_or_container_no] if g else [u.serial_or_container_no for u in units][:2000],
                    "suggestion": best[0] if best else None})
    return {"rows": out, "more": max(0, len(groups) - most)}


# ------------------------------------------------------------------ picking
def walk_key(code: str):
    """The order to walk: zone, aisle, then up one aisle and down the next."""
    m = re.fullmatch(r"([A-Z0-9]+)-(\d+)-(\d+)-(\d+)-(\d+)", code or "")
    if not m:
        return (1, code or "", 0, 0, 0, 0)
    z, a, b, lv, p = m.group(1), *(int(x) for x in m.groups()[1:])
    return (0, z, a, b if a % 2 else -b, lv, p)


def pick_line(db: Session, gp: GatePass, item: StockItem, linked: int) -> dict:
    """What is still to load of one stock entry: the oldest goods first, then grouped by place."""
    units = [u for u in (item.units or []) if not u.is_group]
    loaded = sum(_qty(u) for u in units if u.outbound_gate_pass_id == gp.id and u.status in ("LOADED", "DISPATCHED"))
    left = max(0, linked - loaded)
    here = sorted((u for u in units if u.status in IN_STORE),
                  key=lambda u: ((u.checked_in_at or u.created_at or datetime.min).date(), walk_key(layout.key(u.place)), u.parent_unit_id or 0, u.box_index or 0, u.id))
    chosen, need = [], left
    for u in here:
        if need <= 0:
            break
        take = min(_qty(u), need)
        chosen.append((u, take))
        need -= take
    steps = {}
    for u, take in chosen:
        st = steps.setdefault(u.place, {"place": u.place, "stock_item_id": item.id, "item_name": item.item_name, "sku_code": item.sku_code,
                                        "quantity": 0, "stickers": [], "pallets": []})
        st["quantity"] += take
        st["stickers"].append(u.serial_or_container_no)
    if need > 0 and not here:       # old stock without a sticker on every box
        steps[item.place] = {"place": item.place, "stock_item_id": item.id, "item_name": item.item_name, "sku_code": item.sku_code,
                             "quantity": need, "stickers": [], "pallets": []}
    for g in whole_pallets(db, [u for u, _t in chosen]):
        if layout.key(g.bay_rack_location) in {layout.key(k) for k in steps}:
            next(s for k, s in steps.items() if layout.key(k) == layout.key(g.bay_rack_location))["pallets"].append(g.serial_or_container_no)
    return {"loaded": loaded, "left": left, "chosen": chosen, "steps": list(steps.values())}


# ------------------------------------------------------------------ counting
def count_plan(db: Session, wh: Warehouse) -> list:
    """Every bay with the date it was last counted; bays never counted, or longest ago, come first."""
    o = layout.overview(db, wh)
    last = {}
    for r in db.query(StockCountSession).filter(StockCountSession.warehouse_id == wh.id).order_by(StockCountSession.id):
        last[layout.key(r.bay)] = r
    out = []
    for z in o["zones"]:
        for b in z["bays"]:
            r = last.get(b["code"])
            out.append({"bay": b["code"], "units": b["units"], "last_counted": r.created_at.strftime("%Y-%m-%d") if r and r.created_at else None,
                        "last_ok": bool(r) and (r.missing_json or "[]") == "[]" and (r.extra_json or "[]") == "[]"})
    out.sort(key=lambda b: (b["last_counted"] or "", not b["units"], b["bay"]))
    return out


def item_load(db: Session, item: StockItem, src: str, quantity: Optional[int]) -> Load:
    """Goods chosen from the map (not scanned): `quantity` of an item from one place, or those without a place."""
    if ensure_box_units(db, item):      # old stock gets its boxes first, so part of it can be moved
        db.flush()
    known = layout.bay_of(db, item.warehouse_id)
    boxes = (db.query(InventoryUnit).filter(InventoryUnit.stock_item_id == item.id, InventoryUnit.status.in_(IN_STORE), InventoryUnit.is_group.isnot(True))
             .order_by(InventoryUnit.box_index, InventoryUnit.id).all())
    src = layout.key(src)
    here = [u for u in boxes if (layout.key(u.place) == src if src else layout.key(u.place) not in known)]
    if not boxes:
        raise HTTPException(status_code=400, detail="These goods are not checked in yet.")
    if not here:
        raise HTTPException(status_code=400, detail="These goods are no longer there. Refresh the map.")
    take, moved = [], 0
    for u in here:
        if quantity is not None and moved >= quantity:
            break
        take.append(u)
        moved += _qty(u)
    if quantity is not None and moved != quantity:
        raise HTTPException(status_code=400, detail=(f"Only {moved} are there." if moved < quantity else
                                                     "One sticker stands for the whole lot, so the lot must stay together."))
    return Load(item.client_id, take, whole_pallets(db, take))
