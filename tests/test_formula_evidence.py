"""受控片段仅验证计算依据归属，不执行公式。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_retrieval import lookup_knowledge
from test_knowledge_boundaries import Silent
from test_knowledge_candidates import Reader, Vector, channel, response
from test_source_mapping import MemoryMapping, partition, records


@pytest.mark.parametrize("mode", ["text", "vector", "graph"])
@pytest.mark.parametrize("limit", [1, 8])
@pytest.mark.parametrize("code,section,body,accepted", [
    ("F16", "设备参数", "记录 `distance=350mm`，按 F16 核算节拍。", False),
    ("F16", "设备参数", "按 F16 核算，`mr=1200-3000`，`collecttime=0.5-0.9 s`。", False),
    ("F06", "F06 运动拖影", "V=300 mm/s，D=0.0300 mm。", False),
    ("F06", "成像", "按 F06 缩短曝光或改频闪。", False),
    ("F03", "丢帧", "按 F03 `B = W×H×fps×bit÷8×1.15`。仍丢帧则查 F16 算力。", True),
    ("F16", "丢帧", "按 F03 `B = W×H×fps×bit÷8×1.15`。仍丢帧则查 F16 算力。", False),
    ("Ｆ０６", "运动拖影", "按 F06 缩短曝光。`D ＝ V×Texp`，必要时采用频闪（F11）。", True),
    ("F11", "运动拖影", "按 F06 缩短曝光。`D = V×Texp`，必要时采用频闪（F11）。", False),
    ("F07", "F07 景深", "`DOF ≈ 2 × N × c × (1 + m) ÷ m²`", True),
    ("F08", "F08 远心镜头景深", "`DOF_tele ≈ 2 × N × c ÷ m²`", True),
    ("F06", "F06 运动拖影", "另见 F03 `B = W×H×fps×bit÷8×1.15`", False),
    ("F16", "交叉引用", "按 F16 核算。\n\n另一个问题：B = W×H。", False),
    ("F06", "计算示例", "按 F03 B=W×H×fps×bit÷8×1.15；按 F06 D=V×Texp。", True),
])
def test_local_expression(mode: str, limit: int, code: str, section: str, body: str, accepted: bool) -> None:
    data = memory((FAQ,), (fragment(FAQ, "single", "原文位置", section, body),))
    request = RetrievalRequest(question=code + " 怎么计算？", top_k=limit)
    if mode == "text":
        hit = lookup_knowledge(request, BRANDS, data, CTX)
    elif mode == "vector":
        hit = lookup_knowledge(request, BRANDS, data, CTX, recall=Silent(), vector=Vector())
    else:
        graph = channel(data, response(body))
        hit = lookup_knowledge(request, BRANDS, data, CTX, recall=Silent(), graph=graph)
    assert hit.status == ("ok" if accepted else "no_match")
    assert [(e.anchor, e.quote) for e in hit.evidence] == ([("原文位置", body)] if accepted else [])
    assert [f.fragment_id for f in hit.fragments] == (["single"] if accepted else [])


@pytest.mark.parametrize("limit", [1, 8])
@pytest.mark.parametrize("reverse", [True, False])
def test_mixed_sources(limit: int, reverse: bool) -> None:
    bad = fragment(FAQ, "a", "参数", "设备资料", "F16 核算。mr=1200-3000。")
    good = fragment(FAQ, "b", "公式", "F16 算力与节拍", "模拟节拍：`t = 区域像素数 × 单像素耗时(ns/px) ÷ 1e6`")
    rows = (good, bad) if reverse else (bad, good)
    data = memory((FAQ,), rows)
    chunks = [dict(chunk_id=f.fragment_id, content=f.text, reference_id="temp") for f in rows]
    reader = Reader(dict(status="success", data=dict(chunks=chunks), metadata={}))
    mapping = MemoryMapping(tuple(
        replace(r, key=r.key.model_copy(update={"engine_chunk_id": r.source.fragment_id}))
        for r in records(partition(data))
    ))
    graph = replace(channel(data, {}), mapping=mapping, reader=reader)
    request = RetrievalRequest(question="F16 怎么计算？", top_k=limit)
    for hit in (
        lookup_knowledge(request, BRANDS, data, CTX),
        lookup_knowledge(request, BRANDS, data, CTX, recall=Silent(), vector=Vector()),
        lookup_knowledge(request, BRANDS, data, CTX, recall=Silent(), graph=graph),
    ):
        assert hit.status == "ok" and bad.text not in hit.answer
        assert [(e.evidence_id, e.quote) for e in hit.evidence] == [("b", good.text)]
