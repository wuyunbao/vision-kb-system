"""使用 v1 真实检索结果回放，仅在受控传输中改变归属或元数据。"""
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest

import test_manual_targets as manual
import test_retrieval_composite as samples
from mcp_server.image_retrieval_client import retrieve_images
from mcp_server.image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
from rag_service.composite import CompositeRequest, CompositeResult, retrieve_composite
from rag_service.composite_merge import index
from rag_service.contracts import RetrievalRequest
from rag_service.manual_catalog import MemoryManualCatalog
from test_image_retrieval_client import POLICY, port as port, replay

LAMP = "JL-MAL-184-V1"
CO = "OPT-CO40"
CHAPTER = "第2.4.2.1节 光耦隔离输入"
FIGURE = "图3.5.7.11 软件安装位置"


def _call(port: Mock, request: ImagePlan | ImageQuery, hit: CompositeResult) -> ImageResult:
    def send(req: httpx.Request) -> httpx.Response:
        trace = uuid4().hex
        ack = req.headers["X-Vision-Delegation"] + "." + trace
        return httpx.Response(200, json=hit.model_dump(),
                              headers={"X-Retrieval-Trace": trace, "X-Vision-Authorized": ack})

    port.side_effect = send
    return retrieve_images(request, policy=POLICY)


def _run(request: ImageQuery | ImagePlan) -> CompositeResult:
    cls = CompositeRequest if isinstance(request, ImagePlan) else RetrievalRequest
    return retrieve_composite(cls.model_validate(request.model_dump()), samples.DOC_CTX, samples.DEPS)


@pytest.mark.parametrize("topic", [CHAPTER, FIGURE, "#### 3.5.7.11. 触发输入时序", "手册图２．４．２．１ 输入"])
def test_technical_question(port: Mock, topic: str) -> None:
    q = ImageQuery(question=topic)
    out = _call(port, q, _run(q))
    port.assert_called_once()
    assert out.error_code is None


@pytest.mark.parametrize("field,text", [
    ("anchor", CHAPTER), ("anchor", "4.6.2.1 Trigger Timing"), ("title", "#### 3.5.7.11. 触发输入时序"),
    ("claim", FIGURE), ("warnings", "未覆盖图3.5.7.11。"), ("warnings", CHAPTER),
    ("claim", "原文图3.5.7.10校准为图3.5.7.11（已核验）"),
])
def test_metadata(port: Mock, field: str, text: str) -> None:
    obj = samples.run(samples.FIGURE).model_dump()
    r = obj["parts"][0]["result"]
    if field == "warnings":
        r["warnings"].append(text)
    elif field == "title":
        r["documents"][0][field] = text
    else:
        r["evidence"][-1][field] = text
    out = replay(port, obj)
    assert out.display and text in out.model_dump_json()


@pytest.mark.parametrize("bad", [
    "手册第10.1.2.3节 配置", "图127.0.0.1", "图8.8.8.8 DNS", "图3.5.7.11 地址为8.8.4.4",
    "手册第2.4.2.1节 192.168.1.10", "图3.5.7.11:8080", "图3.5.7.11 /srv/secret",
    "手册图3.5.7.11 https://internal.invalid", "异常 4.3.2.1", "图3.5.7.11 API_KEY=hidden",
])
def test_restricted(port: Mock, bad: str) -> None:
    out = retrieve_images({"question": bad}, policy=POLICY)
    assert out.error_code == "invalid_request"
    port.assert_not_called()
    obj = samples.run(samples.FIGURE).model_dump()
    obj["parts"][0]["result"]["evidence"][-1]["claim"] = bad
    assert replay(port, obj).error_code == "invalid_response"


@pytest.mark.parametrize("topic", [samples.FAQ, samples.SHUTTER, samples.FIGURE])
def test_drop_body_keep_proof(port: Mock, topic: str) -> None:
    hit = samples.run(topic)
    raw = hit.parts[0].result.evidence
    assert raw[0].claim == raw[0].quote
    out = replay(port, hit.model_dump())
    evidence = out.parts[0].evidence
    assert evidence[0].claim is None and raw[0].quote not in out.model_dump_json()
    assert evidence[0].anchor == raw[0].anchor and evidence[0].evidence_id == raw[0].evidence_id
    if topic == samples.FIGURE:
        assert evidence[-1].claim == raw[-1].claim == raw[-1].quote
        assert evidence[-1].page == raw[-1].page


@pytest.mark.parametrize("topic", [samples.LAMP, samples.RIG])
def test_keep_description(port: Mock, topic: str) -> None:
    hit = samples.run(topic)
    out = replay(port, hit.model_dump())
    assert out.parts[0].evidence[-1].claim == hit.parts[0].result.evidence[-1].claim


