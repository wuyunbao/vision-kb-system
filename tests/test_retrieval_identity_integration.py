"""两跳身份委托。隔离注册器、外部引擎和网络，执行正式工具、审计包装和 RAG 应用。"""
import asyncio
import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import pytest
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import knowledge_samples as k
from mcp_server import retrieval_client
from test_mcp_retrieval_client import NEW, OLD, port as port
from mcp_server.retrieval_identity import IdentityPolicy
from rag_service.catalog import QueryContext
from rag_service.dispatcher import RetrievalDependencies
from rag_service.request_context import AccessPolicy, Grant, Identity, current_identity
from rag_service.retrieval_api import AuditEvent, RetrievalAccess
from test_mcp_retrieval_service import (
    CATEGORY, DEPS, FAQ, FIGURE, KEY, LAMP, MISSING, RIG, UNKNOWN, _engine, _load, _post, _transport,
)

UP = secrets.token_hex()
DOWN = secrets.token_hex()
USER = "X-Vision-User"
CHAT = "X-Vision-Conversation"
Q = "人工接口维护指南"
INBOUND = ContextVar[Request]("inbound")
GRANTS = {
    "alice": Grant(frozenset({"west", "shared"}), "one"),
    "bob": Grant(frozenset({"east", "shared"}), "one"),
    "later": Grant(frozenset({"west"}), "two"),
    "old": Grant(frozenset({"west"}), "invalid"),
    "isolated": Grant(frozenset({"isolated"}), "one"),
    "demo_user": Grant(frozenset({"demo"}), "batch"),
    "offline": Grant(frozenset({"west"}), "one"),
}


def incoming(user: str, chat: str = "chat1", proof: str = UP) -> Request:
    fields = [(USER, user), (CHAT, chat), ("Authorization", proof), ("Cookie", UP), ("Mcp-Session-Id", UP),
              ("X-Scopes", "all"), ("X-Batch", "one"), ("X-Vision-Message", "response"),
              ("X-Vision-Parent", "parent")]
    return Request({"type": "http", "headers": [(n.lower().encode(), v.encode()) for n, v in fields]})


def source(req: Request) -> str | None:
    return "chat" if req.headers.getlist("authorization") == [UP] else None


def downstream(req: Request) -> str | None:
    return "tools" if req.headers.getlist("authorization") == ["Bearer " + DOWN] else None


def test_minimal_fields() -> None:
    p = IdentityPolicy("chat", source, lambda: DOWN, lambda: incoming("alice"))
    assert set(p.headers()) == {USER, "Authorization"}
    assert set(replace(p, require_chat=True).headers()) == {USER, CHAT, "Authorization"}
    assert set(replace(p, include_messages=True).headers()) == {
        USER, CHAT, "Authorization", "X-Vision-Message", "X-Vision-Parent",
    }


    with pytest.raises(PermissionError):
        replace(p, credential=lambda: UP).headers()


@pytest.mark.parametrize("mode", sorted(retrieval_client.MODES))
def test_compatibility(mode: str, port: Mock) -> None:
    policy = IdentityPolicy("chat", source, lambda: DOWN, lambda: incoming("alice"))
    port.return_value = httpx.Response(200, json=dict(OLD, mode=mode))
    assert retrieval_client.search(Q, mode, 8)["status"] == "ok"
    assert retrieval_client.search(Q, mode, 8, policy=policy)["error_code"] == "invalid_response"
    def confirmed(req: httpx.Request) -> httpx.Response:
        trace = uuid4().hex
        headers = {"X-Retrieval-Trace": trace,
                   "X-Vision-Authorized": req.headers["X-Vision-Delegation"] + "." + trace}
        return httpx.Response(200, json=dict(NEW, mode=mode, message=message), headers=headers)

    message = ""
    port.side_effect = confirmed
    assert retrieval_client.search(Q, mode, 70, policy=policy)["retrieval_status"] == "ok"
    assert json.loads(port.call_args.args[0].content) == dict(query=Q, mode=mode, top_k=50)
    message = DOWN
    assert retrieval_client.search(Q, mode, 8, policy=policy)["error_code"] == "invalid_response"
    assert port.call_count == 4


@pytest.mark.parametrize("key", [USER, CHAT, "X-Vision-Message", "X-Vision-Parent", "Authorization"])
def test_duplicate_headers(key: str) -> None:
    req = incoming("alice")
    req.scope["headers"].append((key.lower().encode(), b"duplicate"))
    with pytest.raises(PermissionError):
        IdentityPolicy("chat", source, lambda: DOWN, lambda: req).headers()


def directory() -> RetrievalDependencies:
    docs, rows = [], []
    for name, scope, batch in [("da", "west", "one"), ("db", "east", "one"), ("dc", "shared", "one"),
                               ("dd", "west", "two"), ("retired", "shared", "one")]:
        doc = replace(k.FAQ, document_id=name, scope=scope, batch=batch, title=name+".md", active=name != "retired")
        docs.append(doc)
        rows.append(replace(k.fragment(doc, name, "line 1", Q, Q+"合成内容"+name), scope=scope, batch=batch))
    return replace(DEPS, knowledge=k.memory(tuple(docs), tuple(rows)))


