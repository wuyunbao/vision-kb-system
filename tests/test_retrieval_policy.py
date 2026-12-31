"""策略注入与原有检索行为独立。无外部模型或真实文件依赖。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory, sample
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import KnowledgeFragment
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker
from rag_service.retrieval_policy import RetrievalPolicy
from rag_service.vector_recall import DenseRecall
from test_knowledge_boundaries import F03, F06, F16
from test_vector_recall import Fake

POLICY = RetrievalPolicy(0.8)


@pytest.mark.parametrize("row", [F03, F06, F16])
def test_formula_precision(row: KnowledgeFragment) -> None:
    data = memory((FAQ,), (F03, F06, F16))
    req = RetrievalRequest(question=row.section.split()[1] + " 怎么计算？")
    enc = Fake({req.question: (1, 0), row.text: (0, 1)})
    opts = dict(vector=DenseRecall(enc), scorer=CosineReranker(enc), policy=POLICY)
    h = lookup_knowledge(req, BRANDS, data, CTX, **opts)
    assert [e.quote for e in h.evidence] == [row.text] and not enc.calls
    assert h.fragments[0].score is None
    for threshold, status in [(0, "ok"), (0.5, "ok"), (0.8, "no_match")]:
        h = lookup_knowledge(req.model_copy(update={"min_score": threshold}), BRANDS, data, CTX, **opts)
        assert h.status == status
    assert lookup_knowledge(req.model_copy(update={"min_score": 0.}), BRANDS, data, CTX,
                            policy=POLICY).error_code == "unavailable"


def test_exact_title_protected_with_strict_threshold() -> None:
    exact = fragment(FAQ, "answer", "甲", "图像采集接口维护？", "先检查采集卡接头。")
    other = fragment(FAQ, "other", "乙", "采集接口设置", "调整采集接口参数。")
    req = RetrievalRequest(question="图像采集接口维护?")
    enc = Fake({req.question: (1, 0), exact.text: (-1, 0), other.text: (1, 0)})
    data = memory((FAQ,), (other, exact))
    opts = dict(vector=DenseRecall(enc), scorer=CosineReranker(enc), policy=POLICY)
    assert lookup_knowledge(req, BRANDS, data, CTX, **opts).fragments[0].fragment_id == "answer"
    assert not enc.calls
    strict = req.model_copy(update={"min_score": 1.0})
    assert lookup_knowledge(strict, BRANDS, data, CTX, **opts).status == "no_match"


@pytest.mark.parametrize("q,good,bad", [
    ("产线设备断连怎么排查？", "相机掉线", "搜索不到设备"),
    ("采图总缺帧", "采集丢帧", "相机掉线"),
    ("零件拍出长尾", "高速拖影", "曝光上限"),
    ("怎样选择合适的焦距档位", "焦距估算", "三维安装"),
])
def test_topic_evidence(q: str, good: str, bad: str) -> None:
    a = fragment(FAQ, "a", "甲", good, "人工说明甲")
    b = fragment(FAQ, "b", "乙", bad, "人工说明乙")
    data = memory((FAQ,), (a, b))
    enc = Fake({q: (1, 0), a.text: (4, 3), b.text: (1, 0)})
    opts = dict(vector=DenseRecall(enc), scorer=CosineReranker(enc), policy=POLICY)
    req = RetrievalRequest(question=q)
    h = lookup_knowledge(req, BRANDS, data, CTX, **opts)
    assert [e.quote for e in h.evidence] == [a.text]
    restricted = replace(data, originals=(replace(data.originals[0], scope="private"), data.originals[1]))
    assert lookup_knowledge(req, BRANDS, restricted, CTX, **opts).status == "no_match"
    assert a.text not in enc.calls[-1]


@pytest.mark.parametrize("q", ["F06 怎么计算？", "F384 参数", "镜头装不上相机", "相机掉线日志路径", "光源尺寸图"])
def test_business_rejection(q: str) -> None:
    data = sample()
    enc = Fake({q: (1, 0), **{f.text: (1, 0) for f in data.fragments}})
    hit = lookup_knowledge(RetrievalRequest(question=q), BRANDS, data, CTX,
                           vector=DenseRecall(enc), scorer=CosineReranker(enc), policy=POLICY)
    assert hit.status == "no_match" and not hit.evidence


def test_model_failure_does_not_promote_weak_match() -> None:
    data = memory((FAQ,), (fragment(FAQ, "a", "甲", "端口保养", "连接部件维护"),))
    h = lookup_knowledge(RetrievalRequest(question="接口维护方法"), BRANDS, data, CTX,
                         vector=DenseRecall(Fake({})), scorer=CosineReranker(Fake({})), policy=POLICY)
    assert h.error_code == "unavailable" and not h.evidence
