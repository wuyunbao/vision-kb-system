"""结构化补答闭环：使用受控事实，不依赖甲方文件或服务。"""
from typing import Any

import pytest
from pydantic import ValidationError

from mcp_server.selection_contracts import Region, Solution
from mcp_server.selection_facts import Basis, Interval, Requirement
from mcp_server.selection_history import (BoundDraft, Correction, DescriptionCorrection, OutputUpdate,
                                          StructureUpdate, Turn, merge_requirements)
from mcp_server.selection_questions import Decision
from test_selection_history import V2, scoped
from test_selection_requirements import BASE, PHONE, SCRATCH, V, fact, sample
from test_selection_scope_review import ASSUME, MOVING, SIZE, ZERO, check, submit

MANDATORY = (fact("criterion", "无螺丝即不合格"), fact("coverage", "孔位"))
TRANSIT = fact("speed", 300, "mm/s", condition="转运")
GUESS = fact("distance", None, state="not_applicable", basis=ASSUME)
EXEMPT = fact("distance", None, state="not_applicable", basis=Basis(source="user", original="本轮工作距离不适用"))
STEEL = Basis(source="user", original="工件为钢材镜面")


def presence(*common: Requirement) -> tuple[Solution, Decision]:
    return sample("presence", common=common, inputs={"presence": MANDATORY})


def test_unused_field_does_not_change_substitution() -> None:
    before = check(*presence(BASE[0], TRANSIT))
    after = check(*presence(BASE[0], TRANSIT, fact("search", "定位区", condition="转运")))
    assert before.questions == after.questions
    assert after.outcome.missing_fields == ("motion", "cycle") and not after.can_proceed
    assert check(*presence(BASE[0], MOVING, fact("search", "定位区", condition="转运"))).can_proceed


def test_stitch_and_mixed_conditions() -> None:
    r = check(*sample("presence", stage="imaging", features=("stitch",), common=(TRANSIT,),
                      inputs={"presence": (MANDATORY[0], fact("total_fov", 180, "mm"))}))
    assert r.outcome.missing_fields == ("motion",)
    r = check(*presence(fact("distance", 88, "mm", condition="转运"), TRANSIT))
    assert r.outcome.missing_fields == ("motion", "cycle")


def test_target_and_direct_values() -> None:
    plan, d = presence(BASE[0], MOVING, TRANSIT)
    target = d.targets[0].model_copy(update={"condition": "拍照"})
    assert check(plan, Decision(stage="hardware", targets=(target,))).can_proceed
    assert check(*presence(*BASE, MOVING, fact("motion", "静止"))).can_proceed


def test_exemption_confirmation() -> None:
    plan, d = presence(GUESS, *BASE[1:])
    assert check(plan, d).questions[0].kind == "review"
    prev = scoped(None, GUESS)
    current = scoped(None, EXEMPT)
    added = submit(plan, d, additions=(current,))
    assert added.report.can_proceed and not added.report.questions
    assert prev in added.inherited and current in added.added
    assert submit(added.draft, d).report.can_proceed
    for replacement in (current, scoped(None, BASE[0])):
        correction = Correction(previous=prev, current=replacement)
        result = submit(plan, d, corrections=(correction,))
        assert result.corrected == (correction,) and result.report.can_proceed
        assert prev not in result.inherited and not result.report.questions


@pytest.mark.parametrize("source", ["document", "history", "formula", "assumption"])
def test_exemption_requires_user(source: str) -> None:
    other = EXEMPT.model_copy(update={"basis": Basis(source=source, original="不可代替用户确认")})
    assert not check(*presence(other, *BASE[1:])).can_proceed
    plan, d = presence(GUESS, *BASE[1:])
    with pytest.raises(ValueError):
        submit(plan, d, corrections=(Correction(previous=scoped(None, GUESS), current=scoped(None, other)),))


def test_preserve_value() -> None:
    plan, d = presence(*BASE)
    result = submit(plan, d, additions=(scoped(None, EXEMPT),))
    assert not result.report.can_proceed and result.report.issues
    assert scoped(None, BASE[0]) in result.inherited
    with pytest.raises(ValueError):
        submit(plan, d, corrections=(Correction(previous=scoped(None, BASE[0]), current=scoped(None, EXEMPT)),))


@pytest.mark.parametrize("field", ["region_id", "station_id", "imaging_id", "field_id", "condition"])
def test_exemption_scope(field: str) -> None:
    plan, d = presence(GUESS, *BASE[1:])
    other = EXEMPT.model_copy(update={field: "other"})
    with pytest.raises(ValueError, match="作用范围"):
        submit(plan, d, corrections=(Correction(previous=scoped(None, GUESS), current=scoped(None, other)),))


