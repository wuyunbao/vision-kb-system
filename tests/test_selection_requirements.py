"""案例结构来自项目资料，补答均为受控条件，不代表厂商参数。"""
from itertools import combinations
from typing import Any

import pytest

from mcp_server.selection_conflicts import conflicts, facts_of
from mcp_server.selection_contracts import Dependency, Execution, Region, Solution, Station, Task, Version, Workpiece
from mcp_server.selection_facts import Basis, Interval, Requirement
from mcp_server.selection_questions import Decision, RULES, Target
from mcp_server.selection_requirements import check_requirements

V = Version(solution_id="demo", revision="V1")
SRC = Basis(source="user", original="受控补答")


def fact(key: str, value: Any = "已说明", unit: str | None = None, **kwargs: Any) -> Requirement:
    dim = {None: "text", "mm": "length", "μm": "length", "mm²": "area", "s": "time",
           "mm/s": "speed", "m/s": "speed", "°": "angle", "rad": "angle", "%": "percentage"}
    raw = dict(name=key, field_id=key, value=value, unit=unit, dimension=dim[unit], condition="拍照",
               state="confirmed", basis=Basis(source="user", original=f"{key} {value}{unit or ''}"))
    return Requirement(**(raw | kwargs))


def sample(*branches: str, areas: tuple[str, ...] = ("正面",), name: str = "工件",
           stage: str = "hardware", common: tuple[Requirement, ...] = (),
           inputs: dict[str, tuple[Requirement, ...]] | None = None, outputs: bool = True,
           features: tuple[str, ...] = ()) -> tuple[Solution, Decision]:
    tasks = []
    targets = []
    region_ids = tuple(f"r{i}" for i in range(len(areas)))
    for branch in branches:
        kind = next(k for k, rules in RULES.items() if branch in rules)
        tasks.append(Task(task_id=branch, task_type=kind, subtype=branch, version=V, region_ids=region_ids,
                          workpiece_id="w", requirements=(inputs or {}).get(branch, ()),
                          outputs=("判定结果",) if outputs else ()))
        targets.append(Target(task_id=branch, branch=branch, features=features))
    regions = tuple(Region(region_id=k, workpiece_id="w", description=a) for k, a in zip(region_ids, areas))
    plan = Solution(version=V, workpieces=(Workpiece(workpiece_id="w", name=name, requirements=common),),
                    tasks=tuple(tasks), regions=regions)
    return plan, Decision(stage=stage, targets=tuple(targets))


BASE = (fact("distance", 88, "mm"), fact("cycle", 1.5, "s"), fact("speed", 0, "mm/s"))
PHONE = BASE + (fact("material", "铝合金"), fact("surface", "半哑光"))
SCRATCH = (fact("defect", "划痕"), fact("coverage", "29.73 × 24.87 mm"))
ROBOT = tuple(fact(k) for k in ("search", "datum", "height_change", "occlusion", "frame", "calibration"))
CODE = (fact("symbology", "DataMatrix"), fact("code_area", "正面 10×10 mm"))
CELL = {"presence": (fact("coverage"),), "plane": (fact("search"), fact("datum")),
        "polarity": (fact("coverage"),)}


def test_empty() -> None:
    report = check_requirements(Solution(version=V), Decision(stage="goal"))
    assert report.outcome.missing_fields == ("workpiece", "task")
    assert not report.sufficient


@pytest.mark.parametrize("stage", ["goal", "imaging", "hardware"])
def test_stage(stage: str) -> None:
    plan, d = sample("surface", stage=stage, common=PHONE, inputs={"surface": SCRATCH})
    result = check_requirements(plan, d)
    assert result.can_proceed == (stage != "hardware")
    if stage == "hardware":
        assert result.outcome.missing_fields == ("min_defect",)
        assert "划痕" in result.questions[0].text
    assert check_requirements(Solution.model_validate_json(plan.model_dump_json()),
                              Decision.model_validate_json(d.model_dump_json())) == result
    assert type(result).model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("branch,required,absent", [
    ("surface", "defect", "tolerance"), ("dimension", "tolerance", "min_defect"),
    ("position", "datum", "min_defect"), ("presence", "criterion", "min_defect"),
    ("assembly", "feature_size", "min_defect"), ("height", "height_range", "module_size"),
    ("continuous", "sync", "tolerance"), ("plane", "accuracy", "pose"),
    ("hole", "feature_size", "angle_accuracy"), ("angle", "angle_accuracy", "depth_accuracy"),
    ("robot", "accuracy", "pose"), ("spatial", "depth_accuracy", "angle_accuracy"),
    ("ocr", "char_size", "symbology"), ("code", "module_size", "tolerance"),
    ("category", "classes", "module_size"), ("polarity", "polarity_feature", "symbology"),
])
def test_branch(branch: str, required: str, absent: str) -> None:
    report = check_requirements(*sample(branch))
    assert required in report.outcome.missing_fields and absent not in report.outcome.missing_fields


