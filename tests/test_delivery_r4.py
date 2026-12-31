"""原生对话只按当前分支的用户原话解除待核对条件。"""
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
from native_review import review
from test_selection_plan import work, stock, Stock, delivery

CHANGE = "每件三秒，照明使用同轴，单价多少"
CYCLE = "确认节拍为三秒"
LIGHT = "确认采用同轴"
PROOF = "同轴试拍确认同一帧覆盖全部任务，光照兼容"


@pytest.mark.parametrize("tail", [
    [], [CYCLE], [LIGHT], ["确认生成方案"] * 3, [CYCLE, LIGHT],
    [CYCLE, LIGHT, "尚未试拍"], [CYCLE, "是否能用同轴"],
])
def test_rebuilt_plan_is_not_confirmation(tail: list[str]) -> None:
    base = work()
    next_plan = base.model_copy(deep=True)
    next_plan.takt_s = 3
    next_plan.views[0].lighting = "同轴"
    next_plan.views[0].share_basis = PROOF
    for candidate in (base, next_plan, None):
        assert review(base, candidate, [CHANGE, *tail])


def test_reconfirm_each_value() -> None:
    base = work()
    plan = base.model_copy(deep=True)
    plan.takt_s = 3
    messages = [CHANGE, CYCLE, "确认采用原暗场，暗场试拍确认同一帧覆盖两任务，光照兼容"]
    assert not review(base, plan, messages)
    assert review(base, base, messages)
    assert not review(base, plan, [CHANGE, CYCLE, "撤销同轴修改，" + messages[-1]])
    assert review(base, None, messages)
    plan.views[0].lighting = "同轴"
    assert review(base, plan, [CHANGE, CYCLE, LIGHT, PROOF])
    plan.views[0].share_basis = PROOF
    assert not review(base, plan, [CHANGE, CYCLE, LIGHT, PROOF])


@pytest.mark.parametrize("text", ["单价多少", "是否可以用背光？", "预算改为性能优先", "节拍改为三秒"])
def test_no_false_hold(text: str) -> None:
    old = work()
    new = old.model_copy(deep=True)
    if "节拍" in text:
        new.takt_s = 3
    assert not review(old, new, [text])


def test_independent_dimensions() -> None:
    old = work()
    new = old.model_copy(deep=True)
    new.views[0].wd_mm = 340
    messages = ["工作距离改为340毫米，每件三秒，同时询问单价", "确认工作距离340毫米"]
    assert "节拍" in review(old, new, messages)
    new.takt_s = 3
    assert not review(old, new, [*messages, CYCLE])


def test_basis(stock: Stock) -> None:
    response = delivery.prepare(work(), Mock())[0]
    assert "额定帧率" in response["parameter_basis"]
    assert "另行实测" in response["parameter_basis"]


def test_two_locations_one_manual() -> None:
    from dataclasses import replace
    import knowledge_samples as k
    from rag_service.composite import retrieve_composite
    from rag_service.contracts import RetrievalRequest
    from rag_service.query_adapter import to_response
    from test_retrieval_composite import DEPS, DOC_CTX

    doc = k.FAQ
    rows = tuple(k.fragment(doc, f"source{i}", f"段{i}", "接口维护", "接口维护说明" + side)
                 for i, side in enumerate(("右侧", "顶部")))
    query = RetrievalRequest(question="接口维护")
    hit = retrieve_composite(query, DOC_CTX, replace(DEPS, knowledge=k.memory((doc,), rows)))
    refs = to_response(hit, query).references
    assert {e.evidence_id for e in refs} == {"source0", "source1"}
    assert len({(e.document_id, e.revision) for e in refs}) == 1
