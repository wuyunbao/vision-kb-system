"""策略 E 的公式请求与局部输出归属。测试目录独立于甲方文件。"""

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, MANUAL, fragment, memory
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.retrieval_policy import RetrievalPolicy

OUTPUTS = (
    ("所需像素", "N = FOV×k÷d_min"), ("所需帧率", "fps_req = v÷H_single"),
    ("接口带宽", "B = W×H×fps×bit÷8×1.15"), ("焦距", "f = WD×靶面尺寸÷FOV"),
    ("像素当量", "E = FOV÷像素数"), ("运动拖影", "D = V×Texp"),
    ("普通镜头景深", "DOF≈2×N×c×(1+m)÷m²"), ("远心镜头景深", "DOF_tele≈2×N×c÷m²"),
    ("畸变校正视野余量", "FOV_need = FOV×(1+|distortion|÷100)"),
    ("测量能力比", "R = 公差T÷像素当量E"), ("频闪峰值功率", "P_peak = P_avg×周期÷脉宽"),
    ("标定法像素当量", "E_cal = 标定板实际间距÷图像测得像素间距"),
    ("3D Z精度", "Δz(d) = Δz(d0)×(d÷d0)²"), ("位置度", "位置度 = 2×√((Δx)²+(Δy)²)"),
    ("多相机拼接误差", "σ_total = √n×σ_single"), ("算力与节拍", "t = ROI像素数×算法系数÷1e6"),
)
SPEC = tuple(fragment(MANUAL, f"F{i:02}", str(i), f"F{i:02} {title}", text)
             for i, (title, text) in enumerate(OUTPUTS, 1))
EXAMPLES = (
    fragment(FAQ, "a", "101", "像素", "F01 `N = FOV×k÷d_min`。d=0.1 mm、k=3。"),
    fragment(FAQ, "b", "131", "景深", "F07 普通 `DOF≈2×N×c×(1+m)÷m²`，验算 m=0.2/F=8/c=0.003；"
             "F08 远心 `DOF_tele≈2×N×c÷m²`。"),
    fragment(FAQ, "c", "带宽", "丢帧", "按 F03 `B = W×H×fps×bit÷8×1.15`。"),
    fragment(FAQ, "d", "拖影", "运动拖影", "按 F06 缩短曝光。`D = V×Texp`。"),
)
ONLY = memory((MANUAL,), SPEC)
MIXED = memory((MANUAL, FAQ), SPEC + EXAMPLES)
FAQ_ONLY = memory((FAQ,), EXAMPLES)


def _ask(data: MemoryKnowledgeCatalog, question: str) -> RetrievalResult:
    result = lookup_knowledge(RetrievalRequest(question=question), BRANDS, data, CTX,
                              policy=RetrievalPolicy(.8))
    if result.status == "ok":
        assert result.evidence and all(f.score is None for f in result.fragments)
    else:
        assert not result.fragments and not result.evidence and not result.documents
    return result


@pytest.mark.parametrize("data", [ONLY, MIXED], ids=["spec", "mixed"])
@pytest.mark.parametrize("phrase", ["请给我 {} 的计算公式", "{} 公式怎么写？", "能给出 {} 公式吗？"])
@pytest.mark.parametrize("i", range(16))
def test_natural(data: MemoryKnowledgeCatalog, phrase: str, i: int) -> None:
    code = SPEC[i].fragment_id
    result = _ask(data, phrase.format(code))
    assert result.status == "ok" and [f.fragment_id for f in result.fragments] == [code]


@pytest.mark.parametrize("i", range(16))
def test_output(i: int) -> None:
    code = SPEC[i].fragment_id
    result = _ask(MIXED, f"{code} 怎么计算{OUTPUTS[i][0]}？")
    assert result.status == "ok" and result.fragments[0].fragment_id == code


@pytest.mark.parametrize("q", [
    "请给我 f03 的表达式吧", "麻烦讲讲Ｆ０３的计算式", "可以帮我列一下F03的计算方法吗",
    "请列出 F03 的计算表达式",
    "F03 已知帧率怎么算带宽？", "F03 已知帧率怎么计算带宽？", "F03 的计算公式是什么？",
])
def test_method(q: str) -> None:
    assert [f.fragment_id for f in _ask(MIXED, q).fragments] == ["F03"]


@pytest.mark.parametrize("q", ["F03 报警代码是什么", "F03 的库存是多少", "F03 证书是什么",
                               "F03 的质保期", "F03 的接口类型是什么", "F03 怎么计算体积",
                               "F03 天气是什么", "F03 型号 MV65021A 的公式怎么写"])
def test_other_intent(q: str) -> None:
    assert _ask(MIXED, q).status == "no_match"


@pytest.mark.parametrize("data", [ONLY, FAQ_ONLY, MIXED], ids=["spec", "faq", "mixed"])
@pytest.mark.parametrize("q", ["F07 怎么计算焦距？", "F01 怎么计算运动模糊？"])
def test_assignment(data: MemoryKnowledgeCatalog, q: str) -> None:
    assert _ask(data, q).status == "clarify"


@pytest.mark.parametrize("q,fid", [
    ("F01 所需像素怎么算", "a"), ("F07 怎么计算普通镜头景深", "b"),
    ("F08 远心景深怎么算", "b"), ("F03 计算带宽", "c"), ("F06 计算运动拖影", "d"),
])
def test_local_formula(q: str, fid: str) -> None:
    assert [f.fragment_id for f in _ask(FAQ_ONLY, q).fragments] == [fid]


@pytest.mark.parametrize("assignment", ["b=12", "b=100 MB/s", "b≈3.1", "b=0.5-0.9 s"])
def test_unrelated_value(assignment: str) -> None:
    row = fragment(FAQ, "x", "夹具", "计算", f"F01 N=FOV×k÷d_min。{assignment}")
    assert _ask(memory((FAQ,), (row,)), "F01 怎么算带宽？").status == "clarify"


def test_formal_conflict_wins() -> None:
    row = fragment(FAQ, "x", "夹具", "计算", "F01 B=W×H×fps。")
    for rows in (SPEC + (row,), (row,) + SPEC):
        assert _ask(memory((FAQ, MANUAL), rows), "F01 怎么算带宽？").status == "clarify"
