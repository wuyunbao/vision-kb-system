"""组合选型反例。只使用合成规格，不修改已有发布状态。"""
from dataclasses import replace
from math import nextafter
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_selection_plan import Plan, Stock, component, delivery, stock, work
from selection_rules import add_relation
from solution_models import SolutionPayload


@pytest.mark.parametrize("text", ["未验证", "光照互斥，不可共用", "两个任务视野完全不重叠", "同一个工件", ""])
def test_shared_evidence(text: str, stock: Stock) -> None:
    plan = work()
    plan.views[0].share_basis = text
    reply, payload = delivery.prepare(plan, Mock())
    assert reply["status"] == "clarify" and not payload and "selection_ref" not in reply


def double() -> Plan:
    plan = work()
    v = plan.views[0]
    v.tasks = [v.tasks[1]]
    v.share_controller = "同控制器"
    other = v.model_copy(deep=True)
    other.direction = other.tasks[0].region = "背面"
    plan.views.append(other)
    return plan


@pytest.mark.parametrize("reverse", [True, False])
def test_capacity_before_selection(stock: Stock, reverse: bool) -> None:
    stock.parts["ctrl"].specs["channels"] = 1
    stock.parts["two"] = component("two","controller","lightcontroller", external_trigger=True,
                                   channels=2, output_v=24, total_output_w=12, channel_output_w=7)
    stock.links["lamp","two"] = "two_lamp"
    if reverse:
        stock.links = dict(reversed(stock.links.items()))
    result, payload = delivery.prepare(double(), Mock())
    assert payload and "暗场兼容" not in str(payload.requirements)
    assert {x.variant_id:x.quantity for x in payload.bom} == {"cam":2,"lens":2,"lamp":2,"two":1}
    assert result["selection_ref"]
    stock.parts["two"].specs["total_output_w"] = 11
    assert not delivery.prepare(double(), Mock())[1]


def test_cross_view_exclusion(stock: Stock) -> None:
    p = double()
    p.views[1].lighting = "背光"
    stock.parts["back"] = component("back","light","backlight", channels=1, voltage_v=24, power_w=5)
    stock.parts["other"] = component("other","light","striplight", optical_path="暗场", channels=1, voltage_v=24, power_w=5)
    for key in ("back","other"):
        stock.links["cam",key] = key
        stock.links[key,"ctrl"] = "power_" + key
    stock.blocked.add(frozenset(("back","lamp")))
    _, payload = delivery.prepare(p,Mock())
    assert payload and {x.variant_id for x in payload.bom} == {"cam","lens","other","back","ctrl"}


def relation(**changes: object) -> SimpleNamespace:
    row = dict(source_variant_id="cam", target_variant_id="lens", relation_type="lens_mount", relation_id="link",
               conditions=None, exclusions=None)
    return SimpleNamespace(**(row | changes))


@pytest.mark.parametrize("bad", [dict(status="pending"), dict(target_level="interface"), dict(target_level="model"),
                                dict(match_status="candidate"), dict(target_variant_id=None), dict(exclusions=["X"]),
                                dict(source_variant_id="lens",target_variant_id="cam"), dict(conditions={"missing":1})])
def test_exact_pair_only(stock: Stock, bad: dict[str,object]) -> None:
    del stock.links["cam","lens"]
    add_relation(stock, relation(**bad))
    assert not delivery.prepare(work(),Mock())[1]


