"""只使用进程内合成图片，检查授权先于内容读取和失败脱敏。"""
import asyncio
import sys
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from secrets import token_hex
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from PIL import Image

from rag_service.image_access import ImageAccess, ImageBytes, ImageKey, MemoryImages, Permission, Version
from rag_service.image_read_api import create_image_router
from rag_service.original_image import ImageLimits
from rag_service.request_context import AccessPolicy, Grant, current_identity
from rag_service.retrieval_api import RetrievalAccess

SECRET = token_hex()
PROOF = token_hex()
KEY = ImageKey(asset_id="mal1", revision="sample")
GRANT = Grant(frozenset({"demo"}), "batch")


def picture(fmt: str = "PNG", animated: bool = False) -> bytes:
    stream = BytesIO()
    im = Image.new("RGB", (6, 4), "green")
    if animated:
        im.save(stream, format=fmt, save_all=True, append_images=[Image.new("RGB", im.size, "red")])
    else:
        im.save(stream, format=fmt)
    return stream.getvalue()


PNG = picture()
JPEG = picture("JPEG")


def headers(user: str = "alice", chat: str = "chat1") -> dict[str, str]:
    return {"X-API-Key": SECRET, "Authorization": "Bearer " + PROOF, "X-Vision-User": user,
            "X-Vision-Conversation": chat, "X-Vision-Delegation": "v1." + uuid4().hex}


def row(data: bytes = PNG, key: ImageKey = KEY, kind: str = "dimension", quality: str = "normal",
        media: str = "image/png") -> Permission:
    asset = Version(**key.model_dump(), digest=sha256(data).hexdigest(), media_type=media,
                    kind=kind, availability="ready", quality=quality, shared=False)
    return Permission(resource=asset, scope="demo", batch="batch", user="alice", conversation="chat1",
                      active=True, link_id="product1", evidence_id="proof1", verification="verified",
                      displayable=True)


class Fixture:
    def __init__(self, records: tuple[Permission, ...], data: bytes = PNG,
                 limits: ImageLimits = ImageLimits()) -> None:
        self.storage = MemoryImages({KEY: records}, {("batch", KEY): data})
        self.reader = Mock(spec=MemoryImages, wraps=self.storage)
        self.audit = Mock()
        self.grant = Mock(return_value=GRANT)
        policy = AccessPolicy("tools", lambda r: "tools" if r.headers.get("authorization") == "Bearer " + PROOF
                              else None, self.grant, True)
        self.access = RetrievalAccess(service_key=lambda: SECRET, policy=policy, audit=self.audit)
        self.images = ImageAccess(self.reader, limits)
        app = FastAPI()
        app.include_router(create_image_router(self.access, self.images))
        self.app = app

    def send(self, fields: dict[str, str] | list[tuple[str, str]], body: bytes,
             url: str = "/images/read") -> Response:
        async def post() -> Response:
            async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://asgi.invalid") as client:
                return await client.post(url, content=body, headers=fields)

        return asyncio.run(post())

    def post(self, fields: dict[str, str] | None = None, key: ImageKey = KEY) -> Response:
        h = headers() if fields is None else fields
        return self.send({**h, "content-type": "application/json"}, key.model_dump_json().encode())

    def failure(self, response: Response, status: int) -> None:
        assert response.status_code == status
        data = response.json()
        assert set(data) == {"status", "error_code", "message", "request_id"} and data["status"] == "error"
        assert "X-Vision-Authorized" not in response.headers
        assert response.headers["Cache-Control"] == "no-store" and response.headers["X-Content-Type-Options"] == "nosniff"
        self.audit.assert_called_once()
        event = self.audit.call_args.args[0]
        assert event.correlation_id == data["request_id"] == response.headers["X-Retrieval-Trace"]
        assert event.http_status == status and event.error_code == data["error_code"] and not event.images
        for hidden in (SECRET, PROOF, "chat1", "alice", "mal1", "/private/", "base64", "Traceback"):
            assert hidden not in repr((event, data, response.headers))


