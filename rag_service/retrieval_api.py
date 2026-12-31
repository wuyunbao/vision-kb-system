"""可独立挂载的内网检索路由。主体解析器只使用服务端已验证的请求级身份。"""
import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from hmac import compare_digest
from time import perf_counter
from typing import Any, Literal, Union, get_args, get_origin
from types import UnionType
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, TypeAdapter

from .brands import BrandConfigError, BrandIndex
from .catalog import QueryContext
from .composite import retrieve_composite
from .composite_merge import CompositeResult, Status
from .composite_plan import CompositeRequest
from .contracts import ErrorCode, Intent, RetrievalRequest, RetrievalResult
from .dispatcher import RetrievalDependencies, _public
from .request_context import AccessPolicy, _current, current_context, current_identity, delegated, delegation_id

Query = RetrievalRequest | CompositeRequest
_INPUT = TypeAdapter(Query)
_LIMIT = 64 * 1024
_HTTP: dict[ErrorCode, int] = {
    "invalid_request": 422, "access_denied": 403, "unavailable": 503, "timeout": 504, "internal": 500,
}
_LOG = logging.getLogger(__name__)
_PRIVATE = re.compile(
    r"(?:^|[\s=（(])(?:[a-z]:[/\\]|/(?!/)[^\s]+/)|(?:https?|file|ftp|postgres(?:ql)?|mongodb|redis)://"
    r"|(?:^|\s)traceback \(most recent call last\)|(?:^|\s)eyJ[\w-]+\.[\w-]+\.[\w-]+"
    # 仅排除带度数单位的视场轴标注，防止将小数点前的整数当成端口。
    r"|(?<![a-z0-9.-])(?![dhv]:\d+(?:\.\d+)?\s*°)(?:[a-z0-9.-]{1,253}|\[[\da-f:]+\]):\d{2,5}(?:/|\b)"
    r"|(?:api[-_]?key|authorization|password)\s*[:=]"
    r"|(?:^|\s)(?:R0lGOD|UklGR|Qk[0-9a-z])[a-z0-9+/]{24,}", re.I
)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    correlation_id: str
    endpoint: Literal["/retrieve", "/query", "/images/read"]
    kind: Literal["unknown", "structured", "single", "image"]
    intents: tuple[Intent, ...]
    part_count: int
    status: Status
    http_status: int
    hits: int
    images: int
    elapsed_ms: float
    error_code: ErrorCode | None


def _key() -> str | None:
    return os.getenv("LIGHTRAG_API_KEY")


def _audit(event: AuditEvent) -> None:
    _LOG.info("%s", event)


@dataclass(frozen=True, slots=True, kw_only=True)
class RetrievalAccess:
    """提供器从受信中间件绑定的上下文取值。附件另须核对主体、会话及用途。"""
    service_key: Callable[[], str | None] = _key
    context: Callable[[], QueryContext | None] | None = None
    dependencies: Callable[[QueryContext], RetrievalDependencies | None] | None = None
    authorize_attachment: Callable[[QueryContext, str], bool] | None = None
    audit: Callable[[AuditEvent], None] = _audit
    policy: AccessPolicy | None = None


class _Reject(Exception):
    def __init__(self, code: ErrorCode, status: int | None = None) -> None:
        self.code = code
        self.status = status or _HTTP[code]


def _authenticate(request: Request, access: RetrievalAccess) -> str:
    expected = access.service_key()
    if not isinstance(expected, str) or not expected.strip():
        raise _Reject("unavailable")
    values = request.headers.getlist("x-api-key")
    if len(values) != 1 or not compare_digest(values[0].encode(), expected.encode()):
        raise _Reject("access_denied", 401)
    return expected


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _safe(value: str, key: str) -> bool:
    decoded = unquote(value)
    return not value or (_public(value, None) and key not in decoded and not _PRIVATE.search(decoded))


def _protocol(annotation: object) -> bool:
    origin = get_origin(annotation)
    if origin in (Union, UnionType):
        return all(t is type(None) or get_origin(t) is Literal for t in get_args(annotation))
    return origin is Literal


