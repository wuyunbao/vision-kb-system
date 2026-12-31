import asyncio
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from pydantic import ValidationError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import test_manual_targets as manual
import test_retrieval_composite as samples
import test_mcp_retrieval_service as service
import test_retrieval_identity_integration as auth
from mcp_server import image_tool, retrieval_client as transport
from mcp_server.image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
from rag_service.composite_merge import index
from rag_service.manual_catalog import MemoryManualCatalog
from test_image_retrieval_client import POLICY, port as port
from test_image_retrieval_review import _call


@pytest.mark.parametrize("intent", ["auto", "drawing"])
def test_single_echo(port: Mock, intent: str) -> None:
    req = ImageQuery(question="  "+samples.LAMP+" ", intent=intent)
    assert _call(port, req, samples.run(samples.LAMP)).display
    out = _call(port, req, samples.run("OPT-CO40尺寸图"))
    assert out.error_code == "invalid_response" and not out.display, (out.status, out.display)


def test_cross_body(port: Mock) -> None:
    kb, snap = manual._circuits()
    deps = replace(samples.DEPS, knowledge=kb, manual_images=MemoryManualCatalog(snap))
    a, b = "手册图2-2 光耦隔离输入电路图", "手册图2-3 光耦隔离输出电路图"
    plan = ImagePlan(queries=[ImageQuery(question=q) for q in (a, b)])
    hit = samples.run(a, b, deps=deps)
    assert len(_call(port, plan, hit).display) == 2
    repeat = ImagePlan(queries=[plan.queries[0]]*2)
    assert _call(port, repeat, samples.run(a, a, deps=deps)).display[0].parts == [1, 2]
    first, second = (p.result for p in hit.parts)
    assert [e.evidence_id for e in second.evidence] == ["3", "e3"]
    second.evidence[1] = first.evidence[0]
    image = second.images[0]
    image.evidence_ids = ["3", "2"]
    image.associations[0].evidence_ids = ["3", "2"]
    hit.sources = index(hit.parts)
    out = _call(port, plan, hit)
    assert out.error_code == "invalid_response" and not out.display, (out.status, out.display)


@pytest.mark.parametrize("field", ["user_id", "conversation_id", "scope", "attachment_id", "url", "policy"])
def test_untrusted(field: str) -> None:
    with pytest.raises(ValidationError):
        ImagePlan.model_validate({"queries": [{"model": "x", field: "private"}]})


@pytest.mark.parametrize("failure,expected", [
    (httpx.ReadTimeout(auth.UP), "timeout"),
    (httpx.Response(503), "unavailable"),
    (httpx.Response(403, headers={"X-Retrieval-Trace": "invalid"}), "access_denied"),
    (httpx.Response(200, content=auth.UP), "invalid_response"),
])
def test_failure_audit(port: Mock, failure: Exception | httpx.Response, expected: str) -> None:
    port.side_effect = [failure]
    write = Mock()
    token = transport.TRACE.set("outer")
    try:
        out = image_tool.execute(ImageQuery(question=samples.LAMP), POLICY, write)
        assert transport.TRACE.get() == "outer"
    finally:
        transport.TRACE.reset(token)
    assert out.error_code == expected and not out.display
    write.assert_called_once()
    port.assert_called_once()
    args = write.call_args.args
    assert args[-1] == expected and args[3] == "error" and "retrieval_trace" not in args[1]
    assert all(x not in repr(args) for x in (samples.LAMP, auth.UP, auth.DOWN, "outer"))


def test_trace_and_denial(port: Mock) -> None:
    trace = uuid4().hex
    port.return_value = httpx.Response(403, headers={"X-Retrieval-Trace": trace})
    write = Mock()
    q = ImageQuery(question=samples.LAMP)
    result = image_tool.execute(q, POLICY, write)
    assert result.error_code == "access_denied" and trace not in result.model_dump_json()
    assert write.call_args.args[1]["retrieval_trace"] == trace
    assert image_tool.execute(q, None, write).error_code == "access_denied"
    assert "retrieval_trace" not in write.call_args.args[1]
    assert write.call_count == 2 and port.call_count == 1


def test_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image_tool.client, "retrieve_images", Mock(side_effect=RuntimeError(auth.UP)))
    write = Mock()
    result = image_tool.execute(ImageQuery(question=samples.LAMP), POLICY, write)
    write.assert_called_once()
    assert result.error_code == "internal" and auth.UP not in repr((result, write.call_args))


def test_image_bridge(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=service.ROOT, check=True, timeout=90)


def _bridge() -> None:
    os.environ.update(LIGHTRAG_BASE_URL="http://asgi.invalid", LIGHTRAG_API_KEY=auth.KEY)
    engine = service._engine()
    m = service._load()
    bridge = auth.Bridge(m)
    m.RETRIEVAL_POLICY = bridge.policy
    assert m.image_tool.client.transport is m.retrieval_client
    writer = Mock()
    m._write_audit = writer

    def send(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/retrieve"
        return asyncio.run(service._post(bridge.app, req))

    def call(user: str, question: str) -> ImageResult:
        token = auth.INBOUND.set(auth.incoming(user, "session_" + user))
        try:
            reply = m.search_vision_images(m.ImageQuery(question=question))
            result = ImageResult.model_validate(reply.structured_content)
            assert result.status in reply.content and question not in reply.content
            assert m.retrieval_client.TRACE.get() is None
            return result
        finally:
            auth.INBOUND.reset(token)

    with patch.object(httpx, "Client", lambda **kw: service._transport(send, **kw)):
        for i in [0, 1, 2, 3, 5, 6, 8, 9, 11]:
            result = call("demo_user", service.QUESTIONS[i])
            assert result.status == service.EXPECTED[i]
            name, fields, missing, status, solution, code = writer.call_args.args
            assert name == "search_vision_images" and missing == result.missing_fields
            assert fields["display_count"] == len(result.display) and fields["request_id"] == result.request_id
            assert status == result.status and solution is code is None
        assert call("unmapped", auth.Q).error_code == "access_denied"
        assert writer.call_args.args[1]["retrieval_trace"] == bridge.events[-1].correlation_id
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(call, ["alice", "bob", "later"], [auth.Q]*3))
        docs = [{d.document_id for d in r.parts[0].documents} for r in results]
        assert docs == [{"da", "dc"}, {"db", "dc"}, {"dd"}]
        assert len(bridge.events) == writer.call_count == 13
        assert {c.args[1]["retrieval_trace"] for c in writer.call_args_list} == {
            e.correlation_id for e in bridge.events}
        for secret in (auth.UP, auth.DOWN, auth.KEY, auth.Q, "alice", "session_", service.LAMP, "mal1"):
            assert secret not in repr(writer.call_args_list)
        writer.side_effect = RuntimeError(auth.UP)
        assert call("demo_user", service.LAMP).display[0].asset_id == "mal1"
        assert writer.call_count == len(bridge.events) == 14
    engine.assert_not_called()


if __name__ == "__main__":
    _bridge()
