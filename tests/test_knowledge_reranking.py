"""统一评分与通道内部名次相互独立。"""

from dataclasses import replace
from math import nextafter

import httpx
import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory
from rag_service.candidates import Candidate, SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.embedding_client import EmbeddingClient
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, Scored
from rag_service.vector_recall import DenseRecall
from test_knowledge_boundaries import Silent
from test_embedding_client import Stub, config
from test_knowledge_candidates import QUESTION, Vector, channel, response
from test_source_mapping import TEXT, corpus
from test_vector_recall import Fake

Q = "接口维护"
A = fragment(FAQ, "a", "甲", Q, "接口维护说明甲")
B = fragment(FAQ, "b", "乙", Q, "接口维护说明乙")
DATA = memory((FAQ,), (A, B))


@pytest.mark.parametrize("limit,expected", [
    (0.0, ["b", "a"]), (0.5, ["b", "a"]), (nextafter(0.5, 0), ["b", "a"]),
    (nextafter(0.5, 1), ["b"]), (1.0, ["b"]),
])
def test_threshold(limit: float, expected: list[str]) -> None:
    encoder = Fake({Q: (1, 0), A.text: (0, 2), B.text: (3, 0)})
    req = RetrievalRequest(question=Q, min_score=limit)
    assert lookup_knowledge(req, BRANDS, DATA, CTX).error_code == "unavailable"
    hit = lookup_knowledge(req, BRANDS, DATA, CTX, scorer=CosineReranker(encoder))
    assert [f.fragment_id for f in hit.fragments] == expected
    assert [f.score for f in hit.fragments] == [1, 0.5][:len(expected)]
    assert all(f.score_kind == "normalized_cosine" for f in hit.fragments)
    assert [e.evidence_id for e in hit.evidence] == expected
    assert (A.text in hit.answer) == ("a" in expected)
    one = lookup_knowledge(req.model_copy(update={"top_k": 1}), BRANDS, DATA, CTX, scorer=CosineReranker(encoder))
    assert [f.fragment_id for f in one.fragments] == ["b"]


