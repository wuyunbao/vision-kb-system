"""多轮演示复用真实场景结构，补答值仅作测试。"""
from typing import Any

import pytest

from mcp_server.selection_conflicts import Fact, Owner, facts_of
from mcp_server.selection_contracts import Dependency, Solution, Version
from mcp_server.selection_facts import Basis, Evidence, ModelMention, Requirement
from mcp_server.selection_history import Correction, MergeResult, OutputUpdate, Turn, merge_requirements
from mcp_server.selection_questions import Decision
from mcp_server.selection_requirements import Report, check_requirements
from test_selection_contracts import CAT, configured
from test_selection_requirements import BASE, CELL, CODE, PHONE, ROBOT, SCRATCH, SRC, V, fact, sample

V2 = Version(solution_id="demo", revision="V2")


def scoped(task: str | None, r: Requirement) -> Fact:
    return Fact(owner=Owner(workpiece_id="w", task_id=task), requirement=r)


def apply(plan: Solution, d: Decision, *adds: Fact, **options: Any) -> MergeResult:
    turn = Turn(base=plan.version, version=plan.version, additions=adds, **options)
    before = plan.model_dump_json(), turn.model_dump_json()
    result = merge_requirements(plan, turn, d)
    assert before == (plan.model_dump_json(), turn.model_dump_json())
    assert result == merge_requirements(Solution.model_validate_json(before[0]),
                                        Turn.model_validate_json(before[1]), d)
    assert MergeResult.model_validate_json(result.model_dump_json()) == result
    return result


def phone_demo() -> tuple[Report, ...]:
    plan, d = sample("surface", name="手机中框", areas=("正面", "反面"), common=PHONE[:2] + PHONE[3:],
                     inputs={"surface": SCRATCH})
    second = apply(plan, d, scoped("surface", fact("min_defect", .04, "mm")))
    third = apply(second.draft, d, scoped(None, BASE[2]))
    return check_requirements(plan, d), second.report, third.report


def robot_demo() -> tuple[Report, ...]:
    plan, d = sample("robot", name="汽车零部件", common=BASE, inputs={"robot": ROBOT}, outputs=False)
    turn = apply(plan, d, scoped("robot", fact("accuracy", .2, "mm")),
                 outputs=(OutputUpdate(task_id="robot", outputs=("机器人平面X/Y",)),))
    return check_requirements(plan, d), turn.report


def code_demo() -> tuple[Report, ...]:
    plan, d = sample("code", name="包装盒", common=BASE[:2], inputs={"code": CODE})
    turn = apply(plan, d, scoped("code", fact("module_size", .3, "mm")), scoped(None, fact("motion", "静止")))
    return check_requirements(plan, d), turn.report


def cell_demo() -> tuple[Report, ...]:
    plan, d = sample(*CELL, name="电芯", common=BASE[1:], inputs=CELL)
    second = apply(plan, d, scoped(None, BASE[0]), scoped("presence", fact("criterion", "缺料或倾倒判异常")))
    third = apply(second.draft, d, scoped("plane", fact("accuracy", 1.5, "mm")),
                  scoped("polarity", fact("polarity_feature", "端部极性标记")))
    return check_requirements(plan, d), second.report, third.report


def test_phone() -> None:
    a, b, c = phone_demo()
    assert [q.region_id for q in a.questions if q.field == "min_defect"] == ["r0", "r1"]
    assert b.outcome.missing_fields == ("motion",) and c.can_proceed


def test_robot() -> None:
    a, b = robot_demo()
    assert set(a.outcome.missing_fields) == {"accuracy", "coordinates"} and b.can_proceed


def test_code() -> None:
    a, b = code_demo()
    assert set(a.outcome.missing_fields) == {"module_size", "motion"} and b.can_proceed


def test_cell() -> None:
    a, b, c = cell_demo()
    assert len([q for q in a.questions if q.field == "distance"]) == 1
    assert [t.sufficient for t in b.tasks] == [True, False, False] and c.can_proceed


def test_edit() -> None:
    plan, d = sample("surface", inputs={"surface": (fact("min_defect", .04, "mm"),)})
    old = facts_of(plan)[0]
    new = scoped("surface", fact("min_defect", .1, "mm"))
    unconfirmed = apply(plan, d, new)
    assert unconfirmed.report.issues and old in unconfirmed.inherited
    edit = Correction(previous=old, current=new)
    revised = apply(plan, d, corrections=(edit,))
    assert not revised.report.issues and revised.corrected == (edit,)
    assert facts_of(revised.draft) == (new,) and revised.corrected[0].previous.requirement.value == .04


