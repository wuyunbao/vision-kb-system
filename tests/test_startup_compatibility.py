"""在子进程内隔离两种启动模式、模块级术语表及受控引擎。"""
import asyncio
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "search_vision_images"
TEXT = "search_knowledge_graph"
BASE = {"search_image_assets", "check_compatibility", "lookup_product_spec", "select_compatible_kit", "verify_hardware_compatibility",
        "evaluate_bom_pricing", "search_visual_assets", TEXT, "evaluate_requirement_feasibility", "calc_vision_formula",
        "query_hardware_sql", "render_and_export_solution"}


def test_startup_compatibility() -> None:
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   cwd=ROOT, timeout=100, check=True)


def _brands(rag: Any) -> None:
    from mcp_server import brand_catalog as team

    rag._RAG = AsyncMock()
    rag._RAG.aquery.return_value = "sample"
    client = TestClient(rag.api)

    def query(value: str) -> int:
        res = client.post("/query", headers={"X-API-Key": os.environ["LIGHTRAG_API_KEY"]},
                          json={"query": "测试", "brand_filter": [value]})
        return res.status_code

    strict = rag.load_brands()
    assert len(team._NAMES) == 61 and len(strict.canonical_names) == 14
    for explicit in (False, True):
        if explicit:
            os.environ["TERMINOLOGY_PATH"] = str(team._PATH)
        for value, canonical in team._NAMES.items():
            assert query(value) == 200
            assert canonical in rag._RAG.aquery.call_args.kwargs['param'].user_prompt
        for value in ("", "未知", "Hikrobot", "大华/OPT"):
            assert query(value) == 400
    with patch.object(team, "ALLOWED_BRANDS", ("invalid",)):
        assert query("Basler") == 503
    with patch.dict(os.environ, TERMINOLOGY_PATH=str(ROOT / "absent.json")):
        assert query("Basler") == 503
    os.environ.pop("TERMINOLOGY_PATH")
    with patch.object(rag, "find_spec", return_value=None), patch.object(rag, "__file__", str(ROOT / "x.py")):
        for value in team._NAMES:
            assert query(value) == (200 if strict.resolve(value).canonical else 400)


def _verify(client: TestClient, headers: dict[str, str], published: bool, svc: Any) -> None:
    from scripts.smoke_mcp import _result

    def rpc(method: str, params: dict[str, Any], h: dict[str, str]) -> dict[str, Any]:
        res = client.post("/mcp", headers=h, json=dict(jsonrpc="2.0", method=method, id=3, params=params))
        assert res.status_code == 200
        return _result(res.content, method, 3)

    tools = rpc("tools/list", {}, headers)["tools"]
    expected = BASE | ({IMAGE} if published else set())
    assert sorted(t["name"] for t in tools) == sorted(expected)
    assert any(IMAGE in t["description"] for t in tools if t["name"] != IMAGE) == published
    image = dict(name=IMAGE, arguments={"request": {"question": svc.LAMP}})
    if not published:
        assert rpc("tools/call", image, headers)["isError"]
        return
    assert client.post("/mcp", headers={"Accept": headers["Accept"]}).status_code == 401
    text = dict(name=TEXT, arguments={"question": svc.LAMP})
    result = rpc("tools/call", text, headers)["structuredContent"]
    assert result["retrieval_status"] == "ok", result.get("error_code")
    assert rpc("tools/call", image, headers)["structuredContent"]["display"]
    for h in (headers | {"X-Vision-Conversation": "other"},
              {k: v for k, v in headers.items() if k != "Authorization"}):
        assert rpc("tools/call", image, h)["structuredContent"]["error_code"] == "access_denied"
    svc.revoked = True
    assert rpc("tools/call", image, headers)["structuredContent"]["error_code"] == "access_denied"


def _protocol(server: Any, rag: Any, svc: Any) -> None:
    from rag_service.request_context import AccessPolicy, Grant
    from rag_service.retrieval_api import RetrievalAccess
    from test_retrieval_composite import DOC_CTX
    env = os.environ
    headers = {"Accept": "application/json, text/event-stream", "X-Api-Key": env["MCP_API_KEY"],
               "X-Vision-Identity-Key": env["VISION_MCP_IDENTITY_KEY"], "X-User-Email": "lab@example.invalid",
               "Authorization": "Bearer " + env["VISION_MCP_TOKEN"], "X-Vision-User": "alice",
               "X-Vision-Conversation": "chat1"}
    svc.revoked = False
    policy = AccessPolicy("tools", lambda req: "tools" if req.headers.get("authorization") ==
                          "Bearer " + env["VISION_RAG_TOKEN"] else None,
                          lambda actor: Grant(DOC_CTX.scopes, DOC_CTX.batch) if not svc.revoked and
                          (actor.user, actor.conversation) == ("alice", "chat1") else None, True)
    app = rag.create_app(RetrievalAccess(service_key=lambda: svc.KEY, dependencies=lambda ctx: svc.DEPS,
                                         policy=policy), unified_query=True)

    def bridge(req: httpx.Request) -> httpx.Response:
        return asyncio.run(svc._post(app, req))

    with TestClient(server.published_app()) as pub, TestClient(server.api) as old:
        with patch.object(server, "_write_audit") as audit, patch.object(
                httpx, "Client", lambda **kw: svc._transport(bridge, **kw)):
            _verify(old, headers, False, svc)
            audit.assert_not_called()
            _verify(pub, headers, True, svc)
            assert [c.args[0] for c in audit.call_args_list] == [TEXT] + [IMAGE] * 4
            assert svc.LAMP not in repr(audit.call_args_list)


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT / "mcp_server"), str(ROOT)]
    import test_mcp_retrieval_service as samples
    os.environ.pop("TERMINOLOGY_PATH", None)
    for key in ("MCP_API_KEY", "VISION_MCP_IDENTITY_KEY", "VISION_MCP_TOKEN", "VISION_RAG_TOKEN"):
        os.environ[key] = secrets.token_hex(24)
    os.environ.update(LIGHTRAG_API_KEY=samples.KEY, LIGHTRAG_BASE_URL="http://asgi.invalid")
    samples._engine()
    import server
    from rag_service import server as service
    _brands(service)
    _protocol(server, service, samples)
