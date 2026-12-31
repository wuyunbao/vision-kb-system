"""在独立子进程验证正式应用。替身仅覆盖外部 LightRAG 包及网络监听边界。"""
import asyncio
import json
import os
import runpy
import secrets
import shutil
import subprocess
import sys
import warnings
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "rag_service"
ROUTES = {
    "/health": "get", "/documents/status_counts": "get", "/kg/stats": "get",
    "/documents/text": "post", "/kg/custom": "post", "/query": "post", "/retrieve": "post",
}


def _engine() -> Mock:
    for name in ("lightrag", "lightrag.llm", "lightrag.llm.openai", "lightrag.utils"):
        sys.modules[name] = ModuleType(name)
    factory = Mock()
    factory.return_value.initialize_storages = AsyncMock()
    factory.return_value.finalize_storages = AsyncMock()
    factory.return_value.aquery = AsyncMock(return_value="受控回答")
    factory.return_value.doc_status.get_all_status_counts = AsyncMock(return_value={})
    graph = SimpleNamespace(nodes=lambda: [], number_of_edges=lambda: 0)
    factory.return_value.chunk_entity_relation_graph._get_graph = AsyncMock(return_value=graph)
    package = sys.modules["lightrag"]
    package.LightRAG = factory
    package.QueryParam = SimpleNamespace
    sys.modules["lightrag.utils"].EmbeddingFunc = SimpleNamespace
    external = sys.modules["lightrag.llm.openai"]
    external.openai_complete_if_cache = AsyncMock(side_effect=AssertionError)
    external.openai_embed = SimpleNamespace(func=AsyncMock(side_effect=AssertionError))
    return factory


def _schema(app: FastAPI) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        spec = app.openapi()
    assert app.title == "Vision KB Embedded LightRAG Service"
    assert {path: list(verbs) for path, verbs in spec["paths"].items()} == {
        path: [verb] for path, verb in ROUTES.items()}
    post = spec["paths"]["/retrieve"]["post"]
    variants = post["requestBody"]["content"]["application/json"]["schema"]["anyOf"]
    assert {item["title"] for item in variants} == {"RetrievalRequest", "CompositeRequest"}
    for status in ("200", "400", "401", "403", "413", "415", "422", "500", "503", "504"):
        response = post["responses"][status]["content"]["application/json"]
        assert response["schema"]["$ref"].endswith("/CompositeResult")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://asgi.invalid")


async def _default() -> None:
    factory = _engine()
    from rag_service import server
    from rag_service.composite_merge import CompositeResult

    _schema(server.api)
    factory.assert_not_called()
    async with server.api.router.lifespan_context(server.api), _client(server.api) as client:
        factory.assert_called_once()
        engine = factory.return_value
        engine.initialize_storages.assert_awaited_once()
        h = (await client.get("/health")).json()
        assert h == dict(status="healthy", mode="embedded-python-library", llm_model="test-model",
                         embedding_model="test-embedding", embedding_dim=1024,
                         embedding_max_token_size=8192, chunk_token_size=700)
        key = secrets.token_hex()
        valid = {"X-API-Key": key}
        req = {"query": "  历史查询  ", "top_k": 3, "mode": "mix"}
        assert (await client.post("/query", json=req)).status_code == 200
        for setting, headers, code in [(None, {}, 503), (" ", {}, 503), (key, {}, 401),
                                       (key, {"X-API-Key": secrets.token_hex()}, 401), (key, valid, 403)]:
            if setting is not None:
                os.environ["LIGHTRAG_API_KEY"] = setting
            r = await client.post("/retrieve", headers=headers, json={"question": "查询"})
            assert r.status_code == code and key not in r.text
            assert CompositeResult.model_validate_json(r.content).status == "error"
            assert r.headers["x-retrieval-trace"] and r.headers["cache-control"] == "no-store"
        assert (await client.post("/query", json=req)).status_code == 401
        r = await client.post("/query", headers=valid, json=req)
        assert r.json() == dict(status="ok", mode="mix", response="受控回答", references=[])
        args = engine.aquery.await_args
        assert args.args == ("历史查询",) and args.kwargs["param"].top_k == 3
        assert args.kwargs["param"].include_references
        for path in ("/documents/status_counts", "/kg/stats"):
            assert (await client.get(path)).status_code == 401
        assert (await client.get("/documents/status_counts", headers=valid)).json() == {"status_counts": {}}
        assert (await client.get("/kg/stats", headers=valid)).json() == {
            "status": "ok", "node_count": 0, "edge_count": 0, "sample_entities": []}
        for path in ("/documents/text", "/kg/custom"):
            assert (await client.post(path, json={"text": "拒绝"})).status_code == 401
        engine.ainsert.assert_not_called()
        engine.ainsert_custom_kg.assert_not_called()
        factory.assert_called_once()
        engine.finalize_storages.assert_not_called()
    engine.finalize_storages.assert_awaited_once()