@pytest.mark.parametrize("marker", ["-", "[null]", "参数库未收录", " - "])
def test_structure_placeholders(marker: str) -> None:
    for branch, field in (("plane", "coordinates"), ("presence", "outputs")):
        p, d = sample(branch, stage="goal", outputs=False, inputs={branch: MANDATORY})
        invalid = submit(p, d, outputs=(OutputUpdate(task_id=branch, outputs=(marker,)),))
        assert invalid.report.outcome.missing_fields == (field,)
        assert not check(invalid.draft, d).can_proceed
        valid = "X/Y" if branch == "plane" else "有无"
        assert submit(invalid.draft, d, outputs=(OutputUpdate(task_id=branch, outputs=(valid,)),)).report.can_proceed
        assert submit(p, d, outputs=(OutputUpdate(task_id=branch, outputs=(marker, valid)),)).report.can_proceed
    p, d = sample("plane", stage="goal", areas=())
    structure = StructureUpdate(task_id="plane", region_ids=("r0",))
    region = Region(region_id="r0", workpiece_id="w", description=marker)
    invalid = submit(p, d, structures=(structure,), regions=(region,))
    assert invalid.report.outcome.missing_fields == ("region",)
    assert not check(invalid.draft, d).can_proceed
    valid_region = region.model_copy(update={"description": "正面"})
    assert submit(invalid.draft, d, structures=(structure,), regions=(valid_region,)).report.can_proceed


def metal(**options: Any) -> tuple[Solution, Decision]:
    plan, d = sample("surface", common=BASE, inputs={"surface": SCRATCH + (SIZE,)}, **options)
    w = plan.workpieces[0].model_copy(update=dict(material="钢材", surface="镜面", sources=(STEEL,)))
    return plan.model_copy(update={"workpieces": (w,)}), d


def test_description_closure() -> None:
    plan, d = metal()
    assert check(plan, d).can_proceed
    added = (scoped(None, fact("material", "铝合金")), scoped(None, fact("surface", "半哑光")))
    result = submit(plan, d, additions=added)
    assert not result.report.can_proceed and len(result.report.questions) == 2
    assert {i.attribute_value for i in result.report.issues} == {"钢材", "镜面"}
    assert all(i.attribute_sources == (STEEL,) for i in result.report.issues)
    assert {i.facts[0] for i in result.report.issues} == set(added)
    changes = tuple(DescriptionCorrection(workpiece_id="w", field=key, previous=old, current=new,
                                          basis=Basis(source="user", original="明确更正为" + new))
                    for key, old, new in (("material", "钢材", "铝合金"), ("surface", "镜面", "半哑光")))
    fixed = submit(result.draft, d, descriptions=changes)
    assert fixed.report.can_proceed and fixed.descriptions == changes
    assert STEEL in fixed.draft.workpieces[0].sources
    with pytest.raises(ValueError):
        submit(fixed.draft, d, descriptions=changes)
    with pytest.raises(ValueError):
        submit(plan, d, descriptions=(changes[0].model_copy(update={"basis": ASSUME}),))


def test_local_and_matching_description() -> None:
    plan, d = metal(areas=("正面", "背面"))
    assert submit(plan, d, additions=(scoped(None, fact("surface", "镜面")),)).report.can_proceed
    local = tuple(scoped(None, fact("surface", value, region_id=region))
                  for value, region in (("半哑光", "r0"), ("拉丝", "r1")))
    assert submit(plan, d, additions=local).report.can_proceed


def test_question_labels() -> None:
    local = tuple(fact("min_defect", .1, "mm", region_id=k) for k in ("r0", "r1"))
    r = check(*sample("surface", common=PHONE, areas=("正面", "背面"),
                      inputs={"surface": SCRATCH + (SIZE,) + local}))
    by_region = {q.region_id: q.text for q in r.questions}
    assert len(by_region) == 2 and "正面" in by_region["r0"] and "背面" in by_region["r1"]
    assert by_region["r0"] != by_region["r1"]


def test_bound_revalidation() -> None:
    before, d = metal()
    fresh, _ = sample("surface", name="外壳")
    bound = submit(before, d, restart=fresh).draft
    assert isinstance(bound, BoundDraft)
    stale = Turn(base=V, version=V2, additions=(scoped("surface", SIZE),))
    for key in (None, "", "broken"):
        bad = bound.model_copy(update={"target_key": key})
        with pytest.raises(ValidationError):
            BoundDraft.model_validate_json(bad.model_dump_json())
        with pytest.raises(ValidationError):
            merge_requirements(bad, stale, d)
    saved = BoundDraft.model_validate_json(bound.model_dump_json())
    assert submit(saved, d, target_key=saved.target_key, additions=stale.additions).added == stale.additions


def test_speed_intersection() -> None:
    ge = fact("speed", 0, "mm/s", comparison="ge")
    le = fact("speed", 0, "mm/s", comparison="le")
    for values in ((ZERO,), (fact("speed", Interval(lower=0, upper=0), "mm/s", comparison="range"),),
                   (ge, le), (le, ge)):
        assert check(*presence(*BASE[:2], *values)).can_proceed
    assert check(*presence(BASE[0], ge, le)).outcome.missing_fields == ("cycle",)
    for other in (le.model_copy(update={"condition": "转运"}), le.model_copy(update={"unit": "m/s"}),
                  le.model_copy(update={"comparison": "lt"}), le.model_copy(update={"value": 300})):
        assert not check(*presence(*BASE[:2], ge, other)).can_proceed
