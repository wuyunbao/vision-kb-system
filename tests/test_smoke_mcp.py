"""通过原始 mcp_call 入口回放脱敏协议样本，不访问网络或运行完整体检。"""
import json
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest

from scripts import smoke_test as smoke

URL = "http://synthetic.invalid/mcp"
TOOL = "search_knowledge_graph"
PRIVATE = "synthetic-private"
ARGUMENTS = {"question": "问题-" + PRIVATE}
SESSION = "session-" + PRIVATE
VERSION = "2025-03-26"
REPLY = {"status": "no_match", "mode": "hybrid", "references": [], "retrieval_status": "no_match",
         "message": "参数库未收录", "missing_fields": [], "warnings": [], "error_code": None,
         "request_id": "req", "answer": "参数库未收录"}
ERROR = {"code": -32602, "message": PRIVATE, "data": {"params": ARGUMENTS}}
Packet = tuple[int, dict[str, str], bytes]


def encode(obj: object, sse: bool) -> bytes:
    data = json.dumps(obj, ensure_ascii=False)
    return (f"event: message\r\ndata: {data}\r\n\r\n" if sse else data).encode()


def rpc(i: int, **fields: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": i, **fields}


def text(value: object) -> list[dict[str, str]]:
    return [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]


def packets(result: object, sse: bool = False) -> list[Packet]:
    init = rpc(1, result={"protocolVersion": VERSION, "capabilities": {}, "serverInfo": {"name": "test"}})
    return [(200, {"MCP-Session-ID": SESSION}, encode(init, sse)), (202, {}, b""),
            (200, {}, encode(rpc(2, result=result), sse))]


def reject(replies: list[Packet], count: int, reason: str) -> None:
    with patch.object(smoke, "http_request", side_effect=replies) as http:
        with pytest.raises(RuntimeError, match=reason) as err:
            smoke.mcp_call(URL, TOOL, ARGUMENTS)
        assert http.call_count == count
        assert all(v not in str(err.value) for v in (PRIVATE, SESSION, URL, "Traceback", "D:/", "Bearer"))


@pytest.mark.parametrize("sse", [False, True])
@pytest.mark.parametrize("form", ["structured", "text", "both", "description"])
def test_payload_and_session(sse: bool, form: str) -> None:
    result: dict[str, Any] = {"isError": False}
    if form != "text":
        result["structuredContent"] = REPLY
    if form in {"text", "both"}:
        result["content"] = text(dict(reversed(list(REPLY.items()))))
    if form == "description":
        result["content"] = [{"type": "text", "text": "普通说明"}]
    with patch.object(smoke, "http_request", side_effect=packets(result, sse)) as http:
        assert smoke.mcp_call(URL, TOOL, ARGUMENTS) == REPLY
    assert http.call_count == 3
    first, notice, call = [c.kwargs for c in http.call_args_list]
    assert all(c.args == (URL,) and c.kwargs["method"] == "POST" for c in http.call_args_list)
    assert first["body"]["params"]["protocolVersion"] == VERSION
    assert first["body"]["method"] == "initialize" and first["body"]["id"] == 1
    assert "mcp-session-id" not in first["headers"]
    assert notice["headers"]["mcp-session-id"] == call["headers"]["mcp-session-id"] == SESSION
    assert notice["body"] == {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert call["body"] == rpc(2, method="tools/call", params={"name": TOOL, "arguments": ARGUMENTS})
    assert call["timeout"] == 120.0


@pytest.mark.parametrize("tool,obj", [
    ("calc_vision_formula", {"status": "ok", "recommended_pixels": 1800}),
    ("query_hardware_sql", {"status": "not_found", "message": "参数库未收录"}),
    ("render_and_export_solution", {"status": "ok", "html_url": "/exports/sample.html"}),
    (TOOL, {"status": "ok", "mode": "hybrid", "answer": "历史回答", "references": []}),
    (TOOL, dict(REPLY, status="ok", retrieval_status="partial", warnings=["尺寸图缺失"],
                answer="已找到产品 [1]", references=[{"number": 1, "anchor": "第2行"}])),
    (TOOL, dict(REPLY, status="clarify", retrieval_status="clarify", missing_fields=["category_ids"],
                answer="请确认类别")),
    (TOOL, {"status": "partial", "missing_fields": ["variant_id"]}),
    (TOOL, {"status": "missing_fields", "missing_fields": ["question"]}),
    (TOOL, {"status": "invalid_mode", "message": "请确认模式"}),
    (TOOL, {"status": "error", "error_code": "timeout", "message": "检索超时"}),
])
@pytest.mark.parametrize("sse", [True, False])
def test_business(tool: str, obj: dict[str, Any], sse: bool) -> None:
    replies = packets(dict(content=text(obj), structuredContent=obj, isError=False), sse)
    replies[0] = (200, {}, replies[0][2])
    with patch.object(smoke, "http_request", side_effect=replies) as http:
        assert smoke.mcp_call(URL, tool, {}) == obj
        assert all("mcp-session-id" not in c.kwargs["headers"] for c in http.call_args_list)


@pytest.mark.parametrize("sse", [True, False])
@pytest.mark.parametrize("value", [PRIVATE, json.dumps({"status": "ok"}), "Traceback D:/private Bearer token"])
@pytest.mark.parametrize("structured", [False, True])
def test_tool_error_first(sse: bool, value: str, structured: bool) -> None:
    result: dict[str, Any] = dict(isError=True, content=[dict(type="text", text=value)])
    if structured:
        result["structuredContent"] = {"status": "ok"}
    reject(packets(result, sse), 3, "tools/call 工具")


@pytest.mark.parametrize("sse", [True, False])
@pytest.mark.parametrize("step", [0, 1, 2])
def test_rpc_error(sse: bool, step: int) -> None:
    replies = packets(dict(content=text(REPLY)), sse)
    replies[step] = (200, {}, encode(rpc(1 if step == 0 else 2, error=ERROR), sse))
    reject(replies, step + 1, "JSON-RPC 错误 -32602")


@pytest.mark.parametrize("step,status", [(0, 403), (1, 503), (2, 500), (2, 302)])
def test_http_failure(step: int, status: int) -> None:
    replies = packets({})
    replies[step] = (status, {}, (PRIVATE + URL).encode())
    reject(replies, step + 1, f"HTTP {status}")


@pytest.mark.parametrize("step", [0, 1, 2])
def test_transport(step: int) -> None:
    with patch.object(smoke, "http_request", side_effect=packets({})[:step] + [OSError(PRIVATE)]) as http:
        with pytest.raises(RuntimeError, match="HTTP 传输失败") as exc:
            smoke.mcp_call(URL, TOOL, ARGUMENTS)
        assert http.call_count == step + 1 and PRIVATE not in str(exc.value)


@pytest.mark.parametrize("sse", [True, False])
@pytest.mark.parametrize("step", [0, 2])
@pytest.mark.parametrize("wrong", [99, "2", True, None])
def test_wrong_id(sse: bool, step: int, wrong: object) -> None:
    replies = packets(dict(content=text(REPLY)), sse)
    replies[step] = (200, {}, encode(dict(jsonrpc="2.0", id=wrong, result={"structuredContent": REPLY}), sse))
    reject(replies, step + 1, "缺少匹配")


def test_sse_selection() -> None:
    other = encode(rpc(55, result=dict(content=text({"status": "error"}))), True)
    event = (b": heartbeat\r\n\r\nevent: message\r\nid: 9\r\nretry: 500\r\n"
             b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n')
    correct = json.dumps(rpc(2, result=dict(content=text(REPLY))))
    multiline = ("data:" + correct.replace(", ", ",\ndata: ", 1)).encode()
    replies = packets({}, True)
    replies[2] = (200, {}, event + other + multiline + b"\n\n" + other)
    with patch.object(smoke, "http_request", side_effect=replies):
        assert smoke.mcp_call(URL, TOOL, ARGUMENTS) == REPLY


@pytest.mark.parametrize("raw", [b"", b"\xff", b"[]", b"null", b": ping\n\n", b"data: garbage",
                                 b'{"jsonrpc":"2.0","id":2,"id":2,"result":{}}',
                                 b'{"jsonrpc":"1.0","id":2,"result":{}}',
                                 encode(rpc(2, result={"structuredContent": REPLY}), True)*2])
def test_wire(raw: bytes) -> None:
    replies = packets({})
    replies[2] = (200, {}, raw)
    reject(replies, 3, "tools/call")


@pytest.mark.parametrize("value", [
    {}, None, [], dict(content=[]), dict(content=[{}]), dict(content=text([])), dict(content=text(None)),
    dict(content=text({})), dict(content=text("double")), dict(content=[{"text": PRIVATE}]),
    dict(structuredContent={"status": False}), dict(structuredContent=[], content=text(REPLY)),
    dict(isError="false", content=text(REPLY)), dict(content=text({"answer": PRIVATE})),
    dict(structuredContent=REPLY, content=text(dict(REPLY, status="ok"))),
    dict(structuredContent=REPLY, content=text(dict(REPLY, references=[PRIVATE]))),
])
def test_invalid_result(value: object) -> None:
    reject(packets(value), 3, "tools/call")


def test_bad_session() -> None:
    replies = packets({})
    replies[0][1]["MCP-Session-ID"] += "\r\n"
    reject(replies, 1, "会话")


@pytest.mark.parametrize("result", [None, [], {"protocolVersion": "unsupported"}])
def test_init_result(result: object) -> None:
    replies = packets({"content": text(REPLY)})
    replies[0] = (200, {}, encode(rpc(1, result=result), True))
    reject(replies, 1, "initialize")


def test_script_import(monkeypatch: pytest.MonkeyPatch) -> None:
    script = Path(smoke.__file__).resolve()
    monkeypatch.syspath_prepend(str(script.parent))
    namespace = runpy.run_path(str(script), run_name="smoke_import_only")
    call = namespace["mcp_call"]
    transport = Mock(side_effect=packets({"content": text(REPLY)}))
    monkeypatch.setitem(call.__globals__, "http_request", transport)
    assert call(URL, TOOL, ARGUMENTS) == REPLY and transport.call_count == 3


def test_import_from_scripts_directory() -> None:
    subprocess.run([sys.executable, "-B", "-c", "import smoke_test; assert callable(smoke_test.mcp_call)"],
                   cwd=Path(smoke.__file__).resolve().parent, check=True, timeout=15)