@pytest.mark.parametrize("kind,quality", [("dimension", "normal"), ("manual", "low"), ("case", "unknown"),
                                          ("wiring", "normal"), ("installation", "normal")])
def test_binary(kind: str, quality: str) -> None:
    f = Fixture((row(kind=kind, quality=quality),))
    h = headers()
    result = f.post(h)
    assert result.status_code == 200 and result.content == PNG
    assert result.headers["content-type"] == "image/png" and result.headers["x-image-quality"] == quality
    assert result.headers["X-Vision-Authorized"] == h["X-Vision-Delegation"] + "." + result.headers["X-Retrieval-Trace"]
    assert result.headers["cache-control"] == "no-store" and "content-disposition" not in result.headers
    assert result.headers["x-content-type-options"] == "nosniff"
    f.reader.read.assert_called_once()
    f.audit.assert_called_once()
    assert f.audit.call_args.args[0].images == 1 and current_identity() is None


@pytest.mark.parametrize("field", ["X-API-Key", "Authorization", "X-Vision-User",
                                   "X-Vision-Conversation", "X-Vision-Delegation"])
def test_missing_or_duplicate(field: str) -> None:
    for duplicate in (True, False):
        f = Fixture((row(),))
        h = headers()
        pairs = list(h.items()) + [(field, h[field])] if duplicate else [(k, v) for k, v in h.items() if k != field]
        pairs.append(("content-type", "application/json"))
        f.failure(f.send(pairs, KEY.model_dump_json().encode()), 401 if field == "X-API-Key" else 403)
        f.reader.permissions.assert_not_called()
        f.reader.read.assert_not_called()


@pytest.mark.parametrize("field,value,status", [
    ("X-API-Key", "wrong", 401), ("Authorization", "Bearer wrong", 403), ("X-Vision-Delegation", "v1.bad", 403),
    ("X-Vision-User", "bob", 403), ("X-Vision-Conversation", "other", 403),
])
def test_denied(field: str, value: str, status: int) -> None:
    f = Fixture((row(),))
    f.failure(f.post({**headers(), field: value}), status)
    f.reader.read.assert_not_called()


@pytest.mark.parametrize("change", [
    {"scope": "private"}, {"batch": "old"}, {"active": False}, {"evidence_id": None},
    {"displayable": False}, {"verification": "pending"}, {"verification": "conflict"},
])
def test_invalid_basis(change: dict[str, object]) -> None:
    f = Fixture((row().model_copy(update=change),))
    f.failure(f.post(), 403)
    f.reader.read.assert_not_called()


@pytest.mark.parametrize("change", [
    {"availability": "remote_only"}, {"availability": "missing"}, {"availability": "unreadable"},
    {"quality": "low"}, {"quality": "unknown"}, {"revision": "old"}, {"asset_id": "other"},
])
def test_ineligible(change: dict[str, str]) -> None:
    record = row()
    f = Fixture((record.model_copy(update={"resource": record.resource.model_copy(update=change)}),))
    f.failure(f.post(), 403)
    f.reader.read.assert_not_called()


def test_shared_and_conflict() -> None:
    first = row()
    second = first.model_copy(update={"link_id": "product2", "evidence_id": "proof2"})
    conflict = second.model_copy(update={"verification": "conflict", "evidence_id": None})
    hidden = conflict.model_copy(update={"scope": "secret"})
    assert Fixture((first, second, hidden)).post().content == PNG
    for bad in (conflict, row(JPEG, media="image/jpeg")):
        f = Fixture((first, bad))
        f.failure(f.post(), 403)
        f.reader.read.assert_not_called()


