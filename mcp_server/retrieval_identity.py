"""仅在服务端显式装配时读取 FastMCP 当前请求。"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from starlette.requests import Request

_FIELDS = ("X-Vision-User", "X-Vision-Conversation", "X-Vision-Message", "X-Vision-Parent")


def _identifier(value: str) -> str:
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.:@-]{0,127}", value):
        raise PermissionError
    return value


def _single(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if not values:
        return None
    if len(values) != 1:
        raise PermissionError
    return _identifier(values[0])


@dataclass(frozen=True, slots=True, repr=False)
class Identity:
    source: str
    user: str
    conversation: str | None = None
    message: str | None = None
    parent: str | None = None

    def __post_init__(self) -> None:
        _identifier(self.source)
        _identifier(self.user)
        for value in (self.conversation, self.message, self.parent):
            if value is not None:
                _identifier(value)


def _resolve(request: Request, verify: Callable[[Request], str | None],
             expected: str, require_chat: bool) -> Identity:
    # 验证器必须认证直接调用服务及其代传身份的资格，不能从普通身份头推断来源。
    source = verify(request)
    if source is None or _identifier(source) != _identifier(expected):
        raise PermissionError
    user, chat, message, parent = (_single(request, name) for name in _FIELDS)
    if user is None or (require_chat and chat is None):
        raise PermissionError
    return Identity(source, user, chat, message, parent)


def _current() -> Request:
    from fastmcp.server.dependencies import get_http_request
    return get_http_request()


@dataclass(frozen=True, slots=True, repr=False)
class IdentityPolicy:
    expected: str
    verify: Callable[[Request], str | None]
    # 由本服务独立取得下游委托凭据，不复制入站认证头。
    credential: Callable[[], str]
    request: Callable[[], Request] = _current
    require_chat: bool = False
    include_messages: bool = False

    def headers(self) -> dict[str, str]:
        request = self.request()
        if len(request.headers.getlist("authorization")) > 1:
            raise PermissionError
        actor = _resolve(request, self.verify, self.expected, self.require_chat or self.include_messages)
        token = self.credential()
        if type(token) is not str or not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,4096}=*", token):
            raise PermissionError
        if token == request.headers.get("authorization", "").split(" ")[-1]:
            raise PermissionError
        result = {"Authorization": "Bearer " + token, _FIELDS[0]: actor.user}
        if self.require_chat or self.include_messages:
            result[_FIELDS[1]] = _identifier(actor.conversation or "")
        if self.include_messages:
            for name, value in zip(_FIELDS[2:], (actor.message, actor.parent)):
                if value is not None:
                    result[name] = value
        return result


def published_policy() -> IdentityPolicy:
    from hmac import compare_digest
    import os
    import httpx

    up, down, key = (os.getenv(k, "") for k in ("VISION_MCP_TOKEN", "VISION_RAG_TOKEN", "LIGHTRAG_API_KEY"))
    if len({up, down, key}) != 3 or not all(re.fullmatch(r"[A-Za-z0-9._~+/-]{16,4096}=*", v)
                                           for v in (up, down, key)):
        raise RuntimeError("需要相互独立的 VISION_MCP_TOKEN、VISION_RAG_TOKEN 和 LIGHTRAG_API_KEY")
    try:
        url = httpx.URL(os.getenv("LIGHTRAG_BASE_URL", ""))
        if url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise RuntimeError("LIGHTRAG_BASE_URL 缺失或无效") from None

    def verify(request: Request) -> str | None:
        received = request.headers.get("authorization", "").encode()
        return "gateway" if compare_digest(received, ("Bearer " + up).encode()) else None

    return IdentityPolicy("gateway", verify, lambda: down, require_chat=True)
