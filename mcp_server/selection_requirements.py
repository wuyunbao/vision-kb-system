"""只判断给定决策的需求准备程度。调用方显式标注分支、字段与共同适用范围。"""
from typing import Literal

if __package__:
    from .selection_catalog import Catalog
    from .selection_conflicts import Fact, Issue, conflicts, effective_scope, excludes_zero, facts_of, motion_known, zero_intersection
    from .selection_contracts import Solution, Task, Workpiece
    from .selection_facts import Contract, Id, Interval, Outcome, Requirement, Text, meaningful
    from .selection_questions import (COMMON, DIMENSIONS, LABEL, OPTIONAL, RULES, Decision, Stage,
                                      STRUCTURE, Target, distinguish, fields_for, wording)
else:
    from selection_catalog import Catalog
    from selection_conflicts import Fact, Issue, conflicts, effective_scope, excludes_zero, facts_of, motion_known, zero_intersection
    from selection_contracts import Solution, Task, Workpiece
    from selection_facts import Contract, Id, Interval, Outcome, Requirement, Text, meaningful
    from selection_questions import (COMMON, DIMENSIONS, LABEL, OPTIONAL, RULES, Decision, Stage,
                                     STRUCTURE, Target, distinguish, fields_for, wording)


class Question(Contract):
    field: Text
    kind: Literal["missing", "conflict", "review", "brand"]
    stage: Stage
    workpiece_id: Id | None = None
    task_ids: tuple[Id, ...] = ()
    region_id: Id | None = None
    station_id: Id | None = None
    imaging_id: Id | None = None
    condition: Text | None = None
    reason: Text
    known: tuple[Fact, ...] = ()
    text: Text


class TaskCheck(Contract):
    task_id: Id
    sufficient: bool
    missing: tuple[str, ...]
    deferred: tuple[str, ...]


class Report(Contract):
    decision: Decision
    sufficient: bool
    can_proceed: bool
    outcome: Outcome
    tasks: tuple[TaskCheck, ...]
    questions: tuple[Question, ...]
    issues: tuple[Issue, ...]
    confirmed: tuple[Fact, ...]
    notices: tuple[str, ...]


def _scope(f: Fact, task: Task, target: Target, region: str | None) -> bool:
    r = f.requirement
    return (f.owner.workpiece_id in (None, task.workpiece_id) and f.owner.task_id in (None, task.task_id)
            and r.region_id in (None, region) and r.station_id in (None, target.station_id)
            and r.imaging_id in (None, target.imaging_id)
            and (target.condition is None or r.condition == target.condition))


def _valid(r: Requirement) -> bool:
    if r.field_id in STRUCTURE or r.basis.source == "assumption":
        return False
    if r.state == "not_applicable":
        return r.basis.source == "user"
    if r.state != "confirmed":
        return False
    if isinstance(r.value, str) and not meaningful(r.value):
        return False
    return r.dimension in DIMENSIONS.get(r.field_id, (r.dimension,))


def _known(facts: tuple[Fact, ...]) -> dict[str, tuple[Fact, ...]]:
    known: dict[str, tuple[Fact, ...]] = {}
    for fact in facts:
        r = fact.requirement
        if not r.field_id or not _valid(r):
            continue
        if not fact.owner.task_id and r.field_id not in COMMON:
            continue
        known[r.field_id] = (*known.get(r.field_id, ()), fact)
    return known


def _direct(key: str, known: dict[str, tuple[Fact, ...]], w: Workpiece) -> bool:
    if key in STRUCTURE:
        return False
    if known.get(key):
        return True
    if w.sources and all(s.source == "assumption" for s in w.sources):
        return False
    return (key in ("surface", "material", "motion")
            and meaningful(getattr(w, key)))


def _alternatives(required: tuple[str, ...], known: dict[str, tuple[Fact, ...]],
                  w: Workpiece, target: Target) -> dict[str, str]:
    pairs = {"motion": "speed", "rpm": "cycle"}
    if "disc" not in target.features:
        pairs["cycle"] = "speed"
    return {k: v for k, v in pairs.items() if k in required and not _direct(k, known, w)}


def _substitute(key: str, source: str | None, known: dict[str, tuple[Fact, ...]]) -> bool:
    if not source:
        return False
    if key == "motion" and zero_intersection(known.get(source, ())):
        return True
    check = motion_known if key == "motion" else excludes_zero
    return any(check(f.requirement) for f in known.get(source, ()))