@pytest.mark.parametrize("flag,fields", [
    ("shaft", "diameter length axial circumference rotation rpm sync installation"),
    ("disc", "faces circumference position_requirement rotation fixture localization_output cycle"),
    ("multi_face", "faces direction flip sequential"), ("stitch", "single_fov total_fov overlap"),
    ("compound", "localization_output dependency"), ("installation", "installation"),
    ("environment", "environment"), ("reuse", "existing"), ("moving", "speed")
])
def test_special(flag: str, fields: str) -> None:
    report = check_requirements(*sample("surface", features=(flag,)))
    assert set(fields.split()) <= set(report.outcome.missing_fields)


def test_angle_and_read_quality() -> None:
    assert "angle_accuracy" in check_requirements(*sample("robot", features=("angular",))).outcome.missing_fields
    report = check_requirements(*sample("code", features=("read_quality",), inputs={"code": CODE}))
    assert {"read_rate", "misread"} <= set(report.outcome.missing_fields)
    assert any("DataMatrix" in q.text for q in report.questions)


def test_washer() -> None:
    inputs = {"dimension": (fact("measure", "外径"), fact("datum", "基准圆"), fact("coverage", "整面"),
                            fact("tolerance", 0.15, "mm", comparison="tolerance"))}
    report = check_requirements(*sample("dimension", name="垫片", common=BASE, inputs=inputs))
    assert report.can_proceed and "brand" in report.tasks[0].deferred
    assert any(f.requirement.value == 0 for f in report.confirmed)


def test_not_applicable() -> None:
    inputs = {"presence": (fact("criterion"), fact("coverage"))}
    report = check_requirements(*sample("presence", common=BASE[1:] + (
        fact("distance", None, state="not_applicable"),), inputs=inputs))
    assert report.can_proceed


@pytest.mark.parametrize("obstacle", ["not_recorded", "formula_unavailable", "not_connected", "service_error",
                                      "brand_unknown", "brand_empty", "brand_ambiguous"])
def test_system(obstacle: str) -> None:
    plan, d = sample("plane", stage="goal")
    r = check_requirements(plan, d.model_copy(update={"obstacles": (obstacle,)}))
    assert not r.can_proceed and not r.outcome.missing_fields
    assert bool(r.questions) == obstacle.startswith("brand")
    if obstacle == "not_recorded":
        assert r.notices == ("参数库未收录",)
    assert r.outcome.status != "no_match"


@pytest.mark.parametrize("other,expected", [
    (fact("min_defect", 0.1, "mm"), "conflict"), (fact("min_defect", 40, "μm"), None),
    (fact("min_defect", 0.04, "mm²"), "conflict"), (fact("min_defect", 0.04, "mm", state="conflict"), "conflict"),
    (fact("feature_size", 0.04, "mm", name="min_defect"), None),
    (fact("min_defect", 1, "mm", condition="运动"), None),
    (fact("min_defect", 1, "mm", imaging_id="other"), None),
    (fact("min_defect", 0.03, "mm", basis=Basis(source="document", original="其他依据")), "conflict"),
])
def test_scope(other: Requirement, expected: str | None) -> None:
    plan, d = sample("surface", common=PHONE, inputs={"surface": SCRATCH + (fact("min_defect", .04, "mm"), other)})
    report = check_requirements(plan, d)
    assert [i.kind for i in report.issues] == ([expected] if expected else [])
    if expected:
        assert not report.can_proceed and other.basis.original in report.questions[0].text


@pytest.mark.parametrize("first,second,expected", [
    (fact("speed", 0, "mm/s"), fact("speed", 300, "mm/s", condition="运动校核"), None),
    (fact("single_fov", 56, "mm"), fact("total_fov", 100.8, "mm"), None),
    (fact("angle_accuracy", 1, "°"), fact("angle_accuracy", 1, "rad"), "review"),
    (fact("x", 1, "mm", comparison="gt"), fact("x", 1, "mm", comparison="le"), "conflict"),
    (fact("x", 1, "mm", comparison="ge"), fact("x", 1, "mm", comparison="le"), None),
    (fact("x", Interval(lower=1, upper=2), "mm", comparison="range"),
     fact("x", Interval(lower=3, upper=4), "mm", comparison="range"), "conflict"),
])
def test_constraints(first: Requirement, second: Requirement, expected: str | None) -> None:
    plan, _ = sample("surface", common=(first, second))
    assert [i.kind for i in conflicts(facts_of(plan))] == ([expected] if expected else [])


def test_regions_and_tasks() -> None:
    sizes = tuple(fact("min_defect", v, "mm", region_id=f"r{i}") for i, v in enumerate((.04, .1)))
    inputs = {"surface": SCRATCH + sizes, "plane": (fact("coverage", 100, "mm"),)}
    result = check_requirements(*sample("surface", "plane", areas=("正", "反"), common=PHONE, inputs=inputs))
    assert not result.issues and result.tasks[0].sufficient and not result.tasks[1].sufficient


