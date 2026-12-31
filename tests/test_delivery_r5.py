"""换光后按视角核对共用试拍，保护普通聊天与 REST 两条路径。"""
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
import chat_gateway
from chat_flow import Session, natural, patch
from chat_inputs import Extraction, Fact, ROOT, form_input
from native_review import review
from selection_plan import _sharing, assess
from test_selection_plan import work

PROOF = "样件试拍确认同一帧覆盖所有任务，光照兼容，外触发同步采集"
BASIS = ROOT + "share_basis"
LIGHT = ROOT + "lighting"


@pytest.mark.parametrize("old,new", [("暗场", "背光"), ("背光", "同轴"), ("环形", "线光")])
def test_mismatched_plan(old: str, new: str) -> None:
    plan = work()
    view = plan.views[0]
    view.lighting = new
    view.share_basis = old + PROOF
    assert "照明" in _sharing(view) and assess(plan)[1]
    view.share_basis = new + PROOF
    assert not _sharing(view)


@pytest.mark.parametrize("evidence", ["", "尚未试拍", "试拍失败", "试拍效果待确认", "暗场" + PROOF])
def test_prior_generic_proof_expires(evidence: str) -> None:
    plan = work()
    view = plan.views[0]
    view.share_basis = PROOF
    view.sharing = "confirmed"
    state = Session(draft=form_input({}, None, plan))
    patch(state, {LIGHT: "同轴", BASIS: PROOF, ROOT + "sharing": "confirmed"}, False, "确认改用同轴光")
    patch(state, {LIGHT: "同轴", ROOT + "sharing": "confirmed"}, False, evidence)
    current = state.draft.plan().views[0]
    assert current.lighting == "同轴" and current.sharing == "unknown" and not current.share_basis
    assert state.draft.unresolved == [BASIS] and _sharing(current)
    proposed = plan.model_copy(deep=True)
    proposed.views[0].lighting = "同轴"
    proposed.views[0].share_basis = "同轴" + PROOF
    assert review(plan, proposed, ["确认改用同轴光", evidence])


@pytest.mark.parametrize("same_turn", [True, False])
def test_real_words_only(monkeypatch: pytest.MonkeyPatch, same_turn: bool) -> None:
    plan = work()
    state = Session(draft=form_input({}, None, plan), pending="old")
    change = "确认改用同轴光"
    result = Extraction(intent="update", facts=[Fact(path=LIGHT, quote=change, value="同轴")])
    model = Mock(return_value=result.model_dump_json())
    monkeypatch.setattr(chat_gateway, "complete", model)
    messages = [change + "，" + PROOF] if same_turn else [change, PROOF]
    assert natural(state, messages[0], []) is None
    if not same_turn:
        assert state.draft.unresolved == [BASIS]
        model.return_value = Extraction(intent="update", facts=[]).model_dump_json()
        assert natural(state, PROOF, []) is None
    current = state.draft.plan()
    assert not state.pending and not state.draft.unresolved
    assert PROOF in current.views[0].share_basis and not _sharing(current.views[0])
    assert not review(plan, current, messages)


@pytest.mark.parametrize("index", [0, 1])
def test_affected_view_only(index: int) -> None:
    plan = work()
    plan.views.append(plan.views[0].model_copy(update={"direction": "背面"}, deep=True))
    state = Session(draft=form_input({}, None, plan))
    patch(state, {f"views.{index}.lighting": "环形"}, False)
    result = state.draft.plan()
    assert state.draft.unresolved == [f"views.{index}.share_basis"]
    assert result.views[1-index] == plan.views[1-index]
    assert result.views[index].tasks == plan.views[index].tasks
    assert result.views[index].wd_mm == plan.views[index].wd_mm
    assert review(plan, result, [plan.views[index].direction + "改用环形光"])


def test_keep_and_restore() -> None:
    plan = work()
    state = Session(draft=form_input({}, None, plan))
    patch(state, {"takt_s": 3, "budget.preference": "value"}, False)
    patch(state, {LIGHT: "暗场"}, False, "继续使用低角度暗场光")
    assert state.draft.plan().views == plan.views
    assert not review(plan, plan, ["是否可以使用背光？"])
    patch(state, {LIGHT: "环形"}, False, "改用环形光")
    patch(state, {LIGHT: "暗场"}, False, "恢复暗场，原" + PROOF)
    assert not state.draft.unresolved and not _sharing(state.draft.plan().views[0])


def test_single_task() -> None:
    plan = work()
    plan.views[0].tasks.pop(0)
    state = Session(draft=form_input({}, None, plan))
    patch(state, {LIGHT: "环形"}, False)
    assert not state.draft.unresolved and not _sharing(state.draft.plan().views[0])


def test_coverage_is_not_a_dimension_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    state = Session(draft=form_input({}, None, work()))
    patch(state, {LIGHT: "背光"}, False)
    snippet = "同视场覆盖各项任务"
    fact = Fact(path=ROOT + "fov_y_mm", quote=snippet, value=None)
    model = Mock(return_value=Extraction(intent="update", facts=[fact]).model_dump_json())
    monkeypatch.setattr(chat_gateway, "complete", model)
    with pytest.raises(ValueError):
        natural(state, "更换视野尺寸，试拍确认" + snippet, [])
    assert state.draft.unresolved == [BASIS]
    assert natural(state, "试拍确认" + snippet + "，光照兼容、同步采集", []) is None
    assert not state.draft.unresolved and state.draft.plan().views[0].fov_y_mm == 75
