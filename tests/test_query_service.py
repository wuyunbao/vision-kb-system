"""隔离进程加载正式应用。只替换外部 LightRAG，引擎调用计数包裹真实统一核心。"""
import asyncio
import os
import secrets
import subprocess
import sys
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from rag_service import retrieval_api as api
from rag_service.brands import BrandConfigError
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.query_adapter import QueryResponse, to_response
from rag_service.reranking import CosineReranker
from test_knowledge_reranking import A, B, DATA, Q
from test_retrieval_composite import DEPS, DOC_CTX, FAQ, FIGURE, LAMP, PAIR, RIG, SHUTTER, UNKNOWN
from test_retrieval_service import _client, _engine, _schema
from test_vector_recall import Fake

KEY = secrets.token_hex()
HEAD = {"X-API-Key": KEY}
MODES = ("local", "global", "hybrid", "naive", "mix")
USER = ContextVar[QueryContext | None]("user", default=DOC_CTX)
EVENTS: list[api.AuditEvent] = []
ACCESS = api.RetrievalAccess(service_key=lambda: KEY, context=USER.get, dependencies=lambda ctx: DEPS,
                             audit=EVENTS.append)


async def _legacy(engine: Mock) -> None:
    from rag_service import server
    _schema(server.api)
    async with server.api.router.lifespan_context(server.api), _client(server.api) as c:
        for mode in MODES:
            res = await c.post("/query?unified_query=true", headers={"X-Unified-Query": "true"},
                               json=dict(query=FAQ, mode=mode, unified_query=True))
            assert res.json() == dict(status="ok", mode=mode, response="受控回答", references=[])
            assert engine.aquery.await_args.kwargs["param"].mode == mode
    assert engine.aquery.await_count == len(MODES)


async def _business(c: httpx.AsyncClient) -> None:
    texts = [FAQ, SHUTTER, LAMP, PAIR, "JL-COX2-150X120尺寸图", "MC2501A尺寸图", UNKNOWN, FIGURE, RIG,
             RIG+"，"+FAQ+"？", LAMP+"；"+SHUTTER, FAQ+"；"+UNKNOWN, "生成方案", RIG+"，如何检测倾倒？"]
    inputs = [dict(query=t) for t in texts]
    inputs += [dict(query=FAQ, mode=m, top_k=n) for m in MODES for n in (1, 50)]
    inputs += [dict(query=FAQ, brand_filter=[b]) for b in ("OPT", "大华/OPT", "未收录", "海康机器人/Hikrobot")]
    inputs += [dict(query=FAQ, min_score=s) for s in (0, 0.2, 0.8)]
    for data in inputs:
        q = RetrievalRequest(question=data["query"], **{k: v for k, v in data.items() if k != "query"})
        hit = api.retrieve_composite(q, DOC_CTX, DEPS)
        before = len(EVENTS)
        with patch.object(api, "retrieve_composite", wraps=api.retrieve_composite) as spy:
            res = await c.post("/query?legacy=true", headers=HEAD, json=data)
            spy.assert_called_once()
            assert spy.call_args.args[0] == q
        assert len(EVENTS) == before+1 and EVENTS[-1].endpoint == "/query"
        assert EVENTS[-1].correlation_id == res.headers["X-Retrieval-Trace"]
        assert FAQ not in repr(EVENTS[-1]) and KEY not in repr(EVENTS[-1])
        assert res.headers["cache-control"] == "no-store"
        assert res.status_code == (503 if q.min_score is not None else 200)
        out = QueryResponse.model_validate_json(res.content)
        assert out == to_response(hit, q) and out.mode == q.mode
        if q.brand_filter:
            assert out.status == ("ok" if q.brand_filter == ["OPT"] else "clarify")
    res = await c.post("/retrieve", headers=HEAD, json={"question": FAQ})
    assert res.status_code == 200 and EVENTS[-1].endpoint == "/retrieve" and "parts" in res.json()