async def _access() -> None:
    _engine()
    from rag_service import server, retrieval_api
    from test_retrieval_composite import DOC_CTX, DEPS, FAQ
    from test_original_image import TOKEN

    key = secrets.token_hex()
    headers = {"X-API-Key": key, "X-Scopes": "demo", "X-Batch": "batch", "X-User-ID": "forged"}
    provider = Mock(return_value=DEPS)
    base = retrieval_api.RetrievalAccess(service_key=lambda: key, dependencies=provider)
    identified = replace(base, context=lambda: DOC_CTX)
    with patch.object(retrieval_api, "retrieve_composite", wraps=retrieval_api.retrieve_composite) as spy:
        for access, body, code in (
            (base, {"question": FAQ}, 403),
            (base, {"question": FAQ, "scopes": ["demo"], "user_id": "forged"}, 422),
            (replace(identified, dependencies=None), {"question": FAQ}, 503),
            (identified, {"attachment_id": TOKEN}, 403),
            (replace(identified, dependencies=Mock(side_effect=TimeoutError("private"))), {"question": FAQ}, 504),
        ):
            async with _client(server.create_app(access)) as client:
                r = await client.post("/retrieve", headers=headers, json=body)
                assert r.status_code == code and "private" not in r.text and TOKEN not in r.text
                assert "forged" not in r.text and key not in r.text
        spy.assert_not_called()
        provider.assert_not_called()


async def _business() -> None:
    factory = _engine()
    from rag_service import server
    from rag_service.composite import CompositeResult, retrieve_composite
    from rag_service.retrieval_api import RetrievalAccess
    from test_original_image import TOKEN, SINGLE, MemoryOriginals
    from test_retrieval_composite import CTX, D, DOC_CTX, DEPS, FAQ, FIGURE, LAMP, PAIR, Q, RIG, UNKNOWN
    from test_retrieval_composite_review import pair

    key = secrets.token_hex()
    events = []
    upload = replace(D, originals=MemoryOriginals(SINGLE))
    for ctx, deps, samples in [
        (DOC_CTX, DEPS, [(Q(question=LAMP), "ok"), (Q(question=PAIR), "ok"), (Q(question=FAQ), "ok"),
                         (Q(question=FIGURE), "ok"), (Q(question=RIG), "ok"), (pair(FAQ, FIGURE, LAMP), "ok"),
                         (Q(question=RIG+"，"+FAQ), "ok"), (pair(LAMP, UNKNOWN), "partial"),
                         (Q(question="MC2501A尺寸图"), "clarify"), (Q(question=UNKNOWN), "no_match")]),
        (CTX, upload, [(Q(attachment_id=TOKEN), "ok")]),
    ]:
        access = RetrievalAccess(service_key=lambda: key, context=lambda: ctx, audit=events.append,
                                 dependencies=lambda c: deps, authorize_attachment=lambda c, ref: c == CTX and ref == TOKEN)
        app = server.create_app(access)
        _schema(app)
        async with _client(app) as client:
            for q, expected in samples:
                r = await client.post("/retrieve", headers={"X-API-Key": key}, json=q.model_dump())
                result = CompositeResult.model_validate_json(r.content)
                assert r.status_code == 200 and result.status == expected
                assert result == retrieve_composite(q, ctx, deps)
                assert r.headers["x-retrieval-trace"] == events[-1].correlation_id
                assert TOKEN not in r.text and key not in r.text
    assert len(events) == 11 and TOKEN not in repr(events) and key not in repr(events)
    factory.assert_not_called()


async def _isolation() -> None:
    _engine()
    from rag_service import server
    from rag_service.catalog import QueryContext
    from rag_service.retrieval_api import RetrievalAccess
    from test_retrieval_composite import DOC_CTX, DEPS, LAMP

    principal: ContextVar[QueryContext] = ContextVar("principal")
    key = secrets.token_hex()
    access = RetrievalAccess(service_key=lambda: key, context=principal.get, dependencies=lambda ctx: DEPS)
    async with _client(server.create_app(access)) as client:
        async def lookup(ctx: QueryContext) -> str:
            token = principal.set(ctx)
            try:
                reply = await client.post("/retrieve", json={"question": LAMP}, headers={"X-API-Key": key})
                assert reply.status_code == 200 and reply.json()["request_id"] == ctx.request_id
                return reply.json()["status"]
            finally:
                principal.reset(token)

        contexts = [DOC_CTX, replace(DOC_CTX, request_id="other", scopes=frozenset({"other"})),
                    replace(DOC_CTX, request_id="old", batch="old")]
        assert await asyncio.gather(*(lookup(c) for c in contexts)) == ["ok", "no_match", "no_match"]


