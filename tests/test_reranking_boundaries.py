"""评分数值边界、来源身份及跨请求隔离。"""

import math
from dataclasses import replace
from itertools import product

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, memory
from rag_service.candidates import SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import Entry
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, Scored, normalized_cosine
from rag_service.vector_recall import DenseRecall, request_channels
from test_knowledge_reranking import A, B, Q
from test_vector_recall import Fake


def test_integer_orthogonal() -> None:
    for a, b, c in product(range(1, 26), repeat=3):
        assert normalized_cosine((a, b, c), (b, -a, 0)) == 0.5


@pytest.mark.parametrize("threshold", [math.nextafter(0.5, 0), 0.5, math.nextafter(0.5, 1)])
def test_adjacent_threshold(threshold: float) -> None:
    req = RetrievalRequest(question=Q, min_score=threshold)
    encoder = Fake({Q: (3, 4, 5), A.text: (4, -3, 0)})
    hit = lookup_knowledge(req, BRANDS, memory((FAQ,), (A,)), CTX, scorer=CosineReranker(encoder))
    assert hit.status == ("ok" if threshold <= 0.5 else "no_match")
    assert [f.score for f in hit.fragments] == ([0.5] if threshold <= 0.5 else [])


@pytest.mark.parametrize("wrap", [0, 1, 2])
def test_request_lifetime(wrap: int) -> None:
    encoder = Fake({Q: (1, 0), A.text: (1, 0), B.text: (-1, 0)})
    vector, scorer = DenseRecall(encoder), CosineReranker(encoder)
    for _ in range(wrap):
        vector, scorer = request_channels(vector, scorer)
    for name, expected in (("first", "a"), ("second", "b")):
        doc = replace(FAQ, scope=name, batch=name)
        data = memory((doc,), tuple(replace(f, scope=name, batch=name) for f in (A, B)))
        req = RetrievalRequest(question=Q, min_score=0.9)
        ctx = QueryContext(name, frozenset({name}), name)
        hit = lookup_knowledge(req, BRANDS, data, ctx, vector=vector, scorer=scorer)
        assert [f.fragment_id for f in hit.fragments] == [expected]
        encoder.vectors[A.text], encoder.vectors[B.text] = encoder.vectors[B.text], encoder.vectors[A.text]
    assert encoder.calls == [(Q, A.text, B.text)] * 2


@pytest.mark.parametrize("threshold", [None, 0.0])
@pytest.mark.parametrize("change", [
    {"page": 1}, {"page": True}, {"page": 1.0}, {"page": 2}, {"revision": "old"},
    {"text_hash": "0" * 64}, {"anchor": "other"}, {"fragment_id": "missing"}, {},
])
def test_source_identity(change: dict[str, object], threshold: float | None) -> None:
    class Score:
        def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
            key = SourceKey.of(entries[0]).model_copy(update=change)
            return (Scored(key, 1.0),) * (1 if change else 2)

    req = RetrievalRequest(question=Q, min_score=threshold)
    hit = lookup_knowledge(req, BRANDS, memory((FAQ,), (replace(A, page=1),)), CTX, scorer=Score())
    if type(change.get("page")) is int and change["page"] == 1:
        assert hit.status == "ok" and hit.fragments[0].score == 1.0
    elif threshold is None:
        assert hit.status == "partial" and hit.fragments[0].score is None and hit.evidence[0].page == 1
    else:
        assert hit.error_code == "unavailable" and not hit.evidence
