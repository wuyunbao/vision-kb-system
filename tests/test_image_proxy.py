"""受控普通聊天身份，真实 H-4 联调在隔离进程中执行。"""
import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from secrets import token_hex
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import test_image_read as s
import test_image_read_service as svc
from mcp_server.image_proxy import PATH, Channels, create_image_proxy
from mcp_server.image_proxy_client import MAX_IMAGE
from rag_service.image_access import ImageAccess, MemoryImages

CHAT = "https://chat.invalid"
RAG = "https://rag.invalid"
TOKEN = token_hex()
BODY = dict(conversationId="chat1", **s.KEY.model_dump())


class Lab:
    def __init__(self) -> None:
        self.user = httpx.Response(200, json={"id": "alice", "_id": "alice", "tenantId": "org"})
        self.chat = httpx.Response(200, json={"user": "alice", "conversationId": "chat1", "tenantId": "org"})
        self.user.headers["Set-Cookie"] = "session=secret"
        self.audit = Mock()
        self.calls: list[httpx.Request] = []
        self.mode = ""
        self.rag: httpx.AsyncBaseTransport = httpx.MockTransport(self.image)

    def identity(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.mode == "timeout":
            raise httpx.ReadTimeout(TOKEN)
        return self.user if req.url.path == "/api/user" else self.chat

    def image(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.mode.isdigit():
            return httpx.Response(int(self.mode), text=TOKEN, headers={"location": CHAT})
        if self.mode == "slow":
            raise httpx.ReadTimeout(TOKEN)
        if self.mode == "exception":
            raise RuntimeError(TOKEN)
        trace = "bad" if self.mode == "trace" else uuid4().hex
        headers = {"X-Retrieval-Trace": trace, "X-Image-Quality": "normal", "Content-Type": "image/png",
                   "X-Vision-Authorized": req.headers["X-Vision-Delegation"] + "." + trace,
                   "Set-Cookie": TOKEN, "Location": RAG}
        if self.mode == "missing":
            del headers["X-Vision-Authorized"]
        headers.update({"ack": {"X-Vision-Authorized": TOKEN}, "type": {"Content-Type": "image/svg+xml"},
                        "quality": {"X-Image-Quality": "bad"}, "large": {"Content-Length": str(MAX_IMAGE + 1)},
                        "encoded": {"Content-Encoding": "identity, gzip"}}.get(self.mode, {}))
        pairs = list(headers.items())
        if self.mode.startswith("dup"):
            name = self.mode[3:]
            pairs.append((name.lower(), headers[name]))
        data = {"empty": b"", "format": s.JPEG, "bad": b"junk"}.get(self.mode, s.PNG)
        return httpx.Response(200, headers=pairs, content=data)

    def client(self) -> httpx.AsyncClient:
        cfg = Channels(CHAT, RAG, s.SECRET, s.PROOF, httpx.MockTransport(self.identity), self.rag)
        app = create_image_proxy(cfg, self.audit)
        assert [r.path for r in app.routes] == [PATH]
        return svc.service._client(app)

    async def submit(self, status: int, body: bytes = json.dumps(BODY).encode(), token: str = TOKEN) -> httpx.Response:
        headers = {"Cookie": "session=secret", "Content-Type": "application/json",
                   "X-Vision-User": "mallory", "X-Vision-Delegation": "fake", "X-API-Key": "fake"}
        if token:
            headers["Authorization"] = "Bearer " + token
        async with self.client() as client:
            res = await client.post(PATH, content=body, headers=headers)
        assert res.status_code == status
        assert res.headers["cache-control"] == "no-store" and res.headers["x-content-type-options"] == "nosniff"
        assert not {"set-cookie", "location", "x-vision-authorized", "authorization"} & set(res.headers)
        event = self.audit.call_args.args[0]
        assert event.status == status and event.request_id == res.headers["x-retrieval-trace"]
        if status != 200:
            assert res.json()["request_id"] == event.request_id and res.json()["error_code"] == event.error_code
        for secret in (TOKEN, s.SECRET, s.PROOF, CHAT, RAG, "session=secret", "alice", "chat1"):
            assert secret not in repr((res.content, res.headers, event))
        return res


@pytest.mark.parametrize("mode,status", [
    ("", 200), ("missing", 502), ("ack", 502), ("trace", 502), ("401", 502), ("403", 403),
    ("404", 403), ("503", 503), ("504", 504), ("302", 503), ("type", 502), ("empty", 502),
    ("format", 502), ("bad", 502), ("large", 502), ("quality", 502), ("slow", 504), ("exception", 500),
    ("encoded", 502), ("dupX-Vision-Authorized", 502), ("dupX-Retrieval-Trace", 502),
    ("dupX-Image-Quality", 502), ("dupContent-Type", 502),
])
def test_channels(mode: str, status: int) -> None:
    lab = Lab()
    lab.mode = mode
    res = asyncio.run(lab.submit(status))
    user, chat, image = lab.calls
    assert [str(r.url) for r in lab.calls] == [CHAT + "/api/user", CHAT + "/api/convos/chat1", RAG + "/images/read"]
    for req in (user, chat):
        assert req.method == "GET" and req.headers["authorization"] == "Bearer " + TOKEN
        assert not {"cookie", "x-api-key", "x-vision-user", "x-vision-delegation"} & set(req.headers)
    assert image.method == "POST" and json.loads(image.content) == s.KEY.model_dump()
    assert image.headers["authorization"] == "Bearer " + s.PROOF and image.headers["x-api-key"] == s.SECRET
    assert image.headers["x-vision-user"] == "alice" and image.headers["x-vision-conversation"] == "chat1"
    assert "cookie" not in image.headers and image.headers["x-vision-delegation"].startswith("v1.")
    lab.audit.assert_called_once()
    if status == 200:
        assert res.content == s.PNG and lab.audit.call_args.args[0].rag_trace


@pytest.mark.parametrize("stage,code,obj,status", [
    ("user", 401, {}, 401), ("user", 302, {}, 503), ("user", 500, {}, 503),
    ("user", 200, [], 502), ("user", 200, {}, 502), ("user", 200, {"id": "a", "_id": "b"}, 502),
    ("user", 200, {"id": 1}, 502), ("chat", 401, {}, 401), ("chat", 404, {}, 404),
    ("chat", 403, {}, 403), ("chat", 200, {"conversationId": "chat2", "user": "alice"}, 403),
    ("chat", 200, {"conversationId": "chat1", "user": "bob"}, 403),
    ("chat", 200, {"conversationId": "chat1", "user": "alice", "tenantId": "other"}, 403),
])
def test_stop(stage: str, code: int, obj: object, status: int) -> None:
    lab = Lab()
    setattr(lab, stage, httpx.Response(code, json=obj, headers={"Location": RAG}))
    asyncio.run(lab.submit(status))
    assert len(lab.calls) == (1 if stage == "user" else 2)
    assert lab.audit.call_args.args[0].stage == ("user" if stage == "user" else "conversation")


@pytest.mark.parametrize("body", [b"{}", b"[]", b"x", b'{"conversationId":"x","conversationId":"chat1",'
                                  b'"asset_id":"mal1","revision":"sample"}',
                                  json.dumps(dict(BODY, conversationId="../api")).encode(),
                                  json.dumps(dict(BODY, user="mallory")).encode()])
def test_request(body: bytes) -> None:
    lab = Lab()
    asyncio.run(lab.submit(400, body))
    assert not lab.calls


def test_limits_and_audit() -> None:
    lab = Lab()
    asyncio.run(lab.submit(401, token=""))
    asyncio.run(lab.submit(413, b"x" * 4097))
    assert not lab.calls
    lab.mode = "timeout"
    asyncio.run(lab.submit(504))
    assert len(lab.calls) == 1
    lab.mode = ""
    lab.audit.side_effect = RuntimeError(TOKEN)
    assert asyncio.run(lab.submit(200)).content == s.PNG
    assert len(lab.calls) == 4 and lab.audit.call_count == 4


@pytest.mark.parametrize("base", ["", RAG, "file:///path", CHAT + "/path", CHAT + "?mode=x"])
def test_no_unsafe_configuration(base: str) -> None:
    with pytest.raises(ValueError):
        Channels(base, RAG, s.SECRET, s.PROOF)


def test_stream_cutoff() -> None:
    lab = Lab()
    steps = []

    class Large(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            block = bytes(1024 * 1024)
            for i in range(20):
                steps.append(i)
                yield block

    def send(req: httpx.Request) -> httpx.Response:
        headers = lab.image(req).headers
        del headers["content-length"]
        return httpx.Response(200, headers=headers, stream=Large())

    lab.rag = httpx.MockTransport(send)
    asyncio.run(lab.submit(502))
    assert len(steps) == 17


def test_concurrent_users() -> None:
    asyncio.run(_concurrent())


async def _concurrent() -> None:
    tokens = {token_hex(): "alice", token_hex(): "bob"}
    lab = Lab()
    calls: list[httpx.Request] = []

    async def lookup(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        name = tokens[req.headers["authorization"][7:]]
        await asyncio.sleep(0)
        if req.url.path == "/api/user":
            return httpx.Response(200, json={"_id": name}, headers={"Set-Cookie": "test=" + name})
        return httpx.Response(200, json={"conversationId": name + "-chat", "user": name})

    cfg = Channels(CHAT, RAG, s.SECRET, s.PROOF, httpx.MockTransport(lookup), lab.rag)
    async with svc.service._client(create_image_proxy(cfg, lab.audit)) as client:
        results = await asyncio.gather(*(
            client.post(PATH, headers={"Authorization": "Bearer " + token},
                        json=dict(BODY, conversationId=name + "-chat", asset_id=name))
            for _ in range(10) for token, name in tokens.items()))
    assert all(r.content == s.PNG for r in results)
    assert len({r.headers["x-retrieval-trace"] for r in results}) == 20
    assert len(calls) == 40 and len(lab.calls) == lab.audit.call_count == 20
    assert len({r.headers["x-vision-delegation"] for r in lab.calls}) == 20
    assert all("cookie" not in r.headers for r in calls + lab.calls)
    for req in lab.calls:
        name = json.loads(req.content)["asset_id"]
        assert req.headers["x-vision-user"] == name
        assert req.headers["x-vision-conversation"] == name + "-chat"


def test_real_h4(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=ROOT, timeout=90, check=True)


async def _integration() -> None:
    svc.service._engine()
    f = s.Fixture(())
    first = s.row().model_copy(update={"link_id": "l_mal_1", "evidence_id": "arealight_2"})
    records = {s.KEY: (first,)}
    blobs = {("batch", s.KEY): s.PNG}
    f.images = ImageAccess(MemoryImages(records, blobs))
    app = svc._app(f)
    q = svc.ImageQuery(question=svc.catalog.LAMP)
    async with svc.service._client(app) as client:
        result = await client.post("/retrieve", headers=s.headers(), json=q.model_dump(exclude_none=True))
    image = svc.convert(result.json(), result.headers["X-Retrieval-Trace"], q)
    ref, = svc.manifest(image).images
    body = json.dumps(dict(conversationId="chat1", asset_id=ref.asset_id, revision=ref.revision)).encode()
    lab = Lab()
    lab.rag = httpx.ASGITransport(app=app)
    for _ in range(2):
        assert (await lab.submit(200, body)).content == s.PNG
        assert lab.audit.call_args.args[0].rag_trace == f.audit.call_args.args[0].correlation_id
    f.grant.return_value = None
    await lab.submit(403, body)
    f.grant.return_value = s.GRANT
    records[s.KEY] = (first.model_copy(update={"active": False}),)
    await lab.submit(403, body)
    records[s.KEY] = (first,)
    count = f.audit.call_count
    lab.chat = httpx.Response(200, json={"user": "bob", "conversationId": "chat1"})
    await lab.submit(403, body)
    lab.user = httpx.Response(401)
    await lab.submit(401, body)
    assert f.audit.call_count == count
    for kind, quality in [("manual", "low"), ("case", "normal")]:
        records[svc.SECOND] = (s.row(s.JPEG, svc.SECOND, kind, quality, "image/jpeg"),)
        blobs["batch", svc.SECOND] = s.JPEG
        other = Lab()
        other.rag = lab.rag
        reply = await other.submit(200, json.dumps(dict(BODY, revision="V2")).encode())
        assert reply.content == s.JPEG and reply.headers["x-image-quality"] == quality


if __name__ == "__main__":
    asyncio.run(_integration())
