"""体检用的同步 MCP 请求子集。只向调用方报告阶段和受控的错误类别。"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from typing import Any, NoReturn, Protocol

Reply = tuple[int, dict[str, str], bytes]
Payload = dict[str, Any]


class Transport(Protocol):
    def __call__(self, url: str, *, method: str, headers: dict[str, str],
                 body: Payload, timeout: float = 30.0) -> Reply: ...


class MCPError(RuntimeError):
    """提供可直接展示的体检失败原因。"""


def _unique(pairs: list[tuple[str, Any]]) -> Payload:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _invalid_number(_: str) -> NoReturn:
    raise ValueError


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _load(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_number, parse_float=_finite)


def _messages(raw: bytes) -> Iterator[Payload]:
    text = raw.decode("utf-8-sig").strip()
    if text.startswith("{"):
        yield _load(text)
        return
    # SSE 的多个 data 行按事件拼接，忽略注释、心跳和事件元数据。
    data: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") + [""]:
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line.strip() and data:
            event = "\n".join(data)
            data.clear()
            if event.strip():
                yield _load(event)


def _result(raw: bytes, stage: str, request_id: int | None) -> Payload:
    found = None
    try:
        for msg in _messages(raw):
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                raise ValueError
            if "method" in msg:
                if "result" in msg or "error" in msg or not isinstance(msg["method"], str):
                    raise ValueError
                continue
            if request_id is not None and (type(msg.get("id")) is not int or msg["id"] != request_id):
                continue
            if "error" in msg:
                error = msg["error"]
                code = error.get("code") if isinstance(error, dict) else None
                detail = f" {code}" if type(code) is int and -(2**31) <= code < 2**31 else ""
                raise MCPError(f"MCP {stage} JSON-RPC 错误{detail}")
            if request_id is None or found is not None or not isinstance(msg.get("result"), dict):
                raise ValueError
            found = msg["result"]
    except (ValueError, RecursionError):
        raise MCPError(f"MCP {stage} 协议响应无效") from None
    if found is None:
        raise MCPError(f"MCP {stage} 缺少匹配的 JSON-RPC 响应")
    return found


def _post(transport: Transport, url: str, headers: dict[str, str], body: Payload) -> Reply:
    stage = body["method"]
    try:
        if stage == "tools/call":
            status, received, raw = transport(url, method="POST", headers=headers.copy(), body=body, timeout=120.0)
        else:
            status, received, raw = transport(url, method="POST", headers=headers.copy(), body=body)
    except TimeoutError:
        raise MCPError(f"MCP {stage} 请求超时") from None
    except Exception:
        raise MCPError(f"MCP {stage} HTTP 传输失败") from None
    if type(status) is not int or not 100 <= status <= 599:
        raise MCPError(f"MCP {stage} HTTP 状态无效")
    accepted = (200, 202, 204) if stage == "notifications/initialized" else (200,)
    if status not in accepted:
        raise MCPError(f"MCP {stage} HTTP {status}")
    if not isinstance(raw, bytes) or not isinstance(received, dict):
        raise MCPError(f"MCP {stage} HTTP 响应无效")
    return status, received, raw


def _session(headers: dict[str, str]) -> str | None:
    ids = [v for k, v in headers.items() if isinstance(k, str) and k.lower() == "mcp-session-id"]
    if not ids:
        return None
    if len(ids) != 1 or not isinstance(ids[0], str) or not re.fullmatch(r"[!-~]+", ids[0]):
        raise MCPError("MCP initialize 会话标识无效")
    return ids[0]


def _business(value: object) -> Payload:
    # 四个项目工具都提供业务状态，包括未命中、需澄清和业务错误。
    if (not isinstance(value, dict) or "jsonrpc" in value
            or not isinstance(value.get("status"), str) or not value["status"].strip()):
        raise MCPError("MCP tools/call 业务对象无效")
    return value


def _extract(result: Payload) -> Payload:
    if result.get("isError", False) is not False:
        raise MCPError("MCP tools/call 工具执行失败")
    structured = _business(result["structuredContent"]) if "structuredContent" in result else None
    content = result.get("content", [])
    if not isinstance(content, list):
        raise MCPError("MCP tools/call 内容格式无效")
    if not content:
        if structured is not None:
            return structured
        raise MCPError("MCP tools/call 缺少业务内容")
    first = content[0]
    if not isinstance(first, dict) or first.get("type", "text") != "text" or not isinstance(first.get("text"), str):
        raise MCPError("MCP tools/call 文本格式无效")
    try:
        parsed = _load(first["text"])
    except (ValueError, RecursionError):
        # 允许结构化结果附带普通人类可读说明，损坏的对象不能冒充说明。
        if structured is not None and not first["text"].lstrip().startswith(("{", "[")):
            return structured
        raise MCPError("MCP tools/call 业务 JSON 无效") from None
    obj = _business(parsed)
    if structured is not None:
        if json.dumps(obj, sort_keys=True) != json.dumps(structured, sort_keys=True):
            raise MCPError("MCP tools/call 结构化内容与文本业务结果冲突")
        return structured
    return obj


def call_tool(url: str, name: str, arguments: Payload, transport: Transport) -> Payload:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "vision-kb-smoke-test", "version": "1.0.0"}},
    }
    _, received, raw = _post(transport, url, headers, init)
    negotiated = _result(raw, "initialize", 1)
    if "protocolVersion" in negotiated and negotiated["protocolVersion"] != "2025-03-26":
        raise MCPError("MCP initialize 不支持协商的协议版本")
    session = _session(received)
    if session:
        headers["mcp-session-id"] = session
    notice = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    _, _, raw = _post(transport, url, headers, notice)
    if raw.strip():
        _result(raw, "notifications/initialized", None)
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}
    _, _, raw = _post(transport, url, headers, call)
    return _extract(_result(raw, "tools/call", 2))