def test_scoped_rules(stock: Stock) -> None:
    stock.links = {("cam","lamp"):"light"}
    add_relation(stock,relation(conditions={"mount":"C"}))
    add_relation(stock,relation(source_variant_id="lamp",target_variant_id="ctrl",relation_type="light_controller"))
    rule = dict(rule_type="hard",subject_type="lens",object_type="camera",lhs="lens.mount",operator="=",
                rhs="camera.mount",threshold=None,scenario=None,unit=None,conditions=None,rule_id="mount")
    stock.rules = [SimpleNamespace(**rule),SimpleNamespace(**(rule | dict(subject_type="camera3d",lhs="x")))]
    assert delivery.prepare(work(),Mock())[1]
    stock.rules.append(SimpleNamespace(**(rule | dict(lhs="lens.unknown",rule_id="unresolved"))))
    reply, payload = delivery.prepare(work(),Mock())
    assert not payload and "unresolved" in reply["message"] and reply["candidate_specs"]
    stock.rules.pop()
    stock.parts["lens"] = replace(stock.parts["lens"],item=replace(stock.parts["lens"].item,lens_mount="F"))
    assert not delivery.prepare(work(),Mock())[1]


def test_sampling_and_exposure(stock: Stock) -> None:
    p = work()
    v = p.views[0]
    v.tasks[1].feature_mm = .01
    result, payload = delivery.prepare(p,Mock())
    assert not payload and "0.2 px" in result["message"]
    v.tasks[1].feature_mm = .25
    v.exposure_us = 600
    assert not delivery.prepare(p,Mock())[1]
    v.exposure_us = 500
    _, payload = delivery.prepare(p,Mock())
    assert payload and not any(x.formula_id=="F10" for x in payload.formula_results)


def test_rotary_coverage(stock: Stock) -> None:
    p = work()
    p.workpiece = "轴棒"
    v = p.views[0]
    v.tasks = [v.tasks[0]]
    v.tasks[0].uses = []
    assert delivery.prepare(p,Mock())[1]
    v.tasks[0].region = "外圆全周360°"
    assert delivery.prepare(p,Mock())[0]["status"] == "clarify"
    p.workpiece = "刹车盘"
    v.tasks[0].region = "端面"
    assert delivery.prepare(p,Mock())[1].scene_spec.stations[0].workpiece == "disc_ring"


@pytest.mark.parametrize("count,layout", [(1,1),(2,2),(9,1)])
def test_export_provenance(count: int, layout: int) -> None:
    data = dict(title="视觉检测",layout={"camera_count":layout},
                bom=[dict(model="合成",category="工业相机",quantity=count)])
    assert bool(SolutionPayload.model_validate(data).legacy_conflict()) == (count != layout)
    assert SolutionPayload.model_validate(data | dict(selection_ref="untrusted")).legacy_conflict()
    data["bom"][0]["slots"] = ["first"]
    assert SolutionPayload.model_validate(data).legacy_conflict()


@pytest.mark.parametrize("scenario,ok", [("3D", True), ("面阵", False), (None, False)])
def test_exclusion_scope(stock: Stock, scenario: str | None, ok: bool) -> None:
    stock.exclusions.append(SimpleNamespace(lhs="cam",rhs="lamp",scenario=scenario,conditions=None))
    reply, payload = delivery.prepare(work(),Mock())
    assert bool(payload) == ok and ("selection_ref" in reply) == ok


def test_missing_pair_preserves_candidate(stock: Stock) -> None:
    del stock.links["lamp", "ctrl"]
    reply, payload = delivery.prepare(work(), Mock())
    assert not payload and "控制器" in reply["message"] and "参数库未收录" in reply["message"]
    assert reply["candidate_specs"][0]["variant_id"] == "cam" and "selection_ref" not in reply


