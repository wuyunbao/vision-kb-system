"""结构化业务场景；设备 ID 仅用于验证关系，不代表厂商实际配置。"""
from itertools import combinations
from typing import Any

import pytest

from mcp_server.selection_contracts import Solution, Version
from mcp_server.selection_facts import ModelMention, Outcome, Requirement
from mcp_server.selection_catalog import Catalog, Snapshot
from test_selection_catalog import CAMERAS, CAT, DATA, INDEX, LIGHTS, product, ref, variant

V = {"solution_id": "design", "revision": "V1"}
SRC = {"source": "user", "original": "受控需求"}
TYPES = ("detection", "localization", "recognition")


def task(kind: str, *areas: str) -> dict[str, Any]:
    return dict(version=V, task_id=kind, task_type=kind, subtype="受控任务", workpiece_id="w",
                region_ids=areas, outputs=(kind + "_result",), sources=(SRC,), verification="verified")


def plan(*tasks: dict[str, Any]) -> dict[str, Any]:
    return dict(version=V, workpieces=(dict(workpiece_id="w", name="工件"),),
                regions=tuple(dict(workpiece_id="w", region_id=i, description=i) for i in ("front", "back")),
                tasks=tasks)


def dependency(up: str) -> dict[str, Any]:
    return dict(upstream_task_id=up, output=up + "_result", basis=SRC)


@pytest.mark.parametrize("kinds", [g for n in (1, 2, 3) for g in combinations(TYPES, n)])
def test_combinations(kinds: tuple[str, ...]) -> None:
    data = plan(*(task(k, "front") for k in kinds))
    result = Solution.model_validate(data)
    assert tuple(t.task_type for t in result.tasks) == kinds
    assert not result.slots and not result.stations


@pytest.mark.parametrize("coordinates", [True, False])
def test_cells(coordinates: bool) -> None:
    tasks = [dict(task("detection", "front"), subtype="缺料及倾倒", outputs=("异常状态",)),
             dict(task("recognition", "front"), subtype="极性", outputs=("朝向",))]
    if coordinates:
        tasks.append(dict(task("localization", "front"), subtype="电芯定位", outputs=("抓取坐标",)))
    data = plan(*tasks)
    data["workpieces"][0]["name"] = "托盘电芯"
    result = Solution.model_validate(data)
    assert len(result.tasks) == 2 + int(coordinates)
    assert all(not t.dependencies for t in result.tasks)


def test_burr_draft() -> None:
    basis = dict(source="document", original="上方定位偏差驱动侧面相机移动",
                 evidence=dict(evidence_id="burr141", document_id="burr", revision="sample", anchor="line 141"))
    detection = dict(task("detection", "back"), subtype="毛刺", dependencies=(
        dict(upstream_task_id="localization", output="偏差", basis=basis, condition="检测相机调位"),))
    data = plan(detection, dict(task("localization", "front"), subtype="极片定位", outputs=("偏差",)))
    data["workpieces"][0]["name"] = "铝箔极片"
    data["slots"] = tuple(dict(version=V, slot_id=k, role=r, adoption="required_pending")
                          for k, r in [("upper", "上方相机"), ("side", "侧面相机")])
    data["contributions"] = tuple(dict(version=V, slot_id=k, task_id=t, verification="pending", role=t, basis=basis)
                                  for k, t in [("upper", "localization"), ("side", "detection")])
    result = Solution.model_validate(data)
    assert result.tasks[0].dependencies[0].upstream_task_id == "localization"
    assert not result.stations and all(not link.station_id for link in result.contributions)
    assert all(slot.selection is None for slot in result.slots)
    with pytest.raises(ValueError):
        Solution.model_validate(dict(data, phase="confirmed"))


@pytest.mark.parametrize("disc", [False, True])
def test_rotation(disc: bool) -> None:
    areas = ("outside", "end") if disc else ("outside",)
    data = plan(task("detection", *areas))
    data["workpieces"][0].update(name="刹车盘" if disc else "轴棒", motion="旋转")
    data["regions"] = tuple(dict(region_id=r, workpiece_id="w", description=r) for r in areas)
    roles = {"motor": "旋转机构", "line": "线扫描相机", "light": "线光源"}
    if disc:
        roles["area"] = "端面面阵相机"
    data["slots"] = tuple(dict(version=V, slot_id=k, role=r, adoption="required_pending") for k, r in roles.items())
    data["stations"] = tuple(dict(version=V, station_id=r,
                                  executions=(dict(task_id="detection", region_ids=(r,)),),
                                  slot_ids=("area",) if r == "end" else ("motor", "line", "light")) for r in areas)
    assert len(Solution.model_validate(data).stations) == len(areas)


