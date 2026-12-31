"""G2-R1。受控内存目录与人工附件，不读取本地客户资料。"""
from dataclasses import replace
from itertools import product
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

import test_manual_images as manual
import test_original_image as original
from rag_service import dispatcher
from rag_service.catalog import QueryContext
from rag_service.composite import CompositeRequest, CompositeResult, retrieve_composite
from rag_service.contracts import RetrievalRequest as Q, RetrievalResult
from rag_service.dispatcher import RetrievalDependencies, retrieve
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog
from rag_service.manual_catalog import MemoryManualCatalog
from test_retrieval_composite import CTX, D, DEPS, DOC_CTX, FAQ, FIGURE, LAMP, RIG, TOKEN, run

TILT = "如何检测倾倒"
MANUAL = replace(DEPS, knowledge=manual.TWO, manual_images=MemoryManualCatalog(
    manual._union(manual.BASE, manual._pair(manual.KB))))
BOTH = CompositeRequest(queries=[Q(question=FIGURE, top_k=i) for i in (1, 8)])


def pair(*texts: str) -> CompositeRequest:
    return CompositeRequest(queries=[Q(question=s) for s in texts])


@pytest.mark.parametrize("topic,eid", [(TILT, "a2"), ("如何识别极性朝向", "a1")])
def test_claims(topic: str, eid: str) -> None:
    for result in (run(RIG+"，"+topic+"？"), run(RIG, topic), run(topic, RIG, topic)):
        assert result.status == "ok"
        ref = next(s for s in result.sources if s.id == eid and s.kind == "evidence")
        assert ref.parts == list(range(1, len(result.parts)+1))
        for p in result.parts:
            e = next(x for x in p.result.evidence if x.evidence_id == eid)
            assert e.claim == (ref.case_section if p.result.intent == "case" else e.quote)
            assert "[1]" in p.result.answer


