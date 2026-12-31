"""跨服务委托配置矩阵。RAG 在独立 Context 中只从 HTTP 获得身份。"""
import asyncio
import os
import subprocess
import sys
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from mcp_server import retrieval_client as client
from mcp_server.retrieval_identity import IdentityPolicy
from rag_service import retrieval_api as api
from rag_service.catalog import QueryContext
from rag_service.request_context import AccessPolicy, Grant, Identity, current_identity
from test_mcp_retrieval_client import NEW, port as port
from test_mcp_retrieval_service import _engine, _load, _post, _transport
from test_retrieval_identity_integration import (
    CHAT, DOWN, GRANTS, INBOUND, KEY, Q, UP, USER, directory, downstream, incoming, source,
)

MARK = "X-Vision-Delegation"
ACK = "X-Vision-Authorized"
TRACE = "X-Retrieval-Trace"
POLICY = IdentityPolicy("chat", source, lambda: DOWN, lambda: incoming("alice"), True)


@pytest.mark.parametrize("bad", ["absent", "wrong", "duplicate", "previous", "echo", "trace", "no_trace"])
def test_unconfirmed(port: Mock, bad: str) -> None:
    seen: list[str] = []

    def answer(req: httpx.Request) -> httpx.Response:
        marker = req.headers[MARK]
        trace = uuid4().hex
        ack = marker+"."+trace
        headers = httpx.Headers({TRACE: trace, ACK: ack})
        if seen:
            if bad == "absent":
                del headers[ACK]
            elif bad == "duplicate":
                headers = httpx.Headers([*headers.items(), (ACK, ack)])
            elif bad == "no_trace":
                del headers[TRACE]
            elif bad == "trace":
                headers[TRACE] = uuid4().hex
            else:
                headers[ACK] = {"wrong": "confirmed", "previous": seen[0], "echo": marker}[bad]
        seen.append(ack)
        return httpx.Response(200, json=NEW, headers=headers)

    port.side_effect = answer
    token = client.TRACE.set(None)
    try:
        assert client.search(Q, "hybrid", 8, policy=POLICY)["status"] == "ok"
        assert client.search(Q, "hybrid", 8, policy=POLICY) == client.failure("invalid_response")
        assert seen[0].split(".")[1] != seen[1].split(".")[1]
    finally:
        client.TRACE.reset(token)


@pytest.mark.parametrize("status,code", [(401, "access_denied"), (403, "access_denied"), (503, "unavailable"),
                                         (500, "internal"), (504, "timeout"), (None, "timeout")])
def test_error_without_ack(port: Mock, status: int | None, code: str) -> None:
    if status:
        port.return_value = httpx.Response(status, text=UP)
    else:
        port.side_effect = httpx.ReadTimeout(UP)
    assert client.search(Q, "hybrid", 8, policy=POLICY) == client.failure(code)
    port.assert_called_once()


def test_matrix() -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=ROOT, timeout=90, check=True)


