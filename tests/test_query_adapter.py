"""旧接口转换使用受控原文和真实编排结果。"""
from dataclasses import replace

import pytest
from pydantic import ValidationError

import knowledge_samples as k
from rag_service.composite import retrieve_composite
from rag_service.composite_merge import CompositeResult, index
from rag_service.contracts import RetrievalRequest
from rag_service.query_adapter import QueryRequest, QueryResponse, StrictQuery, to_response, to_retrieval
from test_retrieval_composite import DEPS, DOC_CTX, FAQ, FIGURE, LAMP, PAIR, RIG, SHUTTER, UNKNOWN, run


@pytest.mark.parametrize("mode", ["local", "global", "hybrid", "naive", "mix"])
@pytest.mark.parametrize("limit", [1, 50])
def test_convert(mode: str, limit: int) -> None:
    req = QueryRequest.model_validate(dict(query="  查询  ", top_k=limit, mode=mode, brand_filter=["OPT"]))
    assert req.min_score == 0.2
    assert to_retrieval(req) == RetrievalRequest(question="查询", top_k=limit, mode=req.mode, brand_filter=["OPT"])


@pytest.mark.parametrize("score", [0, 0.2, 0.74, 1])
def test_explicit(score: float) -> None:
    assert to_retrieval(QueryRequest(query=FAQ, min_score=score)).min_score == score


@pytest.mark.parametrize("field,value", [
    ("min_score", -0.1), ("min_score", 1.1), ("min_score", None), ("min_score", True),
    ("mode", "auto"), ("top_k", 0), ("top_k", 51), ("top_k", True), ("top_k", "3"),
    ("brand_filter", [" "]), ("query", " "), ("user", "test"), ("batch", "test"),
    ("scopes", ["demo"]), ("attachment_id", "img"), ("unified_query", False),
])
def test_strict(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        to_retrieval(StrictQuery.model_validate({"query": FAQ, **{field: value}}))


def checked(hit: CompositeResult) -> QueryResponse:
    before = hit.model_dump_json()
    out = to_response(hit, RetrievalRequest(question=FAQ))
    assert before == hit.model_dump_json()
    assert out.retrieval_status == hit.status and out.missing_fields == hit.missing_fields
    assert QueryResponse.model_validate_json(out.model_dump_json()) == out
    for n, ref in enumerate(out.references, 1):
        assert n == ref.number and f"[{n}]" in out.response
        assert any((e.evidence_id, e.document_id, e.revision, e.anchor, e.page) ==
                   (ref.evidence_id, ref.document_id, ref.revision, ref.anchor, ref.page)
                   for p in hit.parts for e in p.result.evidence)
    return out


@pytest.mark.parametrize("question", [
    FAQ, SHUTTER, FIGURE, RIG, LAMP, PAIR, UNKNOWN, "MC2501A尺寸图", "JL-COX2-150X120尺寸图",
    "生成方案", LAMP+"；"+SHUTTER, FAQ+"；"+UNKNOWN, FAQ+"；MC2501A尺寸图",
])
def test_conclusion(question: str) -> None:
    h = run(question)
    out = checked(h)
    assert out.status == ("ok" if h.status == "partial" else h.status)
    assert bool(out.references) == (out.status == "ok")
    for p in h.parts:
        r = p.result
        if not r.fragments:
            assert r.answer in out.response
        for f in r.fragments:
            assert f.excerpt in out.response
    if h.status == "partial":
        assert out.message and out.message in out.response


def test_local_numbers() -> None:
    out = checked(run(RIG+"，"+FAQ+"？"))
    assert [e.evidence_id for e in out.references] == ["a2", "a1", "Q002"]
    assert out.response.index("[1]") < out.response.index("[2]") < out.response.index("[3]")
    assert "通用知识" in out.response and "托盘上料" in out.response


def test_shared_claims() -> None:
    out = checked(run(RIG, "如何检测倾倒"))
    assert [e.evidence_id for e in out.references] == ["a2", "a1"]
    assert out.response.count("[1]") == 2


@pytest.mark.parametrize("count", [10, 11, 16])
@pytest.mark.parametrize("same", [True, False])
def test_budget(count: int, same: bool) -> None:
    docs = tuple(replace(k.FAQ, document_id=f"doc{i}") for i in range(count))
    raw = "接口维护说明 A[1]、[2]、[10] "
    rows = tuple(k.fragment(d, f"e{i}", "段1", "接口维护", raw + ("相同" if same else f"记录{i}。"))
                 for i, d in enumerate(docs))
    q = RetrievalRequest(question="接口维护", top_k=50)
    hit = retrieve_composite(q, DOC_CTX, replace(DEPS, knowledge=k.memory(docs, rows)))
    assert len(hit.parts[0].result.evidence) == count
    out = checked(hit)
    assert len({e.document_id for e in out.references}) == 10
    assert raw in out.response and "[11]" not in out.response
    assert ("十条" in out.response) == (count > 10)
    if not same:
        for row in rows:
            assert (row.text in out.response) == any(e.evidence_id == row.fragment_id for e in out.references)


def test_versions() -> None:
    parts = [run(FAQ).parts[0], run(SHUTTER).parts[0]]
    a, b = (p.result for p in parts)
    b.documents[0] = a.documents[0].model_copy(update={"revision": "V2"})
    for obj in (b.evidence[0], b.fragments[0]):
        obj.document_id, obj.revision = a.documents[0].document_id, "V2"
    out = checked(CompositeResult(request_id=DOC_CTX.request_id, status="ok", parts=parts, sources=index(parts)))
    assert [e.revision for e in out.references] == ["sample", "V2"]


def test_reserve_later_part() -> None:
    parts = [run(LAMP).parts[0], run(FAQ).parts[0]]
    drawing = parts[0].result
    for n in range(10):
        extra = drawing.evidence[0].model_copy(update={"evidence_id": f"link{n}", "anchor": f"图{n}"})
        drawing.evidence.append(extra)
        drawing.images[0].evidence_ids.append(extra.evidence_id)
    hit = CompositeResult(request_id=DOC_CTX.request_id, status="ok", parts=parts, sources=index(parts))
    out = checked(CompositeResult.model_validate_json(hit.model_dump_json()))
    assert [e.evidence_id for e in out.references] == ["arealight_2", "Q002"]
    assert "未展开尺寸图结论" in out.response and drawing.answer not in out.response
    assert "十条" in out.message


@pytest.mark.parametrize("bad", ["quote", "answer"])
def test_unverifiable(bad: str) -> None:
    hit = run(FAQ)
    r = hit.parts[0].result
    if bad == "quote":
        r.evidence[0].quote = "其他内容"
    else:
        r.answer += " [10]"
    with pytest.raises(ValueError):
        to_response(hit, None)
