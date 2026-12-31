"""显式增量只适用于指定旧版。切换业务对象时以全新需求草案重新开始。"""
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import StringConstraints

if __package__:
    from .selection_catalog import Catalog
    from .selection_conflicts import Fact, Owner, facts_of
    from .selection_contracts import Region, Solution, Version, Workpiece
    from .selection_facts import Basis, Contract, Id, ModelMention, Requirement, Text, meaningful, register_evidence
    from .selection_questions import Decision, RULES
    from .selection_requirements import Report, check_requirements
else:
    from selection_catalog import Catalog
    from selection_conflicts import Fact, Owner, facts_of
    from selection_contracts import Region, Solution, Version, Workpiece
    from selection_facts import Basis, Contract, Id, ModelMention, Requirement, Text, meaningful, register_evidence
    from selection_questions import Decision, RULES
    from selection_requirements import Report, check_requirements


class Correction(Contract):
    previous: Fact
    current: Fact


class DescriptionCorrection(Contract):
    workpiece_id: Id
    field: Literal["material", "surface", "motion"]
    previous: Text
    current: Text
    basis: Basis


class OutputUpdate(Contract):
    task_id: Id
    outputs: tuple[Text, ...]


class StructureUpdate(Contract):
    task_id: Id
    branch: Id | None = None
    region_ids: tuple[Id, ...] = ()


class BoundDraft(Solution):
    """续答基线是传输元数据，业务内容仍按完整 Solution 比较。"""
    target_key: Annotated[Id, StringConstraints(pattern=r'^[0-9a-f]{64}$')]

    def content(self) -> Solution:
        return Solution.model_validate(self.model_dump(exclude={"target_key"}))

    def __eq__(self, other: object) -> bool:
        return self.content() == (other.content() if isinstance(other, BoundDraft) else other)

    def __hash__(self) -> int:
        return hash(self.content())


class Turn(Contract):
    target_key: Id | None = None
    structures: tuple[StructureUpdate, ...] = ()
    regions: tuple[Region, ...] = ()
    base: Version
    version: Version
    additions: tuple[Fact, ...] = ()
    corrections: tuple[Correction, ...] = ()
    descriptions: tuple[DescriptionCorrection, ...] = ()
    outputs: tuple[OutputUpdate, ...] = ()
    mentions: tuple[ModelMention, ...] = ()
    restart: Solution | None = None


class MergeResult(Contract):
    draft: BoundDraft | Solution
    added: tuple[Fact, ...]
    corrected: tuple[Correction, ...]
    descriptions: tuple[DescriptionCorrection, ...] = ()
    superseded: tuple[Fact, ...] = ()
    inherited: tuple[Fact, ...]
    recheck: tuple[ModelMention, ...]
    report: Report


_Facts = tuple[Fact, ...]


def _apply(old: _Facts, turn: Turn) -> tuple[_Facts, _Facts, _Facts]:
    replaced = set()
    kept = list(old)
    new: list[Fact] = []
    for change in turn.corrections:
        previous, current = change.previous, change.current
        if previous not in kept or previous.key != current.key or not previous.requirement.field_id:
            raise ValueError("更正必须精确指向原始字段及其作用范围")
        exemption = (previous.requirement.state == current.requirement.state == "not_applicable"
                     and previous.requirement.basis.source == "assumption")
        if current.requirement.basis.source != "user" or not (current.requirement.state == "confirmed" or exemption):
            raise ValueError("更正须由用户明确确认")
        if previous.requirement.state == "not_applicable" and previous.requirement.basis.source == "user":
            replaced.add(previous.key)
        kept.remove(previous)
        if current not in new:
            new.append(current)
    for fact in turn.additions:
        if fact not in kept and fact not in new:
            new.append(fact)
    for fact in new:
        if fact.requirement.state == "confirmed" and fact.requirement.field_id:
            kept = [f for f in kept if not (f.key == fact.key and f.requirement.state == "missing")]
    # 仅归档本次被用户撤销的不适用判断所覆盖的旧假设，实值仍须参与冲突检查。
    archived = tuple(f for f in kept if f.key in replaced and f.requirement.state == "not_applicable"
                     and f.requirement.basis.source == "assumption")
    return tuple(f for f in kept if f not in archived), tuple(new), archived


def _structure(plan: Solution, turn: Turn) -> Solution:
    updates = {u.task_id: u for u in turn.structures}
    if len(updates) != len(turn.structures):
        raise ValueError("重复补充任务结构")
    tasks = []
    for task in plan.tasks:
        update = updates.pop(task.task_id, None)
        if not update:
            tasks.append(task)
            continue
        branch = update.branch
        rules = RULES[task.task_type]
        if branch and (branch not in rules or task.subtype in rules and branch != task.subtype):
            raise ValueError("分支不适用或已切换目标")
        if task.region_ids and update.region_ids and task.region_ids != update.region_ids:
            raise ValueError("切换部位须重新建立需求基线")
        tasks.append(task.model_copy(update=dict(subtype=branch or task.subtype,
                                                 region_ids=update.region_ids or task.region_ids)))
    if updates or not {r.region_id for r in turn.regions} <= {i for u in turn.structures for i in u.region_ids}:
        raise ValueError("任务或补充区域没有有效归属")
    regions = {r.region_id: r for r in plan.regions}
    if len({r.region_id for r in turn.regions}) != len(turn.regions):
        raise ValueError("重复补充目标区域")
    for region in turn.regions:
        old = regions.get(region.region_id)
        if old is None:
            regions[region.region_id] = region
        elif (not meaningful(old.description) and meaningful(region.description)
              and old.workpiece_id == region.workpiece_id):
            regions[region.region_id] = old.model_copy(update={"description": region.description})
        else:
            raise ValueError("仅可补齐缺失描述，切换部位须重新建立需求基线")
    return plan.model_copy(update=dict(tasks=tuple(tasks), regions=tuple(regions.values())))


