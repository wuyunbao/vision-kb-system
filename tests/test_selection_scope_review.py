"""结构补答、替代条件、局部适用范围与跨目标续答。"""
from typing import Any

import pytest

from mcp_server.selection_contracts import Execution, Region, Solution, Station
from mcp_server.selection_facts import Basis, Evidence, Interval, Requirement
from mcp_server.selection_history import (BoundDraft, Correction, MergeResult, OutputUpdate, StructureUpdate,
                                          Turn, merge_requirements)
from mcp_server.selection_questions import Decision, Target
from mcp_server.selection_requirements import Report, check_requirements
from test_selection_history import V2, scoped
from test_selection_requirements import BASE, PHONE, SCRATCH, V, fact, sample

SIZE = fact("min_defect", .04, "mm")
ASSUME = Basis(source="assumption", original="尚未确认")
MOVING = fact("speed", 300, "mm/s")
ZERO = BASE[2]


def change(plan: Solution, **fields: Any) -> Solution:
    return plan.model_copy(update={"tasks": (plan.tasks[0].model_copy(update=fields),)})


def check(plan: Solution, decision: Decision) -> Report:
    result = check_requirements(plan, decision)
    assert Report.model_validate_json(result.model_dump_json()) == result
    return result


def submit(plan: Solution, d: Decision, **options: Any) -> MergeResult:
    turn = Turn(base=V, version=V, **options)
    result = merge_requirements(plan, turn, d)
    replay = merge_requirements(type(plan).model_validate_json(plan.model_dump_json()),
                                Turn.model_validate_json(turn.model_dump_json()), d)
    assert result.model_dump_json() == replay.model_dump_json()
    assert MergeResult.model_validate_json(result.model_dump_json()).model_dump_json() == result.model_dump_json()
    return result


@pytest.mark.parametrize("key", ["branch", "region", "outputs", "coordinates"])
def test_structure(key: str) -> None:
    task = "plane" if key == "coordinates" else "surface"
    plan, _ = sample(task, inputs={task: SCRATCH})
    d = Decision(stage="hardware" if key == "branch" else "goal")
    if key == "branch":
        plan = change(plan, subtype="未明确")
        update = dict(structures=(StructureUpdate(task_id=task, branch="surface"),))
    elif key == "region":
        plan = change(plan, region_ids=()).model_copy(update={"regions": ()})
        update = dict(structures=(StructureUpdate(task_id=task, region_ids=("front",)),),
                      regions=(Region(region_id="front", workpiece_id="w", description="正面"),))
    else:
        plan = change(plan, outputs=())
        update = dict(outputs=(OutputUpdate(task_id=task, outputs=("X/Y" if task == "plane" else "缺陷位置",)),))
    fake = submit(plan, d, additions=(scoped(task, fact(key, task)),))
    assert not fake.report.can_proceed and key in fake.report.outcome.missing_fields
    real = submit(fake.draft, d, **update)
    assert key not in real.report.outcome.missing_fields
    if key == "branch":
        assert {"distance", "min_defect", "material"} <= set(real.report.outcome.missing_fields)
        assert not real.report.can_proceed
    else:
        assert real.report.can_proceed


def test_invalid_structure() -> None:
    plan, d = sample("surface")
    for update in (StructureUpdate(task_id="surface", branch="robot"),
                   StructureUpdate(task_id="surface", region_ids=("unknown",))):
        with pytest.raises(ValueError):
            submit(change(plan, subtype="未明确", region_ids=()), d, structures=(update,))


def presence(*conditions: Requirement) -> Report:
    return check(*sample("presence", common=(BASE[0], *conditions),
                         inputs={"presence": (fact("criterion"), fact("coverage"))}))


@pytest.mark.parametrize("conditions", [
    (fact("speed", 300, "mm/s", condition="转运"),),
    (ZERO, MOVING), (MOVING, ZERO.model_copy(update={"state": "conflict"})),
    (MOVING, ZERO.model_copy(update={"state": "pending"})),
    (fact("speed", 300, "mm/s", state="pending"),),
    (fact("motion", "静止"), ZERO, fact("speed", 300, "mm/s", condition="转运")),
    (fact("motion", "静止"), fact("speed", 300, "mm/s", condition="转运")),
])
def test_unusable_alternative(conditions: tuple[Requirement, ...]) -> None:
    report = presence(*conditions)
    assert not report.can_proceed and "cycle" in report.outcome.missing_fields