def _describe(r: Requirement) -> str:
    sign = {"eq": "=", "lt": "<", "le": "≤", "gt": ">", "ge": "≥", "tolerance": "±", "range": ""}
    value = r.value
    if isinstance(value, Interval):
        value = f"{value.lower} 至 {value.upper}"
    if value is None:
        return r.basis.original
    return f"{r.basis.original}（{sign[r.comparison]}{value}{r.unit or ''}）"


def _issue_question(issue: Issue, stage: Stage, tasks: tuple[str, ...]) -> Question:
    fact = issue.facts[0]
    r = fact.requirement
    name = LABEL.get(r.field_id, r.name)
    terms = "；".join(_describe(f.requirement) for f in issue.facts)
    if issue.attribute_value is not None:
        terms = f"工件记录为{issue.attribute_value}；{terms}"
    return Question(field=r.field_id or r.name, kind=issue.kind, stage=stage,
                    workpiece_id=fact.owner.workpiece_id, task_ids=tasks, region_id=r.region_id,
                    station_id=r.station_id, imaging_id=r.imaging_id, condition=r.condition,
                    known=issue.facts, reason=issue.reason,
                    text=f"{r.condition}下，{name}的依据为“{terms}”。{issue.reason}，请确认适用条件。")


def _missing(key: str, decision: Decision, task: Task, w: Workpiece, target: Target,
             region: str | None, area: str, known: dict[str, tuple[Fact, ...]]) -> Question:
    context = known.get({"module_size": "symbology", "min_defect": "defect"}.get(key, ""), ())
    value = str(context[0].requirement.value) if context and context[0].requirement.value is not None else ""
    label = area if region else ""
    text = wording(key, decision.stage, w.name, label, value)
    if key == "cycle" and (known.get("speed") or "disc" in target.features):
        text = text.replace("允许节拍或运动速度", "允许节拍")
    return Question(field=key, kind="missing", stage=decision.stage, workpiece_id=w.workpiece_id,
                    task_ids=(task.task_id,), region_id=region, station_id=target.station_id,
                    imaging_id=target.imaging_id, condition=target.condition, known=context,
                    reason="当前决策缺少已确认的适用条件", text=text)


def _scope_issues(scope: tuple[Fact, ...], required: tuple[str, ...],
                  issues: tuple[Issue, ...]) -> tuple[Issue, ...]:
    relevant = set(required) - STRUCTURE
    active = [i for i in issues if i.facts[0].requirement.field_id in relevant
              or not i.facts[0].requirement.field_id]
    for key in required:
        if key in STRUCTURE:
            continue
        group = tuple(f for f in scope if f.requirement.field_id == key and
                      f.requirement.state in ("confirmed", "not_applicable"))
        if not group or any(i.facts[0].requirement.field_id == key for i in active):
            continue
        if any(not _valid(f.requirement) for f in group):
            exemption = any(f.requirement.state == "not_applicable" and not _valid(f.requirement) for f in group)
            reason = "不适用的依据仍待您确认" if exemption else "字段值或量纲需核对"
            active.append(Issue(kind="review", reason=reason, facts=group))
    return tuple(active)


def _conditions(known: dict[str, tuple[Fact, ...]], required: tuple[str, ...], task: Task,
                target: Target, region: str | None, stage: Stage) -> list[Question]:
    result = []
    for field, group in known.items():
        if field not in required:
            continue
        names = tuple(dict.fromkeys(f.requirement.condition for f in group))
        if len(names) < 2:
            continue
        result.append(Question(field=field, kind="review", stage=stage, workpiece_id=task.workpiece_id,
                               task_ids=(task.task_id,), region_id=region, station_id=target.station_id,
                               imaging_id=target.imaging_id, reason="须指定适用工况", known=group,
                               text=f"{LABEL[field]}有多个工况（{'、'.join(names)}），本轮按哪个工况判断？"))
    return result


def _context_question(issue: Issue, stage: Stage, task: Task, target: Target, region: str | None) -> Question:
    question = _issue_question(issue, stage, (task.task_id,))
    return question.model_copy(update=dict(
        workpiece_id=task.workpiece_id,
        region_id=region if any(f.requirement.region_id for f in issue.facts) else None,
        station_id=target.station_id, imaging_id=target.imaging_id))


