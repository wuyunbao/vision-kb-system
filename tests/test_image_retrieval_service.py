"""隔离进程使用真实 /retrieve；合成图片状态，无外部服务和文件读取。"""
import asyncio
import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from pathlib import Path
from unittest.mock import patch

import httpx

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_mcp_retrieval_service as samples
import test_retrieval_identity_integration as auth
from mcp_server.image_retrieval_client import ImagePlan, ImageQuery, ImageResult, retrieve_images
from mcp_server.retrieval_identity import IdentityPolicy
from rag_service.request_context import AccessPolicy, Grant, Identity, current_identity
from rag_service.retrieval_api import AuditEvent, RetrievalAccess


def _query(question: str, user: str = "demo_user", chat: str = "chat1") -> ImageResult:
    policy = IdentityPolicy("chat", auth.source, lambda: auth.DOWN,
                            lambda: auth.incoming(user, chat), require_chat=True)
    return retrieve_images(ImageQuery(question=question), policy=policy)


def _business() -> None:
    for index in (0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13):
        hit = _query(samples.QUESTIONS[index])
        assert hit.status == samples.EXPECTED[index], (index, hit)
        assert hit.request_id and hit.retrieval_trace and hit.request_id != hit.retrieval_trace
        assert ImageResult.model_validate_json(hit.model_dump_json()) == hit
    lamp = _query(samples.LAMP)
    assert lamp.display[0].asset_id == "mal1"
    assert lamp.parts[0].products[0].model == "JL-MAL-184-V1"
    co = _query("OPT-CO40尺寸图")
    assert len(co.display[0].verified_links) == 4
    pair = _query(samples.PAIR)
    assert len(pair.display) == 1 and pair.display[0].parts == [1, 2]
    assert len(pair.display[0].verified_links) == 7
    assert [p.products[0].product_id for p in pair.parts] == ["id13", "id50"]
    assert all(p.images[0].resources[0].shared for p in pair.parts)
    assert not _query(samples.FAQ).display
    missing = _query(samples.MISSING)
    assert missing.parts[0].images[0].resources[0].availability == "missing" and not missing.display
    assert _query(samples.CATEGORY).missing_fields == ["category_ids"]
    manual = _query(samples.FIGURE)
    assert manual.parts[0].images[0].associations[0].target_kind == "fragment"
    assert "图1.4.3" in manual.parts[0].evidence[-1].claim
    case = _query(samples.RIG)
    assert len(case.display) == 2 and case.parts[0].cases[0].role == "illustration"
    assert not case.parts[0].products
    policy = IdentityPolicy("chat", auth.source, lambda: auth.DOWN,
                            lambda: auth.incoming("demo_user"), require_chat=True)
    plan = ImagePlan(queries=[ImageQuery(question=q) for q in [samples.LAMP, samples.FIGURE, samples.UNKNOWN]])
    combined = retrieve_images(plan, policy=policy)
    assert combined.status == "partial" and len(combined.display) == 2
    assert [p.status for p in combined.parts] == ["ok", "ok", "no_match"]


def _concurrent(actors: list[tuple[str, str]]) -> None:
    pairs = [(u, f"chat{i}") for i, u in enumerate(["alice", "bob", "later"] * 6)]
    expected = {"alice": {"da", "dc"}, "bob": {"db", "dc"}, "later": {"dd"}}
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda pair: _query(auth.Q, *pair), pairs))
    assert Counter(actors[-len(pairs):]) == Counter(pairs)
    for (user, chat), result in zip(pairs, results):
        assert result.status == "ok"
        assert {d.document_id for d in result.parts[0].documents} == expected[user]
        assert all(s not in result.model_dump_json() for s in (auth.UP, auth.DOWN, auth.KEY, user, chat))
    assert _query(auth.Q, "unmapped").error_code == "access_denied"


def _exercise() -> None:
    os.environ.update(LIGHTRAG_BASE_URL="http://asgi.invalid", LIGHTRAG_API_KEY=auth.KEY)
    engine = samples._engine()
    from rag_service.server import create_app

    actors: list[tuple[str, str]] = []
    events: list[AuditEvent] = []
    markers: set[str] = set()
    data = auth.directory()

    def grant(actor: Identity) -> Grant | None:
        assert actor.conversation
        actors.append((actor.user, actor.conversation))
        return auth.GRANTS.get(actor.user)

    access = RetrievalAccess(service_key=lambda: auth.KEY, audit=events.append,
                             policy=AccessPolicy("tools", auth.downstream, grant, require_chat=True),
                             dependencies=lambda ctx: samples.DEPS if ctx.batch == "batch" else data)
    app = create_app(access, unified_query=True)

    def send(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/retrieve" and req.method == "POST"
        assert "query" not in json.loads(req.content) and auth.UP not in str(req.headers.raw)
        assert req.headers["X-API-Key"] == auth.KEY
        markers.add(req.headers["X-Vision-Delegation"])
        return Context().run(asyncio.run, samples._post(app, req))

    with patch.object(httpx, "Client", lambda **kw: samples._transport(send, **kw)):
        _business()
        _concurrent(actors)
    assert len(markers) == len(events) == len(actors)
    assert len({e.correlation_id for e in events}) == len(events)
    assert current_identity() is None
    engine.assert_not_called()


def test_authorized_retrieve(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=Path(__file__).resolve().parents[1], timeout=90, check=True)


if __name__ == "__main__":
    _exercise()