@pytest.mark.parametrize("value,op,usable", [
    (0, "eq", False), (Interval(lower=0, upper=0), "range", False),
    (Interval(lower=0, upper=300), "range", False), (Interval(lower=1, upper=300), "range", True),
    (0, "ge", False), (0, "gt", True), (300, "le", False), (300, "lt", False),
    (1, "ge", True), (300, "eq", True), (300, "tolerance", False)
])
def test_nonzero(value: Interval | int, op: str, usable: bool) -> None:
    report = presence(fact("speed", value, "mm/s", comparison=op))
    assert report.can_proceed == usable
    assert ("cycle" in report.outcome.missing_fields) != usable
    assert report.confirmed[1].requirement.value == value


def test_unused_speed_and_preferences() -> None:
    r = presence(ZERO, MOVING, BASE[1], fact("motion", "静止"), fact("brand", state="conflict"))
    assert r.can_proceed and not r.questions and r.issues


def test_cycle_substitution() -> None:
    plan, d = sample("surface", features=("shaft",), common=(BASE[1], fact("cycle", 4, "s")))
    r = check(plan, d)
    assert any(q.field == "cycle" and q.kind == "conflict" for q in r.questions)
    assert "rpm" in r.outcome.missing_fields
    assert "rpm" not in check(*sample("surface", features=("shaft",), common=BASE)).outcome.missing_fields


@pytest.mark.parametrize("level", ["plan", "workpiece", "region", "station", "imaging"])
def test_overlap(level: str) -> None:
    local = fact("distance", 188, "mm")
    target = Target(task_id="surface", branch="surface")
    plan, _ = sample("surface", common=PHONE, inputs={"surface": SCRATCH + (SIZE,)})
    if level == "plan":
        plan = plan.model_copy(update={"requirements": (local,)})
    else:
        if level == "region":
            local = local.model_copy(update={"region_id": "r0"})
        if level in ("station", "imaging"):
            field = level + "_id"
            target = target.model_copy(update={field: "one"})
            local = local.model_copy(update={field: "one"})
        if level == "station":
            s = Station(version=V, station_id="one", executions=(Execution(task_id="surface", region_ids=("r0",)),))
            plan = plan.model_copy(update={"stations": (s,)})
        plan = change(plan, requirements=SCRATCH + (SIZE, local))
    r = check(plan, Decision(stage="hardware", targets=(target,)))
    assert not r.can_proceed and len(r.issues) == 1
    assert {f.requirement.value for f in r.issues[0].facts} == {88, 188}


def test_numeric_and_description_precedence() -> None:
    local = fact("surface", "镜面", region_id="r0")
    for v, unit, ok in ((.1, "mm", False), (40, "μm", True)):
        size = fact("min_defect", v, unit, region_id="r0")
        plan, d = sample("surface", common=PHONE, inputs={"surface": SCRATCH + (SIZE, size, local)})
        r = check(plan, d)
        assert r.can_proceed == ok
        assert {f.requirement.value for f in r.confirmed if f.requirement.field_id == "surface"} == {"镜面", "半哑光"}
        assert not any(q.field == "surface" for q in r.questions)


def test_conflict_task_and_unaffected_task() -> None:
    plan, d = sample("surface", "plane", stage="goal", inputs={"surface": SCRATCH})
    first = plan.tasks[0].model_copy(update={"verification": "conflict"})
    r = check(plan.model_copy(update={"tasks": (first, plan.tasks[1])}), d)
    assert not r.can_proceed and [t.sufficient for t in r.tasks] == [False, True]
    assert r.questions[0].kind == "conflict"


def test_assumed_attributes() -> None:
    plan, d = sample("surface", common=BASE, inputs={"surface": SCRATCH + (SIZE,)})
    w = plan.workpieces[0].model_copy(update=dict(material="铝", surface="反光", sources=(ASSUME,)))
    r = check(plan.model_copy(update={"workpieces": (w,)}), d)
    assert set(r.outcome.missing_fields) == {"material", "surface"}
    assert check(plan.model_copy(update={"workpieces": (w.model_copy(update={"sources": ()}),)}), d).can_proceed