def _descriptions(plan: Solution, changes: tuple[DescriptionCorrection, ...]) -> tuple[Workpiece, ...]:
    items = {w.workpiece_id: w for w in plan.workpieces}
    seen = set()
    for edit in changes:
        w = items.get(edit.workpiece_id)
        key = (edit.workpiece_id, edit.field)
        if key in seen or w is None or getattr(w, edit.field) != edit.previous:
            raise ValueError("工件描述更正未匹配唯一原值")
        if edit.basis.source != "user" or not meaningful(edit.current):
            raise ValueError("工件描述更正须由用户确认有效内容")
        if w.sources and all(s.source == "assumption" for s in w.sources):
            raise ValueError("假设工件请按具体字段补充已确认的需求事实")
        items[w.workpiece_id] = w.model_copy(update={edit.field: edit.current, "sources": (*w.sources, edit.basis)})
        seen.add(key)
    return tuple(items.values())


def _build(plan: Solution, turn: Turn, facts: tuple[Fact, ...]) -> Solution:
    plan = _structure(plan, turn)
    groups: dict[Owner, list[Requirement]] = {}
    for f in facts:
        groups.setdefault(f.owner, []).append(f.requirement)
    updates = {u.task_id: u.outputs for u in turn.outputs}
    if len(updates) != len(turn.outputs):
        raise ValueError("重复补充任务输出")
    tasks = []
    for task in plan.tasks:
        owner = Owner(workpiece_id=task.workpiece_id, task_id=task.task_id)
        outputs = updates.pop(task.task_id, task.outputs)
        if not set(filter(meaningful, task.outputs)) <= set(outputs):
            raise ValueError("补充不得删除已知输出")
        tasks.append(task.model_copy(update=dict(version=turn.version, outputs=outputs,
                                                 requirements=tuple(groups.pop(owner, ())))))
    workpieces = tuple(w.model_copy(update=dict(requirements=tuple(groups.pop(
        Owner(workpiece_id=w.workpiece_id), ())))) for w in _descriptions(plan, turn.descriptions))
    requirements = tuple(groups.pop(Owner(), ()))
    if groups or updates:
        raise ValueError("补答指向未知工件或任务")
    mentions = (*plan.mentions, *(m for s in plan.slots for m in s.mentions), *turn.mentions)
    clues = tuple(dict.fromkeys(m for m in mentions if m.origin != "history_query"))
    stations = tuple(s.model_copy(update=dict(version=turn.version, slot_ids=())) for s in plan.stations)
    return Solution(version=turn.version, requirements=requirements, workpieces=workpieces,
                    regions=plan.regions, tasks=tuple(tasks), stations=stations, mentions=clues)


def _audit_history(plan: Solution, draft: Solution, catalog: Catalog | None) -> None:
    # 被更正的事实及旧引用也不能与新证据共用相互矛盾的身份。
    evidence = plan._check_facts()
    plan._check_slots({s.slot_id: s for s in plan.slots}, catalog, evidence)
    for source in draft._check_facts().values():
        register_evidence(evidence, source)


def merge_requirements(previous: Solution, turn: Turn, decision: Decision, *,
                       catalog: Catalog | None = None) -> MergeResult:
    if isinstance(previous, BoundDraft):
        bound = BoundDraft.model_validate(previous, context=catalog)
        key, plan = bound.target_key, bound.content()
    else:
        key, plan = None, Solution.model_validate(previous, context=catalog)
    turn = Turn.model_validate(turn)
    if turn.target_key != key:
        raise ValueError("补答目标基线已失效，请使用当前目标重新确认")
    if turn.base != plan.version or turn.version.solution_id != plan.version.solution_id:
        raise ValueError("不允许跨方案或使用过期基线")
    if turn.restart is not None:
        draft = turn.restart
        if draft.version != turn.version or draft.phase != "draft" or draft.slots or draft.pairings:
            raise ValueError("切换目标需要新版本纯需求草案")
        if any((turn.additions, turn.corrections, turn.outputs, turn.mentions, turn.structures,
                turn.regions, turn.descriptions)):
            raise ValueError("切换目标时不得混入旧目标的增量")
        if any(m.origin == "history_query" for m in draft.mentions):
            raise ValueError("新目标不得导入旧查询结果")
        kept, added, archived = (), facts_of(draft), ()
        # 把前一代身份纳入摘要，避免目标切回时复用早先的基线。
        key = sha256((key or "").encode() + plan.model_dump_json().encode()
                     + draft.model_dump_json().encode()).hexdigest()
    else:
        kept, added, archived = _apply(facts_of(plan), turn)
        draft = _build(plan, turn, kept + added)
    _audit_history(plan, draft, catalog)
    if key:
        draft = BoundDraft(**dict(draft), target_key=key)
    report = check_requirements(draft, decision)
    return MergeResult(draft=draft, added=added, corrected=turn.corrections, inherited=kept, superseded=archived,
                       recheck=draft.mentions, report=report, descriptions=turn.descriptions)
