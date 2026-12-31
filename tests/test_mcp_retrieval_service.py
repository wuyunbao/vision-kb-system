"""独立进程内的同步 MCP 工具到 ASGI 应用。受控注册、渲染、引擎及审计边界。"""
import asyncio
import inspect
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Callable
from unittest.mock import Mock, patch

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import knowledge_samples as k
from test_query_service import ACCESS, KEY, _engine
from test_retrieval_composite import DEPS, FAQ, FIGURE, LAMP, PAIR, RIG, SHUTTER, UNKNOWN

TOOL = "search_knowledge_graph"
FACTORY = httpx.Client
ANGLE = "微距镜头D:19.6°, H:16.2°是角度吗？"
BUDGET = RIG+"；MV-ID3050PM尺寸图；MV-ID3013PM尺寸图；R5016MG-12M-WGG01尺寸图"
CATEGORY = "MC2501A尺寸图"
MISSING = "JL-COX2-150X120尺寸图"
QUESTIONS = (LAMP, PAIR, MISSING, CATEGORY, "MV-CH250-90YM尺寸图", UNKNOWN, FAQ, SHUTTER, FIGURE, RIG,
             RIG+"，"+FAQ+"？", LAMP+"；"+UNKNOWN, LAMP+"；"+CATEGORY, "生成方案", ANGLE, BUDGET)
EXPECTED = ("ok", "ok", "partial", "clarify", "clarify", "no_match", "ok", "ok", "ok", "ok", "ok",
            "partial", "partial", "clarify", "ok", "ok")
Tool = Callable[..., dict[str, Any]]


def _load() -> ModuleType:
    registry: dict[str, Tool] = {}

    def register(fn: Tool) -> Tool:
        registry[fn.__name__] = fn
        return fn

    stub = SimpleNamespace(tool=lambda **kw: register, http_app=lambda **kw: SimpleNamespace(lifespan=None))
    sys.modules["fastmcp.tools"] = SimpleNamespace(ToolResult=SimpleNamespace)
    sys.modules["fastmcp"] = SimpleNamespace(FastMCP=lambda name: stub)
    sys.modules["docxtpl"] = SimpleNamespace(DocxTemplate=Mock())
    sys.path.insert(0, str(ROOT / "mcp_server"))
    import server
    expected = {"evaluate_requirement_feasibility", TOOL, "calc_vision_formula", "query_hardware_sql",
                "render_and_export_solution", "check_compatibility", "search_image_assets",
                "lookup_product_spec", "select_compatible_kit", "verify_hardware_compatibility",
                "evaluate_bom_pricing", "search_visual_assets"}
    assert set(registry) == expected
    assert "search_vision_images" not in str(server.query_hardware_sql.__doc__)
    registry.clear()
    with patch.dict(os.environ, {key: os.urandom(24).hex() for key in (
        "MCP_API_KEY", "VISION_MCP_IDENTITY_KEY", "VISION_MCP_TOKEN", "VISION_RAG_TOKEN", "LIGHTRAG_API_KEY"
    )} | {"LIGHTRAG_BASE_URL": "http://asgi.invalid"}):
        assert server.published_app() is not server.api
    assert set(registry) == expected | {"search_vision_images"}
    assert registry["search_vision_images"] is server.search_vision_images
    fn = registry[TOOL]
    assert fn is server.search_knowledge_graph and not inspect.iscoroutinefunction(fn)
    params = inspect.signature(fn).parameters
    assert list(params) == ["question", "mode", "top_k"]
    assert params["mode"].default == "hybrid" and params["top_k"].default == 8
    return server


