"""MCP 容器内的检索传输与 /query 兼容客户端。"""
import json
import math
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Annotated, Any, Literal, Self, get_args
from urllib.parse import unquote
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

if __package__:
    from .retrieval_identity import IdentityPolicy
else:
    from retrieval_identity import IdentityPolicy

Mode = Literal["local", "global", "hybrid", "naive", "mix"]
Missing = Literal["question", "intent", "model", "brand_filter", "category_ids", "variant_id", "formula_target"]
Code = Literal["invalid_request", "access_denied", "unavailable", "timeout", "internal", "invalid_response"]
MODES = frozenset(get_args(Mode))
TRACE = ContextVar[str | None]("retrieval_trace", default=None)
_MESSAGES: dict[Code, str] = {
    "invalid_request": "请检查查询条件", "access_denied": "资源不可用",
    "unavailable": "知识图谱检索服务暂不可用", "timeout": "知识图谱检索超时，请稍后重试或缩小问题范围",
    "internal": "知识检索失败，请稍后重试", "invalid_response": "知识检索服务返回格式异常",
}
_HTTP: dict[int, Code] = {
    400: "invalid_request", 401: "access_denied", 403: "access_denied", 413: "invalid_request",
    415: "invalid_request", 422: "invalid_request", 500: "internal", 503: "unavailable", 504: "timeout",
}
_PRIVATE = re.compile(
    r"[a-z][a-z0-9+.-]{0,31}://|[a-z]:[/\\]|\\\\|\\[^\\\s]+\\|(?:^|[\s=(（：:])/(?:[^/\s]+/|[^/\s]+\.\w+)"
    r"|/[\w.-]+\.(?:png|jpe?g|gif|webp|pdf|csv|docx?|xlsx?|dwg|step|md)\b"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+"
    r"|(?:api[-_]?key|authorization|password|secret|token|signature|attachment[-_]?id)\s*[:=]"
    r"|bearer\s+\S+|sk-[a-z0-9_-]{8,}|traceback \(most recent call last\)|data:image|base64,"
    r"|iVBORw0KGgo|/9j/|(?:R0lGOD|UklGR|Qk)[a-z0-9+/]{16,}|[a-z0-9+/]{128,}"
    r"|(?<![a-z0-9.-])(?![dhv]:\d+(?:\.\d+)?\s*°)[a-z0-9.-]{1,253}:\d{2,5}\b"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f]", re.I,
)
_ADDRESS = re.compile(r"(?<![A-Za-z0-9_])(?:\d{1,3}\.){3}\d{1,3}(?![A-Za-z0-9_])")
_HEADING = re.compile(
    r"^[ \t]*(?:第\d+项（(?:ok|partial)）[ \t]*)?(?:【[^】\r\n]+】[ \t]*)?(?P<md>#{1,6}[ \t]+)?"
    r"(?P<number>[1-9][0-9]{0,2}(?:\.[1-9][0-9]{0,2}){3})\.?[ \t]+"
    r"(?P<title>[A-Za-z一-鿿][^\r\n]*)", re.M,
)
_NETWORK = re.compile(
    r"地址|主机|端口|服务器|网关|内网|服务节点|(?<![a-z])(?:ip(?:v4)?|dns|url|host|server|gateway|port|address)(?![a-z])",
    re.I,
)
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Text = Annotated[str, Field(pattern=r"\S")]


