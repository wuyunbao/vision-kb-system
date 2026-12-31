"""公式标题和算式摘自补充规范。灯、次数和代码示例均为人工测试夹具。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, MANUAL, fragment, memory, sample
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker
from rag_service.retrieval_policy import RetrievalPolicy
from rag_service.vector_recall import DenseRecall
from test_vector_recall import Fake

FORMULAS = {
    "F02": ("所需帧率", "fps_req = v ÷ H_single"),
    "F03": ("接口带宽需求", "B = W × H × fps × bit ÷ 8 × 1.15"),
    "F04": ("焦距", "f = WD × 靶面尺寸 ÷ FOV"),
    "F14": ("位置度", "位置度 = 2 × √((Δx)² + (Δy)²)"),
    "F06": ("运动拖影", "D = V × Texp"),
    "F07": ("景深 DOF（普通镜头）", "DOF ≈ 2 × N × c × (1 + m) ÷ m²"),
    "F08": ("远心镜头景深", "DOF_tele ≈ 2 × N × c ÷ m²"),
}
CODES = tuple(FORMULAS)[:4]
FLASH = "工业相机掉线后网口指示灯具体闪几下？"
SECOND = "相机连上后隔一会儿就掉线，网口闪几下？"
RETRY = "故障后默认重试次数是多少？"


def _catalog(mixed: bool = False) -> MemoryKnowledgeCatalog:
    rows = tuple(fragment(MANUAL, k, k, k + " " + title, expression)
                 for k, (title, expression) in FORMULAS.items())
    if mixed:
        return memory((MANUAL, FAQ), rows + tuple(f for f in sample().fragments if f.document_id == "faq"))
    return memory((MANUAL,), rows)


def _ask(data: MemoryKnowledgeCatalog, q: str, floor: float | None = None) -> RetrievalResult:
    enc = Fake({**{f.text: (4, 3) for f in data.fragments}, q: (1, 0)})
    result = lookup_knowledge(RetrievalRequest(question=q, min_score=floor), BRANDS, data, CTX,
                              policy=RetrievalPolicy(.8), vector=DenseRecall(enc), scorer=CosineReranker(enc))
    legal = {o.passage.text for o in data.originals if o.visible(CTX)}
    assert all(set(batch) <= legal | {q} for batch in enc.calls)
    if result.status in ("clarify", "no_match"):
        assert not result.evidence and not result.fragments and not result.documents
    return result


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("target", CODES)
def test_cross(mixed: bool, code: str, target: str) -> None:
    name = FORMULAS[target][0].removesuffix("需求")
    result = _ask(_catalog(mixed), f"{code} 怎么计算{name}？")
    if code == target:
        assert result.status == "ok" and [r.fragment_id for r in result.fragments] == [code]
        assert result.fragments[0].score is None
    else:
        assert result.status == "clarify" and result.missing_fields == ["formula_target"]


@pytest.mark.parametrize("q,expected", [
    ("Ｆ０３ 已知帧率怎么计算接口带宽？", "F03"), ("F02 怎么求帧频？", "F02"),
    ("F04 如何反算焦长？", "F04"), ("F06 运动模糊怎么算？", "F06"),
    ("请问 F08 的计算式是什么？", "F08"),
    ("F08 如何算远心景深？", "F08"), ("F07 远心镜头景深怎么算？", "clarify"),
    ("F08 普通镜头景深怎么算？", "clarify"), ("Ｆ０３", "F03"),
    ("F03 的报警代码是多少？", "no_match"), ("Ｆ０３ 的报警代码是什么？", "no_match"),
    ("F06 的库存是多少？", "no_match"), ("F02 怎么安装接口？", "no_match"),
    ("F04 质保几年？", "no_match"), ("F14 有什么证书？", "no_match"),
])
def test_formula_intent(q: str, expected: str) -> None:
    result = _ask(_catalog(True), q)
    if expected in FORMULAS:
        assert [f.fragment_id for f in result.fragments] == [expected]
    else:
        assert result.status == expected


@pytest.mark.parametrize("floor", [None, 0., .7, 1.])
def test_threshold(floor: float | None) -> None:
    data = sample()
    for q in (FLASH, SECOND, "掉线后网口指示灯具体闪烁次数？", "相机掉线后默认重试次数？",
              "相机掉线后重试间隔是多少？"):
        assert _ask(data, q, floor).status == "no_match"
    normal = _ask(data, data.fragments[0].section, floor)
    assert normal.status == ("no_match" if floor == 1 else "ok")
    assert _ask(_catalog(True), "F03 怎么计算焦距？", floor).status == "clarify"


@pytest.mark.parametrize("question,text,ok", [
    (FLASH, "掉线后网口指示灯闪烁三次。", True),
    (SECOND, "网口连续闪 3 下。", True),
    (RETRY, "默认重试次数为 3。", True),
    ("报警代码是多少？", "报警代码为 E27。", True),
    ("报警代码是多少？", "报警代码见手册第 3 页。", False),
    (FLASH, "网口指示灯闪烁次数待定。", False),
    (FLASH, "网口指示灯闪烁，检查 12 V 供电。", False),
    (FLASH, "网口检查供电，电源指示灯闪烁 3 次。", False),
    (FLASH, "网口重试三次。", False),
    (FLASH, "检查供电或线缆。", False),
    (RETRY, "重试次数未说明，蜂鸣三次。", False),
])
def test_exact_detail(question: str, text: str, ok: bool) -> None:
    row = fragment(FAQ, "fixture", "测试夹具", question, text)
    data = memory((FAQ,), (row,))
    result = _ask(data, question)
    assert result.status == ("ok" if ok else "no_match")
    if ok:
        assert [r.quote for r in result.evidence] == [text]
        assert _ask(replace(data, originals=()), question).status == "no_match"
        private = replace(data.originals[0], scope="private")
        assert _ask(replace(data, originals=(private,)), question).status == "no_match"


def test_semantic_detail() -> None:
    rows = tuple(fragment(FAQ, str(i), str(i), "相机掉线", text) for i, text in enumerate(
        ("网口指示灯闪烁 2 次。", "其他指示灯闪烁 2 次。")))
    hit = _ask(memory((FAQ,), rows), FLASH)
    assert [(f.fragment_id, f.score) for f in hit.fragments] == [("0", .9)]