@pytest.mark.parametrize("up", ["self", "cycle", "unknown", "output"])
def test_invalid_dependencies(up: str) -> None:
    d, l = task("detection", "front"), task("localization", "front")
    link = dependency({"self": "detection", "unknown": "other"}.get(up, "localization"))
    if up == "output":
        link["output"] = "absent"
    if up == "cycle":
        l["dependencies"] = (dependency("detection"),)
    d["dependencies"] = (link,)
    with pytest.raises(ValueError):
        Solution.model_validate(plan(d, l))


def configured() -> dict[str, Any]:
    data = plan(task("detection", "front", "back"), task("localization", "front"))
    data["phase"] = "confirmed"
    roles = {"cam1": "正面相机", "cam2": "反面相机", "lamp": "共享光源"}
    data["slots"] = tuple(dict(version=V, slot_id=k, role=r, adoption="selected",
                               selection=ref(LIGHTS[0] if k == "lamp" else CAMERAS[0])) for k, r in roles.items())
    data["stations"] = (dict(version=V, station_id="one", slot_ids=tuple(roles),
                             executions=tuple(dict(task_id=t["task_id"], region_ids=t["region_ids"])
                                              for t in data["tasks"])),)
    data["contributions"] = tuple(dict(version=V, station_id="one", slot_id=k, task_id=t, role=roles[k],
                                       region_ids=(a,), verification="verified", basis=SRC)
                                  for k, t, a in [("cam1", "detection", "front"), ("cam2", "detection", "back"),
                                                  ("cam1", "localization", "front"), ("lamp", "detection", "front"),
                                                  ("lamp", "detection", "back")])
    data["pairings"] = tuple(dict(version=V, main_slot_id=k, accessory_slot_id="lamp", basis=SRC)
                             for k in ("cam1", "cam2"))
    return data


def test_shared_and_independent() -> None:
    data = configured()
    for state in ("alternative", "optional"):
        data["slots"] += (dict(version=V, slot_id=state, role="未采用相机", adoption=state),)
    result = Solution.model_validate(data, context=CAT)
    assert result.slots[0].selection == result.slots[1].selection
    assert len({p.accessory_slot_id for p in result.pairings}) == 1
    assert Solution.model_validate_json(result.model_dump_json(), context=CAT) == result
    with pytest.raises(ValueError):
        Solution.model_validate(data)


def test_cross_station() -> None:
    data = configured()
    data["stations"] += (dict(version=V, station_id="two", slot_ids=("lamp",),
                              executions=(dict(task_id="detection", region_ids=("back",)),)),)
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)
    data["contributions"] += (dict(data["contributions"][-1], station_id="two"),)
    assert len(Solution.model_validate(data, context=CAT).stations) == 2


@pytest.mark.parametrize("group,field,bad", [
    ("regions", "workpiece_id", "missing"), ("tasks", "region_ids", ("lost",)),
    ("tasks", "workpiece_id", "other"), ("tasks", "task_type", "mixed"),
    ("tasks", "version", dict(V, revision="V2")), ("stations", "version", dict(V, solution_id="other")),
    ("slots", "version", dict(V, revision="V2")), ("contributions", "version", dict(V, revision="V2")),
    ("stations", "slot_ids", ("cam2",)), ("contributions", "station_id", None),
    ("contributions", "station_id", "absent"), ("contributions", "region_ids", ("other",)),
    ("contributions", "task_id", "absent"), ("slots", "selection", None),
    ("slots", "adoption", "required_pending"), ("slots", "adoption", "optional"),
    ("slots", "selection", ref(LIGHTS[0]).model_copy(update={"product_id": "cam"})),
    ("pairings", "accessory_slot_id", "cam1"), ("tasks", "outputs", ()),
])
def test_bad_link(group: str, field: str, bad: object) -> None:
    data = configured()
    data["workpieces"] += (dict(workpiece_id="other", name="其他"),)
    data[group][0][field] = bad
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)


@pytest.mark.parametrize("group", ["tasks", "regions", "workpieces", "stations", "slots", "contributions"])
def test_duplicates(group: str) -> None:
    data = configured()
    data[group] += (data[group][0],)
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)


def test_intersection() -> None:
    data = configured()
    data["phase"] = "draft"
    data["stations"][0]["executions"][0]["region_ids"] = ("front",)
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)
    data = configured()
    data["contributions"][2]["region_ids"] = ("back",)
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)