def test_assumed_exemption() -> None:
    na = fact("min_defect", None, state="not_applicable", basis=ASSUME)
    r = check(*sample("surface", common=PHONE, inputs={"surface": SCRATCH + (na,)}))
    assert not r.can_proceed and r.questions[0].field == "min_defect"
    assert check(*sample("presence", common=BASE[1:] + (fact("distance", None, state="not_applicable"),),
                         inputs={"presence": (fact("criterion"), fact("coverage"))})).can_proceed


def test_distinct_questions() -> None:
    plan, d = sample("surface", "plane")
    assert len([q for q in check(plan, d).questions if q.field == "distance"]) == 1
    targets = tuple(t.model_copy(update={"imaging_id": t.task_id}) for t in d.targets)
    r = check(plan, Decision(stage="hardware", targets=targets))
    assert len({q.text for q in r.questions if q.field == "distance"}) == 2


@pytest.mark.parametrize("name,area", [("中框", "背面"), ("外壳", "正面"), ("外壳", "背面"), ("中框", "正面")])
def test_target_generation(name: str, area: str) -> None:
    old, d = sample("surface", name="中框")
    fresh, _ = sample("surface", name=name, areas=(area,))
    reply = scoped("surface", fact("min_defect", .04, "mm", region_id="r0"))
    result = submit(old, d, restart=fresh)
    assert isinstance(result.draft, BoundDraft)
    assert result.draft.content().model_dump_json() == fresh.model_dump_json()
    saved = MergeResult.model_validate_json(result.model_dump_json()).draft
    for version in (V, V2):
        with pytest.raises(ValueError, match="基线"):
            merge_requirements(saved, Turn(base=V, version=version, additions=(reply,)), d)
    new = submit(saved, d, target_key=saved.target_key, additions=(reply,))
    assert new.added == (reply,) and new.draft.target_key == saved.target_key
    corrected = scoped("surface", fact("min_defect", .1, "mm", region_id="r0"))
    edited = submit(new.draft, d, target_key=saved.target_key,
                    corrections=(Correction(previous=reply, current=corrected),))
    assert edited.corrected[0].current == corrected
    again = submit(edited.draft, d, target_key=saved.target_key, restart=old)
    with pytest.raises(ValueError, match="基线"):
        submit(again.draft, d, target_key=saved.target_key, additions=(reply,))


def test_restart_evidence() -> None:
    def build(name: str, line: str) -> Solution:
        e = Evidence(evidence_id="e", document_id="doc", revision="V1", anchor=line)
        basis = Basis(source="document", original="记录", evidence=e)
        return sample("surface", name=name, common=(fact("distance", 88, "mm", basis=basis),))[0]

    old = build("中框", "line 1")
    d = Decision(stage="goal")
    with pytest.raises(ValueError, match="证据"):
        submit(old, d, restart=build("外壳", "line 2"))
    assert not submit(old, d, restart=build("外壳", "line 1")).inherited


def test_out_of_scope_speed() -> None:
    plan, d = sample("presence", common=(BASE[0], MOVING, fact("speed", 0, "mm/s", condition="转运")),
                     inputs={"presence": (fact("criterion"), fact("coverage"))})
    target = d.targets[0].model_copy(update={"condition": "拍照"})
    assert check(plan, Decision(stage="hardware", targets=(target,))).can_proceed


def test_different_tasks_and_regions() -> None:
    local = fact("min_defect", .1, "mm", region_id="r0")
    plan, d = sample("surface", "plane", common=PHONE, areas=("正面", "反面"),
                     inputs={"surface": SCRATCH + (SIZE, local,),
                             "plane": (fact("search"), fact("datum"), fact("accuracy", .05, "mm"))})
    r = check(plan, d)
    assert not r.tasks[0].sufficient and r.tasks[1].sufficient
    assert [q.region_id for q in r.questions] == ["r0"]


def test_structured_completion() -> None:
    plan, _ = sample("surface")
    d = Decision(stage="hardware")
    before = change(plan, subtype="未明确", outputs=(), region_ids=())
    result = submit(before, d, structures=(StructureUpdate(task_id="surface", branch="surface",
                                                          region_ids=("r0",)),),
                    outputs=(OutputUpdate(task_id="surface", outputs=("缺陷位置",)),))
    assert not result.report.can_proceed
    answers = tuple(scoped(None, item) for item in PHONE) + tuple(scoped("surface", x) for x in SCRATCH + (SIZE,))
    assert submit(result.draft, d, additions=answers).report.can_proceed