class Matrix:
    def __init__(self, module: ModuleType, engine: Mock) -> None:
        from rag_service import server
        self.m = module
        self.engine = engine
        self.reader = Mock()
        self.provider = Mock(return_value=replace(directory(), attachments=self.reader))
        self.ctx = Mock(return_value=QueryContext("fixed", frozenset({"east", "shared"}), "one"))
        self.attach = Mock(return_value=True)
        self.events: list[api.AuditEvent] = []
        self.audits: list[dict[str, Any]] = []
        self.responses: list[httpx.Response] = []
        self.markers: list[str] = []
        access = api.RetrievalAccess(context=self.ctx, dependencies=self.provider, audit=self.events.append,
                                     authorize_attachment=self.attach)
        self.fixed = server.create_app(access, unified_query=True)
        self.legacy = server.create_app(access)
        policy = AccessPolicy("tools", downstream, self.grant, True)
        self.trusted = server.create_app(api.RetrievalAccess(policy=policy, dependencies=self.provider,
                                                             audit=self.events.append), unified_query=True)
        self.app = self.fixed

    @staticmethod
    def grant(actor: Identity) -> Grant | None:
        assert INBOUND.get(None) is None
        return GRANTS.get(actor.user)

    def send(self, req: httpx.Request) -> httpx.Response:
        res = Context().run(asyncio.run, _post(self.app, req))
        assert current_identity() is None
        self.responses.append(res)
        if req.headers.get(MARK):
            marker = req.headers[MARK]
            assert marker not in res.text
            if res.status_code == 200:
                self.markers.append(marker)
                assert res.headers[ACK] == marker+"."+res.headers[TRACE]
        if self.app is not self.trusted or res.status_code != 200:
            assert ACK not in res.headers
        return res

    def call(self, user: str, chat: str = "chat") -> dict[str, Any]:
        token = INBOUND.set(incoming(user, chat))
        try:
            return self.m.search_knowledge_graph(Q)
        finally:
            INBOUND.reset(token)

    def audit(self, name: str, fields: dict[str, Any], *args: object) -> None:
        self.audits.append(fields)

    def direct(self, path: str, headers: dict[str, str], upload: bool = False) -> httpx.Response:
        body = {"question" if path == "retrieve" else "query": Q}
        if upload:
            body = {"intent": "upload", "attachment_id": "private_attachment"}
        return self.send(httpx.Request("POST", "http://asgi.invalid/"+path,
                                       headers={"X-API-Key": KEY, **headers}, json=body))

    def mismatch(self) -> None:
        with patch.object(api, "retrieve_composite", wraps=api.retrieve_composite) as core:
            for self.app in (self.fixed, self.legacy):
                out = self.call("alice")
                assert out["error_code"] == "access_denied" and not out.get("references")
                assert self.audits[-1]["retrieval_trace"] == self.events[-1].correlation_id
                for field in (USER, CHAT, "X-Vision-Parent", "X-Vision-Message", MARK):
                    assert self.direct("query", {field: ""}).status_code == 403
                for upload in (True, False):
                    assert self.direct("retrieve", POLICY.headers(), upload).status_code == 403
            self.app = self.trusted
            for value in ("", "v1.wrong", "v2."+uuid4().hex):
                assert self.direct("query", {**POLICY.headers(), MARK: value}).status_code == 403
            self.m.RETRIEVAL_POLICY = None
            assert self.call("bob")["error_code"] == "access_denied"
            assert len(self.responses) == len(self.events) == 20
            assert all(r.status_code == 403 and not r.json().get("references") and not r.json().get("parts") for r in self.responses)
            assert all(not a.hits and not a.images for a in self.events)
            for spy in (core, self.provider, self.ctx, self.attach, self.reader.read):
                spy.assert_not_called()
            self.engine.aquery.assert_not_called()

    def positive(self) -> None:
        self.app = self.legacy
        assert self.call("alice")["status"] == "ok"
        assert self.direct("query", {"Authorization": "Bearer "+UP}).status_code == 200
        assert self.engine.aquery.await_count == 2
        self.app = self.fixed
        assert {r["document_id"] for r in self.call("alice")["references"]} == {"db", "dc"}
        self.app = self.trusted
        self.m.RETRIEVAL_POLICY = self.m.retrieval_client.IdentityPolicy("chat", source, lambda: DOWN, INBOUND.get, True)
        users = ["alice", "bob", "alice"]*6
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(self.call, users, ["chat"+str(i) for i in range(len(users))]))
        for user, result in zip(users, results):
            assert {r["document_id"] for r in result["references"]} == {"da" if user == "alice" else "db", "dc"}
        assert len(set(self.markers)) == len(self.markers) == 18
        assert len(self.audits) == 23 and len(self.events) == 39
        assert {a["retrieval_trace"] for a in self.audits[-18:]} == {e.correlation_id for e in self.events[-18:]}
        for secret in (UP, DOWN, KEY, Q, "alice", "bob", "private_attachment", *self.markers):
            assert secret not in repr((self.events, self.audits))


if __name__ == "__main__":
    os.environ.update(LIGHTRAG_API_KEY=KEY, LIGHTRAG_BASE_URL="http://asgi.invalid")
    engine = _engine().return_value
    from rag_service import server
    server._RAG = engine
    m = _load()
    matrix = Matrix(m, engine)
    with patch.object(m, "RETRIEVAL_POLICY", POLICY), patch.object(m, "_write_audit", matrix.audit), \
            patch.object(httpx, "Client", lambda **kw: _transport(matrix.send, **kw)):
        matrix.mismatch()
        matrix.positive()
