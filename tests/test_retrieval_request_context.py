"""合成委托和真实 ASGI 路由。无有效默认主体。"""
import asyncio
import secrets
from dataclasses import replace
from unittest.mock import Mock, patch

import httpx
import pytest
from fastapi import FastAPI, Request

from mcp_server import retrieval_identity as upstream
from rag_service import request_context as rc
from rag_service.catalog import QueryContext
from rag_service.dispatcher import RetrievalDependencies
from rag_service.original_catalog import MemoryAttachments, MemoryOriginals, Session
from rag_service.retrieval_api import RetrievalAccess, create_retrieval_router
from test_original_image import CTX, RECORD, SINGLE, TOKEN
from test_retrieval_composite import DEPS, FAQ

KEY = secrets.token_hex()
PROOF = secrets.token_hex()
HEAD = {"X-API-Key": KEY, "Authorization": "Bearer " + PROOF, "X-Vision-User": RECORD.subject,
        "X-Vision-Conversation": RECORD.conversation}
QUERY = {"question": FAQ}


def verify(request: Request) -> str | None:
    return "bridge" if request.headers.getlist("authorization") == ["Bearer " + PROOF] else None


def grant(actor: rc.Identity) -> rc.Grant | None:
    return rc.Grant(frozenset({"demo"}), "batch") if actor.user == RECORD.subject else None


ACCESS = RetrievalAccess(service_key=lambda: KEY, policy=rc.AccessPolicy("bridge", verify, grant),
                         dependencies=lambda ctx: DEPS)


async def post(access: RetrievalAccess, headers: dict[str, str] = HEAD,
               body: dict[str, str] = QUERY, duplicate: str = "") -> httpx.Response:
    app = FastAPI()
    app.include_router(create_retrieval_router(access))
    items = list(headers.items())
    if duplicate:
        items.append((duplicate.lower(), headers[duplicate]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://unit.invalid") as c:
        try:
            return await c.post("/retrieve", headers=items, json=body)
        finally:
            assert rc.current_identity() is None and rc.current_context() is None


@pytest.mark.parametrize("model", [rc.Identity, upstream.Identity])
@pytest.mark.parametrize("value", [None, 1, False, "", " ", "A,B", "a\nb", "a\x00", "a"*129,
                                   "{{LIBRECHAT_USER_ID}}", "用户", "a/b"])
def test_reject_malformed(model: type[rc.Identity] | type[upstream.Identity], value: object) -> None:
    with pytest.raises(PermissionError):
        model("bridge", value)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", list(HEAD))
def test_missing_or_duplicate(name: str) -> None:
    provider = Mock()
    access = replace(ACCESS, dependencies=provider, context=lambda: CTX,
                     policy=rc.AccessPolicy("bridge", verify, grant, require_chat=True))
    for res in (asyncio.run(post(access, duplicate=name)),
                asyncio.run(post(access, {k: v for k, v in HEAD.items() if k != name}))):
        assert res.status_code == (401 if name == "X-API-Key" else 403)
    provider.assert_not_called()


@pytest.mark.parametrize("case,code", [
    ("unknown", 403), ("wrong", 403), ("source", 403), ("no_key", 401), ("key_only", 403),
    ("no_deps", 503), ("timeout", 504), ("boom", 500), ("audit", 200), ("parse", 422),
    ("shared", 200), ("user_only", 200), ("require_chat", 403), ("spoof", 403),
])
def test_lifecycle(case: str, code: int) -> None:
    headers = dict(HEAD)
    policy = rc.AccessPolicy("other" if case == "source" else "bridge", verify, grant, case == "require_chat")
    if case in ("unknown", "shared", "spoof"):
        headers["X-Vision-User"] = "unknown"
    if case == "shared":
        policy = replace(policy, authorize=lambda actor: rc.Grant(frozenset({"demo"}), "batch"))
    if case == "spoof":
        headers.update({"X-User-ID": RECORD.subject, "X-Scopes": "demo", "X-Batch": "batch"})
    if case in ("require_chat", "user_only"):
        headers.pop("X-Vision-Conversation")
    if case == "no_key":
        headers.pop("X-API-Key")
    if case in ("wrong", "key_only"):
        headers["Authorization"] = "Bearer " + (KEY if case == "key_only" else secrets.token_hex())
    receiver = Mock(side_effect=RuntimeError if case == "audit" else None)
    provider = Mock(return_value=DEPS, side_effect={"timeout": TimeoutError, "boom": RuntimeError}.get(case))
    access = replace(ACCESS, policy=policy, audit=receiver, dependencies=None if case == "no_deps" else provider)
    res = asyncio.run(post(access, headers, {} if case == "parse" else QUERY))
    assert res.status_code == code and res.headers["X-Retrieval-Trace"]
    receiver.assert_called_once()
    if code in (401, 403, 422):
        provider.assert_not_called()
    for item in (KEY, PROOF, RECORD.subject, FAQ):
        assert item not in repr(receiver.call_args)
    assert PROOF not in res.text and KEY not in res.text


def test_cancel() -> None:
    async def run() -> None:
        async def cancel(*args: object) -> None:
            assert rc.current_identity() is not None
            raise asyncio.CancelledError

        with patch("rag_service.retrieval_api._parse", cancel), pytest.raises(asyncio.CancelledError):
            await post(ACCESS)
        assert (await post(ACCESS)).status_code == 200
    asyncio.run(run())


@pytest.mark.parametrize("case", ["ok", "other_user", "other_chat", "expired", "revoked", "purpose", "no_chat"])
def test_private_attachment(case: str) -> None:
    row = replace(RECORD, active=case != "revoked", expires_at=1 if case == "expired" else 10,
                  purpose="other" if case == "purpose" else RECORD.purpose)
    headers = dict(HEAD)
    if case == "other_user":
        headers["X-Vision-User"] = "bob"
    if case == "other_chat":
        headers["X-Vision-Conversation"] = "other"
    if case == "no_chat":
        headers.pop("X-Vision-Conversation")
    reader = Mock()

    def allow(ctx: QueryContext, ref: str) -> bool:
        actor = rc.current_identity()
        assert actor and ctx == rc.current_context()
        return (row.subject == actor.user and row.conversation == actor.conversation and row.active
                and ref == row.attachment_id and row.expires_at > 1 and row.purpose == RECORD.purpose)

    def deps(ctx: QueryContext) -> RetrievalDependencies:
        actor = rc.current_identity()
        assert actor and actor.conversation
        session = Session(ctx, actor.user, actor.conversation)
        reader.read.side_effect = MemoryAttachments(session, (row,), lambda: 1).read
        return replace(DEPS, attachments=reader, originals=MemoryOriginals(SINGLE))

    policy = rc.AccessPolicy("bridge", verify, lambda actor: rc.Grant(CTX.scopes, CTX.batch))
    access = replace(ACCESS, policy=policy, dependencies=deps, authorize_attachment=allow)
    res = asyncio.run(post(access, headers, {"intent": "upload", "attachment_id": TOKEN}))
    if case == "ok":
        assert res.status_code == 200 and res.json()["parts"][0]["result"]["images"]
        assert reader.read.called
    else:
        assert res.status_code == 403
        reader.read.assert_not_called()
    assert TOKEN not in res.text
