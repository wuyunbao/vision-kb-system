"""受控文本检索。候选没有发布权限，显示前逐条回查授权原文。"""

from dataclasses import dataclass, field, replace

from .brands import BrandIndex
from .candidates import Candidate, SourceKey, VectorRecall
from .catalog import QueryContext, safe_label
from .contracts import DocRef, EvidenceRef, FragmentHit, RetrievalRequest, RetrievalResult
from .knowledge_catalog import Entry, KnowledgeCatalog, KnowledgeDocument, verified_entries
from .lightrag_adapter import GraphError
from .manual_catalog import ManualCatalog
from .manual_index import Graphs, applicable, focused, recall as graph_recall
from .manual_images import attach_pictures, manual_targets, read_pictures, representatives
from .manual_targets import explicit_entry, manual_titles, numbers, version_query, versions, within_location, location_query, section_label
from .reranking import Scored, Scorer
from .retrieval_policy import RetrievalPolicy
from .text_matching import LocalTerms, Recall, permitted_terms, relevance, supports
from .vector_recall import DenseRecall, request_channels

_NOTICE = "当前使用本地词项匹配，未启用语义向量重排或图谱召回。"


@dataclass(frozen=True, slots=True)
class Scope:
    brands: frozenset[str]
    categories: frozenset[str]
    manual: bool
    picture_query: str | None = None
    titles: frozenset[str] | None = None

    def accepts(self, d: KnowledgeDocument) -> bool:
        if self.manual and (d.kind != "manual" or self.titles is not None and d.title not in self.titles):
            return False
        if self.categories and not self.categories.intersection(d.category_ids):
            return False
        if d.applicability == "general":
            return not d.brand_ids
        if d.applicability == "unknown":
            return not (self.brands or self.categories or d.brand_ids)
        return (d.applicability == "specific" and bool(d.brand_ids or d.category_ids)
                and (not self.brands or bool(self.brands.intersection(d.brand_ids))))


def _label(d: KnowledgeDocument, names: dict[str, str]) -> str:
    if d.applicability == "general":
        label = "通用知识，不证明具体品牌或型号能力"
    elif d.applicability == "specific":
        label = "专属资料 " + "、".join(names[b] for b in d.brand_ids)
    else:
        label = "适用范围未确认"
    if d.category_ids:
        label += " 品类 " + "、".join(d.category_ids)
    return ("仅限本案例 " if d.kind == "case" else "") + label


@dataclass(frozen=True, slots=True)
class Channels:
    text: Recall
    vector: VectorRecall | None
    graph: Graphs
    scorer: Scorer | None
    policy: RetrievalPolicy | None = None
    pictures: bool = False


@dataclass(slots=True)
class Selection:
    rows: list[Entry]
    graph_only: set[str]
    degraded: bool = False
    failures: set[str] = field(default_factory=set)
    multi: bool = False
    scores: dict[str, float] = field(default_factory=dict)
    scored: bool = False
    clarify: bool = False


def _snapshot(catalog: KnowledgeCatalog, ctx: QueryContext, scope: Scope, names: dict[str, str],
              query: set[str], result: Selection, channels: Channels) -> tuple[dict[SourceKey, Entry], Channels]:
    entries: dict[SourceKey, Entry] = {}
    evidence: dict[str, set[SourceKey]] = {}
    visible = tuple(e for e in catalog.read(ctx) if e.accessible(ctx) and scope.accepts(e.document)
                    and all(b in names for b in e.document.brand_ids))
    valid = verified_entries(catalog, ctx, visible)
    for e in visible:
        if e not in valid:
            result.degraded |= any(relevance(query, e))
            continue
        source = SourceKey.of(e)
        entries[source] = e
        evidence.setdefault(source.evidence_id, set()).add(source)
    unique = {s: e for s, e in entries.items() if len(evidence[s.evidence_id]) == 1}
    if scope.picture_query:
        scope = replace(scope, titles=manual_titles(scope.picture_query, {e.document.title for e in unique.values()}))
        unique = versions({s: e for s, e in unique.items() if scope.accepts(e.document)}, scope.picture_query)
    graph = applicable(channels.graph, catalog, ctx, scope, names, unique)
    result.multi = graph is not None or channels.vector is not None
    return unique, replace(channels, graph=graph)


