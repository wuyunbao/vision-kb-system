"""向量及图谱均为受控输入，不验证真实语义模型。"""

from dataclasses import replace

import pytest
from pydantic import ValidationError

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory, sample
from rag_service.candidates import Candidate, Index, SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.lightrag_adapter import GraphChannel
from rag_service.source_mapping import MemoryMapping
from rag_service.text_matching import terms
from test_source_mapping import INDEX, KEY, TEXT, corpus, partition, records

QUESTION = "连接端口保养"
PRIVATE = "D:/private/secret.csv"


class Vector:
    def __init__(self, reverse: bool = False) -> None:
        self.calls: list[tuple[Entry, ...]] = []
        self.reverse = reverse

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
        self.calls.append(allowed)
        items = tuple(Candidate(channel="vector", source=SourceKey.of(e), rank=i)
                      for i, e in enumerate(allowed, 1))
        return items[::-1] if self.reverse else items


class Reader:
    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.calls: list[Index] = []

    def query(self, question: str, index: Index) -> object:
        self.calls.append(index)
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def response(text: str) -> dict[str, object]:
    chunk = dict(chunk_id=KEY.engine_chunk_id, content=text, reference_id="temp", file_path=PRIVATE)
    return dict(status="success", data=dict(chunks=[chunk], relationships=[dict(description="伪造事实")]),
                metadata={}, message=PRIVATE)


def channel(data: MemoryKnowledgeCatalog, payload: object) -> GraphChannel:
    part = partition(data)
    return GraphChannel(Reader(payload), MemoryMapping(records(part)), part)


def lookup(data: MemoryKnowledgeCatalog, q: str = QUESTION, **kwargs: object) -> RetrievalResult:
    return lookup_knowledge(RetrievalRequest(question=q), BRANDS, data, CTX, **kwargs)


def test_zero_overlap_controlled_pair() -> None:
    # 人工给定对应关系：连接端口保养 ↔ 接口维护。
    data = corpus()
    assert not terms(QUESTION) & terms(TEXT)
    assert lookup(data).status == "no_match"
    h = lookup(data, vector=Vector())
    assert h.status == "ok" and TEXT in h.answer
    assert all(f.score is None and f.score_kind is None for f in h.fragments)
    # “相机连接”在旧词项路径被去成空集，仍可由受控语义通道提供接口资料。
    assert not terms("相机连接") and lookup(data, "相机连接", vector=Vector()).fragments


def test_independent_evidence_and_safe_graph() -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    h = lookup(data, graph=graph)
    assert h.status == "ok" and h.answer.count(TEXT) == 1
    assert len(h.fragments) == 3 and len(h.documents) == 3
    assert [e.evidence_id for e in h.evidence] == ["ev_a", "ev_d", "ev_b", "ev_c"]
    for f in h.fragments:
        assert f.match == "graph"
        sources = [e for e in h.evidence if e.evidence_id in f.evidence_ids]
        assert len(sources) == len(f.evidence_ids)
        assert all((e.document_id, e.revision) == (f.document_id, f.revision) for e in sources)
    raw = h.model_dump_json()
    assert all(v not in raw for v in (PRIVATE, "伪造事实", "temp", KEY.engine_chunk_id))
    assert RetrievalResult.model_validate_json(raw) == h


def test_channel_union_stable_and_unique() -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    h = lookup(data, "接口维护", graph=graph, vector=Vector())
    assert len(h.evidence) == len({e.evidence_id for e in h.evidence}) == 4
    assert h == lookup(replace(data, fragments=data.fragments[::-1]), "接口维护", vector=Vector(True),
                       graph=replace(graph, mapping=MemoryMapping(records(partition(data))[::-1] * 2)))


