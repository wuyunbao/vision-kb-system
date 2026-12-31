"""按原始归属与工况比较需求，比较用值不写回方案。"""
from fractions import Fraction
from itertools import combinations
from typing import Literal

if __package__:
    from .selection_contracts import Solution
    from .selection_facts import Basis, Contract, Id, Interval, Requirement, meaningful
else:
    from selection_contracts import Solution
    from selection_facts import Basis, Contract, Id, Interval, Requirement, meaningful


class Owner(Contract):
    workpiece_id: Id | None = None
    task_id: Id | None = None


class Fact(Contract):
    owner: Owner
    requirement: Requirement

    @property
    def key(self) -> tuple[Owner, str | None, str | None, str | None, str | None, str]:
        r = self.requirement
        return self.owner, r.field_id, r.region_id, r.station_id, r.imaging_id, r.condition


class Issue(Contract):
    kind: Literal["conflict", "review"]
    reason: str
    facts: tuple[Fact, ...]
    attribute_value: str | None = None
    attribute_sources: tuple[Basis, ...] = ()


def facts_of(plan: Solution) -> tuple[Fact, ...]:
    groups = [(Owner(), plan.requirements)]
    groups.extend((Owner(workpiece_id=w.workpiece_id), w.requirements) for w in plan.workpieces)
    groups.extend((Owner(workpiece_id=t.workpiece_id, task_id=t.task_id), t.requirements) for t in plan.tasks)
    tasks = {t.task_id: t for t in plan.tasks}
    stations = {s.station_id: s for s in plan.stations}
    regions = {r.region_id: r.workpiece_id for r in plan.regions}
    for owner, requirements in groups:
        for r in requirements:
            if r.region_id:
                if r.region_id not in regions or owner.workpiece_id not in (None, regions[r.region_id]):
                    raise ValueError("需求部位不属于当前工件")
                if owner.task_id and r.region_id not in tasks[owner.task_id].region_ids:
                    raise ValueError("需求部位不属于当前任务")
            if r.station_id:
                station = stations.get(r.station_id)
                if not station or (owner.task_id and not any(
                    e.task_id == owner.task_id and (not r.region_id or r.region_id in e.region_ids)
                    for e in station.executions
                )):
                    raise ValueError("需求工位与执行范围不符")
    return tuple(Fact(owner=o, requirement=r) for o, group in groups for r in group)


_LENGTH = {"m": 10**9, "cm": 10**7, "mm": 10**6, "μm": 1000, "µm": 1000, "um": 1000, "nm": 1}


def _scaled(r: Requirement, n: int | float) -> Fraction:
    return Fraction(str(n)) * (_LENGTH[r.unit] if r.dimension == "length" and r.unit else 1)


def _bounds(r: Requirement) -> tuple[Fraction | None, Fraction | None]:
    if isinstance(r.value, Interval):
        return _scaled(r, r.value.lower), _scaled(r, r.value.upper)
    if not isinstance(r.value, (int, float)):
        raise ValueError("期望数值条件")
    v = _scaled(r, r.value)
    return (None if r.comparison in ("lt", "le") else v, None if r.comparison in ("gt", "ge") else v)


def _compare(a: Requirement, b: Requirement) -> str | None:
    if a.dimension != b.dimension:
        return "量纲不同，须核对指标定义"
    if a.unit != b.unit and a.dimension != "length":
        return "单位关系待核验"
    if isinstance(a.value, (str, tuple)):
        return None if a.value == b.value else "确定值不一致"
    if "tolerance" in (a.comparison, b.comparison) and a.comparison != b.comparison:
        return "公差与约束的比较口径待核验"
    for left, right in ((a, b), (b, a)):
        low, high = _bounds(left)[0], _bounds(right)[1]
        if low is None or high is None:
            continue
        if low > high or (low == high and (left.comparison == "gt" or right.comparison == "lt")):
            return "数值约束无交集"
    return None


def conflicts(facts: tuple[Fact, ...], *, effective: bool = False) -> tuple[Issue, ...]:
    issues: list[Issue] = []
    groups: dict[tuple[object, ...], list[Fact]] = {}
    for fact in facts:
        r = fact.requirement
        if r.state == "conflict":
            issues.append(Issue(kind="conflict", reason="原始条件已标记冲突", facts=(fact,)))
        if r.field_id and r.state in ("confirmed", "not_applicable"):
            # 仅当调用方已投影到同一执行范围时才跨归属比较。
            key = (r.field_id, r.condition) if effective else fact.key
            groups.setdefault(key, []).append(fact)
    for group in groups.values():
        for a, b in combinations(group, 2):
            x, y = a.requirement, b.requirement
            if x.state != y.state:
                reason = "适用性不一致"
            elif x.state == "not_applicable":
                continue
            else:
                reason = _compare(x, y)
            if reason:
                kind = "review" if "待核验" in reason else "conflict"
                issues.append(Issue(kind=kind, reason=reason, facts=(a, b)))
    return tuple(issues)

def effective_scope(scope: tuple[Fact, ...]) -> tuple[Fact, ...]:
    """本体的局部优先只适用于材质、表面描述；数值条件不自动覆盖。"""
    local = {(r.field_id, r.condition) for f in scope if (r := f.requirement).region_id
             and r.field_id in ("material", "surface") and r.state == "confirmed"
             and isinstance(r.value, str) and meaningful(r.value)}
    accepted = {f.key for f in scope if f.requirement.field_id and f.requirement.state == "not_applicable"
                and f.requirement.basis.source == "user"}
    effective = []
    for f in scope:
        r = f.requirement
        if r.state == "not_applicable" and r.basis.source == "assumption" and f.key in accepted:
            continue
        if not r.region_id and r.state == "confirmed" and (r.field_id, r.condition) in local:
            continue
        effective.append(f)
    return tuple(effective)


def excludes_zero(r: Requirement) -> bool:
    if r.state != "confirmed" or r.comparison == "tolerance":
        return False
    if not isinstance(r.value, (int, float, Interval)):
        return False
    low, high = _bounds(r)
    positive = low is not None and (low > 0 or low == 0 and r.comparison == "gt")
    negative = high is not None and (high < 0 or high == 0 and r.comparison == "lt")
    return positive or (negative and r.dimension == "speed")


def motion_known(r: Requirement) -> bool:
    if excludes_zero(r):
        return True
    return r.state == "confirmed" and (r.comparison == "eq" and r.value == 0 or
                                       isinstance(r.value, Interval) and r.value.lower == r.value.upper == 0)


def zero_intersection(group: tuple[Fact, ...]) -> bool:
    values = [f.requirement for f in group if f.requirement.state == "confirmed"]
    if not values or len({(r.condition, r.dimension, r.unit) for r in values}) != 1:
        return False
    if any(r.dimension != "speed" or r.comparison == "tolerance" for r in values):
        return False
    bounds = [_bounds(r) for r in values]
    lower = max((lo for lo, _ in bounds if lo is not None), default=None)
    upper = min((hi for _, hi in bounds if hi is not None), default=None)
    return lower == upper == 0 and not any(
        r.comparison in ("lt", "gt") and r.value == 0 for r in values)