def _dynamic(value: object) -> Iterator[str]:
    """只对已重新校验的模型按字段类型区分协议常量和动态内容。"""
    if isinstance(value, BaseModel):
        for name, field in type(value).model_fields.items():
            if not _protocol(field.annotation):
                yield from _dynamic(getattr(value, name))
    elif isinstance(value, list):
        for item in value:
            yield from _dynamic(item)
    else:
        yield from _strings(value)


@dataclass(frozen=True, slots=True)
class QueryAdapter:
    decode: Callable[[object], RetrievalRequest]
    render: Callable[[CompositeResult, Query | None], BaseModel]


async def read_json(request: Request, limit: int = _LIMIT) -> object:
    # 限长读取，避免默认请求校验异常包含 input 或在认证前解析大请求。
    types = request.headers.getlist("content-type")
    if len(types) != 1 or types[0].split(";")[0].strip().lower() != "application/json":
        raise _Reject("invalid_request", 415)
    lengths = request.headers.getlist("content-length")
    if len(lengths) > 1 or (lengths and not re.fullmatch(r"[0-9]{1,20}", lengths[0])):
        raise _Reject("invalid_request", 400)
    if lengths and int(lengths[0]) > limit:
        raise _Reject("invalid_request", 413)
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > limit:
            raise _Reject("invalid_request", 413)
        body.extend(block)
    if lengths and len(body) != int(lengths[0]):
        raise _Reject("invalid_request", 400)
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise _Reject("invalid_request", 400) from None


async def _parse(request: Request, key: str, adapter: QueryAdapter | None) -> Query:
    obj = await read_json(request)
    try:
        query = adapter.decode(obj) if adapter else _INPUT.validate_python(obj, strict=True)
        if not all(_safe(v, key) for v in _strings(obj)):
            raise ValueError
        return query
    except (ValueError, RecursionError):
        raise _Reject("invalid_request") from None


def _context(access: RetrievalAccess) -> QueryContext:
    ctx = access.context() if access.context else None
    if not isinstance(ctx, QueryContext):
        raise _Reject("access_denied")
    try:
        return QueryContext(ctx.request_id, ctx.scopes, ctx.batch)
    except (ValueError, TypeError, AttributeError):
        raise _Reject("access_denied") from None


def _business(query: Query, access: RetrievalAccess, key: str) -> CompositeResult:
    ctx = _context(access)
    queries = query.queries if isinstance(query, CompositeRequest) else [query]
    ids = {q.attachment_id for q in queries if q.attachment_id}
    if not _safe(ctx.request_id, key) or any(not _public(ctx.request_id, ref) for ref in ids):
        raise _Reject("invalid_request")
    for ref in ids:
        actor = current_identity()
        if access.policy is not None and (actor is None or not actor.conversation):
            raise _Reject("access_denied")
        if not access.authorize_attachment or access.authorize_attachment(ctx, ref) is not True:
            raise _Reject("access_denied")
    deps = access.dependencies(ctx) if access.dependencies else None
    if not isinstance(deps, RetrievalDependencies) or not isinstance(deps.brands, BrandIndex):
        raise _Reject("unavailable")
    # 绑定通过后由核心先规划，只有实际执行反查才需要原图目录和读取端口。
    hit = retrieve_composite(query, ctx, deps)
    if type(hit) is not CompositeResult:
        raise _Reject("internal")
    checked = CompositeResult.model_validate_json(hit.model_dump_json(warnings="error"))
    if checked.request_id != ctx.request_id:
        raise _Reject("internal")
    if not all(_safe(value, key) for value in _strings(checked.model_dump())):
        raise _Reject("internal")
    if ids and any(not _public(value, ref) for value in _dynamic(checked) if value for ref in ids):
        raise _Reject("internal")
    return checked


def _error(rid: str, code: ErrorCode) -> CompositeResult:
    return CompositeResult(request_id=rid, status="error", error_code=code,
                           message=RetrievalResult.failure(rid, "auto", code).answer)


def _event(rid: str, query: Query | None, hit: CompositeResult, status: int, start: float,
           adapter: QueryAdapter | None) -> AuditEvent:
    intents = tuple(p.result.intent for p in hit.parts)
    if not intents and query:
        intents = tuple(q.intent for q in query.queries) if isinstance(query, CompositeRequest) else (query.intent,)
    hits = sum(len(r.products) + len(r.fragments) + len(r.cases)
               for r in (p.result for p in hit.parts) if r.status in {"ok", "partial"})
    return AuditEvent(rid, "/query" if adapter else "/retrieve", "unknown" if query is None else
                      "structured" if isinstance(query, CompositeRequest) else "single",
                      intents, len(hit.parts), hit.status, status, hits,
                      sum(s.kind == "resource" for s in hit.sources),
                      (perf_counter() - start) * 1000, hit.error_code)