class Wire(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Reference(Wire):
    number: int = Field(ge=1, le=10)
    evidence_id: Id
    document_id: Id
    title: Text
    revision: str = Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")
    anchor: Text
    page: int | None = Field(ge=1)


class SourceReference(Wire):
    reference_id: Id
    file_path: str = Field(min_length=1, max_length=256, pattern=r"^[^/\\]+$")
    snippet: str | None = Field(default=None, max_length=160)
    chunk_id: Id | None = None


class Legacy(Wire):
    status: Literal["ok"]
    mode: Mode
    response: Text
    references: list[SourceReference] = Field(max_length=10)
    normalized_terms: list[str] = Field(default_factory=list, max_length=6)


class Unified(Wire):
    status: Literal["ok", "clarify", "no_match", "error"]
    mode: Mode
    response: Text
    references: list[Reference] = Field(max_length=10)
    retrieval_status: Literal["ok", "partial", "clarify", "no_match", "error"]
    message: str
    missing_fields: list[Missing]
    warnings: list[Text]
    error_code: Code | None
    request_id: Id

    @model_validator(mode="after")
    def consistent(self) -> Self:
        state = self.retrieval_status
        expected = ("ok" if self.references else "no_match") if state == "partial" else state
        if self.status != expected or bool(self.references) != (self.status == "ok"):
            raise ValueError
        if (state == "error") != bool(self.error_code) or self.error_code == "invalid_response":
            raise ValueError
        if state == "clarify" and not self.missing_fields:
            raise ValueError
        if self.missing_fields and state not in {"partial", "clarify"}:
            raise ValueError
        if len({r.evidence_id for r in self.references}) != len(self.references):
            raise ValueError
        for i, ref in enumerate(self.references, 1):
            if ref.number != i or f"[{i}]" not in self.response:
                raise ValueError
        return self


def failure(code: Code) -> dict[str, Any]:
    return {"status": "error", "error_code": code, "message": _MESSAGES[code]}


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(items)
    if len(data) != len(items):
        raise ValueError
    return data


def _check_addresses(text: str, field: str) -> None:
    # 只豁免标题编号本身的字符区间，标题、正文及其他引用仍须逐个检查。
    addresses = list(_ADDRESS.finditer(text))
    if not addresses:
        return
    if field not in {"response", "anchor"}:
        raise ValueError
    headings = {m.span("number") for m in _HEADING.finditer(text)
                if (m["md"] or (field == "anchor" and m.group() == text)) and not _NETWORK.search(m["title"])}
    for match in addresses:
        if match.span() not in headings:
            raise ValueError
        address = IPv4Address(match.group())
        if not address.is_global or address.is_multicast:
            raise ValueError


def _check(value: object, key: str, field: str = "") -> None:
    if isinstance(value, str):
        decoded = unquote(value)
        if (key and key in decoded) or _PRIVATE.search(decoded):
            raise ValueError
        _check_addresses(decoded, field)
    elif isinstance(value, list):
        for item in value:
            _check(item, key)
    elif isinstance(value, dict):
        for name, item in value.items():
            _check(item, key, name)


def _convert(res: httpx.Response, mode: str, key: str) -> dict[str, Any]:
    if res.status_code != 200:
        code = _HTTP.get(res.status_code, "unavailable")
        result = failure(code)
        # 非成功响应只采信与 HTTP 一致的错误分类，绝不转发错误正文。
        try:
            error = Unified.model_validate(json.loads(res.content.decode("utf8"), object_pairs_hook=_unique))
            if error.mode == mode and error.error_code == code:
                result["retrieval_status"] = "error"
        except (ValueError, RecursionError):
            pass
        return result
    data = json.loads(res.content.decode("utf8"), object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.get("mode") != mode:
        raise ValueError
    if set(data) <= set(Legacy.model_fields):
        old = Legacy.model_validate(data)
        _check(data, key)
        return dict(status="ok", answer=old.response, message="知识图谱检索完成", mode=mode,
                    references=[r.model_dump(exclude_none=True) for r in old.references],
                    **({"normalized_terms": old.normalized_terms} if old.normalized_terms else {}))
    new = Unified.model_validate(data)
    if new.error_code:
        return dict(failure(new.error_code), retrieval_status="error")
    _check(data, key)
    result = new.model_dump(exclude={"response"})
    result["answer"] = new.response
    return result


@dataclass(frozen=True, repr=False)
class _Reply:
    response: httpx.Response
    key: str
    proof: str
    headers: dict[str, str]


def _exchange(path: Literal["/query", "/retrieve"], payload: dict[str, Any],
              policy: IdentityPolicy | None) -> _Reply | Code:
    if path == "/retrieve" and (policy is None or not policy.require_chat):
        return "access_denied"
    try:
        delegated = policy.headers() if policy is not None else {}
    except Exception:
        return "access_denied"
    try:
        base = (os.getenv("LIGHTRAG_BASE_URL") or "").strip().rstrip("/")
        url = httpx.URL(base)
        timeout = float(os.getenv("LIGHTRAG_TIMEOUT_SECONDS", "60"))
        if (url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.query or url.fragment
                or not math.isfinite(timeout) or timeout <= 0):
            return "unavailable"
        key = os.getenv("LIGHTRAG_API_KEY") or ""
        headers = {"X-API-Key": key} if key else {}
        if policy is not None:
            if not key.strip() or delegated["Authorization"] == "Bearer " + key:
                return "unavailable"
            headers.update(delegated)
            headers["X-Vision-Delegation"] = "v1." + uuid4().hex
        with httpx.Client(timeout=timeout) as client:
            res = client.post(base + path, headers=headers, json=payload)
    except httpx.TimeoutException:
        return "timeout"
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, OverflowError):
        return "unavailable"
    trace = res.headers.get("X-Retrieval-Trace", "")
    proof = delegated.get("Authorization", "")[7:]
    valid_trace = (re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", trace)
                   and trace not in (key, proof, *delegated.values()))
    if valid_trace:
        TRACE.set(trace)
    if policy is not None and res.status_code == 200:
        # 仅确认本次委托已处理。服务来源仍由独立凭据及受信传输保障。
        expected = headers["X-Vision-Delegation"] + "." + trace
        if not valid_trace or res.headers.get_list("X-Vision-Authorized") != [expected]:
            return "invalid_response"
    return _Reply(res, key, proof, headers)


def _post(question: str, mode: str, limit: int, policy: IdentityPolicy | None) -> dict[str, Any]:
    payload = dict(query=question, mode=mode, top_k=limit)
    if "【规格ID" in question:
        choice = re.fullmatch(r"(.+?)\s*【规格ID=([A-Za-z0-9_-]{1,128})】", question)
        if not choice or "【规格ID" in choice[1] or policy is None:
            return failure("invalid_request")
        payload.update(query=choice[1], variant_id=choice[2])
    reply = _exchange("/query", payload, policy)
    if isinstance(reply, str):
        return failure(reply)
    res, key, proof = reply.response, reply.key, reply.proof
    try:
        result = _convert(res, mode, key)
        if policy is not None and res.status_code == 200:
            if "retrieval_status" not in result or proof in unquote(json.dumps(result)):
                return failure("invalid_response")
        return result
    except (ValueError, RecursionError):
        return failure("invalid_response")


def search(question: str, mode: str, top_k: int, *, policy: IdentityPolicy | None = None) -> dict[str, Any]:
    if not isinstance(question, str) or not question.strip():
        return {"status": "missing_fields", "message": "缺失参数: question", "missing_fields": ["question"]}
    if not isinstance(mode, str) or mode not in MODES:
        return {"status": "invalid_mode", "message": "检索模式仅支持 local/global/hybrid/naive/mix"}
    if type(top_k) is not int:
        return failure("invalid_request")
    return _post(question.strip(), mode, max(1, min(top_k, 50)), policy)


def audit_fields(mode: object, limit: object, result: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {"reference_count": len(result.get("references", []))}
    if isinstance(mode, str) and mode in MODES:
        fields["mode"] = mode
    if type(limit) is int:
        fields["top_k"] = max(1, min(limit, 50))
    if TRACE.get():
        fields["retrieval_trace"] = TRACE.get()
    fields["status"] = result["status"]
    if "retrieval_status" in result:
        fields["retrieval_status"] = result["retrieval_status"]
    return fields