async def _security(c: httpx.AsyncClient) -> None:
    with patch.object(api, "retrieve_composite", wraps=api.retrieve_composite) as spy:
        for headers in ({}, {"X-API-Key": secrets.token_hex()}):
            res = await c.post("/query", headers=headers, json={"query": FAQ})
            assert res.status_code == 401 and res.json()["error_code"] == "access_denied"
        for data in [{}, {"query": " "}, {"query": "D:/private/data.csv"}, {"query": "https://private.invalid"},
                     {"query": KEY}, {"query": FAQ, "attachment_id": "foo"}, {"query": FAQ, "user": "foo"},
                     {"query": FAQ, "batch": "foo"}, {"query": FAQ, "mode": "invalid"},
                     {"query": FAQ, "min_score": -1}, {"query": FAQ, "unified_query": False}]:
            res = await c.post("/query", headers=HEAD, json=data)
            assert res.status_code == 422 and KEY not in res.text and "private" not in res.text
        for body, code in [(b"{", 400), (b'{"query":"a","query":"b"}', 400), (b"x"*65537, 413)]:
            res = await c.post("/query", headers={**HEAD, "content-type": "application/json"}, content=body)
            assert res.status_code == code and res.json()["status"] == "error"
        spy.assert_not_called()


async def _failures() -> None:
    from rag_service import server
    deps = Mock(return_value=DEPS)
    base = replace(ACCESS, dependencies=deps)
    for access, code in [(replace(base, service_key=lambda: None), 503), (replace(base, context=None), 403),
                         (replace(base, dependencies=None), 503)]:
        async with _client(server.create_app(access, unified_query=True)) as c:
            res = await c.post("/query", headers=HEAD, json={"query": FAQ})
            assert res.status_code == code
    deps.assert_not_called()
    async with _client(server.create_app(base, unified_query=True)) as c:
        for exc, code in [(BrandConfigError, 503), (TimeoutError, 504), (RuntimeError, 500), (PermissionError, 403)]:
            with patch.object(server, "load_brands", side_effect=exc(KEY)):
                res = await c.post("/query", headers=HEAD, json={"query": FAQ})
                assert res.status_code == code and KEY not in res.text
                assert res.json()["status"] == "error" and not res.json()["references"]
        deps.assert_not_called()
        for exc, code in [(TimeoutError, 504), (RuntimeError, 500)]:
            deps.side_effect = exc(KEY)
            res = await c.post("/query", headers=HEAD, json={"query": FAQ})
            assert res.status_code == code and KEY not in res.text


async def _scored() -> None:
    from rag_service import server
    scorer = CosineReranker(Fake({Q: (1, 0), A.text: (0, 2), B.text: (3, 0)}))
    access = replace(ACCESS, dependencies=lambda ctx: replace(DEPS, knowledge=DATA, scorer=scorer))
    async with _client(server.create_app(access, unified_query=True)) as c:
        for score, ids in [(0, ["b", "a"]), (0.2, ["b", "a"]), (0.9, ["b"])]:
            res = await c.post("/query", headers=HEAD, json=dict(query=Q, min_score=score))
            assert res.status_code == 200
            assert [e["evidence_id"] for e in res.json()["references"]] == ids


async def _user(c: httpx.AsyncClient, ctx: QueryContext) -> None:
    token = USER.set(ctx)
    try:
        res = await c.post("/query", headers=HEAD, json={"query": FAQ})
        assert res.json()["request_id"] == ctx.request_id
        assert bool(res.json()["references"]) == (ctx == DOC_CTX)
        if ctx != DOC_CTX:
            assert "Q002" not in res.text
    finally:
        USER.reset(token)


async def _check(scenario: str) -> None:
    engine = _engine().return_value
    from rag_service import server
    if scenario == "legacy":
        await _legacy(engine)
        return
    app = server.create_app(ACCESS, unified_query=True)
    _schema(app)
    async with app.router.lifespan_context(app), _client(app) as c:
        if scenario == "business":
            await _business(c)
            await _scored()
        else:
            await _security(c)
            await _failures()
            await asyncio.gather(_user(c, DOC_CTX), _user(c, replace(DOC_CTX, request_id="old", batch="old")),
                                 _user(c, replace(DOC_CTX, request_id="deny", scopes=frozenset({"other"}))))
    engine.aquery.assert_not_awaited()
    engine.initialize_storages.assert_awaited_once()
    engine.finalize_storages.assert_awaited_once()


@pytest.mark.parametrize("scenario", ["legacy", "business", "security"])
def test_application(scenario: str, tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "HOME"}}
    env.update(WORKING_DIR=str(tmp_path), EMBEDDING_MODEL="test-embedding", LLM_MODEL="test-model")
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), scenario],
                   cwd=ROOT, env=env, check=True, timeout=90)


if __name__ == "__main__":
    asyncio.run(_check(sys.argv[1]))
