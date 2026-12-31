"""服务端可信委托与查询授权。此模块不依赖 MCP 服务。"""
from __future__ import annotations

import re
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

from starlette.requests import Request

from .catalog import QueryContext

_FIELDS = ("X-Vision-User", "X-Vision-Conversation", "X-Vision-Message", "X-Vision-Parent")


def delegated(request: Request) -> bool:
    return any(name in request.headers for name in (*_FIELDS, "X-Vision-Delegation"))


def delegation_id(request: Request) -> str | None:
    values = request.headers.getlist("X-Vision-Delegation")
    if not values:
        return None
    if len(values) != 1 or not re.fullmatch(r"v1\.[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", values[0]):
        raise PermissionError
    return values[0]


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


@dataclass(frozen=True, slots=True)
class Grant:
    scopes: frozenset[str]
    batch: str


@dataclass(frozen=True, slots=True, repr=False)
class Authorized:
    actor: Identity
    context: QueryContext


_current = ContextVar[Authorized | None]("retrieval_identity", default=None)


def current_identity() -> Identity | None:
    bound = _current.get()
    return bound.actor if bound else None


def current_context() -> QueryContext | None:
    bound = _current.get()
    return bound.context if bound else None


@dataclass(frozen=True, slots=True, repr=False)
class AccessPolicy:
    expected: str
    verify: Callable[[Request], str | None]
    authorize: Callable[[Identity], Grant | None]
    require_chat: bool = False

    def resolve(self, request: Request) -> Authorized:
        proofs = request.headers.getlist("authorization")
        if (len(proofs) != 1 or not re.fullmatch(r"Bearer [A-Za-z0-9._~+/-]{1,4096}=*", proofs[0])
                or proofs[0][7:] == request.headers.get("x-api-key")):
            raise PermissionError
        actor = _resolve(request, self.verify, self.expected, self.require_chat)
        grant = self.authorize(actor)
        if type(grant) is not Grant:
            raise PermissionError
        try:
            ctx = QueryContext(uuid4().hex, grant.scopes, grant.batch)
        except (ValueError, TypeError):
            raise PermissionError from None
        return Authorized(actor, ctx)
