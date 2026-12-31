"""一版方案内的结构与引用校验，不推断工位、硬件或业务依赖。"""
from graphlib import CycleError, TopologicalSorter
from typing import Literal, Self

from pydantic import ValidationInfo, model_validator

if __package__:
    from .selection_catalog import Catalog, ProductRef
    from .selection_facts import (Basis, Contract, Evidence, Id, ModelMention, Requirement, Revision, Text, Verification, meaningful, register_evidence)
else:
    from selection_catalog import Catalog, ProductRef
    from selection_facts import (Basis, Contract, Evidence, Id, ModelMention, Requirement, Revision, Text, Verification, meaningful, register_evidence)


def _unique(ids: tuple[str, ...]) -> None:
    if len(set(ids)) != len(ids):
        raise ValueError("同类身份或引用重复")


class Version(Contract):
    solution_id: Id
    revision: Revision


class Workpiece(Contract):
    workpiece_id: Id
    name: Text
    shape: Text | None = None
    material: Text | None = None
    surface: Text | None = None
    motion: Text | None = None
    sources: tuple[Basis, ...] = ()
    requirements: tuple[Requirement, ...] = ()


class Region(Contract):
    region_id: Id
    workpiece_id: Id
    description: Text
    direction: Text | None = None
    extent: Text | None = None


class Dependency(Contract):
    upstream_task_id: Id
    output: Text
    basis: Basis
    condition: Text | None = None


class Task(Contract):
    version: Version
    task_id: Id
    task_type: Literal["detection", "localization", "recognition"]
    subtype: Text
    workpiece_id: Id
    region_ids: tuple[Id, ...] = ()
    outputs: tuple[Text, ...] = ()
    requirements: tuple[Requirement, ...] = ()
    dependencies: tuple[Dependency, ...] = ()
    sources: tuple[Basis, ...] = ()
    verification: Verification = "pending"


class Execution(Contract):
    task_id: Id
    region_ids: tuple[Id, ...]


class Station(Contract):
    version: Version
    station_id: Id
    executions: tuple[Execution, ...] = ()
    slot_ids: tuple[Id, ...] = ()
    trigger_condition: Text | None = None


class EquipmentSlot(Contract):
    version: Version
    slot_id: Id
    role: Text
    adoption: Literal["selected", "alternative", "optional", "required_pending"]
    selection: ProductRef | None = None
    mentions: tuple[ModelMention, ...] = ()

    @model_validator(mode="after")
    def adoption_valid(self) -> Self:
        if self.adoption == "selected" and self.selection is None:
            raise ValueError("采用设备必须锁定规格")
        if self.adoption == "required_pending" and self.selection is not None:
            raise ValueError("必要未定型设备不得冒充已选规格")
        return self


class Contribution(Contract):
    version: Version
    slot_id: Id
    task_id: Id
    role: Text
    station_id: Id | None = None
    region_ids: tuple[Id, ...] = ()
    trigger_condition: Text | None = None
    verification: Verification
    basis: Basis


class Pairing(Contract):
    version: Version
    main_slot_id: Id
    accessory_slot_id: Id
    basis: Basis