def _text(question: str, query: set[str], recall: Recall, allowed: tuple[Entry, ...],
          result: Selection) -> list[Candidate]:
    if not query:
        return []
    scores = {}
    snapshot = frozenset(allowed)
    for entry in recall.candidates(question, allowed):
        if entry not in snapshot:
            result.degraded |= any(e.fragment.fragment_id == entry.fragment.fragment_id for e in allowed)
            continue
        score = relevance(query, entry)
        if any(score):
            scores[SourceKey.of(entry)] = score
    ordered = sorted(scores, key=lambda key: key.fragment_id)
    ordered.sort(key=lambda key: scores[key], reverse=True)
    return [Candidate(source=source, channel="text", rank=i) for i, source in enumerate(ordered, 1)]


def _narrow(catalog: KnowledgeCatalog, ctx: QueryContext, entries: dict[SourceKey, Entry],
            result: Selection) -> None:
    # 回调之间只能缩小授权范围，已经移除的成员即使重新获权也不再加入。
    current = set(catalog.read(ctx))
    valid = verified_entries(catalog, ctx, tuple(e for e in entries.values() if e in current))
    for key in tuple(entries):
        if entries[key] not in valid:
            del entries[key]
            result.degraded = True


def _collect(question: str, query: set[str], channels: Channels, ctx: QueryContext, catalog: KnowledgeCatalog,
             entries: dict[SourceKey, Entry], result: Selection) -> list[Candidate]:
    allowed = tuple(sorted(entries.values(), key=lambda e: e.fragment.fragment_id))
    items = []
    try:
        items.extend(_text(question, query, channels.text, allowed, result))
        if channels.pictures and type(channels.text) is LocalTerms:
            wanted = numbers(question)
            rank = 1 if wanted else len(items) + 1
            items.extend(Candidate(channel="text", source=SourceKey.of(e), rank=rank)
                         for e in allowed if wanted.intersection(numbers(e.fragment.text)) or explicit_entry(question, e))
    except Exception:
        result.failures.add("text_unavailable")
    if channels.vector is not None:
        _narrow(catalog, ctx, entries, result)
        allowed = tuple(sorted(entries.values(), key=lambda e: e.fragment.fragment_id))
        try:
            vectors = tuple(channels.vector.candidates(question, allowed))
            if not all(isinstance(v, Candidate) and v.channel == "vector" for v in vectors):
                raise ValueError("向量通道返回格式错误")
            checked = [Candidate.model_validate(v.model_dump()) for v in vectors]
            for candidate in checked:
                if candidate.source in entries:
                    items.append(candidate)
                else:
                    result.failures.add("vector_unverified")
        except Exception:
            result.failures.add("vector_unavailable")
    if channels.graph is not None:
        _narrow(catalog, ctx, entries, result)
        try:
            graph, damaged = graph_recall(channels.graph, question, ctx, frozenset(entries))
            items.extend(graph)
            if damaged:
                result.failures.add("graph_unverified")
        except GraphError as exc:
            result.failures.add("graph_" + exc.reason)
        except Exception:
            result.failures.add("graph_unavailable")
    return items


