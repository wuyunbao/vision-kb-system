"""只在进程内挂载路由，真实执行检索核心。目录、主体与附件均受控。"""
import asyncio
import json
import secrets
import subprocess
import sys
import threading
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import replace
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI

import knowledge_samples as k
import test_case_retrieval as cases
import test_original_image as original
from rag_service import dispatcher, retrieval_api as api
from rag_service.brands import BrandConfigError, load_brands
from rag_service.catalog import QueryContext
from rag_service.composite import CompositeRequest, CompositeResult, retrieve_composite
from rag_service.contracts import RetrievalRequest as Q, RetrievalResult
from rag_service.dispatcher import RetrievalDependencies, retrieve
from test_retrieval_composite import CTX, D, DEPS, DOC_CTX, FAQ, FIGURE, LAMP, PAIR, RIG, SHUTTER, UNKNOWN
from test_retrieval_composite_review import BOTH, MANUAL, pair


class Client:
    def __init__(self) -> None:
        self.events: list[api.AuditEvent] = []
        self.key = secrets.token_urlsafe(32)
        self.access = api.RetrievalAccess(service_key=lambda: self.key, context=lambda: DOC_CTX,
                                          dependencies=lambda ctx: DEPS, audit=self.events.append)

    def app(self) -> FastAPI:
        app = FastAPI()
        app.include_router(api.create_retrieval_router(self.access))
        return app

    async def send(self, **options: Any) -> httpx.Response:
        options.setdefault("headers", {"X-API-Key": self.key})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app()),
                                     base_url="http://asgi.invalid") as client:
            return await client.post("/retrieve", **options)

    def post(self, code: int = 200, **options: Any) -> CompositeResult:
        count = len(self.events)
        response = asyncio.run(self.send(**options))
        assert response.status_code == code
        assert len(self.events) == count + 1
        event = self.events[-1]
        assert event.http_status == code and event.correlation_id == response.headers["x-retrieval-trace"]
        assert self.key not in response.text + repr(event)
        result = CompositeResult.model_validate_json(response.content)
        assert result.status == event.status and result.error_code == event.error_code
        if code != 200:
            assert result.status == "error" and not result.sources and not result.parts
            assert "input" not in response.text and "Traceback" not in response.text
        return result


@pytest.fixture
def client() -> Client:
    return Client()


def compare(client: Client, req: api.Query, deps: RetrievalDependencies = DEPS,
            ctx: QueryContext = DOC_CTX, code: int = 200) -> CompositeResult:
    client.access = replace(client.access, context=lambda: ctx, dependencies=lambda c: deps)
    result = client.post(code, json=req.model_dump())
    assert result == retrieve_composite(req, ctx, deps)
    return result


@pytest.mark.parametrize("text,status", [
    (LAMP, "ok"), ("MV-ID3013PM尺寸图", "ok"), ("OPT-CO40尺寸图", "ok"), (FAQ, "ok"),
    (SHUTTER, "ok"), (FIGURE, "ok"), (RIG, "ok"), (LAMP+"，并解释"+SHUTTER, "ok"),
    (FIGURE+"，并提供"+LAMP, "ok"), (RIG+"，"+FAQ, "ok"), (PAIR, "ok"),
    ("JL-COX2-150X120尺寸图", "partial"), (UNKNOWN, "no_match"),
    ("MC2501A尺寸图", "clarify"), (RIG+"，并查询这台相机的价格", "clarify"),
])
def test_business(client: Client, text: str, status: str) -> None:
    assert compare(client, Q(question=text)).status == status
    assert text not in repr(client.events)


@pytest.mark.parametrize("req", [pair(FAQ, LAMP, FIGURE), pair(RIG, FAQ, FIGURE, LAMP),
                                 pair(RIG, "如何检测倾倒"), pair(LAMP, UNKNOWN)])
def test_structured(client: Client, req: CompositeRequest) -> None:
    hit = compare(client, req)
    assert len(hit.parts) == len(req.queries)
    assert hit.sources and hit.status == ("partial" if hit.parts[-1].result.status == "no_match" else "ok")


def test_shared(client: Client) -> None:
    result = compare(client, BOTH, MANUAL)
    assert [p.result.images[0].resources[0].shared for p in result.parts] == [False, True]
    assert client.events[-1].images == 1


def test_cell(client: Client) -> None:
    doc = replace(cases.DOC, title="电芯上料")
    deps = replace(DEPS, knowledge=k.memory((doc,), cases.ROWS[:3]),
                   cases=cases.MemoryCases((replace(cases.A, title=doc.title),)))
    result = compare(client, Q(question="电芯上料如何定位、检测并配图"), deps)
    assert result.status == "ok" and result.parts[0].result.images


@pytest.mark.parametrize("model", ["AX7C10M/CK250", "MV-CU020-19GC (850nm带通)", "ABC 90°×2"])
def test_model(client: Client, model: str) -> None:
    compare(client, Q(model=model, intent="drawing", top_k=50, min_score=1.0))


