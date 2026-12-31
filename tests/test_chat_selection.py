"""统一聊天的需求归属、正式门禁与会话交付边界。"""
from contextvars import ContextVar
from pathlib import Path
import sys
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
from api_v1 import VisionChatRequest
from chat_flow import Reply, Session, Tools, patch, persist, process, receipt, scoped
from chat_inputs import Draft, Extraction, Fact, ROOT, TASK, changes, checks, decode, form_input
from feasibility import RequirementInput
from test_selection_plan import stock, work, Stock
import chat_gateway
import selection_delivery


@pytest.mark.parametrize("speed,expected", [(0, 0), (.5, 500)])
def test_legacy_units(speed: float, expected: float) -> None:
    form = dict(categories=["尺寸测量"], accuracy_mm="±0.05 mm", dimensions_mm="120×60",
                price_tier="主流", motion_speed_ms=speed, max_wd_mm=210, takt_rate="40 pcs/min")
    draft = form_input(form, None, None)
    plan = draft.plan()
    v = plan.views[0]
    assert v.speed_mm_s == expected and plan.takt_s == 1.5
    assert not v.wd_mm and not v.fov_x_mm and not plan.budget and not v.mode
    assert v.tasks[0].tolerance_mm == .1 and not v.tasks[0].accuracy_mm
    assert checks(draft)[1] and draft.constraints["price_tier"] == "主流"
    assert not form_input(form | {"accuracy_mm": "0.05"}, None, None).plan().views[0].tasks[0].tolerance_mm


@pytest.mark.parametrize("key,quote,value,expected", [
    (ROOT+"speed_mm_s", "速度0.75m/s", "0.75", 750),
    (TASK+"tolerance_mm", "公差±0.04毫米", "0.04", .08),
    (TASK+"accuracy_mm", "位置精度0.03毫米", "0.03", .03),
    (TASK+"character_mm", "字符高度2毫米", "2", 2),
    (TASK+"module_mm", "码元0.5mm", "0.5", .5),
    ("takt_s", "节拍30件/分", "30", 2),
    ("views.1.mode", "旋转线扫", "旋转线扫", "rotary"),
])
def test_grounded(key: str, quote: str, value: str, expected: Any) -> None:
    assert decode(Fact(path=key, quote=quote, value=value), quote) == expected


@pytest.mark.parametrize("key,quote,value", [
    ("selection_ref", "确认", "确认"), ("views.0.model", "任意", "任意"),
    (ROOT+"wd_mm", "最大工作距离300毫米", "300"), (ROOT+"wd_mm", "工作距离300", "300"),
    (TASK+"tolerance_mm", "公差0.04毫米", "0.04"), (TASK+"accuracy_mm", "缺陷0.1mm", "0.1"),
    (ROOT+"fov_x_mm", "视场60×40毫米", "40"), (ROOT+"fov_x_mm", "尺寸60×40毫米", "60"),
    ("budget.limit", "取消曝光", None), ("budget.limit", "预算5万元", "50000"),
    ("budget.limit", "预算50", "50"), (ROOT+"speed_mm_s", "速度-3m/s", "3"),
])
def test_bad_evidence(key: str, quote: str, value: str | None) -> None:
    with pytest.raises(ValueError):
        decode(Fact(path=key, quote=quote, value=value), quote)


def test_requirement_and_conflicts() -> None:
    req = RequirementInput(task_type="detection", motion_speed_mm_s=0, min_defect_mm=.2)
    draft = form_input({}, req, None)
    assert draft.fields[TASK+"defect_mm"] == .2 and ROOT+"shots" not in draft.fields
    assert "single_camera_only" not in draft.fields
    with pytest.raises(ValueError):
        form_input({"motion_speed_ms": 1}, req, None)
    with pytest.raises(ValueError):
        form_input({"mode": "linescan"}, None, work())
    with pytest.raises(ValueError):
        form_input({"takt_rate": "20"}, None, None)


def test_inherit_change_reset() -> None:
    state = Session(draft=form_input({}, None, work()))
    patch(state, {"budget.limit": "100", "budget.unit": "元"}, False)
    patch(state, {"budget.limit": None, "budget.preference": "performance", ROOT+"wd_mm": 310}, False)
    plan = state.draft.plan()
    assert plan.budget and not plan.budget.ceiling and not plan.budget.unit
    assert plan.views[0].speed_mm_s == 0 and plan.views[0].wd_mm == 310
    patch(state, {ROOT+"wd_mm": None}, False)
    assert not state.draft.plan().views[0].wd_mm
    patch(state, {"workpiece": "新零件"}, False)
    assert state.draft == Draft(fields={"workpiece": "新零件"})