def _rerank(request: RetrievalRequest, scorer: Scorer, selected: dict[SourceKey, Entry],
            result: Selection) -> None:
    scores: dict[SourceKey, float] = {}
    seen: set[SourceKey] = set()
    try:
        rows = scorer.score(request.question, tuple(selected.values()))
        for row in rows:
            if not isinstance(row, Scored) or type(row.source) is not SourceKey:
                raise ValueError("评分来源格式异常")
            # model_copy 不校验更新字段，必须在集合比较前区分页码 1、True 和 1.0。
            source = SourceKey.model_validate(vars(row.source), strict=True)
            if source not in selected or source in seen:
                raise ValueError("评分身份异常")
            seen.add(source)
            if type(row.score) in (float, int) and 0 <= row.score <= 1:
                scores[source] = float(row.score)
    except Exception:
        scores.clear()
    if len(scores) != len(selected):
        result.failures.add("score_unavailable")
        # 不把不完整评分与原有名次混排。显式阈值下只保留核验通过的分数。
        if request.min_score is None:
            return
    result.scored = bool(scores)
    for key in tuple(selected):
        value = scores.get(key)
        if value is None or (request.min_score is not None and value < request.min_score):
            del selected[key]
        else:
            result.scores[key.fragment_id] = value


def _protected(request: RetrievalRequest, catalog: KnowledgeCatalog, ctx: QueryContext, channels: Channels,
               entries: dict[SourceKey, Entry], result: Selection) -> Selection:
    # 已确定目标时不退回近邻。显式阈值仍需可信评分及回调后复核。
    _narrow(catalog, ctx, entries, result)
    if entries and request.min_score is not None and channels.scorer is not None:
        _rerank(request, channels.scorer, entries, result)
        _narrow(catalog, ctx, entries, result)
    result.rows.extend(sorted(entries.values(), key=lambda e: (
        bool(request.brand_filter and not e.document.brand_ids),
        -result.scores.get(e.fragment.fragment_id, 0), e.fragment.fragment_id)))
    result.multi = False
    return result


def _checked(request: RetrievalRequest, catalog: KnowledgeCatalog, ctx: QueryContext,
             scope: Scope, names: dict[str, str], channels: Channels) -> Selection:
    result = Selection([], set(), multi=channels.vector is not None or channels.graph is not None)
    query = permitted_terms(location_query(request.question))
    if query is None:
        return result
    entries, channels = _snapshot(catalog, ctx, scope, names, query, result, channels)
    active = entries
    located = {s: e for s, e in entries.items() if within_location(request.question, e)}
    def refresh() -> set[SourceKey]:
        _narrow(catalog, ctx, active, result)
        return set(active)
    vector, scorer = request_channels(channels.vector, channels.scorer, refresh)
    channels = replace(channels, vector=vector, scorer=scorer)
    if (policy := channels.policy) is not None:
        keys = policy.protected(request.question, query, located)
        if keys == "clarify":
            return Selection([], set(), clarify=True)
        if keys is not None:
            active = {s: entries[s] for s in keys}
            return _protected(request, catalog, ctx, channels, active, result)
    items = _collect(location_query(request.question), query, channels, ctx, catalog, entries, result)
    # 只比较各路名次。相同名次按固定通道次序及稳定 ID 破同分，不混用通道分数。
    order = {"text": 0, "vector": 1, "graph": 2}
    ranks: dict[SourceKey, tuple[int, int, int, str]] = {}
    nongraph = set()
    for item in items:
        # 未校准时，内置最近邻不能单独取得发布资格。其他通道独立提供的依据仍可重排。
        if not policy and item.channel == "vector" and isinstance(channels.vector, DenseRecall) and request.min_score is None:
            continue
        e = entries.get(item.source)
        if e is None or not supports(query, e, semantic=item.channel != "text"):
            continue
        if item.channel != "graph":
            nongraph.add(item.source)
        general = int(bool(scope.brands and not e.document.brand_ids))
        rank = (general, item.rank, order[item.channel], item.source.fragment_id)
        ranks[item.source] = min(rank, ranks.get(item.source, rank))
    selected = {s: entries[s] for s in ranks if s in located}
    if selected:
        _narrow(catalog, ctx, selected, result)
    if selected and channels.scorer is not None:
        active = selected
        _rerank(request, channels.scorer, selected, result)
        _narrow(catalog, ctx, selected, result)
        result.scores = {s.fragment_id: result.scores[s.fragment_id] for s in selected
                         if s.fragment_id in result.scores}
    ordered = sorted(selected, key=ranks.__getitem__)
    if result.scores:
        ordered.sort(key=lambda s: (ranks[s][0], -result.scores[s.fragment_id], s.fragment_id))
    for source in ordered:
        e = entries[source]
        if policy and not policy.admit(request.question, query, e, result.scores.get(source.fragment_id)):
            continue
        result.rows.append(e)
        if source not in nongraph:
            result.graph_only.add(source.fragment_id)
    if isinstance(channels.graph, tuple):
        result.rows = focused(result.rows, query)
    return result


