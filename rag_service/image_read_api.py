"""内部图片读取。仅通过显式装配开放，不接受浏览器携带的历史授权结果。"""
from time import perf_counter
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from .contracts import Contract, ErrorCode, ResourceId
from .image_access import ImageAccess, ImageKey, ImageUnavailable, read_image
from .request_context import AccessPolicy, Grant, _current, delegation_id
from .retrieval_api import (
    AuditEvent, RetrievalAccess, _Reject, _audit_once, _authenticate, read_json, request_schema,
)


class ImageError(Contract):
    status: Literal["error"] = "error"
    error_code: ErrorCode
    message: str
    request_id: ResourceId


_MESSAGES: dict[ErrorCode, str] = {
    "access_denied": "图片不可用", "invalid_request": "请检查图片引用",
    "timeout": "图片读取超时", "unavailable": "图片服务暂不可用", "internal": "图片读取失败",
}


async def _authorized(request: Request, access: RetrievalAccess, policy: AccessPolicy,
                      images: ImageAccess, trace: str) -> Response:
    await run_in_threadpool(_authenticate, request, access)
    marker = delegation_id(request)
    if not marker:
        raise PermissionError
    auth = await run_in_threadpool(policy.resolve, request)
    _current.set(auth)
    if request.query_params:
        raise _Reject("invalid_request")
    try:
        key = ImageKey.model_validate(await read_json(request, 2048))
    except ValidationError:
        raise _Reject("invalid_request") from None
    version, data = await run_in_threadpool(read_image, images, auth, key)
    # 读取、解码期间用户授权或数据批次可能已经切换。
    grant = await run_in_threadpool(policy.authorize, auth.actor)
    if grant != Grant(auth.context.scopes, auth.context.batch):
        raise PermissionError
    return Response(data, media_type=version.media_type, headers={
        "X-Vision-Authorized": marker + "." + trace,
        "X-Image-Quality": version.quality,
    })


async def _handle(request: Request, access: RetrievalAccess, policy: AccessPolicy, images: ImageAccess) -> Response:
    start, trace = perf_counter(), uuid4().hex
    token = _current.set(None)
    code: ErrorCode | None = None
    try:
        response = await _authorized(request, access, policy, images, trace)
    except _Reject as exc:
        code, status = exc.code, exc.status
    except (PermissionError, FileNotFoundError):
        code, status = "access_denied", 403
    except TimeoutError:
        code, status = "timeout", 504
    except ImageUnavailable:
        code, status = "unavailable", 503
    except Exception:
        code, status = "internal", 500
    finally:
        _current.reset(token)
    if code is not None:
        error = ImageError(request_id=trace, error_code=code, message=_MESSAGES[code])
        response = Response(error.model_dump_json(), status_code=status, media_type="application/json")
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "X-Retrieval-Trace": trace})
    count = int(code is None)
    event = AuditEvent(trace, "/images/read", "image", (), 0, "ok" if count else "error",
                       response.status_code, count, count, (perf_counter() - start) * 1000, code)
    await _audit_once(access.audit, event)
    return response


def create_image_router(access: RetrievalAccess, images: ImageAccess) -> APIRouter:
    policy = access.policy
    if not isinstance(policy, AccessPolicy) or policy.require_chat is not True or not isinstance(images, ImageAccess):
        raise ValueError("图片读取必须配置可信用户及会话授权和图片提供器")
    router = APIRouter()
    binary = {"schema": {"type": "string", "format": "binary"}}
    spec = request_schema(ImageKey)
    for name in ("Authorization", "X-Vision-Delegation", "X-Vision-User", "X-Vision-Conversation"):
        spec["parameters"].append({"in": "header", "name": name, "required": True, "schema": {"type": "string"}})

    @router.post("/images/read", response_class=Response, openapi_extra=spec, responses={
        200: {"content": {"image/png": binary, "image/jpeg": binary}},
        **{code: {"model": ImageError} for code in (400, 401, 403, 413, 415, 422, 500, 503, 504)},
    })
    async def post_image_read(request: Request) -> Response:
        return await _handle(request, access, policy, images)

    return router
