"""行业案例专用入口。top_k 限制独立案例数，原文和图片按来源分别核验。"""

import re
from collections import defaultdict
from dataclasses import dataclass

from .brands import BrandIndex
from .candidates import SourceKey
from .case_catalog import Case, CaseCatalog, CasePictures, MemoryCases, Owner, public
from .case_images import Picture, Read, images, resolve, stable
from .case_matching import Match, picture_sections, rank_cases, sections
from .case_targets import picture_targets, supports_picture
from .catalog import QueryContext
from .contracts import CaseRef, DocRef, EvidenceRef, FragmentHit, RetrievalRequest, RetrievalResult
from .knowledge_catalog import Entry, KnowledgeCatalog, verified_entries
from .knowledge_retrieval import Scope
from .manual_index import Graphs, recall


@dataclass(frozen=True, slots=True)
class Access:
    ctx: QueryContext
    scope: Scope
    known: frozenset[str]
    knowledge: KnowledgeCatalog
    cases: CaseCatalog
    graph: Graphs = None


def _mapped(access: Access) -> tuple[tuple[str, str], ...]:
    return access.cases.chunks if isinstance(access.cases, MemoryCases) else ()


def _index(access: Access) -> dict[tuple[str, str, str], Case]:
    by_id = defaultdict(set)
    by_doc = defaultdict(set)
    for c in access.cases.read(access.ctx):
        if c.visible(access.ctx):
            by_id[c.case_id].add(c)
            by_doc[c.document_id, c.revision, c.case_id if _mapped(access) else ""].add(c)
    result = {}
    for key, group in by_doc.items():
        if len(group) != 1:
            continue
        c = next(iter(group))
        if len(by_id[c.case_id]) != 1 or not re.fullmatch("[A-Za-z0-9_-]{1,128}", c.case_id):
            continue
        if all(public(v) for v in (c.case_id, c.title, *c.scenarios, *c.task_tags)) and "/" not in c.title:
            result[key] = c
    return result


def _allowed(access: Access, prior: dict[Case, tuple[Entry, ...]] | None = None
             ) -> dict[Case, tuple[Entry, ...]]:
    index = _index(access)
    valid = []
    owners = defaultdict(set)
    for owner, cid in _mapped(access):
        owners[cid].add(owner)
    for e in access.knowledge.read(access.ctx):
        d, f = e.document, e.fragment
        if d.kind != "case" or not e.accessible(access.ctx):
            continue
        if owners and owners[f.fragment_id] != {f.scope}:
            continue
        case = index.get((d.document_id, d.revision, f.scope if owners else ""))
        if not case or (prior is not None and e not in prior.get(case, ())):
            continue
        if not access.scope.accepts(d) or not set(d.brand_ids) <= access.known:
            continue
        if not all(public(v) for v in (d.document_id, d.revision, d.title, f.fragment_id,
                                       f.evidence_id or f.fragment_id, f.anchor, f.text)):
            continue
        if f.section and not public(f.section):
            continue
        valid.append(e)
    verified = verified_entries(access.knowledge, access.ctx, tuple(valid))
    fragments = defaultdict(set)
    evidence = defaultdict(set)
    for e in verified:
        fragments[e.fragment.fragment_id].add(e)
        evidence[SourceKey.of(e).evidence_id].add(e)
    groups = defaultdict(list)
    for e in verified:
        if len(fragments[e.fragment.fragment_id]) == len(evidence[SourceKey.of(e).evidence_id]) == 1:
            key = (e.document.document_id, e.document.revision, e.fragment.scope if owners else "")
            groups[index[key]].append(e)
    return {c: tuple(sorted(rows, key=lambda e: e.fragment.fragment_id)) for c, rows in groups.items()}


def _owners(question: str, groups: dict[Case, tuple[Entry, ...]]) -> dict[Owner, Entry]:
    result = {}
    for c, rows in groups.items():
        allowed = picture_sections(question, c, rows)
        result.update({Owner(c.case_id, SourceKey.of(e)): e for e in rows if e.fragment.section in allowed})
    return result