async def _image() -> None:
    factory = _engine()
    from rag_service import brands, server
    from rag_service.catalog import QueryContext
    from rag_service.retrieval_api import RetrievalAccess, RetrievalDependencies

    path = Path.cwd() / "config" / "brands.json"
    if path.resolve().is_relative_to(ROOT) or path.is_symlink():
        raise AssertionError("仅可在仓库外的模拟镜像目录中测试配置异常")
    assert brands.DEFAULT_PATH == path and Path(server.__file__).parent == Path.cwd() / "rag_service"
    assert Path.cwd() != ROOT and not (Path.cwd() / "tests").exists()
    index = brands.load_brands()
    assert index == brands.load_brands(ROOT / "config" / "brands.json")
    assert len(index.config.brands) == 14
    key = secrets.token_hex()
    ctx = QueryContext("check", frozenset({"test"}), "sample")
    access = RetrievalAccess(service_key=lambda: key, context=lambda: ctx,
                             dependencies=lambda c: RetrievalDependencies(brands=index))
    app = server.create_app(access)
    raw = path.read_bytes()
    conflict = json.loads(raw)
    conflict["brands"][0] = conflict["brands"][1]
    path.unlink()
    async with app.router.lifespan_context(app), _client(app) as client:
        for content in (None, b"{", json.dumps(conflict).encode(), raw):
            if content is not None:
                path.write_bytes(content)
            r = await client.post("/retrieve", json={"question": "查询产品价格"}, headers={"X-API-Key": key})
            assert r.status_code == (200 if content == raw else 503)
            assert r.json()["status"] == ("clarify" if content == raw else "error")
            assert str(path) not in r.text and "brands.json" not in r.text
            assert (await client.get("/health")).json()["status"] == "healthy"
    factory.assert_called_once()
    factory.return_value.finalize_storages.assert_awaited_once()


async def _launch() -> None:
    _engine()
    script = Path.cwd() / "rag_service" / "server.py"
    with patch("uvicorn.run") as start:
        if sys.argv[1] == "script":
            sys.path[0] = str(script.parent)
            runpy.run_path(str(script), run_name="__main__")
        else:
            runpy.run_module("rag_service.server", run_name="__main__", alter_sys=True)
        start.assert_called_once()
        _schema(start.call_args.args[0])
        assert start.call_args.kwargs == {"host": os.environ["RAG_HOST"], "port": int(os.environ["RAG_PORT"])}


@pytest.mark.parametrize("scenario", ["default", "access", "business", "isolation", "image", "script", "module"])
def test_service(scenario: str, tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "HOME"}}
    env.update(WORKING_DIR=str(tmp_path / "data" / "rag_storage"), EMBEDDING_MODEL="test-embedding",
               LLM_MODEL="test-model", RAG_HOST="test-host", RAG_PORT=str(10000 + secrets.randbelow(50000)))
    cwd = ROOT
    if scenario in {"script", "module", "image"}:
        cwd = tmp_path / "app"
        target = cwd / "rag_service"
        target.mkdir(parents=True)
        (cwd / "config").mkdir()
        (cwd / "data" / "inputs").mkdir(parents=True)
        shutil.copyfile(ROOT / "config" / "brands.json", cwd / "config" / "brands.json")
        for file in PACKAGE.glob("*.py"):
            shutil.copyfile(file, target / file.name)
    subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), scenario],
                   env=env, cwd=cwd, check=True, timeout=60)


def test_packaging() -> None:
    dockerfile = (PACKAGE / "Dockerfile").read_text("utf8")
    assert [line for line in dockerfile.splitlines() if line.startswith("COPY ")] == [
        "COPY requirements.txt ./", "COPY *.py /app/rag_service/"]
    assert 'CMD ["python", "-m", "rag_service.server"]' in dockerfile
    assert "WORKDIR /app" in dockerfile and "FROM python:3.11-slim" in dockerfile
    assert not list(PACKAGE.glob("test*.py"))
    compose = (ROOT / "docker-compose.yml").read_text("utf8").split("\n  lightrag:\n")[1]
    volumes = compose.split("\n    volumes:\n")[1].split("\n    depends_on:")[0]
    for line in ("type: bind", "source: ./config/brands.json", "target: /app/config/brands.json",
                 "read_only: true", "create_host_path: false", "/app/data/rag_storage", "/app/data/inputs"):
        assert volumes.count(line) == 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    checks = {"default": _default, "access": _access, "business": _business, "isolation": _isolation,
              "image": _image, "script": _launch, "module": _launch}
    asyncio.run(checks[sys.argv[1]]())
