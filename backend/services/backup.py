"""
Daily copy of the whole database, kept in the private file storage (the last 14 copies).

One copy = one packed text file (gzip): a first line about the copy, then for every table one line with its name and
columns and one line per row. Photos and papers themselves are not in it (they live in the file storage); the list of
them is. Put a copy back with:  python scripts/restore_backup.py <file> <address of an EMPTY database>
"""
import datetime as dt
import gzip
import io
import json
import re
from decimal import Decimal

import requests
from sqlalchemy import DateTime, Date, Enum as SAEnum, String, Text, func, insert, select, text

from backend import models  # noqa: F401  (all tables)
from backend.config import settings
from backend.database import Base
from backend.services import cloud_storage as cs

KEEP = 14
NAME = re.compile(r"kwdc-\d{8}-\d{6}\.jsonl\.gz")
SKIP_COLUMNS = {("media_assets", "data_base64")}


def _plain(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if hasattr(v, "name") and hasattr(v, "value"):      # an Enum is kept by its name, as in the database
        return v.name
    if isinstance(v, bytes):
        raise TypeError("binary column in a backup")
    return v


def dump(db) -> tuple:
    """(packed bytes, {table: rows})"""
    buf, counts = io.BytesIO(), {}
    with gzip.open(buf, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"kwdc_backup": 1, "made_at": dt.datetime.utcnow().isoformat()}) + "\n")
        for t in Base.metadata.sorted_tables:
            cols = [col for col in t.columns if (t.name, col.name) not in SKIP_COLUMNS]
            f.write(json.dumps({"table": t.name, "columns": [col.name for col in cols]}) + "\n")
            n = 0
            for row in db.execute(select(*cols).execution_options(yield_per=500)):
                f.write(json.dumps([_plain(v) for v in row], ensure_ascii=False) + "\n")
                n += 1
            counts[t.name] = n
    return buf.getvalue(), counts


def restore(packed: bytes, engine) -> dict:
    """Fills an EMPTY database from a copy. Refuses when there is already something in it."""
    Base.metadata.create_all(engine)
    tables, counts = Base.metadata.tables, {}
    with engine.begin() as con:
        for t in Base.metadata.sorted_tables:
            if con.execute(select(func.count()).select_from(t)).scalar():
                raise SystemExit(f"Stopped: the table {t.name} already has rows. A copy is only put into an empty database.")
        t, cols, rows = None, [], []

        def flush():
            if rows:
                con.execute(insert(t), rows)
                counts[t.name] = counts.get(t.name, 0) + len(rows)
                rows.clear()

        def back(col, v):
            if v is None:
                return None
            if isinstance(col.type, DateTime):
                return dt.datetime.fromisoformat(v)
            if isinstance(col.type, Date):
                return dt.date.fromisoformat(v)
            if isinstance(col.type, SAEnum) and col.type.enum_class:
                return col.type.enum_class[v]
            return v

        later = []       # links between rows of the same table are set after all rows are in
        with gzip.open(io.BytesIO(packed), "rt", encoding="utf-8") as f:
            if json.loads(f.readline()).get("kwdc_backup") != 1:
                raise SystemExit("Stopped: this is not a KTM-WDC backup file.")
            for line in f:
                d = json.loads(line)
                if isinstance(d, dict):
                    flush()
                    t, cols = tables[d["table"]], d["columns"]
                    own = {c.name for c in t.columns if any(fk.column.table is t for fk in c.foreign_keys)}
                    counts.setdefault(t.name, 0)
                    continue
                row = {c: back(t.c[c], v) for c, v in zip(cols, d) if c in t.c}
                links = {c: row[c] for c in own if row.get(c) is not None}
                if links and "id" in row:
                    later.append((t, row["id"], links))
                    row.update({c: None for c in links if t.c[c].nullable})
                rows.append(row)
                if len(rows) >= 500:
                    flush()
            flush()
        for t, i, links in later:
            con.execute(t.update().where(t.c.id == i).values(**links))
        if engine.dialect.name == "postgresql":        # the next new row must not reuse a number
            for t in Base.metadata.sorted_tables:
                if "id" in t.c and t.c.id.primary_key and str(t.c.id.type) == "INTEGER":
                    con.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}','id'), (SELECT COALESCE(MAX(id),0)+1 FROM {t.name}), false)"))
    return counts


