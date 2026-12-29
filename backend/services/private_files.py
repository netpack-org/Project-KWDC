"""
Private papers (KYC, bluebooks, packing lists, proofs, faces) and cleaned text.

A private file is opened only with a signed link that works for one to two days:
    /api/uploads/media/57?k=<day>.<signature>
Nothing has to ask for it. Every JSON answer passes through SafeJson below, which adds the signature to the
private links in it: so whoever is allowed to read the record can open its papers, and nobody else can.
The other way round, a request may name a private file only with a link this server signed before (an old one is
fine). Without that rule somebody could save "file 57" as their own photo and get a signed link to it back.
"""
import hashlib
import hmac
import json
import re
import time
from typing import Optional
from urllib.parse import unquote_plus

from starlette.concurrency import run_in_threadpool

from backend.config import settings

# Shown to everybody in the catalogue. Every other category is private, also one added later.
PUBLIC_CATEGORIES = {"WAREHOUSE_PHOTO", "WAREHOUSE_VIDEO", "EQUIPMENT_PHOTO"}

_REF = re.compile(r"/api/uploads/media/(\d+)(?:\?k=(\d+)\.([0-9a-f]+)(?:&n=[\w.]*)?)?")
_OUT = re.compile(r"""(?<=["',])((?:https?://[^"'\s,\\/]+)?)/api/uploads/media/(\d+)(?![\d?/])""")
_TAG = re.compile(r"<(?=[A-Za-z/!?])")
_SECRET_KEYS = re.compile(r"pass|pin|otp|code|token|secret|base64", re.I)
_known: dict = {}        # file id -> (private?, ending, profile photo?). A file never changes its category.


def is_private_category(category: Optional[str]) -> bool:
    return (category or "GENERAL").upper() not in PUBLIC_CATEGORIES


def _sig(file_id: int, day: int) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"media:{file_id}:{day}".encode(), hashlib.sha256).hexdigest()[:32]


