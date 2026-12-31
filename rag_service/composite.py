"""请求内顺序执行。目录没有事务令牌，观测到快照变化时整单停止发布。"""
from dataclasses import dataclass, field, replace
from typing import Any

from . import dispatcher
from .catalog import QueryContext
from .case_retrieval import _ref
from .composite_merge import CONFLICT_MESSAGE, CompositeResult, Part, Reference, SourceConflict, index, outcome
from .composite_plan import Clarify, CompositeRequest, Step, plan
from .contracts import ErrorCode, RetrievalRequest, RetrievalResult
from .dispatcher import RetrievalDependencies, _check_result, _public
from .knowledge_catalog import KnowledgeCatalog, MemoryKnowledgeCatalog, verified_entries


@dataclass
class _Guard:
    port: Any
    ctx: QueryContext
    seen: dict[tuple[str, tuple[object, ...]], object] = field(default_factory=dict)
    denied: bool = False
    observe_only: bool = False

    def _observe(self, method: str, ctx: QueryContext, args: tuple[object, ...]) -> Any:
        if self.denied or ctx != self.ctx:
            self.denied = True
            raise PermissionError
        try:
            current = getattr(self.port, method)(ctx, *args)
        except PermissionError:
            self.denied = True
            raise
        # C1 自行维护多轮授权交集，外层只观察明确拒绝，不缓存附件。
        if not self.observe_only and self.seen.setdefault((method, args), current) != current:
            self.denied = True
            raise PermissionError
        return current

    def read(self, ctx: QueryContext, *args: object) -> Any:
        return self._observe("read", ctx, args)

    def original(self, ctx: QueryContext, entry: object) -> Any:
        return self._observe("original", ctx, (entry,))

    def confirm(self) -> None:
        for method, args in self.seen:
            self._observe(method, self.ctx, args)


def _failure(rid: str, code: ErrorCode) -> CompositeResult:
    return CompositeResult(request_id=rid, status="error", error_code=code,
                           message=RetrievalResult.failure(rid, "auto", code).answer)


def _verify_sections(refs: list[Reference], parts: list[Part], catalog: KnowledgeCatalog | None,
                     ctx: QueryContext) -> None:
    needed = {s.id: s for s in refs if s.case_section}
    if not needed:
        return
    if catalog is None:
        raise SourceConflict
    rows = tuple(e for e in catalog.read(ctx)
                 if (e.fragment.evidence_id or e.fragment.fragment_id) in needed and e.accessible(ctx))
    valid = verified_entries(catalog, ctx, rows)
    for uid, ref in needed.items():
        matches = [e for e in valid if (e.fragment.evidence_id or e.fragment.fragment_id) == uid]
        if len(matches) != 1:
            raise SourceConflict
        source = _ref(matches[0])
        if not any(source in parts[n - 1].result.evidence and parts[n - 1].result.intent == "case"
                   for n in ref.parts):
            raise SourceConflict


def _execute(steps: list[Step], ctx: QueryContext, deps: RetrievalDependencies) -> CompositeResult:
    guards = {name: _Guard(getattr(deps, name), ctx, observe_only=name in {"attachments", "originals"})
              for name in ("products", "knowledge", "manual_images", "cases", "case_pictures",
                           "attachments", "originals") if getattr(deps, name) is not None}
    local = replace(deps, **guards)
    # 仅精确类型的冻结快照使用原有批量原文核验。动态端口始终逐次观察。
    if type(deps.knowledge) is MemoryKnowledgeCatalog:
        if any(s.intent in {"case", "manual", "knowledge"} for s in steps):
            guards["knowledge"].read(ctx)
        local = replace(local, knowledge=deps.knowledge)
    parts: list[Part] = []
    for step in steps:
        q = step.request
        routed = q.model_copy(update={"intent": step.intent})
        try:
            hit = dispatcher.retrieve(q, ctx, local)
        except TimeoutError:
            hit = RetrievalResult.failure(ctx.request_id, step.intent, "timeout")
        if any(g.denied for g in guards.values()) or hit.error_code == "access_denied":
            return _failure(ctx.request_id, "access_denied")
        if hit.error_code == "invalid_request":
            return _failure(ctx.request_id, "invalid_request")
        checked = _check_result(hit, routed, ctx)
        parts.append(Part(result=checked, top_k=q.top_k, min_score=q.min_score, mode=q.mode))
    status, notes, fields = outcome(parts)
    if status == "error":
        return _failure(ctx.request_id, "unavailable")
    refs = index(parts)
    _verify_sections(refs, parts, local.knowledge, ctx)
    for guard in guards.values():
        guard.confirm()
    result = CompositeResult(request_id=ctx.request_id, status=status, parts=parts,
                             warnings=notes, missing_fields=fields, sources=refs)
    return CompositeResult.model_validate_json(result.model_dump_json(warnings="error"))


def retrieve_composite(request: RetrievalRequest | CompositeRequest, context: QueryContext | None,
                       dependencies: RetrievalDependencies) -> CompositeResult:
    """自然语言用 RetrievalRequest，明确有序计划用 CompositeRequest。"""
    try:
        if not isinstance(context, QueryContext):
            raise ValueError
        ctx = QueryContext(context.request_id, context.scopes, context.batch)
        if not _public(ctx.request_id, None):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        return _failure("unavailable", "access_denied")
    try:
        queries = request.queries if type(request) is CompositeRequest else [request]
        if not isinstance(queries, (tuple, list)):
            return _failure("unavailable", "invalid_request")
        for q in queries:
            key = q.get("attachment_id") if isinstance(q, dict) else getattr(q, "attachment_id", None)
            if key and (not isinstance(key, str) or not _public(ctx.request_id, key)):
                fallback = "redacted" if key == "unavailable" else "unavailable"
                return _failure(fallback, "invalid_request")
        steps = plan(request, dependencies.brands)
    except Clarify as exc:
        return CompositeResult(request_id=ctx.request_id, status="clarify",
                               missing_fields=[exc.field], warnings=[exc.prompt])
    except (ValueError, TypeError, AttributeError):
        return _failure(ctx.request_id, "invalid_request")
    try:
        return _execute(steps, ctx, dependencies)
    except PermissionError:
        return _failure(ctx.request_id, "access_denied")
    except SourceConflict:
        return CompositeResult(request_id=ctx.request_id, status="error", error_code="internal",
                               message=CONFLICT_MESSAGE)
    except ValueError:
        return _failure(ctx.request_id, "internal")
    except Exception:
        return _failure(ctx.request_id, "unavailable")