def _groups(rows: list[Entry], names: dict[str, str], limit: int) -> list[list[Entry]]:
    # 先覆盖不同内容，剩余名额再分给同内容的其他文档版本。
    groups: dict[tuple[str, str, str, str], list[Entry]] = {}
    primary = []
    extra = []
    order: dict[tuple[str, str], int] = {}
    for e in rows:
        d, f = e.document, e.fragment
        content = (_label(d, names), f.text.strip())
        key = (*content, d.document_id, d.revision)
        if key not in groups:
            groups[key] = []
            (extra if content in order else primary).append(groups[key])
            order.setdefault(content, len(order))
        groups[key].append(e)
    selected = (primary + extra)[:limit]
    # 名额分配后把同一回答的出处排在一起，使编号与阅读顺序一致。
    return sorted(selected, key=lambda g: order[_label(g[0].document, names), g[0].fragment.text.strip()])


def _assemble(request: RetrievalRequest, ctx: QueryContext, result: Selection,
              names: dict[str, str], groups: list[list[Entry]] | None = None) -> RetrievalResult:
    if result.clarify:
        return RetrievalResult(request_id=ctx.request_id, question=request.question, intent=request.intent,
                               status="clarify", answer="公式编号与计算目标不一致，请确认要按编号查询还是按目标查询。",
                               missing_fields=["formula_target"])
    if result.failures and not result.rows:
        return RetrievalResult.failure(ctx.request_id, request.intent, "unavailable")
    docs: dict[tuple[str, str], DocRef] = {}
    hits: list[FragmentHit] = []
    refs: list[EvidenceRef] = []
    citations: dict[tuple[str, str], list[str]] = {}
    for group in groups if groups is not None else _groups(result.rows, names, request.top_k):
        d, f = group[0].document, group[0].fragment
        doc = DocRef(document_id=d.document_id, revision=d.revision, title=d.title)
        docs[d.document_id, d.revision] = doc
        label = _label(d, names) + section_label(request.question, group)
        ids = []
        for row in group:
            source = row.fragment
            eid = source.evidence_id or source.fragment_id
            ids.append(eid)
            refs.append(EvidenceRef(evidence_id=eid, document_id=d.document_id,
                                    revision=d.revision, anchor=source.anchor, page=source.page, quote=source.text,
                                    completeness="complete", claim=source.text))
            citations.setdefault((label, f.text.strip()), []).append(f"[{len(refs)}]")
        score = result.scores.get(f.fragment_id)
        hits.append(FragmentHit(fragment_id=f.fragment_id, document_id=d.document_id, revision=d.revision,
                                score=score, score_kind="normalized_cosine" if score is not None else None,
                                match="graph" if f.fragment_id in result.graph_only else "text",
                                excerpt=f.text, evidence_ids=ids))
    warnings = ["多通道候选按通道内名次合并，未启用统一向量评分。" if result.multi else _NOTICE]
    if result.scored:
        warnings = ["原文相似度为归一化余弦值，不代表事实正确率。"]
    elif "score_unavailable" in result.failures:
        warnings = ["统一评分不可用，已按原有候选顺序降级。"]
    if result.failures:
        warnings.append("部分检索通道不可用或返回数据无法核验。")
    if result.degraded:
        warnings.append("部分候选未通过原文核对，已排除。")
    lines = [f"【{label}】{text} {''.join(numbers)}" for (label, text), numbers in citations.items()]
    status = ("partial" if result.degraded or result.failures else "ok") if hits else "no_match"
    return RetrievalResult(request_id=ctx.request_id, question=request.question, intent=request.intent,
                           status=status, answer="\n".join(lines) or "知识库未收录",
                           documents=list(docs.values()), evidence=refs, fragments=hits, warnings=warnings)


