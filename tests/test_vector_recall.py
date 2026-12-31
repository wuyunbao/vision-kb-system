"""所有向量均为人工坐标，只验证算法和准入条件。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory
from rag_service.contracts import RetrievalRequest
from rag_service.embedding_client import EmbeddingError, Vector
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, normalized_cosine
from rag_service.vector_recall import DenseRecall
from test_knowledge_boundaries import Silent
from test_source_mapping import TEXT, corpus


class Fake:
    def __init__(self, vectors: dict[str, Vector]) -> None:
        self.vectors = vectors
        self.calls: list[tuple[str, ...]] = []

    def encode(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        self.calls.append(texts)
        return tuple(self.vectors[t] for t in texts)


@pytest.mark.parametrize("a,b,expected", [
    ((1, 0), (1, 0), 1), ((1, 0), (0, 1), 0.5), ((1, 0), (-1, 0), 0),
    ((3, 4), (2, 0), 0.8), ((2, 0, 0), (3, 0, 4), 0.8),
    ((1e300, 1e300), (1e-300, -1e-300), 0.5),
])
def test_math(a: Vector, b: Vector, expected: float) -> None:
    assert normalized_cosine(a, b) == pytest.approx(expected)


@pytest.mark.parametrize("bad", [(), (0, 0), (1,), (True, 2), (float("nan"), 1), (1, float("inf"))])
def test_math_invalid(bad: Vector) -> None:
    with pytest.raises(EmbeddingError):
        normalized_cosine((1, 0), bad)


@pytest.mark.parametrize("question,section,text", [
    ("相机掉线怎么排查？", "设备断连", "检查供电与网络链路。"),
    ("图像拖影怎么办？", "运动模糊", "缩短曝光或采用频闪。"),
    ("连接端口保养", "接口维护", TEXT),
])
def test_semantic_admission(question: str, section: str, text: str) -> None:
    good = fragment(FAQ, "b", "乙", section, text)
    other = fragment(FAQ, "a", "甲", "机械安装", "核对安装孔。")
    data = memory((FAQ,), (other, good))
    encoder = Fake({question: (1, 0), text: (3, 0), other.text: (-1, 0)})
    req = RetrievalRequest(question=question)
    for threshold in (None, 0.5):
        hit = lookup_knowledge(req.model_copy(update={"min_score": threshold}), BRANDS, data, CTX,
                               recall=Silent(), vector=DenseRecall(encoder), scorer=CosineReranker(encoder))
        assert [e.quote for e in hit.evidence] == ([] if threshold is None else [text])
        assert hit.status == ("no_match" if threshold is None else "ok")
    assert encoder.calls == [(question, other.text, text)] * 2


@pytest.mark.parametrize("question", ["F06 怎么计算？", "光源电压", "设备功率", "设备电流",
                                      "图像过曝", "相机掉线", "Turing F1024", "F384"])
def test_similarity_cannot_override_goal(question: str) -> None:
    encoder = Fake({question: (1, 0), TEXT: (1, 0)})
    req = RetrievalRequest(question=question, min_score=0.0)
    h = lookup_knowledge(req, BRANDS, corpus(), CTX, vector=DenseRecall(encoder), scorer=CosineReranker(encoder))
    assert h.status == "no_match" and not h.evidence
    if question in ("Turing F1024", "F384"):
        assert not encoder.calls


def test_authorized_texts_only() -> None:
    doc = replace(FAQ, applicability="specific", brand_ids=("hikvision", "basler"),
                  category_ids=("camera", "lens"))
    a = replace(fragment(doc, "a", "甲", "接口维护", TEXT), brand_ids=("hikvision",), category_ids=("camera",))
    data = memory((doc,), (a, replace(a, fragment_id="b", brand_ids=("basler",), text="其他品牌"),
                           replace(a, fragment_id="c", category_ids=("lens",), text="其他品类"),
                           replace(a, fragment_id="d", text="受限"), replace(a, fragment_id="e", text="错误"),
                           replace(a, fragment_id="f", text="过期", batch="old"),
                           replace(a, fragment_id="g", text="历史", revision="old")))
    rows = list(data.originals)
    rows[3] = replace(rows[3], scope="private")
    rows[4] = replace(rows[4], passage=replace(rows[4].passage, text="篡改"))
    data = replace(data, originals=tuple(rows))
    req = RetrievalRequest(question="接口维护", min_score=0.5, brand_filter=["hikvision"], category_ids=["camera"])
    encoder = Fake({req.question: (1, 0), TEXT: (2, 0)})
    for group in (data, replace(data, originals=())):
        hit = lookup_knowledge(req, BRANDS, group, CTX, vector=DenseRecall(encoder), scorer=CosineReranker(encoder))
        assert [e.quote for e in hit.evidence] == ([TEXT] if group.originals else [])
    assert encoder.calls == [(req.question, TEXT)]