def test_case_facts() -> None:
    def fact(name: str, dimension: str, value: float, unit: str, condition: str, raw: str) -> Requirement:
        return Requirement(name=name, dimension=dimension, unit=unit, value=value, condition=condition,
                           basis=dict(source="document", original=raw), state="pending")

    area = fact("分类公差", "area", 0.2, "mm²", "手机中框", "±0.2 mm²")
    length = fact("F10", "length", 0.2, "mm", "折算依据待确认", "面积公差折算0.2 mm")
    with pytest.raises(ValueError):
        Requirement.model_validate(area.model_copy(update={"unit": length.unit}))
    stopped = fact("速度", "speed", 0, "mm/s", "静止拍照", "0")
    moving = fact("速度", "speed", 300, "mm/s", "拖影校核", "300 mm/s")
    stitch = fact("有效视野", "length", 100.8, "mm", "重叠口径待确认", "2×56×0.9=100.8 mm")
    draft = Solution(version=Version(**V), requirements=(area, length, stopped, moving, stitch))
    assert [r.value for r in draft.requirements] == [0.2, 0.2, 0, 300, 100.8]
    with pytest.raises(ValueError):
        Requirement.model_validate(stopped.model_copy(update={"state": "missing"}))


@pytest.mark.parametrize("dimension,unit,value", [
    ("angle", "°", 90), ("line_rate", "Hz", 10), ("frame_rate", "fps", 1),
    ("resolution", "px", (200, 300)), ("pixels", "px", 1200), ("percentage", "%", 10),
    ("time", "ms", 10), ("dimensionless", None, 3), ("text", None, "表面"), ("enum", None, "C"),
])
def test_dimensions(dimension: str, unit: str | None, value: Any) -> None:
    fact = Requirement(name="条件", dimension=dimension, unit=unit, value=value,
                       state="confirmed", condition="正面", basis=SRC)
    assert fact.value == value


def test_range_and_missing() -> None:
    args = dict(name="视野", dimension="length", unit="mm", condition="单面", basis=SRC, comparison="range")
    assert Requirement(**args, state="missing").value is None
    assert Requirement(**args, state="confirmed", value={"lower": 0, "upper": 5}).value.lower == 0
    for bad in ({"lower": 5, "upper": 0}, 5, False):
        with pytest.raises(ValueError):
            Requirement(**args, state="confirmed", value=bad)


def test_history() -> None:
    prior = ModelMention(origin="history_recommendation", model_raw="OPT-CO40",
                         basis={"source": "history", "original": "历史推荐"})
    assert prior.needs_recheck
    data = configured()
    data["slots"][0]["selection"] = prior
    with pytest.raises(ValueError):
        Solution.model_validate(data, context=CAT)
    assert ModelMention(origin="user_specified", model_raw="OPT-CO40", basis=SRC).needs_recheck


def test_status() -> None:
    assert Outcome(status="no_match", reasons=("no_candidate",)).missing_fields == ()
    assert Outcome(status="clarify", reasons=("requirement_missing",), missing_fields=("WD",))
    assert Outcome(status="partial", reasons=("not_recorded", "equipment_pending"))
    assert Outcome(status="error", reasons=("not_connected",))
    for reason in ("requirement_missing", "service_error", "not_recorded", "condition_conflict"):
        with pytest.raises(ValueError):
            Outcome(status="no_match", reasons=(reason,))


def test_two_separate_lenses() -> None:
    """仅验证设备位拓扑，未进行光学或配接可行性认定。"""
    lens = product("lens", "FA5001C", "chiopt", "normallens", 10)
    spec = variant(lens, (10,), focallength="50", interface="C")
    catalog = Catalog(Snapshot(batch="b1", products=DATA.products + (lens,),
                               variants=DATA.variants + (spec,)), INDEX)
    data = configured()
    for i, area in enumerate(("front", "back"), 1):
        slot = f"lens{i}"
        data["slots"][i - 1]["selection"] = ref(CAMERAS[3])
        data["slots"] += (dict(version=V, slot_id=slot, role="镜头", adoption="selected", selection=ref(spec)),)
        data["stations"][0]["slot_ids"] += (slot,)
        data["contributions"] += (dict(version=V, station_id="one", slot_id=slot, task_id="detection",
                                       role="镜头", region_ids=(area,), verification="verified", basis=SRC),)
        data["pairings"] += (dict(version=V, main_slot_id=f"cam{i}", accessory_slot_id=slot, basis=SRC),)
    result = Solution.model_validate(data, context=catalog)
    assert result.slots[-1].selection == result.slots[-2].selection
    assert [p.accessory_slot_id for p in result.pairings] == ["lamp", "lamp", "lens1", "lens2"]