@pytest.mark.parametrize("field,value", [
    ("document_id", "other"), ("revision", "V2"), ("anchor", "段8"), ("page", 7),
    ("quote", "不同内容"), ("completeness", "incomplete"), ("claim", "未经确认的结论"),
])
def test_conflict(monkeypatch: pytest.MonkeyPatch, field: str, value: str | int) -> None:
    def changed(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        hit = retrieve(q, ctx, deps)
        if q.question == RIG:
            e = next(item for item in hit.evidence if item.evidence_id == "a2")
            setattr(e, field, value)
            if field in {"document_id", "revision"}:
                for item in [*hit.documents, *hit.fragments, *hit.evidence]:
                    setattr(item, field, value)
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", changed)
    result = run(RIG, TILT)
    assert result.status == "error" and not result.parts and not result.sources


def test_section_json() -> None:
    result = run(RIG, TILT)
    next(e for e in result.parts[0].result.evidence if e.evidence_id == "a2").claim = "其他"
    with pytest.raises(ValidationError):
        CompositeResult.model_validate_json(result.model_dump_json())


def test_scoped_shared() -> None:
    result = retrieve_composite(BOTH, DOC_CTX, MANUAL)
    assert result.status == "ok"
    assert CompositeResult.model_validate_json(result.model_dump_json()) == result
    images = [p.result.images[0] for p in result.parts]
    assert [i.resources[0].shared for i in images] == [False, True]
    assert [{a.link_id for a in i.associations} for i in images] == [{"li"}, {"li", "li2"}]
    assert [(s.id, s.revision, s.parts) for s in result.sources if s.kind == "resource"] == [
        ("img", "image-v2", [1, 2])]


@pytest.mark.parametrize("field,value", [
    ("quality", "low"), ("kind", "other"), ("availability", "missing"), ("shared", False),
])
def test_resource_conflict(monkeypatch: pytest.MonkeyPatch, field: str, value: str | bool) -> None:
    def changed(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        hit = retrieve(q, ctx, deps)
        if q.top_k == 8:
            setattr(hit.images[0].resources[0], field, value)
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", changed)
    assert retrieve_composite(BOTH, DOC_CTX, MANUAL).status == "error"


@pytest.mark.parametrize("a,b", [
    ("手册图1.4.3软件安装位置", "手册卷帘快门原理"), (RIG, "托盘测量架设图"),
])
def test_independent(a: str, b: str) -> None:
    for first, second in ((a, b), (b, a)):
        result = run(first+"；"+second)
        assert result.status == "ok" and result == run(first, second)
        assert [p.result.question for p in result.parts] == [first, second]


def test_limits() -> None:
    result = run("；".join([RIG]*4))
    assert result == run(*([RIG]*4)) and len(result.parts) == 4
    over = run("；".join([RIG]*5))
    assert over.status == "clarify" and not over.parts


@pytest.mark.parametrize("req", [
    Q(question="托盘上料架设图，并查询这台相机的价格"),
    Q(question="给我托盘上料架设图和相机工作电压"),
    Q(question="手册图1.4.3和产品技术参数"),
    Q(question="电芯上料架设图，并查询这台相机的价格"),
    pair(RIG, "查询这台相机的价格"), pair(RIG, "查询该产品具体功率"),
    CompositeRequest(queries=[Q(question=RIG), Q(intent="drawing", model="MV-ID3013PM", question=FAQ)]),
])
def test_unsupported(req: Q | CompositeRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Mock(wraps=retrieve)
    monkeypatch.setattr(dispatcher, "retrieve", spy)
    result = retrieve_composite(req, DOC_CTX, DEPS)
    assert result.status == "clarify" and result.missing_fields == ["intent"]
    spy.assert_not_called()


@pytest.mark.parametrize("text", ["相机功率的含义", "工作电压概念", "解释工作电压的原理"])
def test_concept(text: str) -> None:
    assert run(text).parts[0].result.intent == "knowledge"


def test_drawing() -> None:
    q = Q(intent="drawing", model="MV-ID3013PM")
    assert retrieve_composite(q, DOC_CTX, DEPS).parts[0].result == retrieve(q, DOC_CTX, DEPS)


@pytest.mark.parametrize("text", [
    "反查原图后查看托盘上料架设图", "反查原图后提供GPIO输出电路图", "反查原图后提供图1.4.3的安装步骤",
])
def test_mixed(text: str) -> None:
    attachments = Mock(wraps=original.port())
    directory = Mock(wraps=original.MemoryOriginals(original.SINGLE))
    deps = replace(D, attachments=attachments, originals=directory)
    result = retrieve_composite(Q(attachment_id=TOKEN, question=text), CTX, deps)
    assert result.status == "clarify" and result.missing_fields == ["intent"]
    attachments.read.assert_not_called()
    directory.read.assert_not_called()


@pytest.mark.parametrize("ref", ["x", "ref_123", TOKEN])
def test_collision(ref: str) -> None:
    ctx = replace(CTX, request_id=ref)
    upload = Q(attachment_id=ref)
    for q in [upload, CompositeRequest(queries=[Q(question=FAQ), upload]),
              Q(attachment_id=ref, question="反查后查看手册"), upload.model_copy(update={"top_k": 0})]:
        hit = retrieve_composite(q, ctx, D)
        assert hit.request_id != ref and not hit.parts
        assert ref not in hit.model_dump_json()
    deps = replace(D, attachments=original.port(record=replace(original.RECORD, attachment_id=ref)),
                   originals=original.MemoryOriginals(original.SINGLE))
    actual = retrieve_composite(upload, CTX, deps)
    assert actual.status == "ok" and actual.parts[0].result == retrieve(upload, CTX, deps)


@pytest.mark.parametrize("text", [RIG, FIGURE])
@pytest.mark.parametrize("style", ["single", "one", "two"])
def test_denied(text: str, style: str) -> None:
    denied = Mock()
    denied.read.side_effect = PermissionError("private")
    deps = replace(DEPS, manual_images=denied, case_pictures=denied)
    q = {"single": Q(question=text), "one": pair(text), "two": pair(text, LAMP)}[style]
    result = retrieve_composite(q, DOC_CTX, deps)
    assert result.status == "error" and result.error_code == "access_denied"
    assert not result.parts and not result.sources and "private" not in result.model_dump_json()


@pytest.mark.parametrize("text", [RIG, FIGURE])
def test_timeout(text: str) -> None:
    port = Mock()
    port.read.side_effect = TimeoutError()
    result = run(text, deps=replace(DEPS, manual_images=port, case_pictures=port))
    assert result.status == "partial" and result.parts[0].result.fragments


def test_memory_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    original_read = MemoryKnowledgeCatalog.read
    count = 0

    def read(self: MemoryKnowledgeCatalog, ctx: QueryContext) -> tuple[Entry, ...]:
        nonlocal count
        count += 1
        return original_read(self, ctx)

    monkeypatch.setattr(MemoryKnowledgeCatalog, "read", read)
    assert run(FAQ, LAMP).status == "ok"
    assert count < len(DEPS.knowledge.fragments)


def test_status_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    states = ["ok", "partial", "no_match", "clarify", "error"]
    expected = [
        ["ok", "partial", "partial", "partial", "partial"],
        ["partial"]*5,
        ["partial", "partial", "no_match", "clarify", "error"],
        ["partial", "partial", "clarify", "clarify", "error"],
        ["partial", "partial", "error", "error", "error"],
    ]
    results = [retrieve(Q(question=q), DOC_CTX, DEPS) for q in
               (LAMP, "JL-COX2-150X120尺寸图", "JL-MAL-184-V2尺寸图", "MC2501A尺寸图")]
    results.append(RetrievalResult.failure(DOC_CTX.request_id, "drawing", "timeout"))
    assert [r.status for r in results] == states
    for i, j in product(range(5), repeat=2):
        spy = Mock(side_effect=[results[i], results[j]])
        monkeypatch.setattr(dispatcher, "retrieve", spy)
        assert run(LAMP, LAMP).status == expected[i][j]
        assert spy.call_count == 2