def _pictures(port: CasePictures | None, ctx: QueryContext, owners: dict[Owner, Entry],
              groups: dict[Case, tuple[Entry, ...]]) -> Read:
    if not port or not owners:
        return Read()
    reserved = {SourceKey.of(e).evidence_id for rows in groups.values() for e in rows}
    try:
        return resolve(port, ctx, owners, reserved)
    except Exception:
        return Read(incomplete=frozenset(owners))


def _ref(e: Entry) -> EvidenceRef:
    f = e.fragment
    return EvidenceRef(evidence_id=SourceKey.of(e).evidence_id, document_id=f.document_id,
                       revision=f.revision, anchor=f.anchor, page=f.page, quote=f.text,
                       completeness="complete", claim=f.section.strip() or "案例原文")


def _warnings(hit: Match, pics: list[Picture], question: str) -> list[str]:
    notes = []
    if hit.missing:
        notes.append("原文未覆盖任务：" + "、".join(hit.missing) + "。案例插图仅作引用，不能证明缺项。")
    if re.search("图中|图里|可见|实装|实际采用|实际使用|实际安装|设备型号|相机型号", question):
        notes.append("案例文字及插图引用不能确认图中设备或实际采用的方案版本。")
    absent = []
    for target in picture_targets(question, hit.case, sections(question)):
        matching = [p for p in pics if supports_picture(target, p.link.source.section)]
        if not matching:
            absent.append(target.label)
        elif not any(p.asset.availability == "ready" for p in matching):
            notes.append(target.label + "配图暂不可展示。")
    if absent:
        notes.append("未核验到对应章节配图：" + "、".join(absent))
    elif not pics and re.search("图|架设", question):
        notes.append("未取得可核验的案例配图，已保留可信原文。")
    return [hit.case.title + "：" + note for note in notes]


def _assemble(req: RetrievalRequest, ctx: QueryContext, hits: list[Match],
              owners: dict[Owner, Entry], read: Read) -> RetrievalResult:
    if not hits:
        return RetrievalResult(request_id=ctx.request_id, intent=req.intent, question=req.question,
                               status="no_match", answer="没有找到可核验的对应案例原文。")
    cases, documents, fragments, answer, warnings = [], [], [], [], []
    evidence = {}
    rows = sorted(read.pictures, key=lambda p: (p.link.case_id, p.link.link_id))
    if read.incomplete:
        warnings.append("部分案例配图关联或证据未通过复核，已保留可信原文。")
    for hit in hits:
        c = hit.case
        pics = [p for p in rows if p.link.case_id == c.case_id]
        warnings.extend(_warnings(hit, pics, _case_question(req.question)))
        doc = hit.rows[0].document
        reference = DocRef(document_id=doc.document_id, title=doc.title, revision=doc.revision)
        if reference not in documents:
            documents.append(reference)
        ids = []
        answer.append(c.title)
        for e in hit.rows:
            ref = _ref(e)
            evidence[ref.evidence_id] = ref
            ids.append(ref.evidence_id)
            answer.append(f"{e.fragment.text} [{len(evidence)}]")
            fragments.append(FragmentHit(fragment_id=e.fragment.fragment_id, document_id=c.document_id,
                                         revision=c.revision, excerpt=e.fragment.text, match="text",
                                         evidence_ids=[ref.evidence_id]))
        for pic in pics:
            source = pic.link.source
            evidence[source.evidence_id] = _ref(owners[Owner(c.case_id, source)])
            ids.append(source.evidence_id)
            evidence[pic.proof.evidence_id] = pic.reference()
        cases.append(CaseRef(case_id=c.case_id, title=c.title, role="illustration", match="text",
                             evidence_ids=list(dict.fromkeys(ids))))
    refs = images(rows, warnings)
    return RetrievalResult(request_id=ctx.request_id, intent=req.intent, question=req.question,
                           status="partial" if warnings else "ok", answer="\n".join(answer),
                           cases=cases, documents=documents, fragments=fragments, images=refs,
                           evidence=list(evidence.values()),
                           warnings=["当前使用案例词项匹配，未启用向量或图谱召回。", *dict.fromkeys(warnings)])