@pytest.mark.parametrize("content", [
    b'{}', b'{"asset_id":"a"}', b'{"asset_id":"a","revision":1}', b'{"asset_id":"../x","revision":"v"}',
    b'{"asset_id":"a","revision":"r","revision":"r"}', b'{"asset_id":"a","revision":"r","scope":"demo"}',
    b'{"asset_id":"a","revision":"r","url":"https://invalid"}', b'{"asset_id":"a","revision":"r","ready":true}',
    b'{"asset_id":"a","revision":"r","user":"alice"}', b'{"asset_id":"a","revision":"r","base64":"abc"}',
])
def test_body(content: bytes) -> None:
    f = Fixture((row(),))
    res = f.send({**headers(), "content-type": "application/json"}, content)
    f.failure(res, 400 if content.count(b'"revision"') > 1 else 422)
    f.reader.permissions.assert_not_called()
    f.reader.read.assert_not_called()


@pytest.mark.parametrize("data", [b"", b"not a picture", PNG[:-10], JPEG[:-4], picture("GIF"), picture(animated=True),
                                  PNG[:42] + b"bad" + PNG[45:], JPEG], ids=["empty", "raw", "png-cut", "jpeg-cut",
                                  "gif", "animated", "crc", "mime"])
def test_invalid_content(data: bytes) -> None:
    f = Fixture((row(data, media="image/jpeg" if data == JPEG[:-4] else "image/png"),), data)
    f.failure(f.post(), 503)


@pytest.mark.parametrize("limit", ["max_bytes", "max_side", "max_pixels", "max_decoded_bytes"])
def test_limits(limit: str) -> None:
    f = Fixture((row(),), limits=replace(ImageLimits(), **{limit: 1}))
    f.failure(f.post(), 403 if limit == "max_bytes" else 503)


def test_no_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    f = Fixture((row(),))
    f.failure(f.post(), 503)


@pytest.mark.parametrize("method", ["permissions", "read"])
@pytest.mark.parametrize("error,code", [(TimeoutError, 504), (RuntimeError, 500), (FileNotFoundError, 403)])
def test_failure(method: str, error: type[Exception], code: int) -> None:
    f = Fixture((row(),))
    getattr(f.reader, method).side_effect = error("/private/" + SECRET)
    f.failure(f.post(), code)


def test_race_and_wrong_content() -> None:
    f = Fixture((row(),))
    f.reader.permissions.side_effect = [(row(),), ()]
    f.failure(f.post(), 403)
    f = Fixture((row(),))
    f.grant.side_effect = [GRANT, None]
    f.failure(f.post(), 403)
    for blob in (ImageBytes(KEY, "batch", JPEG), ImageBytes(KEY, "old", PNG),
                 ImageBytes(ImageKey(asset_id="mal1", revision="old"), "batch", PNG)):
        f = Fixture((row(),))
        f.reader.read.return_value = blob
        f.failure(f.post(), 503)


def test_audit_unavailable() -> None:
    f = Fixture((row(),))
    f.audit.side_effect = RuntimeError(SECRET)
    assert f.post().content == PNG
    f.audit.assert_called_once()


@pytest.mark.parametrize("body,mime,status", [(b"{", "application/json", 400),
                                              (b"x"*2049, "application/json", 413),
                                              (b"{}", "text/plain", 415)])
def test_wire(body: bytes, mime: str, status: int) -> None:
    f = Fixture((row(),))
    f.failure(f.send({**headers(), "content-type": mime}, body), status)
    f.reader.permissions.assert_not_called()


def test_no_query_or_historical_proof() -> None:
    f = Fixture((row(),))
    h = {**headers(), "content-type": "application/json"}
    f.failure(f.send(h, KEY.model_dump_json().encode(), "/images/read?batch=batch"), 422)
    f.reader.read.assert_not_called()
    f = Fixture((row(),))
    del h["Authorization"]
    h["X-Vision-Authorized"] = h["X-Vision-Delegation"] + "." + uuid4().hex
    f.failure(f.post(h), 403)
    f.reader.permissions.assert_not_called()