def test_prompt_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    state = Session(draft=form_input({}, None, work()), pending="old")
    raw = Extraction(intent="update", facts=[Fact(path=ROOT+"wd_mm", quote="工作距离360毫米", value="360")])
    monkeypatch.setattr(chat_gateway, "complete", Mock(return_value=raw.model_dump_json()))
    res = process(VisionChatRequest(message="工作距离280毫米"), state, None, "owner", [])
    assert res.status == "clarify" and not state.pending
    assert state.draft.plan().views[0].wd_mm == 250
    with pytest.raises(ValueError):
        changes(raw, "工作距离280毫米")


def test_identity_cleanup() -> None:
    identity = ContextVar("owner", default="original")
    tool = Mock(side_effect=RuntimeError())
    bridge = Tools(identity, tool, tool, tool)
    with pytest.raises(RuntimeError):
        bridge.run("owner", tool)
    assert identity.get() == "original" and receipt.get() is None
    with pytest.raises(RuntimeError):
        bridge.run("owner", Mock(return_value={"status": "ok"}))
    assert identity.get() == "original" and receipt.get() is None


def test_gate_selection_and_refusal(stock: Stock) -> None:
    owner = ContextVar("owner", default="")
    state = Session()

    def select(**kwargs: Any) -> dict[str, Any]:
        assert owner.get() == "verified"
        receipt.set(17)
        return selection_delivery.prepare(kwargs["plan"], Mock(), evaluate=kwargs.get("evaluate", False))[0]

    export = Mock(side_effect=AssertionError)
    bridge = Tools(owner, lambda **kw: select(evaluate=True, **kw), select, export)
    req = VisionChatRequest(plan=work(), message="开始选型")
    answer = process(req, state, bridge, "verified", [])
    assert answer.status == "pending_confirmation" and state.pending and state.pending not in str(answer)
    assert "LAB-cam" in answer.solution_summary and owner.get() == ""
    pause = process(VisionChatRequest(message="暂时不要生成"), state, bridge, "verified", [])
    assert pause.status == "paused" and state.pending
    stock.links.clear()
    failed = process(req, state, bridge, "verified", [])
    assert failed.status in ("partial", "no_match") and not state.pending
    process(VisionChatRequest(message="确认生成方案"), state, bridge, "verified", [])
    export.assert_not_called()


def test_mongo_concurrency() -> None:
    col = Mock()
    req = VisionChatRequest(message="确认生成方案", conversation_id="same", revision=2)
    col.find_one_and_update.return_value = None
    with pytest.raises(HTTPException) as err:
        persist(col, req, "a", "web", None)
    assert err.value.status_code == 409
    query = col.find_one_and_update.call_args.args[0]
    assert query["user_id"] == "a" and query["revision"] == 2
    col.update_one.assert_not_called()
    col.find_one.return_value = None
    with pytest.raises(HTTPException) as err:
        persist(col, req, "b", "web", None)
    assert err.value.status_code == 404


def test_scope_and_ownership() -> None:
    plan = work()
    draft = form_input({}, None, plan)
    assert not scoped(draft, {TASK+"defect_mm": .3}, "最小缺陷改为0.3毫米")
    assert scoped(draft, {TASK+"defect_mm": .3}, "划痕最小缺陷改为0.3毫米")
    plan.views.append(plan.views[0].model_copy(update={"direction": "背面"}))
    draft = form_input({}, None, plan)
    assert not scoped(draft, {ROOT+"wd_mm": 200}, "上料工作距离200毫米")
    assert scoped(draft, {ROOT+"wd_mm": 200}, "正面工作距离200毫米")
    assert not scoped(draft, {ROOT+"wd_mm": 200}, "背面工作距离200毫米")


def test_budget_units_cancel() -> None:
    claim = Fact(path="budget.limit", quote="预算上限3万元", value="3")
    result = Extraction(intent="update", facts=[claim])
    assert changes(result, claim.quote) == {"budget.limit": "3", "budget.unit": "万元"}
    result.facts.append(Fact(path="budget.unit", quote="万元", value="元"))
    with pytest.raises(ValueError):
        changes(result, claim.quote)