async def _audit_once(receiver: Callable[[AuditEvent], None], event: AuditEvent) -> None:
    try:
        await run_in_threadpool(receiver, event)
    except Exception:
        _LOG.warning("检索审计接收失败")


async def reject_legacy_delegation(receiver: Callable[[AuditEvent], None]) -> Response:
    rid = uuid4().hex
    await _audit_once(receiver, AuditEvent(rid, "/query", "unknown", (), 0, "error", 403, 0, 0, 0, "access_denied"))
    return Response(_error(rid, "access_denied").model_dump_json(), status_code=403, media_type="application/json",
                    headers={"X-Retrieval-Trace": rid, "Cache-Control": "no-store"})


async def handle_http(request: Request, access: RetrievalAccess, adapter: QueryAdapter | None = None) -> Response:
    token = _current.set(None)
    try:
        return await _handle(request, access, adapter)
    finally:
        _current.reset(token)


async def _handle(request: Request, access: RetrievalAccess, adapter: QueryAdapter | None) -> Response:
    start, rid = perf_counter(), uuid4().hex
    query = None
    confirmation = None
    try:
        key = await run_in_threadpool(_authenticate, request, access)
        if access.policy is None and delegated(request):
            raise _Reject("access_denied")
        if access.policy is not None:
            marker = delegation_id(request)
            # 认证线程的 ContextVar 写入不会回传，必须在父任务绑定。
            bound = await run_in_threadpool(access.policy.resolve, request)
            _current.set(bound)
            access = replace(access, context=current_context)
            if marker:
                confirmation = marker + "." + rid
        query = await _parse(request, key, adapter)
        hit = await run_in_threadpool(_business, query, access, key)
        status = _HTTP[hit.error_code] if hit.error_code else 200
    except _Reject as exc:
        hit, status = _error(rid, exc.code), exc.status
    except PermissionError:
        hit, status = _error(rid, "access_denied"), 403
    except TimeoutError:
        hit, status = _error(rid, "timeout"), 504
    except BrandConfigError:
        hit, status = _error(rid, "unavailable"), 503
    except Exception:
        hit, status = _error(rid, "internal"), 500
    output: BaseModel = hit
    if adapter:
        try:
            output = await run_in_threadpool(adapter.render, hit, query)
            if status == 200 and not all(_safe(v, key) for v in _strings(output.model_dump())):
                raise ValueError
        except Exception:
            hit, status = _error(rid, "internal"), 500
            output = adapter.render(hit, query)
    await _audit_once(access.audit, _event(rid, query, hit, status, start, adapter))
    headers = {"X-Retrieval-Trace": rid, "Cache-Control": "no-store"}
    if status == 200 and confirmation:
        headers["X-Vision-Authorized"] = confirmation
    return Response(output.model_dump_json(), status_code=status, media_type="application/json", headers=headers)


def request_schema(model: type[BaseModel] | None = None) -> dict[str, Any]:
    # 手动读取请求体时内联两个非递归契约，避免依赖宿主应用的组件注册方式。
    schema = model.model_json_schema() if model else _INPUT.json_schema()
    definitions = schema.pop("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, list):
            return [inline(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(definitions[node["$ref"].split("/")[-1]])
        return {k: inline(v) for k, v in node.items()}

    return {"requestBody": {"required": True, "content": {"application/json": {"schema": inline(schema)}}},
            "parameters": [{"in": "header", "name": "X-API-Key", "required": True, "schema": {"type": "string"}}]}


def create_retrieval_router(access: RetrievalAccess) -> APIRouter:
    router = APIRouter()

    @router.post("/retrieve", response_model=CompositeResult, openapi_extra=request_schema(),
                 responses={code: {"model": CompositeResult} for code in (400, 401, 403, 413, 415, 422, 500, 503, 504)})
    async def post_retrieve(request: Request) -> Response:
        return await handle_http(request, access)

    return router
