"""真实检索核心生成基准响应，仅在受控传输内更改边界条件。"""
from dataclasses import replace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest

import test_retrieval_composite as sample
import test_retrieval_identity_integration as auth
from mcp_server import retrieval_client as transport
from mcp_server.image_retrieval_client import ImageQuery, ImageResult, retrieve_images
from mcp_server.retrieval_identity import IdentityPolicy
from rag_service.composite_merge import index
from rag_service.manual_catalog import MemoryManualCatalog
from test_manual_targets import MANUAL, _corrected, memory
from test_mcp_retrieval_client import KEY, port as port

POLICY = IdentityPolicy("chat", auth.source, lambda: auth.DOWN,
                        lambda: auth.incoming("alice"), require_chat=True)
QUERY = ImageQuery(question=sample.LAMP)


def replay(port: Mock, data: dict[str, Any], bad: str = "") -> ImageResult:
    def respond(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/retrieve" and req.headers["X-Vision-Conversation"] == "chat1"
        trace = uuid4().hex
        marker = req.headers["X-Vision-Delegation"]
        headers = httpx.Headers({"X-Retrieval-Trace": trace, "X-Vision-Authorized": marker+"."+trace})
        if bad == "missing":
            del headers["X-Vision-Authorized"]
        if bad == "wrong":
            headers["X-Vision-Authorized"] = marker+"."+uuid4().hex
        if bad == "duplicate":
            headers = httpx.Headers([*headers.items(), ("X-Vision-Authorized", marker+"."+trace)])
        if bad == "json":
            return httpx.Response(200, headers=headers, content=b'{"status":"ok","status":"error"}')
        return httpx.Response(200, headers=headers, json=data)

    port.side_effect = respond
    questions = [p["result"]["question"] or sample.LAMP for p in data["parts"]]
    return retrieve_images(ImageQuery(question="；".join(questions)), policy=POLICY)


@pytest.mark.parametrize("change", [
    {"question": ""}, {"attachment_id": "ref"}, {"user": "alice"}, {"scope": "west"},
    {"api_key": KEY}, {"top_k": True}, {"top_k": 51}, {"mode": "bad"}, {"intent": "upload"},
    {"question": "https://internal.invalid/image"}, {"question": "data:image/png;base64,AAA"},
])
def test_input(port: Mock, change: dict[str, Any]) -> None:
    out = retrieve_images({"question": sample.LAMP, **change}, policy=POLICY)
    assert out.error_code == "invalid_request"
    port.assert_not_called()


@pytest.mark.parametrize("policy", [None, replace(POLICY, require_chat=False),
                                    replace(POLICY, request=auth.broken),
                                    replace(POLICY, request=lambda: auth.incoming("alice", "")),
                                    replace(POLICY, verify=lambda req: None)])
def test_no_identity(port: Mock, policy: IdentityPolicy | None) -> None:
    assert retrieve_images(QUERY, policy=policy).error_code == "access_denied"
    port.assert_not_called()


@pytest.mark.parametrize("status,code", [(403, "access_denied"), (503, "unavailable"), (504, "timeout"),
                                         (500, "internal"), (422, "invalid_request"), (None, "timeout")])
def test_failure(port: Mock, status: int | None, code: str) -> None:
    if status:
        port.return_value = httpx.Response(status, text=auth.UP)
    else:
        port.side_effect = httpx.ReadTimeout(auth.UP)
    out = retrieve_images(QUERY, policy=POLICY)
    assert out.status == "error" and out.error_code == code and not out.parts
    assert auth.UP not in out.model_dump_json()


@pytest.mark.parametrize("bad", ["missing", "duplicate", "wrong", "json"])
def test_ack(port: Mock, bad: str) -> None:
    assert replay(port, sample.run(sample.LAMP).model_dump(), bad).error_code == "invalid_response"


@pytest.mark.parametrize("bad", [auth.UP, auth.DOWN, KEY, "alice", "chat1", "D:/private/image.png",
                                 "/srv/image", "https%253A%252F%252Finternal", "Bearer hidden",
                                 "attachment_id=abc", "X-Vision-User: other", "data:image/png;base64,AAA",
                                 "Traceback (most recent call last)", "iVBORw0KGgo", "api_key=xxx",
                                 "//storage.internal/hidden", "原件在/srv/images/secret", "a"*64,
                                 "登记附件（att_4567890）", "用户alice的身份"])
def test_sensitive(port: Mock, bad: str) -> None:
    data = sample.run(sample.LAMP).model_dump()
    data["parts"][0]["result"]["documents"][0]["title"] = bad
    out = replay(port, data)
    assert out.error_code == "invalid_response" and not out.parts and bad not in out.model_dump_json()


@pytest.mark.parametrize("field,value", [
    ("revision", "foreign"), ("target_id", "missing"), ("target_kind", "case"),
    ("variant_id", "other"), ("evidence_ids", ["absent"]), ("extent", "series"),
    ("private_url", "url"), ("verification", "approved"),
])
def test_bad_link(port: Mock, field: str, value: object) -> None:
    obj = sample.run(sample.LAMP).model_dump()
    obj["parts"][0]["result"]["images"][0]["associations"][0][field] = value
    assert replay(port, obj).error_code == "invalid_response"


@pytest.mark.parametrize("bad", ["id", "status", "index", "doc", "partial", "proof", "resource", "empty",
                                 "duplicate", "dangling", "no_target", "cross", "permission", "incomplete"])
def test_inconsistent(port: Mock, bad: str) -> None:
    data = sample.run(sample.LAMP, sample.LAMP).model_dump()
    r = data["parts"][0]["result"]
    image = r["images"][0]
    if bad == "id":
        r["request_id"] = "another"
    if bad == "status":
        data["status"] = "no_match"
    if bad == "index":
        data["sources"][0]["parts"] = [1]
    if bad == "doc":
        r["evidence"][0]["revision"] = "other"
    if bad == "partial":
        r["status"] = "partial"
    if bad == "proof":
        r["evidence"][0]["completeness"] = "incomplete"
    if bad == "resource":
        image["resources"][0]["shared"] = 1
    if bad == "empty":
        r["images"] = []
    if bad == "duplicate":
        image["resources"] *= 2
    if bad == "dangling":
        image["evidence_ids"] = ["missing"]
    if bad == "no_target":
        r["products"] = []
    if bad == "cross":
        image["resources"][0]["kind"] = "case"
    if bad == "permission":
        r["error_code"] = "access_denied"
    if bad == "incomplete":
        del r["evidence"]
    assert replay(port, data).error_code == "invalid_response"


@pytest.mark.parametrize("state", ["missing", "unreadable", "remote_only"])
def test_unavailable_image(port: Mock, state: str) -> None:
    snap = sample.SNAP
    asset = replace(snap.assets[0], availability=state)
    deps = replace(sample.DEPS, products=sample.MemoryCatalog(replace(snap, assets=(asset, *snap.assets[1:]))))
    out = replay(port, sample.run(sample.LAMP, deps=deps).model_dump())
    assert out.status == "partial" and out.parts[0].products and not out.display
    assert out.parts[0].images[0].resources[0].availability == state


@pytest.mark.parametrize("verification", ["verified", "pending", "conflict"])
def test_quality(port: Mock, verification: str) -> None:
    obj = sample.run(sample.LAMP).model_dump()
    image = obj["parts"][0]["result"]["images"][0]
    image["resources"][0]["quality"] = "low"
    image["associations"][0]["verification"] = verification
    result = replay(port, obj)
    assert result.warnings and bool(result.display) == (verification == "verified")
    assert result.parts[0].images[0].associations[0].verification == verification


@pytest.mark.parametrize("same_id", [True, False])
def test_group(port: Mock, same_id: bool) -> None:
    hit = sample.run(sample.LAMP)
    image = hit.parts[0].result.images[0]
    first = image.resources[0]
    second = first.model_copy(update={"revision": "V2"} if same_id else {"asset_id": "other"})
    link = image.associations[0].model_copy(update=dict(link_id="l2", revision=second.revision,
                                                        asset_id=second.asset_id))
    image.resources.append(second)
    image.associations.append(link)
    hit.sources = index(hit.parts)
    out = replay(port, hit.model_dump())
    assert len(out.parts[0].images) == 1
    assert len(out.parts[0].images[0].resources) == 2
    assert {(r.asset_id, r.revision) for r in out.display} == {(x.asset_id, x.revision) for x in (first, second)}


def test_repeat(port: Mock) -> None:
    token = transport.TRACE.set("outer")
    try:
        out = replay(port, sample.run(sample.LAMP, sample.LAMP).model_dump())
        assert transport.TRACE.get() == "outer"
        assert out.display[0].parts == [1, 2] and len(out.display[0].verified_links) == 1
        assert out.parts[0].evidence == out.parts[1].evidence
    finally:
        transport.TRACE.reset(token)


def test_part_timeout(port: Mock) -> None:
    deps = replace(sample.DEPS, products=sample.Timeout())
    out = replay(port, sample.run(sample.FIGURE, sample.LAMP, deps=deps).model_dump())
    assert out.status == "partial" and out.parts[1].error_code == "unavailable" and out.display
    assert "hidden" not in out.model_dump_json()


def test_calibration(port: Mock) -> None:
    fragment, snap, correction = _corrected()
    pictures = replace(snap, proofs=(replace(snap.proofs[0], correction=correction),))
    deps = replace(sample.DEPS, knowledge=memory((MANUAL,), (fragment,)), manual_images=MemoryManualCatalog(pictures))
    hit = sample.run("手册软件安装位置图4.2.3", deps=deps)
    out = replay(port, hit.model_dump())
    claim = out.parts[0].evidence[-1].claim
    assert out.display and "4.1.3" in claim and "4.2.3" in claim


@pytest.mark.parametrize("field,value", [("mode", "mix"), ("top_k", 2), ("min_score", 0.8)])
def test_plan_mismatch(port: Mock, field: str, value: object) -> None:
    obj = sample.run(sample.LAMP).model_dump()
    obj["parts"][0][field] = value
    assert replay(port, obj).error_code == "invalid_response"


@pytest.mark.parametrize("question", [sample.FIGURE, sample.RIG])
def test_image_requires_own_proof(port: Mock, question: str) -> None:
    obj = sample.run(question).model_dump()
    image = obj["parts"][0]["result"]["images"][0]
    image["associations"][0]["evidence_ids"].pop()
    image["evidence_ids"].pop()
    assert replay(port, obj).error_code == "invalid_response"


def test_real_group(port: Mock) -> None:
    snap = sample.SNAP
    first = replace(snap.assets[0], content_group="same")
    second = replace(first, asset_id="duplicate_scan")
    link = replace(snap.links[0], asset_id=second.asset_id, link_id="duplicate_link")
    data = replace(snap, assets=(first, second), links=(snap.links[0], link))
    deps = replace(sample.DEPS, products=sample.MemoryCatalog(data))
    result = replay(port, sample.run(sample.LAMP, deps=deps).model_dump())
    assert len(result.parts[0].images) == 1
    assert {r.asset_id for r in result.parts[0].images[0].resources} == {"mal1", "duplicate_scan"}


def test_fields_not_projected(port: Mock) -> None:
    obj = sample.run(sample.FIGURE).model_dump()
    r = obj["parts"][0]["result"]
    r["question"] = "仅请求可见的手册问题"
    r["answer"] = r["fragments"][0]["excerpt"] = r["evidence"][0]["quote"] = auth.UP
    out = replay(port, obj)
    assert out.status == "ok" and auth.UP not in out.model_dump_json()
    assert r["question"] not in out.model_dump_json()


def test_same_resource_different_scope(port: Mock) -> None:
    hit = sample.run(sample.LAMP, sample.LAMP)
    image = hit.parts[1].result.images[0]
    image.associations[0].link_id = "series"
    image.associations[0].extent = "series"
    image.associations[0].variant_id = None
    hit.sources = index(hit.parts)
    result = replay(port, hit.model_dump())
    assert len(result.display) == 1 and len(result.display[0].verified_links) == 2
    assert [p.images[0].associations[0].extent for p in result.parts] == ["variant", "series"]


@pytest.mark.parametrize("q", [sample.FIGURE, sample.RIG])
def test_incomplete_picture_proof(port: Mock, q: str) -> None:
    data = sample.run(q).model_dump()
    data["parts"][0]["result"]["evidence"][-1]["completeness"] = "incomplete"
    assert replay(port, data).error_code == "invalid_response"