@pytest.mark.parametrize("geometry,shape", [("disc_ring_hybrid","disc_ring"), ("cylinder_shaft","cylinder_shaft"),
                                            ("deep_bin_3d","bin_parts"), ("continuous_web","film_web")])
def test_form_geometry(geometry: str, shape: str) -> None:
    draft = form_input({"geometry": geometry, "mode": "multi_station"}, None, None)
    assert draft.fields["shape"] == shape
    assert any("工位" in q for q in checks(draft)[0])


def test_no_forged_export() -> None:
    req = VisionChatRequest.model_validate({"message": "确认生成方案", "role": "ADMIN",
                                            "selection_ref": "fake", "user_email": "other"})
    assert process(req, Session(), None, "owner", []).status == "clarify"


@pytest.mark.parametrize("category,scale", [
    ("表面缺陷检测", "defect_mm"), ("定位引导", "accuracy_mm"), ("尺寸测量", "tolerance_mm"),
])
def test_resubmitted_precision(category: str, scale: str) -> None:
    form = dict(categories=[category], accuracy_mm="0.3", motion_speed_ms=0)
    state = Session(draft=form_input(form, None, None), pending="old")
    fields = state.draft.fields
    fields.update({TASK+"name": "端面检查", TASK+scale: .3, ROOT+"wd_mm": 230})
    req = VisionChatRequest(message="提交表单", structured_params=form)
    process(req, state, None, "owner", [])
    assert fields[TASK+"name"] == "端面检查" and fields[TASK+scale] == .3
    req = VisionChatRequest(message="重交", structured_params=form | {"accuracy_mm": "0.07"})
    assert process(req, state, None, "owner", []).status == "clarify"
    assert TASK+scale not in fields and not state.pending
    assert fields[ROOT+"speed_mm_s"] == 0 and fields[ROOT+"wd_mm"] == 230
    assert fields[TASK+"name"] == "端面检查"
    patch(state, {TASK+scale: .07}, False)
    process(req, state, None, "owner", [])
    assert fields[TASK+scale] == .07


def test_measurement_full_width_update() -> None:
    state = Session(draft=form_input(dict(categories=["尺寸测量"], accuracy_mm="±0.2"), None, None))
    req = VisionChatRequest(message="修正公差", structured_params={"accuracy_mm": "±0.08毫米"})
    process(req, state, None, "owner", [])
    assert state.draft.fields[TASK+"tolerance_mm"] == .16


def test_goal_change_is_task_local() -> None:
    state = Session(draft=form_input({}, None, work()))
    original = state.draft.plan()
    patch(state, {TASK+"criterion": "贯穿即拒收", TASK+"defect_mm": .18}, False)
    patch(state, {TASK+"kind": "surface", TASK+"name": "压痕"}, False, "改为压痕，区域不变")
    plan = state.draft.plan()
    new, other = plan.views[0].tasks
    assert new.region == "正面" and not new.criterion and not new.defect_mm and not new.uses
    assert other == original.views[0].tasks[1]
    assert plan.views[0].wd_mm == original.views[0].wd_mm
    patch(state, {TASK+"name": "压痕", TASK+"defect_mm": .22}, False)
    assert state.draft.plan().views[0].tasks[0].region == "正面"


def test_rename_preserves_references() -> None:
    state = Session(draft=form_input({}, None, work()))
    patch(state, {ROOT+"tasks.1.name": "基准定位"}, False, "只改名为基准定位")
    scratch, datum = state.draft.plan().views[0].tasks
    assert scratch.uses == [datum.name] == ["基准定位"]
    assert datum.accuracy_mm == .2 and datum.datum == "孔中心"