class Bridge:
    def __init__(self, m: ModuleType) -> None:
        from rag_service import server
        self.m = m
        self.data = directory()
        self.events: list[AuditEvent] = []
        self.audits: list[dict[str, Any]] = []
        self.responses: list[httpx.Response] = []
        self.policy = m.retrieval_client.IdentityPolicy("chat", source, lambda: DOWN, INBOUND.get, True)
        access = RetrievalAccess(service_key=lambda: KEY, dependencies=self.deps, audit=self.events.append,
                                 policy=AccessPolicy("tools", downstream, self.grant, True))
        with pytest.raises(ValueError):
            server.create_app(access)
        self.app = server.create_app(access, unified_query=True)

    def grant(self, actor: Identity) -> Grant | None:
        assert actor.user == INBOUND.get().headers[USER]
        assert actor.conversation == INBOUND.get().headers[CHAT]
        return GRANTS.get(actor.user)

    def deps(self, ctx: QueryContext) -> RetrievalDependencies | None:
        actor = current_identity()
        assert actor and actor.conversation == INBOUND.get().headers[CHAT]
        assert GRANTS[actor.user] == Grant(ctx.scopes, ctx.batch)
        if actor.user == "offline":
            return None
        return DEPS if actor.user == "demo_user" else self.data

    def send(self, req: httpx.Request) -> httpx.Response:
        assert set(json.loads(req.content)) == {"query", "mode", "top_k"}
        assert req.headers["X-API-Key"] == KEY
        assert UP not in str(req.headers.raw)
        assert not {"x-scopes", "x-batch", "cookie", "mcp-session-id", "x-vision-message"} & set(req.headers)
        response = asyncio.run(_post(self.app, req))
        assert current_identity() is None
        self.responses.append(response)
        return response

    def audit(self, name: str, fields: dict[str, Any], *rest: object) -> None:
        self.audits.append(fields)
        assert name == "search_knowledge_graph"

    def call(self, user: str, chat: str = "chat1", q: str = Q, proof: str = UP) -> dict[str, Any]:
        token = INBOUND.set(incoming(user, chat, proof))
        try:
            return self.m.search_knowledge_graph(q)
        finally:
            INBOUND.reset(token)
            assert self.m.retrieval_client.TRACE.get() is None

    def check_rights(self, user: str, chat: str) -> None:
        out = self.call(user, chat)
        expected = {"alice": {"da", "dc"}, "bob": {"db", "dc"}, "later": {"dd"}, "old": set(), "isolated": set()}
        assert {r["document_id"] for r in out["references"]} == expected[user], out
        assert out["retrieval_status"] == ("ok" if expected[user] else "no_match")
        for name in {"da", "db", "dc", "dd", "retired"} - expected[user]:
            assert "合成内容"+name not in out["answer"]

    def rejected(self) -> None:
        before = len(self.responses)
        for name, proof in [("", UP), ("alice", ""), ("alice", "other"), ("{{LIBRECHAT_USER_ID}}", UP)]:
            assert self.call(name, proof=proof)["error_code"] == "access_denied"
        self.m.RETRIEVAL_POLICY = replace(self.policy, request=broken)
        assert self.call("alice")["error_code"] == "access_denied"
        self.m.RETRIEVAL_POLICY = self.policy
        assert len(self.responses) == before and len(self.audits) == before+5
        assert self.call("unknown")["error_code"] == "access_denied"
        assert self.call("offline")["error_code"] == "unavailable"
        self.m.RETRIEVAL_POLICY = replace(self.policy, credential=lambda: secrets.token_hex())
        assert self.call("alice")["error_code"] == "access_denied"
        self.m.RETRIEVAL_POLICY = self.policy

    def run(self) -> None:
        self.rejected()
        for user in ("alice", "bob", "alice", "old", "later", "isolated"):
            self.check_rights(user, "chat1")
        pairs = [("alice", "chat1"), ("bob", "chat3"), ("alice", "chat2")]*4
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda pair: self.check_rights(*pair), pairs))
        for q, state in [(LAMP, "ok"), (FIGURE, "ok"), (RIG, "ok"), (RIG+"，"+FAQ+"？", "ok"),
                         (MISSING, "partial"), (CATEGORY, "clarify"), (UNKNOWN, "no_match")]:
            out = self.call("demo_user", q=q)
            assert out["retrieval_status"] == state
            if state == "partial":
                assert out["warnings"]
            if state == "clarify":
                assert out["missing_fields"]
        traces = {a.correlation_id for a in self.events}
        assert len(traces) == len(self.events) == len(self.responses) == 28
        assert len(self.audits) == 33
        assert traces == {a["retrieval_trace"] for a in self.audits if "retrieval_trace" in a}
        assert traces.isdisjoint(r.json()["request_id"] for r in self.responses if r.status_code == 200)
        for s in (UP, DOWN, KEY, Q, "alice", "bob", "chat1", "chat2", "合成内容"):
            assert s not in repr((self.audits, self.events))


def broken() -> Request:
    raise RuntimeError(UP)


def test_cross_service(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=ROOT, timeout=90, check=True)


if __name__ == "__main__":
    os.environ.update(LIGHTRAG_BASE_URL="http://asgi.invalid", LIGHTRAG_API_KEY=KEY)
    engine = _engine()
    module = _load()
    bridge = Bridge(module)
    with patch.object(module, "RETRIEVAL_POLICY", bridge.policy), patch.object(module, "_write_audit", bridge.audit), \
            patch.object(httpx, "Client", lambda **kw: _transport(bridge.send, **kw)):
        bridge.run()
    engine.return_value.aquery.assert_not_called()