def _illustrated(request: RetrievalRequest, catalog: KnowledgeCatalog, ctx: QueryContext,
                 result: Selection, names: dict[str, str], pictures: ManualCatalog) -> RetrievalResult:
    entries = {SourceKey.of(e): e for e in result.rows}
    _narrow(catalog, ctx, entries, result)
    rows = read_pictures(pictures, ctx, entries, request.question, lambda: _narrow(catalog, ctx, entries, result))
    _narrow(catalog, ctx, entries, result)
    rows = {r for r in rows if r.link.source in entries}
    targets = manual_targets(request.question, list(entries.values()), rows)
    groups = _groups(targets, names, request.top_k)
    selected = representatives(groups, rows, request.top_k)
    hit = _assemble(request, ctx, result, names, selected)
    return attach_pictures(hit, rows, truncated=sum(map(len, groups)) < len(targets))


def lookup_knowledge(request: RetrievalRequest, brands: BrandIndex, catalog: KnowledgeCatalog,
                     context: QueryContext | None, *, recall: Recall = LocalTerms(),
                     vector: VectorRecall | None = None, graph: Graphs = None,
                     scorer: Scorer | None = None, policy: RetrievalPolicy | None = None,
                     manual_images: ManualCatalog | None = None) -> RetrievalResult:
    """仅 intent=manual 且调用方明确传入 manual_images 时请求配图。"""
    rid = "unavailable"
    try:
        if context is None:
            return RetrievalResult.failure(rid, request.intent, "access_denied")
        ctx = QueryContext(context.request_id, context.scopes, context.batch)
        rid = ctx.request_id
        if request.min_score is not None and scorer is None:
            return RetrievalResult.failure(rid, request.intent, "unavailable")
        if (request.intent not in {"knowledge", "manual", "auto"} or request.model or request.variant_id
                or request.attachment_id or not request.question.strip() or not safe_label(request.question)):
            return RetrievalResult.failure(rid, request.intent, "invalid_request")
        selected = set()
        for value in request.brand_filter:
            match = brands.resolve(value)
            if not match.brand_id:
                return RetrievalResult(request_id=rid, question=request.question, intent=request.intent,
                                       status="clarify", answer="品牌未知或存在歧义，请确认品牌。",
                                       missing_fields=["brand_filter"])
            selected.add(match.brand_id)
        names = {b.brand_id: b.canonical for b in brands.config.brands}
        scope = Scope(frozenset(selected), frozenset(request.category_ids), request.intent == "manual")
        lookup = request
        if manual_images is not None and scope.manual:
            scope = replace(scope, picture_query=request.question)
            lookup = request.model_copy(update={"question": version_query(request.question)})
        channels = Channels(recall, vector, graph, scorer, policy, scope.picture_query is not None)
        result = _checked(lookup, catalog, ctx, scope, names, channels)
        if manual_images is not None and scope.manual and result.rows:
            return _illustrated(request, catalog, ctx, result, names, manual_images)
        return _assemble(request, ctx, result, names)
    except TimeoutError:
        return RetrievalResult.failure(rid, request.intent, "timeout")
    except Exception:
        return RetrievalResult.failure(rid, request.intent, "unavailable")