@pytest.mark.parametrize("delivered", [False, True])
@pytest.mark.parametrize("text", ["调整工作距离到350毫米，顺便报单价", "改用基恩士，重新选型"])
def test_blocked_edit_stays_blocked(text: str, delivered: bool, stock: Stock) -> None:
    state = Session(draft=form_input({}, None, work()), pending=None if delivered else "old")
    if delivered:
        state.delivered = Reply(status="generated", reply_markdown="历史", solution_id=9)
    tool = Mock()
    tools = Tools(ContextVar("identity", default=""), tool, tool, tool)
    result = process(VisionChatRequest(message=text), state, tools, "owner", [])
    assert result.status == "rejected" and not state.pending and not state.delivered
    assert state.draft.unresolved and "重述" in result.reply_markdown
    follow = VisionChatRequest(message="材质补充", structured_params={"material": "铝"})
    assert process(follow, state, tools, "owner", []).status == "clarify"
    answer = process(VisionChatRequest(message="确认生成方案"), state, tools, "owner", [])
    assert not answer.solution_id and not answer.files
    tool.assert_not_called()


@pytest.mark.parametrize("selection,pending", [({}, False), ({"pending": "internal"}, True)])
def test_history_status(monkeypatch: pytest.MonkeyPatch, selection: dict[str, str], pending: bool) -> None:
    col = Mock()
    legacy = {"status": "consult", "conversation_id": "example"}
    col.find_one.return_value = legacy | ({"selection": selection} if selection else {})
    monkeypatch.setattr(chat_gateway, "_mongo_db", lambda: (Mock(), {"vision_unified_conversations": col}))
    detail = chat_gateway.get_unified_conversation_detail("example", "owner")
    assert detail == legacy | {"pending_confirmation": pending, "can_continue": True}
    assert col.find_one.call_args.args[0]["user_id"] == "owner"


@pytest.mark.parametrize("phrase,region,scale", [
    ("部位照旧待确认", False, False),
    ("沿用原区域，但别沿用最小缺陷", True, False),
    ("区域不变，最小缺陷是否沿用？", True, False),
    ("部位不沿用，沿用原来的最小缺陷", False, True),
    ("部位保持不变，沿用原最小缺陷", True, True),
    ("沿用原区域，区域暂未确定", False, False),
    ("区域不变但最小缺陷未确认", True, False),
    ("能否沿用原区域？不要沿用原最小缺陷", False, False),
])
def test_target_inherits_by_field(phrase: str, region: bool, scale: bool) -> None:
    state = Session(draft=form_input({}, None, work()))
    patch(state, {TASK+"defect_mm": .17}, False)
    patch(state, {TASK+"name": "凹坑"}, False, "改为检测凹坑，"+phrase)
    fields = state.draft.fields
    assert fields.get(TASK+"region") == ("正面" if region else None)
    assert fields.get(TASK+"defect_mm") == (.17 if scale else None)
    assert not fields.get(TASK+"uses")


@pytest.mark.parametrize("first", [ROOT+"wd_mm", TASK+"defect_mm"])
def test_restate_every_edit(first: str) -> None:
    wd, scale = ROOT+"wd_mm", TASK+"defect_mm"
    old = {wd: 240, scale: .22}
    new = {wd: 315, scale: .09}
    state = Session(draft=Draft(fields=old), pending="previous")
    req = VisionChatRequest(message="WD从240变成315毫米，最小缺陷调整到0.09毫米，请列出单价")
    assert process(req, state, None, "owner", []).status == "rejected"
    assert not state.pending and set(state.draft.unresolved) == set(new)
    assert state.draft.fields == old
    patch(state, {first: new[first]}, False)
    remaining, = new.keys() - {first}
    for value in (None, old[remaining]):
        patch(state, {remaining: value}, False)
        assert state.draft.unresolved == [remaining]
        answer = process(VisionChatRequest(message="确认生成方案"), state, None, "owner", [])
        assert not answer.solution_id and not answer.files
    patch(state, {remaining: new[remaining]}, False)
    assert not state.draft.unresolved and state.draft.fields == new


@pytest.mark.parametrize("phrase,blocked", [
    ("工作距离保持240毫米，请问单价是多少？", False),
    ("请问设备单价是多少？", False),
    ("工作距离改一下，实际是480毫米，请报单价", True),
    ("WD 480mm，单价多少？", True),
])
def test_price_request_with_distance(phrase: str, blocked: bool) -> None:
    state = Session(draft=Draft(fields={ROOT+"wd_mm": 240}),
                    delivered=Reply(status="generated", reply_markdown="历史", solution_id=11))
    assert process(VisionChatRequest(message=phrase), state, None, "owner", []).status == "rejected"
    assert bool(state.draft.unresolved) == blocked
    assert (state.delivered is None) == blocked