def _filter_alternatives(scope: tuple[Fact, ...], alternatives: dict[str, str], blocked: set[str | None],
                         known: dict[str, tuple[Fact, ...]], required: tuple[str, ...]) -> None:
    for field in blocked:
        if field:
            known.pop(field, None)
    # 工况来自当前决策实际采纳的直接条件，不从整个事实池找任意交集。
    adopted = {f.requirement.condition for field in required for f in known.get(field, ())
               if f.requirement.state == "confirmed"}
    for key, source in tuple(alternatives.items()):
        values = [f.requirement for f in scope if f.requirement.field_id == source]
        contexts = adopted | {f.requirement.condition for f in known.get(source, ())}
        contexts.update(f.requirement.condition for f in scope
                        if f.requirement.field_id == key and f.requirement.state == "missing")
        if source in blocked or any(r.state == "pending" for r in values) or len(contexts) != 1:
            del alternatives[key]


def _descriptions(w: Workpiece, required: tuple[str, ...],
                  known: dict[str, tuple[Fact, ...]]) -> tuple[Issue, ...]:
    reviews = []
    for key in ("material", "surface", "motion"):
        if key not in required or not _direct(key, {}, w):
            continue
        direct = getattr(w, key)
        for f in known.get(key, ()):
            r = f.requirement
            if r.region_id and key in ("material", "surface"):
                continue
            if isinstance(r.value, str) and direct.strip() == r.value.strip():
                continue
            reviews.append(Issue(kind="review", reason="工件描述与需求记录不同，请核对",
                                 facts=(f,), attribute_value=direct, attribute_sources=w.sources))
    return tuple(reviews)


def _collect(plan: Solution, task: Task, target: Target, decision: Decision,
             facts: tuple[Fact, ...]) -> tuple[list[Question], TaskCheck, list[Issue]]:
    w = next(w for w in plan.workpieces if w.workpiece_id == task.workpiece_id)
    regions = {r.region_id: r.description for r in plan.regions}
    required = fields_for(task, target, decision.stage)
    if any(dep.upstream_task_id == upstream.task_id and upstream.task_type == "localization"
           and dep.basis.source != "assumption" for dep in task.dependencies for upstream in plan.tasks):
        required = tuple(k for k in required if k != "dependency")
    questions: list[Question] = []
    if task.verification == "conflict":
        questions.append(Question(field="task", kind="conflict", stage=decision.stage,
                                  workpiece_id=w.workpiece_id, task_ids=(task.task_id,),
                                  reason="任务存在未解除冲突", text=f"{w.name}的任务 {task.task_id} 有冲突，请确认任务目标和输出。"))
    reviews: list[Issue] = []
    deferred = set(OPTIONAL) - set(required)
    for region in task.region_ids or (None,):
        if target.station_id and region and not any(
            s.station_id == target.station_id and any(e.task_id == task.task_id and region in e.region_ids
                                                     for e in s.executions) for s in plan.stations
        ):
            continue
        if region and not meaningful(regions[region]):
            questions.append(Question(field="region", kind="missing", stage=decision.stage,
                                      workpiece_id=w.workpiece_id, task_ids=(task.task_id,), region_id=region,
                                      reason="部位描述为占位符", text=f"{w.name}：请补充目标部位的真实描述。"))
        scope = effective_scope(tuple(f for f in facts if _scope(f, task, target, region)))
        known = _known(scope)
        deferred.difference_update(known)
        alternatives = _alternatives(required, known, w, target)
        checks = tuple(dict.fromkeys((*required, *alternatives.values())))
        active = _scope_issues(scope, checks, conflicts(scope, effective=True))
        active += _descriptions(w, required, known)
        reviews.extend(active)
        blocked = {i.facts[0].requirement.field_id for i in active}
        questions.extend(_context_question(i, decision.stage, task, target, region) for i in active)
        for q in _conditions(known, checks, task, target, region, decision.stage):
            if q.field not in blocked:
                questions.append(q)
                blocked.add(q.field)
        _filter_alternatives(scope, alternatives, blocked, known, required)
        for key in required:
            if key in blocked or _direct(key, known, w):
                continue
            if _substitute(key, alternatives.get(key), known):
                continue
            area = f"（{regions[region]}）" if region and meaningful(regions[region]) else ""
            shared = key in COMMON and not any(f.requirement.field_id == key and (
                f.owner.task_id == task.task_id or f.requirement.region_id in task.region_ids) for f in facts)
            questions.append(_missing(key, decision, task, w, target, None if shared else region, area, known))
    missing = tuple(dict.fromkeys(q.field for q in questions if q.kind == "missing"))
    return questions, TaskCheck(task_id=task.task_id, sufficient=not questions, missing=missing,
                                deferred=tuple(sorted(deferred))), reviews


