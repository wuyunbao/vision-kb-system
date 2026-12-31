"""把同字节资源投影为独立核验的事实，便于多次读取时按来源取交集。"""

import re
from collections import defaultdict
from dataclasses import dataclass, replace

from .brands import BrandIndex
from .candidates import SourceKey
from .case_catalog import Case, CaseAsset, CaseSnapshot, MemoryCases, MemoryPictures, Owner, public
from .case_images import Picture, resolve
from .case_retrieval import Access, _allowed
from .catalog import Asset, MemoryCatalog, QueryContext, Snapshot, Source
from .images import Mapping, _resolve
from .knowledge_catalog import Entry, verified_entries
from .knowledge_retrieval import Scope
from .manual_catalog import ManualAsset, ManualSnapshot
from .manual_images import Binding, _resolve as resolve_manual, _visible
from .manual_targets import _steps
from .original_catalog import OriginalFile, OriginalSnapshot
from .retrieval import Candidate, _model_key


@dataclass(frozen=True, slots=True)
class Filters:
    scope: Scope
    model: str | None
    variant: str | None


@dataclass(frozen=True, slots=True)
class Drawing:
    mapping: Mapping
    candidate: Candidate

    def identity(self) -> "Drawing":
        m, c = self.mapping, self.candidate
        return Drawing(replace(m, link=replace(m.link, sources=())),
                       Candidate(replace(c.product, sources=()), c.canonical,
                                 tuple(replace(v, sources=()) for v in c.variants)))


@dataclass(frozen=True, slots=True)
class Citation:
    entry: Entry
    picture: Binding | Picture
    case: Case | None = None


@dataclass(frozen=True, slots=True)
class Origin:
    asset: Asset | ManualAsset | CaseAsset
    source: Source


Fact = Drawing | Citation | Origin


def intersect(previous: set[Fact], current: set[Fact]) -> set[Fact]:
    """同一映射可有多行证据。分别收缩各对象的证据，不能用新行替代已撤权的行。"""
    result = previous & current
    old = defaultdict(list)
    for item in previous:
        if isinstance(item, Drawing):
            old[item.identity()].append(item)
    for item in current - previous:
        if not isinstance(item, Drawing):
            continue
        for prior in old[item.identity()]:
            m, c = item.mapping, item.candidate
            links = tuple(x for x in m.link.sources if x in prior.mapping.link.sources)
            products = tuple(x for x in c.product.sources if x in prior.candidate.product.sources)
            if not links or not products:
                continue
            variants = tuple(replace(v, sources=tuple(x for x in v.sources if x in before.sources))
                             for v, before in zip(c.variants, prior.candidate.variants, strict=True))
            if any(not v.sources for v in variants):
                continue
            result.add(Drawing(replace(m, link=replace(m.link, sources=links)),
                               Candidate(replace(c.product, sources=products), c.canonical, variants)))
    return result


def newest(revisions: set[str]) -> str | None:
    if len(revisions) == 1:
        return next(iter(revisions))
    if not all(re.fullmatch(r"[vV]?[0-9]+(?:\.[0-9]+)*", v) for v in revisions):
        return None
    ranks = {v: tuple(map(int, v.lstrip("vV").split("."))) for v in revisions}
    best = max(ranks.values())
    winners = [v for v in ranks if ranks[v] == best]
    return winners[0] if len(winners) == 1 else None


def _versions(data: Snapshot, s: OriginalSnapshot, ctx: QueryContext,
              origins: set[Origin]) -> dict[str, str | None]:
    # 同一 CSV 的版本由授权目录决定，不能随上传文件或用户指定的规格变化。
    revisions = defaultdict(set)
    for item in (*data.products, *data.variants, *data.links):
        if getattr(item, "verification", "verified") == "pending":
            continue
        for src in item.sources:
            revisions[src.document_id].add(src.revision)
    for row in origins:
        revisions[row.source.document_id].add(row.source.revision)
    for doc in s.knowledge.documents:
        if doc.visible(ctx):
            revisions[doc.document_id].add(doc.revision)
    return {key: newest(values) for key, values in revisions.items()}


def _current_sources(data: Snapshot, ctx: QueryContext, latest: dict[str, str | None]) -> Snapshot:

    def keep(sources: tuple[Source, ...]) -> tuple[Source, ...]:
        return tuple(x for x in sources if latest.get(x.document_id) == x.revision)

    products = tuple(replace(p, sources=keep(p.sources)) for p in data.products)
    variants = tuple(replace(v, sources=keep(v.sources)) for v in data.variants)
    links = tuple(replace(l, sources=keep(l.sources)) for l in data.links
                  if not l.sources or keep(l.sources) or l.verification == "conflict"
                  and any(latest.get(x.document_id) is None for x in l.sources))
    return MemoryCatalog(Snapshot(products, variants, data.assets, links)).read(ctx)