@pytest.mark.parametrize("models", [True, False])
def test_order(port: Mock, models: bool) -> None:
    plan = ImagePlan(queries=[ImageQuery(model=m) if models else ImageQuery(question=m+"尺寸图")
                              for m in (LAMP, CO)])
    hit = _run(plan)
    assert [d.asset_id for d in _call(port, plan, hit).display] == ["mal1", "co2"]
    hit.parts.reverse()
    hit.sources = index(hit.parts)
    out = _call(port, plan, hit)
    assert out.error_code == "invalid_response" and not out.display


@pytest.mark.parametrize("request_model,returned", [
    (ImageQuery(model=LAMP), ImageQuery(model=CO)),
    (ImageQuery(model=CO, variant_id="co_357"), ImageQuery(model=CO, variant_id="co_358")),
    (ImageQuery(model=CO, variant_id="co_357"), ImageQuery(model=CO)),
])
def test_target(port: Mock, request_model: ImageQuery, returned: ImageQuery) -> None:
    assert _call(port, request_model, _run(request_model)).display
    out = _call(port, request_model, _run(returned))
    assert out.error_code == "invalid_response" and not out.display


@pytest.mark.parametrize("model", ["  ｏｐｔ-ｃｏ４０ ", "opt-co40", "OPT-CO40"])
def test_normalization(port: Mock, model: str) -> None:
    query = ImageQuery(model=model)
    assert _call(port, query, _run(query)).display[0].asset_id == "co2"


@pytest.mark.parametrize("model,status", [("MC2501A", "clarify"), ("JL-MAL-184-V2", "no_match")])
def test_empty_candidates(port: Mock, model: str, status: str) -> None:
    req = ImagePlan(queries=[ImageQuery(model=LAMP), ImageQuery(model=model)])
    out = _call(port, req, _run(req))
    assert out.status == "partial" and out.parts[1].status == status and out.display


def test_network_body_does_not_block_other_picture(port: Mock) -> None:
    q = "相机网卡同网段怎么设置"
    body = replace(manual.A, text="相机网卡同网段手动设置示例 192.168.1.10", section=q)
    deps = replace(samples.DEPS, knowledge=manual.memory((manual.MANUAL,), (body,)))
    hit = samples.run(samples.LAMP, q, deps=deps)
    assert hit.parts[1].result.evidence[0].claim == body.text
    plan = ImagePlan(queries=[ImageQuery(question=samples.LAMP), ImageQuery(question=q)])
    out = _call(port, plan, hit)
    assert out.status == "ok" and out.display[0].asset_id == "mal1"
    assert out.parts[1].evidence[0].claim is None and "192.168" not in out.model_dump_json()


def test_auto_split(port: Mock) -> None:
    req = ImageQuery(model=CO, question="给我OPT-CO40尺寸图，并解释卷帘快门如何产生几何失真。")
    out = _call(port, req, _run(req))
    assert out.status == "ok" and [p.intent for p in out.parts] == ["drawing", "knowledge"]


def test_plan_error(port: Mock) -> None:
    req = ImagePlan(queries=[ImageQuery(question=samples.FIGURE), ImageQuery(question=samples.LAMP)])
    deps = replace(samples.DEPS, products=samples.Timeout())
    hit = samples.run(samples.FIGURE, samples.LAMP, deps=deps)
    out = _call(port, req, hit)
    assert out.status == "partial" and out.parts[1].status == "error" and out.display


@pytest.mark.parametrize("kind", ["manual", "installation", "wiring", "optical", "other"])
def test_independent_proof(port: Mock, kind: str) -> None:
    asset = replace(manual.ASSET, kind=kind, asset_id="other")
    snap = manual._union(manual.BASE, manual._pair(manual.KB, asset))
    deps = replace(samples.DEPS, knowledge=manual.TWO, manual_images=MemoryManualCatalog(snap))
    hit = samples.run(samples.FIGURE, deps=deps)
    assert len(replay(port, hit.model_dump()).display) == 2
    image = next(i for i in hit.parts[0].result.images if "ev2" in i.evidence_ids)
    image.evidence_ids = ["originalB", "a"]
    image.associations[0].evidence_ids = ["originalB", "a"]
    out = replay(port, hit.model_dump())
    assert out.error_code == "invalid_response" and not out.display


@pytest.mark.parametrize("topic,kind", [
    (samples.LAMP, "case"), (samples.LAMP, "manual"), (samples.FIGURE, "dimension"),
    (samples.FIGURE, "case"), (samples.RIG, "dimension"), (samples.RIG, "wiring"),
])
def test_mismatched_kind(port: Mock, topic: str, kind: str) -> None:
    hit = samples.run(topic)
    hit.parts[0].result.images[0].resources[0].kind = kind
    out = replay(port, hit.model_dump())
    assert out.error_code == "invalid_response" and not out.display