def _case_question(text: str) -> str:
    # 仅去掉句首请求语，工件、任务及编号仍交给原匹配器核验。
    verb = r"(?:查找|找|查看|看|查询|搜)"
    amount = r"(?:一下|一个|一份|几个)"
    return re.sub(rf"^\s*(?:请|麻烦)?(?:(?:帮我|给我|我想要|我想){verb}{amount}?|{verb}{amount})\s*", "", text)


def _lookup(req: RetrievalRequest, access: Access, port: CasePictures | None) -> RetrievalResult:
    groups = _allowed(access)
    question = _case_question(req.question)
    if _mapped(access):
        question = re.sub(r"列举|列出|多个|全部|几个", " ", question)
    ranked = rank_cases(question, groups)
    vector_hits = set()
    if ranked and isinstance(access.graph, tuple):
        allowed = frozenset(SourceKey.of(e) for rows in groups.values() for e in rows)
        relevant = tuple(g for g in access.graph if g.partition and g.partition.members <= allowed)
        if relevant:
            candidates, damaged = recall(relevant, question, access.ctx, allowed)
            if damaged:
                raise ValueError("案例索引核验失败")
            vector_hits = {c.source for c in candidates}
            ranked.sort(key=lambda h: (h.score, any(SourceKey.of(e) in vector_hits for e in h.rows)), reverse=True)
    if _mapped(access) and len(ranked) > 1 and not re.search("列举|多个|哪些|全部|列出|几个", req.question):
        if ranked[0].score == ranked[1].score:
            return RetrievalResult(request_id=access.ctx.request_id, intent=req.intent, question=req.question,
                                   status="clarify", answer="请补充工件、工序或检测目标，以便区分相关案例。",
                                   missing_fields=["case_id"])
        ranked = ranked[:1]
    chosen = ranked[:req.top_k]
    groups = {h.case: groups[h.case] for h in chosen}
    owners = _owners(question, groups)
    reads = []
    for _ in range(2):
        reads.append(_pictures(port, access.ctx, owners, groups))
        groups = _allowed(access, groups)
        # 同一请求只保留首次选定且持续获准的来源，不随可见章节变化重新扩选。
        current = {e for rows in groups.values() for e in rows}
        owners = {o: e for o, e in owners.items() if e in current}
    hits = rank_cases(question, groups)
    kept = {h.case.case_id for h in hits}
    owners = {o: e for o, e in owners.items() if o.case_id in kept}
    read = stable(*reads, set(owners))
    result = _assemble(req, access.ctx, hits, owners, read)
    if any(SourceKey.of(e) in vector_hits for hit in hits for e in hit.rows):
        return result.model_copy(update={"warnings": result.warnings[1:]})
    return result


def lookup_cases(request: RetrievalRequest, brands: BrandIndex, catalog: KnowledgeCatalog,
                 context: QueryContext | None, cases: CaseCatalog,
                 pictures: CasePictures | None = None, graph: Graphs = None) -> RetrievalResult:
    """词项核验业务目标，可用时按授权分区补充向量依据。"""
    rid = "unavailable"
    try:
        if context is None:
            return RetrievalResult.failure(rid, request.intent, "access_denied")
        ctx = QueryContext(context.request_id, context.scopes, context.batch)
        rid = ctx.request_id
        if (request.intent not in {"auto", "case"} or not public(request.question) or request.model
                or request.attachment_id or request.variant_id):
            return RetrievalResult.failure(rid, request.intent, "invalid_request")
        if request.min_score is not None:
            return RetrievalResult.failure(rid, request.intent, "unavailable")
        selected = set()
        for value in request.brand_filter:
            brand = brands.resolve(value).brand_id
            if not brand:
                return RetrievalResult(request_id=rid, intent=request.intent, question=request.question,
                                       status="clarify", answer="请确认品牌。", missing_fields=["brand_filter"])
            selected.add(brand)
        scope = Scope(frozenset(selected), frozenset(request.category_ids), False)
        access = Access(ctx, scope, frozenset(b.brand_id for b in brands.config.brands), catalog, cases, graph)
        result = _lookup(request, access, pictures)
        return RetrievalResult.model_validate_json(result.model_dump_json())
    except TimeoutError:
        return RetrievalResult.failure(rid, request.intent, "timeout")
    except Exception:
        return RetrievalResult.failure(rid, request.intent, "unavailable")
