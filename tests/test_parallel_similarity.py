"""比例与等值边界，独立于真实模型。"""

from itertools import product

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, memory
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, normalized_cosine
from test_knowledge_reranking import A, Q
from test_vector_recall import Fake


@pytest.mark.parametrize("sign,score,threshold", [(1, 1.0, 1.0), (-1, 0.0, 1e-16)])
def test_parallel(sign: int, score: float, threshold: float) -> None:
    for a, b, k in product(range(1, 26), repeat=3):
        assert normalized_cosine((a, b), (sign*k*a, sign*k*b)) == score
    enc = Fake({Q: (1, 1), A.text: (5*sign, 5*sign)})
    h = lookup_knowledge(RetrievalRequest(question=Q, min_score=threshold), BRANDS, memory((FAQ,), (A,)),
                         CTX, scorer=CosineReranker(enc))
    assert h.status == ("ok" if sign == 1 else "no_match")
    assert [f.score for f in h.fragments] == ([1.0] if sign == 1 else [])


def test_extreme_scales() -> None:
    assert normalized_cosine((0, 1e300, 1e300), (0, 1e-300, 1e-300)) == 1
    assert normalized_cosine((0, 1e300, 1e300), (0, -1e-300, -1e-300)) == 0
    assert normalized_cosine((1, 0), (1, 1e-7)) < 1
