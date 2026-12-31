"""分项结果保留局部引用。公开索引按首次出现排序，序号从 1 开始。"""
from collections.abc import Iterator
from typing import Literal, Self

from pydantic import Field, model_validator

from .composite_plan import LIMIT
from .contracts import Contract, ErrorCode, EvidenceRef, ResourceId, RetrievalResult, Revision, Score, Text
from .dispatcher import _public

Kind = Literal["product", "variant", "document", "fragment", "case", "resource", "link", "evidence"]
Status = Literal["ok", "partial", "clarify", "no_match", "error"]
CONFLICT_MESSAGE = "来源身份或版本冲突，无法安全发布本次结果。"


class SourceConflict(ValueError):
    """同一稳定标识下的事实不一致。"""


class Part(Contract):
    top_k: int = Field(ge=1, le=50)
    min_score: Score | None
    mode: Literal["local", "global", "hybrid", "naive", "mix"]
    result: RetrievalResult

    @model_validator(mode="after")
    def safe(self) -> Self:
        values: list[object] = [self.result.model_dump()]
        while values:
            value = values.pop()
            if isinstance(value, dict):
                values.extend(value.values())
            elif isinstance(value, list):
                values.extend(value)
            elif isinstance(value, str) and value and not _public(value, None):
                raise ValueError("分项内容不可公开")
        return self


class Reference(Contract):
    kind: Kind
    id: ResourceId
    revision: Revision | None = None
    parts: list[int]
    case_section: Text | None = None


def _claims(parts: list[Part], ref: Reference, current: EvidenceRef) -> None:
    # B2 引用章节名，知识通道引用整段正文。章节还须在发布前回查原文。
    claims: dict[str, set[str]] = {}
    for n in ref.parts:
        r = parts[n - 1].result
        e = next(x for x in r.evidence if x.evidence_id == ref.id)
        if e.model_dump(exclude={"claim"}) != current.model_dump(exclude={"claim"}):
            raise SourceConflict(CONFLICT_MESSAGE)
        claims.setdefault(r.intent, set()).add(e.claim)
    if (set(claims) != {"case", "knowledge"} or not current.quote or current.completeness != "complete"
            or claims["knowledge"] != {current.quote} or len(claims["case"]) != 1):
        raise SourceConflict(CONFLICT_MESSAGE)
    ref.case_section = next(iter(claims["case"]))


def _facts(r: RetrievalResult) -> Iterator[tuple[Kind, str, str | None, object]]:
    for p in r.products:
        yield "product", p.product_id, None, (p.brand, p.model)
        for v in p.variant_ids:
            yield "variant", v, None, p.product_id
    for d in r.documents:
        yield "document", d.document_id, d.revision, d.title
    for f in r.fragments:
        yield "fragment", f.fragment_id, None, (f.document_id, f.revision, f.excerpt)
    for c in r.cases:
        yield "case", c.case_id, None, (c.title, c.role, c.solution_revision)
    for i in r.images:
        targets = {link.target_id for link in i.associations}
        scoped = r.intent in {"manual", "case"} and bool(targets)
        for a in i.resources:
            # B1/B2 的共享标记随本次可见的片段或案例集合变化。
            derived = scoped and a.shared == (len(targets) > 1)
            yield "resource", a.asset_id, a.revision, a.model_dump(exclude={"shared"} if derived else set())
        for link in i.associations:
            yield "link", link.link_id, None, (link.model_dump(exclude={"evidence_ids"}), set(link.evidence_ids))
    for e in r.evidence:
        yield "evidence", e.evidence_id, None, e


def index(parts: list[Part]) -> list[Reference]:
    refs: dict[tuple[Kind, str, str | None], Reference] = {}
    facts: dict[tuple[Kind, str, str | None], object] = {}
    for n, part in enumerate(parts, 1):
        for kind, uid, version, fact in _facts(part.result):
            key = kind, uid, version
            if key not in refs:
                facts[key] = fact
                refs[key] = Reference(kind=kind, id=uid, revision=version, parts=[])
            refs[key].parts.append(n)
            if facts[key] != fact or refs[key].case_section:
                if not isinstance(fact, EvidenceRef):
                    raise SourceConflict(CONFLICT_MESSAGE)
                _claims(parts, refs[key], fact)
    return list(refs.values())


def outcome(parts: list[Part]) -> tuple[Status, list[str], list[str]]:
    states = {p.result.status for p in parts}
    if any(p.result.error_code in {"access_denied", "invalid_request"} for p in parts):
        return "error", [], []
    notes, fields = [], []
    for n, part in enumerate(parts, 1):
        r = part.result
        if r.status != "ok":
            reason = "、".join(r.warnings) if r.status == "partial" else r.answer
            notes.append(f"第{n}项（{r.status}）{reason}")
            fields.extend(r.missing_fields)
    if states == {"ok"}:
        return "ok", [], []
    if states & {"ok", "partial"}:
        return "partial", notes, list(dict.fromkeys(fields))
    if "error" in states:
        return "error", [], []
    if "clarify" in states:
        return "clarify", notes, list(dict.fromkeys(fields))
    return "no_match", notes, []


class CompositeResult(Contract):
    request_id: ResourceId
    status: Status
    parts: list[Part] = Field(default_factory=list, max_length=LIMIT)
    sources: list[Reference] = Field(default_factory=list)
    warnings: list[Text] = Field(default_factory=list)
    missing_fields: list[Text] = Field(default_factory=list)
    error_code: ErrorCode | None = None
    message: str = ""

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not _public(self.request_id, None):
            raise ValueError("请求标识不安全")
        if self.error_code:
            safe = RetrievalResult.failure(self.request_id, "auto", self.error_code)
            conflict = self.error_code == "internal" and self.message == CONFLICT_MESSAGE
            if self.status != "error" or (not conflict and self.message != safe.answer) or any(
                (self.parts, self.sources, self.warnings, self.missing_fields)
            ):
                raise ValueError("错误结果不可带业务数据")
            return self
        if self.status == "error" or self.message:
            raise ValueError("错误状态不一致")
        if not self.parts:
            if self.status != "clarify" or self.sources or not self.warnings or not self.missing_fields:
                raise ValueError("空计划只能用于澄清")
            if not all(_public(v, None) for v in self.warnings + self.missing_fields):
                raise ValueError("澄清内容不安全")
            return self
        if self.sources != index(self.parts) or outcome(self.parts) != (self.status, self.warnings, self.missing_fields):
            raise ValueError("来源索引或状态不一致")
        for part in self.parts:
            r = part.result
            if r.intent == "auto" or (r.intent == "upload" and len(self.parts) != 1):
                raise ValueError("无效的分项意图")
            if r.request_id != self.request_id:
                raise ValueError("分项不属于当前请求")
        return self