class Solution(Contract):
    version: Version
    phase: Literal["draft", "confirmed"] = "draft"
    workpieces: tuple[Workpiece, ...] = ()
    regions: tuple[Region, ...] = ()
    tasks: tuple[Task, ...] = ()
    stations: tuple[Station, ...] = ()
    slots: tuple[EquipmentSlot, ...] = ()
    contributions: tuple[Contribution, ...] = ()
    pairings: tuple[Pairing, ...] = ()
    requirements: tuple[Requirement, ...] = ()
    mentions: tuple[ModelMention, ...] = ()

    @model_validator(mode="after")
    def consistent(self, info: ValidationInfo) -> Self:
        for group in (self.tasks, self.stations, self.slots, self.contributions, self.pairings):
            if any(item.version != self.version for item in group):
                raise ValueError("禁止跨方案或跨版本关联")
        _unique(tuple(w.workpiece_id for w in self.workpieces))
        _unique(tuple(r.region_id for r in self.regions))
        _unique(tuple(t.task_id for t in self.tasks))
        _unique(tuple(s.station_id for s in self.stations))
        _unique(tuple(s.slot_id for s in self.slots))
        tasks = {t.task_id: t for t in self.tasks}
        slots = {s.slot_id: s for s in self.slots}
        self._check_tasks(tasks)
        evidence = self._check_facts()
        self._check_slots(slots, info.context, evidence)
        self._check_stations(tasks, slots)
        self._check_links(tasks, slots)
        return self

    def _check_tasks(self, tasks: dict[str, Task]) -> None:
        owners = {w.workpiece_id for w in self.workpieces}
        regions = {r.region_id: r.workpiece_id for r in self.regions}
        if not set(regions.values()) <= owners:
            raise ValueError("目标部位引用未知工件")
        graph: TopologicalSorter[str] = TopologicalSorter()
        for task in self.tasks:
            _unique(task.region_ids)
            _unique(task.outputs)
            if task.workpiece_id not in owners or any(regions.get(r) != task.workpiece_id for r in task.region_ids):
                raise ValueError("任务工件或部位归属无效")
            if task.verification == "verified" and (not task.region_ids or not task.outputs or not any(
                    src.source != "assumption" for src in task.sources)):
                raise ValueError("已确认任务需要目标部位、输出和来源")
            if self.phase == "confirmed" and task.verification != "verified":
                raise ValueError("任务未核验")
            seen = set()
            for link in task.dependencies:
                if self.phase == "confirmed" and link.basis.source == "assumption":
                    raise ValueError("假设不能确认任务依赖")
                key = (link.upstream_task_id, link.output)
                upstream = tasks.get(link.upstream_task_id)
                if key in seen or upstream is None or not meaningful(link.output) or link.output not in upstream.outputs:
                    raise ValueError("上游任务输出不存在或重复")
                graph.add(task.task_id, upstream.task_id)
                seen.add(key)
        try:
            graph.prepare()
        except CycleError:
            raise ValueError("任务不能自依赖或循环依赖") from None

    def _check_facts(self) -> dict[str, Evidence]:
        evidence: dict[str, Evidence] = {}
        bases = [src for owner in (*self.workpieces, *self.tasks) for src in owner.sources]
        for owner in (self, *self.workpieces, *self.tasks):
            for fact in owner.requirements:
                if self.phase == "confirmed" and fact.state == "conflict":
                    raise ValueError("需求冲突尚未解除")
                bases.append(fact.basis)
        bases.extend(dep.basis for task in self.tasks for dep in task.dependencies)
        bases.extend(link.basis for link in (*self.contributions, *self.pairings))
        bases.extend(m.basis for item in (self, *self.slots) for m in item.mentions)
        for basis in bases:
            if basis.evidence is not None:
                register_evidence(evidence, basis.evidence)
        return evidence

    def _check_slots(self, slots: dict[str, EquipmentSlot], catalog: object,
                     evidence: dict[str, Evidence]) -> None:
        for slot in self.slots:
            if slot.selection is not None:
                if not isinstance(catalog, Catalog):
                    raise ValueError("锁定规格须通过受信目录核验")
                product, variant = catalog.verify(slot.selection)
                for source in (*product.sources, *variant.sources):
                    register_evidence(evidence, source)
        links = set()
        for pair in self.pairings:
            if self.phase == "confirmed" and pair.basis.source == "assumption":
                raise ValueError("假设不能确认实际配接")
            edge = (pair.main_slot_id, pair.accessory_slot_id)
            if edge in links or edge[0] == edge[1]:
                raise ValueError("配接重复或自连")
            if any(i not in slots or slots[i].adoption != "selected" for i in edge):
                raise ValueError("实际配接双方必须已采用")
            links.add(edge)

    def _check_stations(self, tasks: dict[str, Task], slots: dict[str, EquipmentSlot]) -> None:
        executed: set[str] = set()
        configured: set[str] = set()
        for station in self.stations:
            _unique(station.slot_ids)
            _unique(tuple(e.task_id for e in station.executions))
            if not set(station.slot_ids) <= slots.keys():
                raise ValueError("工位配置了不存在的设备位")
            if self.phase == "confirmed" and (not station.executions or not station.slot_ids):
                raise ValueError("已确认工位缺少任务或设备")
            configured.update(station.slot_ids)
            for execution in station.executions:
                _unique(execution.region_ids)
                task = tasks.get(execution.task_id)
                if not task or not execution.region_ids or not set(execution.region_ids) <= set(task.region_ids):
                    raise ValueError("工位执行范围超出任务目标")
                executed.add(execution.task_id)
        if self.phase == "confirmed":
            selected = {s.slot_id for s in self.slots if s.adoption == "selected"}
            if not tasks or executed != tasks.keys() or not selected or not selected <= configured:
                raise ValueError("方案缺少任务执行或采用设备的工位归属")
            if any(s.adoption == "required_pending" for s in self.slots):
                raise ValueError("必要设备尚未定型")

    def _check_links(self, tasks: dict[str, Task], slots: dict[str, EquipmentSlot]) -> None:
        stations = {s.station_id: s for s in self.stations}
        ranges = {(s.station_id, e.task_id): set(e.region_ids) for s in self.stations for e in s.executions}
        covered: set[tuple[str, str]] = set()
        work: set[tuple[str, str, str]] = set()
        seen = set()
        for link in self.contributions:
            _unique(link.region_ids)
            key = (link.station_id, link.slot_id, link.task_id, frozenset(link.region_ids), link.role,
                   link.trigger_condition)
            if key in seen or link.slot_id not in slots or link.task_id not in tasks:
                raise ValueError("设备参与关系重复或引用不存在")
            seen.add(key)
            allowed = set(tasks[link.task_id].region_ids)
            if link.station_id is not None:
                station = stations.get(link.station_id)
                if station is None or link.slot_id not in station.slot_ids or (link.station_id, link.task_id) not in ranges:
                    raise ValueError("工位未配置该设备或未执行该任务")
                allowed &= ranges[link.station_id, link.task_id]
            if not set(link.region_ids) <= allowed:
                raise ValueError("设备区域超出任务和工位范围")
            if link.verification == "verified":
                if not link.station_id or not link.region_ids or slots[link.slot_id].adoption != "selected":
                    raise ValueError("确认参与须有实际工位、负责部位及已选设备")
                if link.basis.source == "assumption":
                    raise ValueError("假设不能确认设备职责")
                covered.add((link.station_id, link.slot_id))
                work.update((link.station_id, link.task_id, r) for r in link.region_ids)
            elif self.phase == "confirmed":
                raise ValueError("尚有未核验职责")
        if self.phase == "confirmed":
            if any((sid, tid, r) not in work for (sid, tid), regions in ranges.items() for r in regions):
                raise ValueError("工位执行部位缺少设备职责")
            targets = {(tid, area) for _, tid, area in work}
            if any((t.task_id, r) not in targets
                   for t in self.tasks for r in t.region_ids):
                raise ValueError("任务有未覆盖部位")
            for station in self.stations:
                if not any((station.station_id, i) in covered for i in station.slot_ids):
                    raise ValueError("已确认工位没有有效设备职责")
                if any(slots[i].adoption == "selected" and (station.station_id, i) not in covered
                       for i in station.slot_ids):
                    raise ValueError("共享设备须分别明确各工位职责")