def _drawings(data: Snapshot, brands: BrandIndex, filters: Filters) -> set[Fact]:
    products = defaultdict(set)
    variants = defaultdict(set)
    for p in data.products:
        products[p.product_id].add(p)
    for v in data.variants:
        variants[v.variant_id].add(v)
    result: set[Fact] = set()
    for row in _resolve(data):
        link = row.link
        if link.verification != "verified" or link.extent not in {"model", "variant"}:
            continue
        if len(products[link.product_id]) != 1:
            continue
        p = next(iter(products[link.product_id]))
        if filters.model and _model_key(p.model_raw) != _model_key(filters.model):
            continue
        if filters.scope.brands and p.brand_id not in filters.scope.brands:
            continue
        if filters.scope.categories and p.category_id not in filters.scope.categories:
            continue
        brand = brands.resolve(p.brand_raw)
        if not public(p.model_raw) or not brand.canonical or brand.brand_id != p.brand_id:
            continue
        ids = {v.variant_id for v in data.variants if v.product_id == p.product_id}
        if filters.variant and filters.variant not in row.coverage:
            continue
        if not link.variant_id and not filters.variant and not ids <= row.coverage:
            continue
        for vid in ({filters.variant} if filters.variant else row.coverage):
            if vid and len(variants[vid]) != 1:
                continue
            selected = (next(iter(variants[vid])),) if vid else ()
            sources = tuple(x for x in p.sources if x.variant_id in {None, vid})
            if not sources and not selected:
                continue
            # 产品级授权可由其他有效行维持，公开时 Candidate.sources 仅投影目标规格。
            candidate = Candidate(p, brand.canonical, selected)
            refs = candidate.sources() + list(link.sources)
            if len({x.document_id for x in refs}) != len({(x.document_id, x.revision) for x in refs}):
                continue
            result.add(Drawing(replace(row, coverage=frozenset({vid})), candidate))
    return result


def _citations(s: OriginalSnapshot, ctx: QueryContext, brands: BrandIndex, scope: Scope,
               latest: dict[str, str | None]) -> set[Fact]:
    known = frozenset(b.brand_id for b in brands.config.brands)
    cases = MemoryCases(tuple(c for c in s.cases if c.visible(ctx) and latest.get(c.document_id) == c.revision),
                        s.case_chunks)
    knowledge = replace(s.knowledge, documents=tuple(d for d in s.knowledge.documents
                        if d.visible(ctx) and latest.get(d.document_id) == d.revision))
    groups = _allowed(Access(ctx, scope, known, knowledge, cases))
    owners = {Owner(c.case_id, SourceKey.of(e)): (e, c) for c, rows in groups.items() for e in rows}
    case_assets = tuple(f.asset for f in s.files if isinstance(f.asset, CaseAsset))
    port = MemoryPictures(CaseSnapshot(case_assets, s.case_links, s.case_proofs))
    rows = resolve(port, ctx, {o: pair[0] for o, pair in owners.items()}, {o.source.evidence_id for o in owners})
    result: set[Fact] = set()
    for pic in rows.pictures:
        entry, case = owners[Owner(pic.link.case_id, pic.link.source)]
        result.add(Citation(entry, pic, case))

    items = tuple(e for e in knowledge.read(ctx) if e.accessible(ctx) and e.document.kind == "manual"
                  and latest.get(e.document.document_id) == e.document.revision
                  and scope.accepts(e.document) and set(e.document.brand_ids) <= known)
    entries = {SourceKey.of(e): e for e in verified_entries(knowledge, ctx, items)}
    assets = tuple(f.asset for f in s.files if isinstance(f.asset, ManualAsset))
    snap = ManualSnapshot(assets, s.manual_links, s.manual_proofs)
    for binding in resolve_manual(_visible(snap, ctx, entries), entries):
        entry = entries[binding.link.source]
        body, caption = _steps(entry.fragment.text), _steps(binding.proof.caption)
        if not binding.ambiguous and not (body and caption and body.isdisjoint(caption)):
            result.add(Citation(entry, binding))
    return result


def facts(s: OriginalSnapshot, ctx: QueryContext, brands: BrandIndex, filters: Filters,
          matched: tuple[OriginalFile, ...], origins: set[Origin]) -> set[Fact]:
    # 校准和冲突须先看完整授权范围，字节和历史交集仅限制可发布资源。
    assets = {file.asset for file in matched}
    drawings = tuple(f.asset for f in s.files if isinstance(f.asset, Asset))
    data = MemoryCatalog(Snapshot(s.products, s.variants, drawings, s.product_links)).read(ctx)
    latest = _versions(data, s, ctx, origins)
    data = _current_sources(data, ctx, latest)
    result: set[Fact] = {r for r in _drawings(data, brands, filters)
                         if isinstance(r, Drawing) and r.mapping.asset in assets}
    if filters.model or filters.variant:
        return result
    result.update(r for r in _citations(s, ctx, brands, filters.scope, latest)
                  if isinstance(r, Citation) and r.picture.asset in assets)
    if not filters.scope.brands and not filters.scope.categories:
        result.update(row for row in origins if row.asset in assets
                      and latest.get(row.source.document_id) == row.source.revision)
    return result
