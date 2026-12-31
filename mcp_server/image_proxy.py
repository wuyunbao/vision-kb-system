"""按需装配的同源取图代理，独立于 MCP 应用和其 CORS 设置。"""
import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

if __package__:
    from .image_proxy_client import TOKEN, Channels, Failure, Target, bounded, login, ownership, parse, read
else:
    from image_proxy_client import TOKEN, Channels, Failure, Target, bounded, login, ownership, parse, read

PATH = "/api/vision/images/read"
_MESSAGES = {
    "login_required": "请重新登录后查看图片。",
    "invalid_request": "图片请求格式无效。",
    "too_large": "图片请求过大。",
    "access_denied": "无法确认会话访问权限。",
    "conversation_unavailable": "会话暂不可用，请在会话保存后重试。",
    "chat_unavailable": "聊天服务暂不可用。",
    "identity_invalid": "暂时无法核验登录用户或会话。",
    "service_auth": "图片服务认证失败。",
    "image_denied": "图片不可用或无权访问。",
    "image_unavailable": "图片服务暂不可用。",
    "timeout": "读取超时，请稍后重试。",
    "confirmation_failed": "无法确认本次图片授权。",
    "invalid_image": "图片响应无效或超出限制。",
    "internal": "取图暂不可用。",
}


@dataclass(frozen=True, slots=True)
class ProxyAudit:
    request_id: str
    stage: str
    status: int
    error_code: str | None
    rag_trace: str | None


def _authorization(request: Request, cfg: Channels) -> str:
    values = request.headers.getlist("authorization")
    if len(values) != 1 or values[0][:7].lower() != "bearer " or not TOKEN.fullmatch(values[0][7:]):
        raise Failure(401, "login_required")
    token = values[0][7:]
    if token in (cfg.proof, cfg.service_key):
        raise Failure(403, "access_denied")
    return "Bearer " + token


async def _target(request: Request) -> Target:
    types = request.headers.getlist("content-type")
    if (request.url.query or len(types) != 1 or types[0].split(";")[0].strip().lower() != "application/json"
            or "content-encoding" in request.headers):
        raise Failure(400, "invalid_request")
    try:
        data = await bounded(request.stream(), 4096, request.headers.getlist("content-length"))
        return Target.model_validate(parse(data))
    except OverflowError:
        raise Failure(413, "too_large") from None
    except (ValueError, RecursionError):
        raise Failure(400, "invalid_request") from None


async def _handle(request: Request, cfg: Channels, audit: Callable[[ProxyAudit], None]) -> Response:
    trace, stage = uuid4().hex, "request"
    rag_trace = None
    error = None
    try:
        async with asyncio.timeout(20):
            bearer = _authorization(request, cfg)
            target = await _target(request)
            stage = "user"
            actor, tenant = await login(cfg, bearer, target.conversationId)
            stage = "conversation"
            await ownership(cfg, bearer, actor, tenant)
            stage = "image"
            picture = await read(cfg, actor, target)
            if picture.trace == bearer[7:]:
                raise Failure(502, "confirmation_failed")
            rag_trace = picture.trace
            response = Response(picture.data, media_type=picture.mime, headers={"X-Image-Quality": picture.quality})
    except Failure as exc:
        error = exc
    except (TimeoutError, httpx.TimeoutException):
        error = Failure(504, "timeout")
    except httpx.DecodingError:
        error = Failure(502, "invalid_image" if stage == "image" else "identity_invalid")
    except httpx.HTTPError:
        error = Failure(503, "image_unavailable" if stage == "image" else "chat_unavailable")
    except (PermissionError, ValueError, OverflowError, RecursionError):
        error = Failure(502, "invalid_image" if stage == "image" else "identity_invalid")
    except Exception:
        error = Failure(500, "internal")
    if error:
        response = JSONResponse({"request_id": trace, "error_code": error.code, "message": _MESSAGES[error.code]},
                                status_code=error.status)
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "X-Retrieval-Trace": trace})
    try:
        audit(ProxyAudit(trace, stage, response.status_code, error.code if error else None, rag_trace))
    except Exception:
        # 审计接收端故障不能导致重复授权或重复读取。
        pass
    return response


def create_image_proxy(cfg: Channels, audit: Callable[[ProxyAudit], None]) -> FastAPI:
    if not isinstance(cfg, Channels) or not callable(audit):
        raise ValueError("缺少可信取图配置或审计接收端")
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)

    @app.post(PATH)
    async def image(request: Request) -> Response:
        return await _handle(request, cfg, audit)

    return app