def test_bad_rank_one_and_duplicate_content() -> None:
    data = corpus()
    a, b, c = data.fragments[:3]
    data = memory(data.documents, (a, b, replace(c, text="另一段有效内容")))

    class Forged(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            good = super().candidates(question, allowed)
            fake = good[0].source.model_copy(update={"anchor": "伪造"})
            return (Candidate(channel="vector", rank=1, source=fake), *good)

    h = lookup_knowledge(RetrievalRequest(question=QUESTION, top_k=2), BRANDS, data, CTX, vector=Forged())
    assert [f.fragment_id for f in h.fragments] == ["a", "c"] and "伪造" not in h.model_dump_json()


@pytest.mark.parametrize("change", [dict(scope="hidden"), dict(active=False), dict(batch="old")])
def test_mapping_invisible_invariant(change: dict[str, object]) -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    first, second = records(partition(data))[:2]
    def run(mapping: MemoryMapping) -> RetrievalResult:
        return lookup(data, graph=replace(graph, mapping=mapping))
    baseline = run(MemoryMapping((first,)))
    assert baseline.status == "ok"
    hidden = replace(second, **change)
    assert run(MemoryMapping((hidden, first))) == baseline == run(MemoryMapping((first, hidden)))


def test_snapshot_before_callbacks() -> None:
    d = replace(FAQ, applicability="specific", brand_ids=("hikvision", "basler"),
                category_ids=("camera", "lens"))
    a = replace(fragment(d, "a", "第1段", "接口维护", TEXT),
                brand_ids=("hikvision",), category_ids=("camera",))
    data = memory((d,), (a, replace(a, fragment_id="b", brand_ids=("basler",)),
                         replace(a, fragment_id="c", category_ids=("lens",)), replace(a, fragment_id="d"),
                         replace(a, fragment_id="e")))
    data = replace(data, originals=(*data.originals[:3], replace(data.originals[3], scope="private"),
                                    replace(data.originals[4], passage=replace(data.originals[4].passage, page=2))))
    vector = Vector()
    spy = Reader(response(TEXT))
    graph = replace(channel(data, response(TEXT)), reader=spy)
    req = RetrievalRequest(question=QUESTION, brand_filter=["hikvision"], category_ids=["camera"])
    h = lookup_knowledge(req, BRANDS, data, CTX, vector=vector, graph=graph)
    assert [e.fragment.fragment_id for e in vector.calls[0]] == ["a"]
    assert not spy.calls and h.status == "partial"


def test_graph_requires_partition() -> None:
    data = corpus()
    spy = Reader(response(TEXT))
    graph = channel(data, response(TEXT))
    for part in (None, replace(partition(data), scope="private"), replace(partition(data), batch="old")):
        h = lookup(data, graph=replace(graph, reader=spy, partition=part))
        assert h.status == "error" and not spy.calls
    for key in ("workspace", "index_generation"):
        with pytest.raises(ValidationError):
            RetrievalRequest(question=QUESTION, **{key: "untrusted"})


@pytest.mark.parametrize("payload", [RuntimeError(PRIVATE), {"status": "success", "data": {}, "metadata": {}},
                                     {"status": "failure", "metadata": {}, "data": {}, "message": PRIVATE},
                                     response("合并片段 " + TEXT)])
def test_error_vs_partial(payload: object) -> None:
    data = corpus()
    graph = channel(data, payload)
    bad = lookup(data, graph=graph)
    assert bad.status == "error" and bad.error_code == "unavailable"
    fallback = lookup(data, graph=graph, vector=Vector())
    assert fallback.status == "partial" and TEXT in fallback.answer
    assert PRIVATE not in bad.model_dump_json() + fallback.model_dump_json()
    assert "合并片段" not in fallback.answer


def test_missing_mapping_and_empty_engine() -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    assert lookup(data, graph=replace(graph, mapping=MemoryMapping(()))).status == "error"
    empty = Reader(dict(status="failure", metadata={"failure_reason": "no_results"}, data={}))
    assert lookup(data, graph=replace(graph, reader=empty)).status == "no_match"
    assert empty.calls == [INDEX]


def test_model_and_score_rejected_before_recall() -> None:
    data = corpus()
    v = Vector()
    spy = Reader(response(TEXT))
    for req in (RetrievalRequest(question="F384 是卷帘快门吗？"),
                RetrievalRequest(question=QUESTION, min_score=0.0)):
        h = lookup_knowledge(req, BRANDS, data, CTX, vector=v, graph=replace(channel(data, {}), reader=spy))
        assert not v.calls and not spy.calls and not h.fragments
    assert h.error_code == "unavailable"


@pytest.mark.parametrize("question,expected", [("图像偏暗", "Q004"), ("如何降低亮度", "Q005")])
def test_direction_is_shared(question: str, expected: str) -> None:
    data = sample()
    other = next(f for f in data.fragments if f.fragment_id == ("Q005" if expected == "Q004" else "Q004"))
    h = lookup(data, question, vector=Vector(), graph=channel(data, response(other.text)))
    assert [f.fragment_id for f in h.fragments] == [expected]
    assert other.text not in h.answer


def test_target_is_shared() -> None:
    data = sample()
    h = lookup(data, "暗场光源工作电压是多少？", vector=Vector(), graph=channel(data, response(data.fragments[-1].text)))
    assert h.status == "no_match" and not h.evidence


def test_secondary_recheck_and_internal_score() -> None:
    data = corpus()
    revoked: set[str] = set()

    class Revocable(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if entry.fragment.fragment_id in revoked:
                return None
            return super().original(context, entry)

    class Scored(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            revoked.add("a")
            return tuple(Candidate(channel="vector", source=SourceKey.of(e), rank=1,
                                   metric="cosine", score=0.5) for e in allowed)

    h = lookup(Revocable(data.documents, data.fragments, data.originals), vector=Scored())
    assert h.status == "partial" and "ev_a" not in h.model_dump_json()
    assert all(f.score is None and f.score_kind is None for f in h.fragments)


def test_vector_failure_isolated() -> None:
    class Broken(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            raise RuntimeError(PRIVATE)

    h = lookup(corpus(), "接口维护", vector=Broken())
    assert h.status == "partial" and TEXT in h.answer and PRIVATE not in h.model_dump_json()
    assert lookup(corpus(), vector=Broken()).status == "error"


def test_untrusted_hints_not_evidence() -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    hint = {"status": "success", "metadata": {}, "data": {"chunks": [],
            "entities": [{"entity_name": "接口维护"}], "relationships": [{"description": PRIVATE}]}}
    h = lookup(data, graph=replace(graph, reader=Reader(hint)))
    assert h.status == "no_match" and not h.evidence and PRIVATE not in h.model_dump_json()


def test_gate_mixed_channels_and_stable_ids() -> None:
    data = corpus()
    graph = channel(data, response(TEXT))
    items = records(partition(data))
    stale = replace(items[0], source=items[0].source.model_copy(update={"revision": "old"}))
    h = lookup(data, graph=replace(graph, mapping=MemoryMapping((stale, items[1]))))
    assert [e.evidence_id for e in h.evidence] == ["ev_b"] and h.documents[0].revision == "next"