def test_disc_and_shaft_same_shape_across_views(stock: Stock, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_selection_plan import test_shaft_disc_and_single_position
    previous = delivery.prepare
    seen = []

    def capture(plan: Plan, engine: Mock) -> tuple[delivery.Reply, SolutionPayload | None]:
        res, payload = previous(plan,engine)
        if payload:
            seen.append([st.workpiece for st in payload.scene_spec.stations])
        return res,payload

    monkeypatch.setattr(delivery,"prepare",capture)
    test_shaft_disc_and_single_position(stock)
    assert seen == [["disc_ring"], ["disc_ring","disc_ring"], ["cylinder_shaft"]]


@pytest.mark.parametrize("size,accepted", [
    (.149, False), (nextafter(.15, 0), False), (.150, True), (.151, True),
])
def test_position_feature_at_sampling_limit(stock: Stock, size: float, accepted: bool) -> None:
    plan = work()
    plan.views[0].tasks[1].feature_mm = size
    reply, payload = delivery.prepare(plan, Mock())
    assert bool(payload) == accepted
    assert ("selection_ref" in reply) == accepted


@pytest.mark.parametrize("basis,accepted", [
    ("同次曝光覆盖定位孔与检测面", False),
    ("同一视野，同步触发，光照不合适", False),
    ("试拍确认同一视野，光照兼容，同步触发", True),
])
def test_independent_lighting_evidence(stock: Stock, basis: str, accepted: bool) -> None:
    plan = work()
    plan.views[0].share_basis = basis
    reply, payload = delivery.prepare(plan, Mock())
    assert reply["status"] == ("ok" if accepted else "clarify")
    assert bool(payload) == accepted and ("selection_ref" in reply) == accepted


@pytest.mark.parametrize("mode,accepted", [("3D", True), ("面阵", False), (None, False), ("待核", False)])
def test_accessory_exclusion_scope(stock: Stock, mode: str | None, accepted: bool) -> None:
    add_relation(stock, relation(relation_type="exclusive", conditions={"scenario": mode} if mode else None))
    reply, payload = delivery.prepare(work(), Mock())
    assert bool(payload) == accepted and ("selection_ref" in reply) == accepted


def test_hole_parallel_rule_only_for_backlight(stock: Stock) -> None:
    plan = work()
    stock.rules.append(SimpleNamespace(rule_type="exclusive", rule_id="optical", subject_type="光源",
                                      object_type="背光属性", scenario=None, conditions=None,
                                      lhs="spec_light.has_hole", operator="NOT BOTH", rhs="spec_light.is_parallel"))
    assert delivery.prepare(plan, Mock())[1]
    plan.views[0].lighting = "背光"
    plan.views[0].share_basis = "同次曝光覆盖正面和孔，背光兼容"
    lamp = replace(stock.parts["lamp"], category="backlight")
    stock.parts["lamp"] = lamp
    for attributes, accepted in [({}, False), ({"has_hole": True, "is_parallel": True}, False),
                                 ({"has_hole": True, "is_parallel": False}, True)]:
        lamp.specs.update(attributes)
        reply, payload = delivery.prepare(plan, Mock())
        assert bool(payload) == accepted and ("selection_ref" in reply) == accepted


@pytest.mark.parametrize("category,blocked", [
    ("相机（面阵）", True), ("工业相机 ( 线阵 )", True), ("相机镜头", False), ("相机支架", False),
])
def test_legacy_camera_qualifier(category: str, blocked: bool) -> None:
    data = dict(title="工业检测", layout={"camera_count": 1},
                bom=[dict(model="LAB-UNIT", category=category, quantity=9)])
    assert bool(SolutionPayload.model_validate(data).legacy_conflict()) == blocked


def test_inactive_pair_is_not_a_global_block() -> None:
    from unittest.mock import MagicMock
    from selection_match import load_stock

    engine = MagicMock()
    conn = engine.connect.return_value.execution_options.return_value.__enter__.return_value
    pair = SimpleNamespace(rule_type="exclusive", subject_type="variant", object_type="variant",
                           operator="excludes", lhs="unavailable", rhs="retired")
    unknown = SimpleNamespace(rule_type="hard")
    unresolved = SimpleNamespace(**(vars(pair) | {"object_type": "category"}))
    conn.execute.side_effect = [[], [], [], [pair, unknown, unresolved], []]
    loaded = load_stock(engine)
    assert loaded.rules == [unknown, unresolved] and not loaded.exclusions