def _transport(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> httpx.Client:
    return FACTORY(transport=httpx.MockTransport(handler), **kwargs)


async def _post(app: Any, req: httpx.Request) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        res = await client.post(str(req.url), content=req.content, headers=req.headers)
        return httpx.Response(res.status_code, content=res.content, headers=res.headers)


def _check(out: dict[str, Any], res: httpx.Response, writer: Mock, expected: str) -> None:
    data = res.json()
    assert res.status_code == 200 and data["retrieval_status"] == expected
    assert out["answer"] == data.pop("response")
    assert {k: v for k, v in out.items() if k != "answer"} == data
    writer.assert_called_once()
    name, args, missing, summary, solution, code = writer.call_args.args
    assert name == TOOL and missing == data["missing_fields"] and summary == expected
    assert solution is None and code is None and args["reference_count"] == len(out["references"])
    assert args["retrieval_trace"] == res.headers["X-Retrieval-Trace"]
    assert set(args) == {"mode", "top_k", "status", "retrieval_status", "reference_count", "retrieval_trace"}
    assert data["request_id"] != args["retrieval_trace"]
    assert KEY not in repr(writer.call_args) and out["answer"] not in repr(writer.call_args)


async def _business(m: ModuleType, engine: Mock, unified: bool, passage: str) -> None:
    from rag_service import server
    row = k.fragment(k.FAQ, "Q088", "第52行", "如何选择微距镜头？", passage)
    angle = replace(DEPS, knowledge=k.memory((k.FAQ,), (row,)))
    deps = DEPS
    app = server.create_app(replace(ACCESS, dependencies=lambda ctx: deps), unified_query=unified)
    seen: list[httpx.Response] = []

    def bridge(req: httpx.Request) -> httpx.Response:
        assert req.method == "POST" and req.url.path == "/query"
        assert set(json.loads(req.content)) == {"query", "mode", "top_k"}
        seen.append(asyncio.run(_post(app, req)))
        return seen[-1]

    async with app.router.lifespan_context(app):
        for index, topic in enumerate(QUESTIONS if unified else (FAQ,)):
            deps = angle if topic == ANGLE else DEPS
            with patch.object(m, "_write_audit") as writer, patch.object(httpx, "Client", lambda **kw: _transport(bridge, **kw)):
                out = await asyncio.to_thread(m.search_knowledge_graph, question=topic)
            assert len(seen) == index + 1 and topic not in repr(writer.call_args)
            if unified:
                _check(out, seen[-1], writer, EXPECTED[index])
            else:
                assert out == dict(status="ok", message="知识图谱检索完成", mode="hybrid", answer="受控回答", references=[])
                writer.assert_called_once()
            if topic == BUDGET:
                assert len(out["references"]) == 10
            if topic == ANGLE:
                assert passage in out["answer"] and out["references"][0]["evidence_id"] == "Q088"
    assert engine.aquery.await_count == int(not unified)


def _audit(m: ModuleType) -> None:
    secret = "人工问题 D:/private/doc.csv " + KEY
    bad = "http://internal.invalid/" + KEY
    stream = io.StringIO()
    old = dict(status="ok", response="受控正文", mode="hybrid", references=[])
    success = httpx.Response(200, json=old, headers={"X-Retrieval-Trace": "untrusted"})
    handler = Mock()
    with redirect_stdout(stream), redirect_stderr(stream), patch.object(httpx, "Client", lambda **kw: _transport(handler, **kw)):
        for value, status in [(success, "ok"), (httpx.Response(403, text=bad), "access_denied"),
                              (httpx.ReadTimeout(bad), "timeout"), (httpx.ConnectError(bad), "unavailable"),
                              (httpx.Response(200, text=bad), "invalid_response"), (RuntimeError(bad), "internal")]:
            handler.side_effect = value if isinstance(value, Exception) else None
            handler.return_value = value
            with patch.object(m, "_write_audit") as writer:
                out = m.search_knowledge_graph(secret, "hybrid", 100)
                writer.assert_called_once()
                assert out.get("error_code", out["status"]) == status
                assert writer.call_args.args[1]["top_k"] == 50
                assert writer.call_args.args[-1] == out.get("error_code")
                assert "retrieval_trace" not in writer.call_args.args[1]
                assert all(s not in repr(writer.call_args) for s in (KEY, "受控正文", "private", "internal.invalid"))
                assert KEY not in repr(out)
        handler.side_effect, handler.return_value = None, success
        for args, status in [((), "missing_fields"), (("",), "missing_fields"), ((secret, bad), "invalid_mode")]:
            with patch.object(m, "_write_audit") as writer:
                assert m.search_knowledge_graph(*args)["status"] == status
                writer.assert_called_once()
                assert KEY not in repr(writer.call_args)
        for name in ("_write_audit", "_get_engine"):
            with patch.object(m, name, side_effect=RuntimeError(bad)) as fail:
                assert m.search_knowledge_graph(question=secret)["answer"] == old["response"]
                fail.assert_called_once()
        with patch.object(m, "_get_engine") as db:
            m.search_knowledge_graph(question=secret)
            params = db.return_value.begin.return_value.__enter__.return_value.execute.call_args.args[1]
            assert params["question"] is None and KEY not in repr(params)
    assert all(s not in stream.getvalue() for s in (KEY, "Traceback", "private", "internal.invalid", "受控正文"))


def _others(m: ModuleType) -> None:
    with patch.object(m, "_write_audit") as writer:
        m.calc_vision_formula(formula_id="F01")
        m.query_hardware_sql(category="demo")
        m.render_and_export_solution(solution={})
    assert [c.args[:2] for c in writer.call_args_list] == [
        ("calc_vision_formula", {"formula_id": "F01"}), ("query_hardware_sql", {"category": "demo"}),
        ("render_and_export_solution", {"solution": {}})]


@pytest.mark.parametrize("scenario", ["legacy", "unified", "audit", "others"])
def test_service(scenario: str, tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "HOME"}}
    env.update(WORKING_DIR=str(tmp_path), EMBEDDING_MODEL="test-embedding", LLM_MODEL="test-model")
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), scenario],
                   cwd=ROOT, env=env, check=True, timeout=90)


if __name__ == "__main__":
    os.environ.update(LIGHTRAG_BASE_URL="http://asgi.invalid", LIGHTRAG_API_KEY=KEY, LIGHTRAG_TIMEOUT_SECONDS="10")
    os.environ.pop("DATABASE_URL", None)
    factory = _engine()
    module = _load()
    if sys.argv[1] == "audit":
        _audit(module)
    elif sys.argv[1] == "others":
        _others(module)
    else:
        # 常规 pytest 使用受控摘录。原文通过独立只读验证传入。
        text = sys.stdin.read() if sys.argv[1] == "original" else "微距镜头视场角 D:19.6°, H:16.2° 是角度。"
        asyncio.run(_business(module, factory.return_value, sys.argv[1] != "legacy", text))