def _deduplicate(items: list[Question], plan: Solution) -> tuple[Question, ...]:
    unique: dict[Question, list[str]] = {}
    for q in items:
        shared = q.field in COMMON and not any(f.owner.task_id for f in q.known)
        group = q.model_copy(update={"task_ids": ()}) if shared else q
        unique.setdefault(group, []).extend(q.task_ids)
    result = [q.model_copy(update={"task_ids": tuple(dict.fromkeys(ids))}) for q, ids in unique.items()]
    texts = [q.text for q in result]
    for index, question in enumerate(result):
        if texts.count(question.text) > 1:
            related = tuple(t for t in plan.tasks if t.task_id in question.task_ids)
            area = next((r.description for r in plan.regions if r.region_id == question.region_id
                         and meaningful(r.description)), None)
            text = distinguish(question.text, related, question.station_id, question.imaging_id, area)
            result[index] = question.model_copy(update={"text": text})
    return tuple(sorted(result, key=lambda q: q.kind == "missing"))


NOTICES = {"not_recorded": "参数库未收录", "formula_unavailable": "计算能力或公式接口尚未就绪",
           "not_connected": "数据源尚未接入", "service_error": "服务异常，请稍后重试"}


def _outcome(questions: tuple[Question, ...], decision: Decision) -> Outcome:
    errors = tuple(dict.fromkeys(k for k in decision.obstacles if k in NOTICES and k != "not_recorded"))
    if errors:
        return Outcome(status="error", reasons=errors)
    reasons = list(dict.fromkeys(decision.obstacles))
    fields = tuple(dict.fromkeys(q.field for q in questions if q.kind == "missing"))
    if fields:
        reasons.append("requirement_missing")
    if any(q.kind == "conflict" for q in questions):
        reasons.append("condition_conflict")
    if any(q.kind == "review" for q in questions):
        reasons.append("condition_review")
    status = "partial" if "not_recorded" in reasons else "clarify" if reasons else "ok"
    return Outcome(status=status, reasons=tuple(reasons), missing_fields=fields)


def check_requirements(plan: Solution, decision: Decision, *, catalog: Catalog | None = None) -> Report:
    model = type(plan) if isinstance(plan, Solution) else Solution
    plan = model.model_validate(plan, context=catalog)
    decision = Decision.model_validate(decision)
    targets = {t.task_id: t for t in decision.targets}
    if len(targets) != len(decision.targets) or not targets.keys() <= {t.task_id for t in plan.tasks}:
        raise ValueError("决策任务重复或不存在")
    facts = facts_of(plan)
    issues = conflicts(facts)
    questions: list[Question] = []
    checks = []
    observed = list(issues)
    for task in plan.tasks:
        branch = task.subtype if task.subtype in RULES[task.task_type] else "unspecified"
        target = targets.get(task.task_id) or Target(task_id=task.task_id, branch=branch)
        if branch != "unspecified" and target.branch != branch:
            raise ValueError("决策分支与任务类型不一致")
        if target.station_id and not any(s.station_id == target.station_id and any(
                e.task_id == target.task_id for e in s.executions) for s in plan.stations):
            raise ValueError("指定工位未执行该任务")
        items, check, reviews = _collect(plan, task, target, decision, facts)
        observed.extend(reviews)
        questions.extend(items)
        checks.append(check)
    for key, absent in (("workpiece", not plan.workpieces), ("task", not plan.tasks)):
        if absent:
            questions.append(Question(field=key, kind="missing", stage=decision.stage,
                                      reason="尚无目标", text=f"请说明{LABEL[key]}。"))
    for obstacle in decision.obstacles:
        if obstacle.startswith("brand_"):
            questions.append(Question(field="brand", kind="brand", stage=decision.stage,
                                      reason=obstacle, text="请确认品牌全称或规范英文名，避免选错厂商。"))
    ordered = _deduplicate(questions, plan)
    outcome = _outcome(ordered, decision)
    return Report(decision=decision, sufficient=not ordered, can_proceed=outcome.status == "ok",
                  outcome=outcome, tasks=tuple(checks), questions=ordered, issues=tuple(dict.fromkeys(observed)),
                  confirmed=tuple(f for f in facts if f.requirement.state == "confirmed"),
                  notices=tuple(NOTICES[k] for k in decision.obstacles if k in NOTICES))