@pytest.mark.parametrize("branches", [s for n in (2, 3) for s in combinations(tuple(CELL), n)])
def test_multiple(branches: tuple[str, ...]) -> None:
    result = check_requirements(*sample(*branches, inputs=CELL))
    for key in ("motion", "distance", "cycle"):
        shared = [q for q in result.questions if q.field == key]
        assert len(shared) == 1 and shared[0].task_ids == branches
    assert len(result.tasks) == len(branches)
    assert result == check_requirements(*sample(*branches, inputs=CELL))


def test_multiple_conditions() -> None:
    sizes = (fact("min_defect", .04, "mm"), fact("min_defect", .10, "mm", condition="复检"))
    plan, d = sample("surface", common=PHONE, inputs={"surface": SCRATCH + sizes})
    result = check_requirements(plan, d)
    assert not result.issues and result.questions[0].kind == "review"
    assert not result.can_proceed and not result.outcome.missing_fields
    target = d.targets[0].model_copy(update={"condition": "拍照"})
    assert check_requirements(plan, Decision(stage="hardware", targets=(target,))).can_proceed


def test_station_and_imaging() -> None:
    local = fact("min_defect", .1, "mm", station_id="A", imaging_id="left")
    plan, d = sample("surface", areas=("正面", "背面"), common=PHONE, inputs={"surface": SCRATCH + (local,)})
    station = Station(version=V, station_id="A", executions=(Execution(task_id="surface", region_ids=("r0",)),))
    with pytest.raises(ValueError):
        check_requirements(plan, d)
    plan = plan.model_copy(update={"stations": (station,)})
    for image, expected in (("left", True), ("right", False)):
        target = Target(task_id="surface", branch="surface", station_id="A", imaging_id=image)
        result = check_requirements(plan, Decision(stage="hardware", targets=(target,)))
        assert result.can_proceed == expected
    assert len(check_requirements(plan, d).questions) == 2


def test_specific_accuracy() -> None:
    inputs = {"plane": (fact("accuracy", .1, "mm"),), "hole": (fact("accuracy", .02, "mm"),)}
    report = check_requirements(*sample("plane", "hole", inputs=inputs))
    assert not report.issues and "accuracy" not in report.outcome.missing_fields
    assert [f.requirement.value for f in report.confirmed] == [.1, .02]


def test_known_dependency() -> None:
    plan, d = sample("plane", "surface", features=("compound",))
    before = check_requirements(plan, d)
    assert [q.task_ids for q in before.questions if q.field == "dependency"] == [("surface",)]
    dep = Dependency(upstream_task_id="plane", basis=SRC, output="判定结果")
    linked = plan.tasks[1].model_copy(update={"dependencies": (dep,)})
    plan = plan.model_copy(update={"tasks": (plan.tasks[0], linked)})
    assert "dependency" not in check_requirements(plan, d).outcome.missing_fields


def test_conflict_wording() -> None:
    facts = (fact("min_defect", .04, "mm"), fact("min_defect", .1, "mm"))
    report = check_requirements(*sample("surface", common=PHONE, inputs={"surface": SCRATCH + facts}))
    assert report.outcome.reasons == ("condition_conflict",)
    assert all(f.basis.original in report.questions[0].text for f in facts)


def test_no_automatic_robot() -> None:
    plan, d = sample("presence", "polarity", name="机器人抓取前的电芯", inputs=CELL)
    assert len(check_requirements(plan, d).tasks) == 2
    assert all(not t.dependencies for t in plan.tasks)


def test_targets_are_scoped() -> None:
    plan, d = sample("surface", "plane")
    tasks = tuple(t.model_copy(update={"imaging_id": t.task_id}) for t in d.targets)
    report = check_requirements(plan, Decision(stage="hardware", targets=tasks))
    assert len([q for q in report.questions if q.field == "distance"]) == 2


@pytest.mark.parametrize("bad", ["other", "code"])
def test_wrong_branch(bad: str) -> None:
    plan, d = sample("surface")
    with pytest.raises(ValueError):
        check_requirements(plan, Decision(stage=d.stage, targets=(Target(task_id="surface", branch=bad),)))


def test_missing_replaced() -> None:
    absent = fact("accuracy", None, "mm", state="missing")
    report = check_requirements(*sample("plane", inputs={"plane": (absent,)}))
    assert "accuracy" in report.outcome.missing_fields


def test_formula_unavailable() -> None:
    plan, _ = sample("plane")
    result = check_requirements(plan, Decision(stage="goal", obstacles=("formula_unavailable",)))
    assert result.outcome.reasons == ("formula_unavailable",) and not result.questions
    assert result.sufficient and not result.can_proceed