def key_for(file_id: int, long: bool = False) -> str:
    today = int(time.time() // 86400)
    # The same all day, so phones can keep the picture. A profile photo is saved with the sign-in on the phone: 1-2 months.
    day = (today // 30 + 2) * 30 if long else today + 2
    return f"{day}.{_sig(file_id, day)}"


def key_ok(file_id: int, key: Optional[str], allow_old: bool = False) -> bool:
    m = re.fullmatch(r"(\d{1,9})\.([0-9a-f]{32})", key or "")
    if not m or not hmac.compare_digest(m.group(2), _sig(file_id, int(m.group(1)))):
        return False
    return allow_old or int(m.group(1)) > time.time() / 86400


def _look_up(ids: set) -> dict:
    missing = [i for i in ids if i not in _known and i < 2**31]
    if missing:
        from backend.database import SessionLocal
        from backend.models import MediaAsset
        db = SessionLocal()
        try:
            for i, cat, name in db.query(MediaAsset.id, MediaAsset.category, MediaAsset.filename).filter(MediaAsset.id.in_(missing[:900])):
                end = (name or "").rsplit(".", 1)[-1].lower()
                _known[i] = (is_private_category(cat), "" if end in ("jpg", "jpeg", "png", "webp", "gif") or not end.isalnum() else end[:5],
                             (cat or "").upper() == "PROFILE_PHOTO")
        finally:
            db.close()
    return {i: _known[i] for i in ids if i in _known}


def sign_text(text: str) -> str:
    ids = {int(m.group(2)) for m in _OUT.finditer(text)}
    if not ids:
        return text
    found = _look_up(ids)

    def one(m):
        private, end, face = found.get(int(m.group(2)), (False, "", False))
        if not private:
            return m.group(0)
        return f"{m.group(0)}?k={key_for(int(m.group(2)), face)}" + (f"&n=file.{end}" if end else "")
    return _OUT.sub(one, text)


def _refs_ok(text: str) -> bool:
    if "uploads/media" not in text:
        return True
    refs = [(int(m.group(1)), f"{m.group(2)}.{m.group(3)}" if m.group(2) else None) for m in _REF.finditer(text)]
    unsigned = {i for i, k in refs if not key_ok(i, k, allow_old=True)}
    if not unsigned:
        return True
    found = _look_up(unsigned)
    return all(i in found and not found[i][0] for i in unsigned)


def _plain(s: str) -> str:
    """The text as it would read after one more round of JSON (a list of links saved inside a text field)."""
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s).replace("\\/", "/")


class BadFileLink(Exception):
    pass


def clean_value(v, key: str = ""):
    if isinstance(v, str):
        if len(v) > 20 and "\\" in v and not _refs_ok(_plain(v)):
            raise BadFileLink()
        if "uploads/media" in v:
            if not _refs_ok(v):
                raise BadFileLink()
            v = _REF.sub(lambda m: f"/api/uploads/media/{m.group(1)}", v)
        # A name such as <img onerror=...> must never reach a page as a tag. "5 < 6" stays as typed.
        return v if _SECRET_KEYS.search(key) else _TAG.sub("‹", v)
    if isinstance(v, list):
        return [clean_value(x, key) for x in v]
    if isinstance(v, dict):
        return {k: clean_value(x, str(k)) for k, x in v.items()}
    return v


def _clean_body(raw: bytes) -> bytes:
    if not (b"<" in raw or b"media" in raw or b"\\u" in raw):
        return raw
    try:
        data = json.loads(raw)
    except Exception:
        return raw
    out = clean_value(data)
    return raw if out == data else json.dumps(out, ensure_ascii=False).encode("utf-8")


class SafeJson:
    """Plain ASGI middleware around every /api request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope["headers"]}
        ctype = headers.get(b"content-type", b"").lower()
        try:
            asked = unquote_plus(scope.get("query_string", b"").decode("latin-1"))
            if not await run_in_threadpool(_refs_ok, asked):
                raise BadFileLink()
            if scope["method"] in ("POST", "PUT", "PATCH", "DELETE") and not ctype.startswith(b"multipart/"):
                raw, more = b"", True
                while more:
                    msg = await receive()
                    if msg["type"] == "http.disconnect":
                        return
                    raw += msg.get("body", b"")
                    more = msg.get("more_body", False)
                body = await run_in_threadpool(_clean_body, raw)
                if body is not raw:
                    scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k.lower() != b"content-length"]
                             + [(b"content-length", str(len(body)).encode())]}
                inner, given = receive, False

                async def receive():
                    nonlocal given
                    if given:
                        return await inner()
                    given = True
                    return {"type": "http.request", "body": body, "more_body": False}
        except BadFileLink:
            text = json.dumps({"detail": "This file link is too old or not yours. Please reload the page and add the file again."}).encode()
            await send({"type": "http.response.start", "status": 400,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(text)).encode())]})
            return await send({"type": "http.response.body", "body": text})

        start, parts = None, []

        async def send_signed(msg):
            nonlocal start
            if msg["type"] == "http.response.start":
                h = {k.lower(): v for k, v in msg["headers"]}
                if h.get(b"content-type", b"").startswith(b"application/json") and msg["status"] < 400:
                    start = msg
                    return
            elif msg["type"] == "http.response.body" and start is not None:
                parts.append(msg.get("body", b""))
                if msg.get("more_body"):
                    return
                out = b"".join(parts)
                if b"/api/uploads/media/" in out:
                    out = (await run_in_threadpool(sign_text, out.decode("utf-8"))).encode("utf-8")
                head, start = start, None
                await send({**head, "headers": [(k, v) for k, v in head["headers"] if k.lower() != b"content-length"]
                            + [(b"content-length", str(len(out)).encode())]})
                return await send({"type": "http.response.body", "body": out})
            await send(msg)

        await self.app(scope, receive, send_signed)