@pytest.mark.parametrize("text,field", [(FIGURE, "manual_images"), (RIG, "case_pictures")])
def test_optional(client: Client, text: str, field: str) -> None:
    hit = compare(client, Q(question=text), replace(DEPS, **{field: None}))
    assert hit.status == "partial" and hit.parts[0].result.fragments


def test_unavailable(client: Client) -> None:
    deps = RetrievalDependencies(brands=load_brands(), products=DEPS.products)
    assert compare(client, pair(LAMP, FAQ), deps).status == "partial"
    assert compare(client, Q(question=FAQ), deps, code=503).error_code == "unavailable"
    assert compare(client, Q(question=LAMP), deps).status == "ok"


@pytest.mark.parametrize("body", [
    {}, {"question": " "}, {"intent": "other"}, {"mode": "auto"}, {"top_k": 0}, {"top_k": 51},
    {"top_k": True}, {"top_k": "3"}, {"min_score": -0.1}, {"min_score": 1.1}, {"min_score": "0.5"},
    {"question": 17}, {"queries": []}, {"queries": [{"question": FAQ}]*5},
    {"queries": [{"question": FAQ}], "question": LAMP}, {"queries": [{"question": FAQ, "scope": "root"}]},
    {"path": "D:/secret/hidden.csv"}, {"url": "https://private.invalid"}, {"image": "iVBORw0KGgo"},
    {"question": "D:/secret/file.csv"}, {"question": "https://private.invalid"},
    {"question": "image=/synthetic/private.png"}, {"question": "data:image/png;base64,abcdef"},
    {"attachment_id": "not valid"}, {"user_id": "root"}, {"scopes": ["all"]}, {"scope": "all"},
    {"batch": "other"}, {"context": {}}, {"request_id": "fake"}, {"is_admin": True},
])
def test_invalid(client: Client, body: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Mock()
    monkeypatch.setattr(api, "retrieve_composite", spy)
    if body and not ({"question", "queries"} & body.keys()):
        body = {"question": FAQ, **body}
    client.post(422, json=body)
    spy.assert_not_called()


def test_parsing(client: Client) -> None:
    headers = {"X-API-Key": client.key, "Content-Type": "application/json"}
    for bad in [b"{", b'{"question":"a","question":"b"}', b"\xff", b"["*2000]:
        client.post(400, headers=headers, content=bad)
    client.post(415, content=b"{}")
    client.post(415, headers={**headers, "Content-Type": "multipart/form-data"}, content=b"form")
    client.post(413, content=b"x"*65537, headers=headers)

    async def blocks() -> AsyncIterator[bytes]:
        yield b" "*65536
        yield b"{}"

    client.post(413, content=blocks(), headers=headers)


def test_auth(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Mock()
    monkeypatch.setattr(api, "retrieve_composite", spy)
    client.post(401, headers={}, content=b"{")
    client.post(401, headers={"X-API-Key": secrets.token_hex()}, json={})
    client.post(401, headers=[("X-API-Key", client.key)]*2, json={"question": FAQ})
    client.access = replace(client.access, context=None)
    client.post(403, json={"question": FAQ})
    client.access = replace(client.access, service_key=lambda: "")
    client.post(503, json={"question": FAQ})
    spy.assert_not_called()


@pytest.mark.parametrize("error,status", [
    (TimeoutError, 504), (PermissionError, 403), (RuntimeError, 500), (BrandConfigError, 503),
])
def test_exceptions(client: Client, error: type[Exception], status: int) -> None:
    secret = secrets.token_hex()
    client.access = replace(client.access, dependencies=Mock(side_effect=error("D:/private/"+secret)))
    hit = client.post(status, json={"question": FAQ})
    assert secret not in hit.model_dump_json()+repr(client.events)


def test_attachments(client: Client) -> None:
    attachments, originals = Mock(wraps=D.attachments), Mock(wraps=D.originals)
    deps = replace(D, attachments=attachments, originals=originals)
    req = Q(attachment_id=original.TOKEN)
    client.access = replace(client.access, dependencies=lambda ctx: deps, context=lambda: CTX)
    client.post(403, json=req.model_dump())
    client.access = replace(client.access, authorize_attachment=lambda c, ref: c == CTX and ref == original.TOKEN)
    mixed = req.model_copy(update={"question": "反查原图后提供GPIO输出电路图"})
    assert compare(client, mixed, deps, CTX).status == "clarify"
    attachments.read.assert_not_called()
    originals.read.assert_not_called()
    client.post(403, json={"attachment_id": "other"})
    hit = compare(client, req, deps, CTX)
    assert hit.parts[0].result.images and original.TOKEN not in hit.model_dump_json()+repr(client.events)
    compare(client, req, replace(deps, attachments=None), CTX, 503)


def test_conflict(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    def conflict(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        r = retrieve(q, ctx, deps)
        if q.top_k == 1:
            r.evidence[0].anchor = "另一条"
        return r

    monkeypatch.setattr(dispatcher, "retrieve", conflict)
    req = CompositeRequest(queries=[Q(question=LAMP, top_k=i) for i in (1, 3)])
    assert compare(client, req, code=500).error_code == "internal"


def test_public(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    value = retrieve_composite(Q(question=LAMP), DOC_CTX, DEPS)
    monkeypatch.setattr(api, "retrieve_composite", Mock(return_value=value))
    for secret in (client.key, "D:/private/file.csv", "postgresql://internal", "iVBORw0KGgo"):
        value.parts[0].result.answer = secret
        hit = client.post(500, json={"question": LAMP})
        assert secret not in hit.model_dump_json()+repr(client.events)


def test_audit(client: Client, caplog: pytest.LogCaptureFixture) -> None:
    secret = secrets.token_hex()
    for content in [json.dumps({"question": FAQ, "extra": secret}), '{"secret":"'+secret]:
        result = client.post(422 if "extra" in content else 400, content=content,
                             headers={"X-API-Key": client.key, "Content-Type": "application/json"})
        assert secret not in result.model_dump_json()
    client.access = replace(client.access, audit=Mock(side_effect=ValueError(secret)))
    assert asyncio.run(client.send(json={"question": FAQ})).status_code == 200
    assert secret not in repr(client.events)+caplog.text and "审计接收失败" in caplog.text


def test_isolation(client: Client) -> None:
    principal: ContextVar[QueryContext] = ContextVar("principal")
    seen: list[int] = []

    def provide(ctx: QueryContext) -> RetrievalDependencies:
        seen.append(threading.get_ident())
        return replace(DEPS, products=None) if ctx.request_id == "missing" else DEPS

    client.access = replace(client.access, context=principal.get, dependencies=provide)
    app = client.app()

    async def go() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://asgi.invalid") as c:
            async def call(ctx: QueryContext) -> str:
                token = principal.set(ctx)
                try:
                    response = await c.post("/retrieve", json={"question": LAMP}, headers={
                        "X-API-Key": client.key, "X-Scopes": "demo", "X-Batch": "batch", "X-Request-ID": "forged"})
                    hit = CompositeResult.model_validate_json(response.content)
                    assert hit.request_id == ctx.request_id
                    return hit.status
                finally:
                    principal.reset(token)

            contexts = [DOC_CTX, replace(DOC_CTX, request_id="hidden", scopes=frozenset({"private"})),
                        replace(DOC_CTX, request_id="old", batch="old"), replace(DOC_CTX, request_id="missing")]
            assert await asyncio.gather(*(call(ctx) for ctx in contexts)) == ["ok", "no_match", "no_match", "error"]
            assert len(seen) == 4 and threading.get_ident() not in seen

    asyncio.run(go())


def test_openapi(client: Client) -> None:
    spec = client.app().openapi()
    route = spec["paths"]["/retrieve"]["post"]
    schemas = route["requestBody"]["content"]["application/json"]["schema"]["anyOf"]
    assert {s["title"] for s in schemas} == {"RetrievalRequest", "CompositeRequest"}
    assert "CompositeResult" in spec["components"]["schemas"]
    assert "422" in route["responses"] and client.key not in json.dumps(spec)


def test_import() -> None:
    subprocess.run([sys.executable, "-B", "-c", "import sys, rag_service.retrieval_api; "
                    "assert 'rag_service.server' not in sys.modules and 'lightrag' not in sys.modules"], check=True)


def test_directory_errors(client: Client) -> None:
    port = Mock()
    port.read.side_effect = PermissionError("private")
    assert compare(client, Q(question=FIGURE), replace(DEPS, manual_images=port), code=403).error_code == "access_denied"
    port.read.side_effect = TimeoutError("private")
    deps = replace(DEPS, products=port)
    assert compare(client, pair(FAQ, LAMP), deps).status == "partial"
    assert compare(client, Q(question=LAMP), deps, code=503).error_code == "unavailable"
    assert "private" not in repr(client.events)


def test_sensitive_rejection(client: Client) -> None:
    secret = secrets.token_urlsafe()
    for data in [{"question": client.key}, {"question": "X-API-Key: "+secret},
                 {"question": "asset.internal:1234/path"},
                 {"attachment_id": secret, "is_admin": True}]:
        hit = client.post(422, json=data)
        assert secret not in hit.model_dump_json()+repr(client.events)


def test_missing_configuration(client: Client) -> None:
    client.access = replace(client.access, dependencies=None)
    client.post(503, json={"question": FAQ})
    client.access = replace(client.access, dependencies=lambda c: replace(DEPS, brands=None))
    client.post(503, json={"question": FAQ})