@pytest.mark.parametrize("key,value", [("field_id", "coverage"), ("region_id", "r0"), ("condition", "运动")])
def test_cross_scope_edit(key: str, value: str) -> None:
    plan, d = sample("surface", inputs={"surface": SCRATCH})
    old = facts_of(plan)[0]
    new = scoped("surface", old.requirement.model_copy(update={key: value}))
    with pytest.raises(ValueError):
        apply(plan, d, corrections=(Correction(previous=old, current=new),))


@pytest.mark.parametrize("field", ["base", "version"])
def test_versions(field: str) -> None:
    plan, d = sample("surface")
    turn = Turn(base=V, version=V2).model_copy(update={field: Version(solution_id="other", revision="V1")})
    with pytest.raises(ValueError):
        merge_requirements(plan, turn, d)


def test_switch() -> None:
    plan, d = sample("surface", name="中框", inputs={"surface": SCRATCH}, common=PHONE)
    for name, area in (("中框", "背面"), ("外壳", "正面")):
        fresh, _ = sample("surface", name=name, areas=(area,))
        result = apply(plan, d, restart=fresh)
        assert not result.inherited and not result.report.confirmed and result.draft == fresh


@pytest.mark.parametrize("owner", [Owner(task_id="surface", workpiece_id="wrong"),
                                  Owner(workpiece_id="w", task_id="other"), Owner(workpiece_id="absent")])
def test_wrong_owner(owner: Owner) -> None:
    plan, d = sample("surface")
    with pytest.raises(ValueError):
        apply(plan, d, Fact(owner=owner, requirement=BASE[0]))


def test_incomplete_answer() -> None:
    plan, d = sample("surface", areas=("正", "反"), common=PHONE, inputs={"surface": SCRATCH})
    result = apply(plan, d, scoped("surface", fact("min_defect", .04, "mm", region_id="r0")))
    assert [q.region_id for q in result.report.questions] == ["r1"]


def test_hardware_not_inherited() -> None:
    raw = configured()
    raw["mentions"] = tuple(ModelMention(origin=k, model_raw="OPT-CO40", basis=Basis(
        source="user" if k == "user_specified" else "history", original="型号线索"))
        for k in ("history_query", "user_specified", "history_recommendation"))
    plan = Solution.model_validate(raw, context=CAT)
    new = Version(solution_id=plan.version.solution_id, revision="V2")
    result = merge_requirements(plan, Turn(base=plan.version, version=new), Decision(stage="goal"), catalog=CAT)
    assert result.draft.phase == "draft" and not result.draft.slots and not result.draft.pairings
    assert not result.draft.contributions and all(not s.slot_ids for s in result.draft.stations)
    assert all(x.version == new for x in (*result.draft.tasks, *result.draft.stations))
    assert [m.origin for m in result.recheck] == ["user_specified", "history_recommendation"]
    assert all(m.needs_recheck for m in result.recheck)


def test_evidence_after_edit() -> None:
    e = Evidence(evidence_id="e", document_id="doc", revision="V1", anchor="line 1")
    a = fact("distance", 88, "mm", basis=Basis(source="user", original="原条件", evidence=e))
    changed = e.model_copy(update={"anchor": "line 2"})
    b = fact("distance", 90, "mm", basis=Basis(source="user", original="更正", evidence=changed))
    plan, d = sample("surface", common=(a,))
    with pytest.raises(ValueError, match="证据"):
        apply(plan, d, corrections=(Correction(previous=scoped(None, a), current=scoped(None, b)),))


def test_burr() -> None:
    plan, d = sample("plane", "continuous", name="极片")
    dep = Dependency(upstream_task_id="plane", output="偏差", basis=SRC, condition="调位")
    plan = plan.model_copy(update={"tasks": (plan.tasks[0].model_copy(update={"outputs": ("偏差",)}),
                                             plan.tasks[1].model_copy(update={"dependencies": (dep,)}))})
    result = merge_requirements(plan, Turn(base=V, version=V2), d)
    assert result.draft.tasks[1].dependencies == (dep,) and not result.draft.stations
    assert all(task.version == V2 for task in result.draft.tasks)