# ------------------------------------------------------------------ in the file storage
def _folder(body: dict) -> list:
    r = requests.post(f"{settings.SUPABASE_URL}/storage/v1/object/list/{cs.private_bucket()}",
                      headers=cs._supabase_headers("application/json"), json=body, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"Storage list error ({r.status_code})")
    return r.json() or []


def saved() -> list:
    """Newest first: [{name, size, made_at}]"""
    cs.ensure_private_bucket()
    rows = [x for x in _folder({"prefix": "backups", "limit": 100, "sortBy": {"column": "name", "order": "desc"}}) if NAME.fullmatch(x.get("name", ""))]
    return [{"name": x["name"], "size": (x.get("metadata") or {}).get("size"),
             "made_at": dt.datetime.strptime(x["name"][5:20], "%Y%m%d-%H%M%S").isoformat()} for x in rows]


def make(db) -> dict:
    packed, counts = dump(db)
    name = f"kwdc-{dt.datetime.utcnow():%Y%m%d-%H%M%S}.jsonl.gz"
    cs.put_private(f"backups/{name}", packed, "application/gzip")
    for old in saved()[KEEP:]:
        cs.delete_object(cs.private_bucket(), f"backups/{old['name']}")
    return {"name": name, "size": len(packed), "rows": sum(counts.values()), "tables": len(counts)}


# ------------------------------------------------------------------ older private papers leave the public folder
def lock_old_files(db, limit: int = 25) -> dict:
    """KYC papers saved before 2026-12-30 lie in the public folder (whoever has the long address can open them).
    A few each day: copy to the private folder, check the copy, change the address in every record, delete the public one."""
    from backend.models import MediaAsset
    from backend.services.private_files import PUBLIC_CATEGORIES
    rows = (db.query(MediaAsset).filter(MediaAsset.storage_provider == "SUPABASE_STORAGE", MediaAsset.storage_path.isnot(None),
                                        func.upper(func.coalesce(MediaAsset.category, "GENERAL")).notin_(PUBLIC_CATEGORIES))
            .order_by(MediaAsset.id).limit(limit).all())
    new, failed = {}, 0
    for a in rows:
        try:
            public = cs.build_public_object_url(a.storage_path)
            got = requests.get(public, timeout=30)
            if got.status_code != 200 or not got.content:
                raise RuntimeError(f"HTTP {got.status_code}")
            cs.put_private(a.storage_path, got.content, a.content_type or "application/octet-stream")
            back = requests.get(cs.private_open_url(a.storage_path) or "", timeout=30)
            if back.content != got.content:
                raise RuntimeError("the copy is different")
            new[a.id] = (a, {u for u in (public, a.cloud_url) if u})
        except Exception as e:
            failed += 1
            print(f"File {a.id} stays where it is: {e}")
    if new:
        swap = {u: f"/api/uploads/media/{i}" for i, (_, urls) in new.items() for u in urls}
        mark = f"/object/public/{settings.SUPABASE_STORAGE_BUCKET}/"
        for t in Base.metadata.sorted_tables:
            if t.name == "media_assets" or "id" not in t.c:
                continue
            for col in t.columns:
                if not isinstance(col.type, (String, Text)) or isinstance(col.type, SAEnum):
                    continue
                for i, v in db.execute(select(t.c.id, col).where(col.like(f"%{mark}%"))).all():
                    n = v
                    for a, b in swap.items():
                        n = n.replace(a, b)
                    if n != v:
                        db.execute(t.update().where(t.c.id == i).values({col.name: n}))
        for a, _ in new.values():
            a.storage_provider, a.cloud_url = cs.PRIVATE_PROVIDER, None
        db.commit()
        for a, _ in new.values():
            cs.delete_object(settings.SUPABASE_STORAGE_BUCKET, a.storage_path)
    return {"moved": len(new), "failed": failed}