def test_forged_score_and_below_threshold() -> None:
    class High(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            return tuple(c.model_copy(update={"score": 1.0, "metric": "cosine"})
                         for c in super().candidates(question, allowed))

    scorer = CosineReranker(Fake({QUESTION: (1, 0), TEXT: (-2, 0)}))
    for limit in (0.0, 0.5):
        req = RetrievalRequest(question=QUESTION, min_score=limit)
        h = lookup_knowledge(req, BRANDS, corpus(), CTX, vector=High(), scorer=scorer)
        if limit:
            assert h.status == "no_match" and not h.documents and not h.evidence and not h.fragments
            assert "未启用" not in "".join(h.warnings)
            assert TEXT not in h.answer
        else:
            assert h.status == "ok" and all(f.score == 0 for f in h.fragments)


def test_multiple_sources_and_channels() -> None:
    data = corpus()
    enc = Fake({Q: (1, 0), TEXT: (0, 4)})
    req = RetrievalRequest(question=Q, min_score=0.5)
    graph = channel(data, response(TEXT))
    h = lookup_knowledge(req, BRANDS, data, CTX, graph=graph, recall=Silent(), scorer=CosineReranker(enc))
    assert all(f.match == "graph" and f.score == 0.5 for f in h.fragments)
    assert [e.evidence_id for e in h.evidence] == ["ev_a", "ev_d", "ev_b", "ev_c"]
    hits = [lookup_knowledge(req, BRANDS, d, CTX, graph=graph, vector=DenseRecall(enc), scorer=CosineReranker(enc))
            for d in (data, replace(data, fragments=data.fragments[::-1]))]
    assert hits[0] == hits[1] and hits[0].answer.count(TEXT) == 1
    assert hits[0].evidence == h.evidence and len(h.documents) == 3
    assert enc.calls == [(Q, TEXT)] * 3


def test_brand_priority() -> None:
    d = replace(FAQ, document_id="brand", applicability="specific", brand_ids=("hikvision",))
    data = memory((FAQ, d), (A, replace(B, document_id="brand")))
    req = RetrievalRequest(question=Q, brand_filter=["hikvision"])
    enc = Fake({Q: (1, 0), A.text: (2, 0), B.text: (0, 1)})
    h = lookup_knowledge(req, BRANDS, data, CTX, scorer=CosineReranker(enc))
    assert [(f.fragment_id, f.score) for f in h.fragments] == [("b", 0.5), ("a", 1)]


@pytest.mark.parametrize("during", [True, False])
def test_revocation(during: bool) -> None:
    revoked: set[str] = set()

    class Dynamic(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if entry.fragment.fragment_id in revoked:
                return None
            return super().original(context, entry)

    class Revoke(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            if not during:
                revoked.add("a")
            return super().candidates(question, allowed)

    class Score:
        def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
            seen.extend(e.fragment.text for e in entries)
            revoked.add("a")
            return tuple(Scored(SourceKey.of(e), 1.0) for e in entries)

    seen: list[str] = []
    d = replace(FAQ, document_id="separate")
    data = memory((FAQ, d), (replace(A, document_id="separate"), B))
    dynamic = Dynamic(data.documents, data.fragments, data.originals)
    h = lookup_knowledge(RetrievalRequest(question=Q, min_score=0.0), BRANDS, dynamic, CTX,
                         vector=Revoke(), scorer=Score())
    assert seen == ([A.text, B.text] if during else [B.text])
    assert h.status == "partial" and A.text not in h.model_dump_json()
    assert [e.quote for e in h.evidence] == [B.text] and [d.document_id for d in h.documents] == ["faq"]


@pytest.mark.parametrize("threshold", [None, 0.0])
@pytest.mark.parametrize("failure", ["partial", "timeout", "invalid"])
def test_scoring_failure(threshold: float | None, failure: str) -> None:
    class Broken:
        def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
            if failure == "timeout":
                raise TimeoutError("secret")
            value = float("nan") if failure == "invalid" else 0.5
            return (Scored(SourceKey.of(entries[0]), value),)

    h = lookup_knowledge(RetrievalRequest(question=Q, min_score=threshold), BRANDS, DATA, CTX, scorer=Broken())
    assert "secret" not in h.model_dump_json()
    if threshold is None:
        assert h.status == "partial" and len(h.fragments) == 2 and all(f.score is None for f in h.fragments)
    elif failure == "partial":
        assert h.status == "partial" and [e.quote for e in h.evidence] == [A.text]
    else:
        assert h.error_code == "unavailable" and not h.fragments


def test_channel_failures() -> None:
    enc = Fake({Q: (1, 0), A.text: (1, 0), B.text: (0, 1)})
    req = RetrievalRequest(question=Q, min_score=0.5)
    for options in (dict(vector=DenseRecall(Fake({}))),
                    dict(graph=channel(DATA, TimeoutError("secret")), vector=DenseRecall(enc))):
        h = lookup_knowledge(req, BRANDS, DATA, CTX, scorer=CosineReranker(enc), **options)
        assert h.status == "partial" and h.evidence and "secret" not in h.model_dump_json()


@pytest.mark.parametrize("fault", ["", "timeout", "http", "dim", "models", "vec:[1]"])
def test_http_to_evidence(fault: str) -> None:
    stub = Stub(fault)
    client = EmbeddingClient(config(), httpx.MockTransport(stub))
    data = memory((FAQ,), (replace(A, text="-1"), replace(B, text="2")))
    req = RetrievalRequest(question="1", min_score=0.9)
    h = lookup_knowledge(req, BRANDS, data, CTX, recall=Silent(), vector=DenseRecall(client),
                         scorer=CosineReranker(client))
    if fault:
        assert h.error_code == "unavailable" and not h.evidence
        assert "private" not in h.model_dump_json() and "http" not in h.model_dump_json()
        return
    assert stub.calls == ["/health", "/v1/models", "/v1/embeddings", "/v1/embeddings"]
    assert h.status == "ok" and [e.quote for e in h.evidence] == ["2"]
    assert h.fragments[0].score == pytest.approx((1 + 3 / 10 ** 0.5) / 2)


def test_unthresholded_reranking_and_failure() -> None:
    req = RetrievalRequest(question=Q)
    enc = Fake({Q: (1, 0), A.text: (-1, 0), B.text: (1, 0)})
    assert lookup_knowledge(req, BRANDS, DATA, CTX).fragments[0].fragment_id == "a"
    hit = lookup_knowledge(req, BRANDS, DATA, CTX, scorer=CosineReranker(enc))
    assert [f.fragment_id for f in hit.fragments] == ["b", "a"]
    failed = EmbeddingClient(config(), httpx.MockTransport(Stub("timeout")))
    partial = lookup_knowledge(req, BRANDS, DATA, CTX, vector=DenseRecall(failed), scorer=CosineReranker(failed))
    assert partial.status == "partial" and all(f.score is None for f in partial.fragments)
    assert [e.quote for e in partial.evidence] == [A.text, B.text]