@pytest.mark.parametrize("raw,width", [("±0.03", .06), ("±0.12", .24)])
def test_first_name_then_replacement(raw: str, width: float) -> None:
    form = dict(categories=["尺寸测量"], accuracy_mm=raw, motion_speed_ms=0)
    req = VisionChatRequest(message="提交", structured_params=form)
    state = Session()
    process(req, state, None, "owner", [])
    patch(state, {TASK+"name": "槽宽", TASK+"kind": "measurement"}, False, "测量槽宽")
    process(req, state, None, "owner", [])
    assert state.draft.fields[TASK+"tolerance_mm"] == width
    patch(state, {TASK+"name": "孔深"}, False, "改测孔深")
    process(req, state, None, "owner", [])
    assert TASK+"tolerance_mm" not in state.draft.fields
    assert state.draft.fields[TASK+"name"] == "孔深" and state.draft.fields[ROOT+"speed_mm_s"] == 0


@pytest.mark.parametrize("clause,key,value", [
    ("并将照明换成同轴", "lighting", "同轴"),
    ("触发方式调为内触发", "trigger", "内触发"),
    ("，布光改用环形", "lighting", "环形"),
])
@pytest.mark.parametrize("reverse", [True, False])
def test_deferred_view_edits(clause: str, key: str, value: str, reverse: bool) -> None:
    wd, other = ROOT+"wd_mm", ROOT+key
    old = {wd: 230, ROOT+"lighting": "暗场", ROOT+"trigger": "外触发"}
    state = Session(draft=Draft(fields=old), pending="previous")
    req = VisionChatRequest(message="工作距离改至320毫米"+clause+"，同时报出单价")
    assert process(req, state, None, "owner", []).status == "rejected"
    assert set(state.draft.unresolved) == {wd, other} and state.draft.fields == old
    first, last = ({wd: 320}, {other: value})
    if reverse:
        first, last = last, first
    patch(state, first, False)
    assert state.draft.unresolved == list(last) and checks(state.draft)[0]
    result = process(VisionChatRequest(message="确认生成方案"), state, None, "owner", [])
    assert not result.solution_id and not result.files and not state.pending
    patch(state, last, False)
    assert not state.draft.unresolved and state.draft.fields == old | first | last


def test_unmapped_parallel_change() -> None:
    state = Session(draft=Draft(fields={ROOT+"wd_mm": 260}), pending="previous")
    req = VisionChatRequest(message="工作距离改为280毫米，同时支架改为悬臂，报出单价")
    assert process(req, state, None, "owner", []).status == "rejected"
    patch(state, {ROOT+"wd_mm": 280}, False)
    assert state.draft.unresolved == ["*"] and not state.pending


@pytest.mark.parametrize("clause", ["公差暂未确定", "不要沿用原公差", "表单公差稍后提供"])
def test_withdrawn_scale_on_first_name(clause: str) -> None:
    form = dict(categories=["尺寸测量"], accuracy_mm="±0.16", motion_speed_ms=0)
    state = Session(draft=form_input(form, None, None))
    patch(state, {TASK+"name": "槽宽"}, False, "测量槽宽，"+clause)
    for data in [form, {"material": "铝"}]:
        req = VisionChatRequest(message="补充", structured_params=data)
        assert process(req, state, None, "owner", []).status == "clarify"
        assert TASK+"tolerance_mm" not in state.draft.fields
    req = VisionChatRequest(message="修正", structured_params={"accuracy_mm": "±0.09"})
    process(req, state, None, "owner", [])
    assert state.draft.fields[TASK+"tolerance_mm"] == .18 and state.draft.fields[ROOT+"speed_mm_s"] == 0


@pytest.mark.parametrize("data", [None, {}, {"motion_speed_ms": 0}, {"is_mirror": False}])
def test_confirm_with_explicit_form_fields(data: dict[str, Any] | None) -> None:
    saved = Reply(status="generated", solution_id=8, reply_markdown="已生成")
    state = Session(draft=Draft(fields={"material": "铝"}), delivered=saved)
    req = VisionChatRequest(message="确认生成方案", structured_params=data)
    reply = process(req, state, None, "owner", [])
    assert reply.solution_id == (None if data else saved.solution_id)
    assert bool(state.delivered) == (not data)
