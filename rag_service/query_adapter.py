"""旧文本查询的受控入口。局部编号仅在原文及来源均能核对时转换。"""
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .published_products import parameter_evidence
from .retrieval_intent import decide
from .composite_merge import CompositeResult, Status
from .contracts import Contract, ErrorCode, ResourceId, RetrievalRequest, RetrievalResult, Revision, Text
from .retrieval_api import Query, QueryAdapter, RetrievalAccess, handle_http, request_schema

QueryMode = Literal["local", "global", "hybrid", "naive", "mix"]


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    query: str = Field(min_length=1)
    mode: QueryMode = "hybrid"
    top_k: int = Field(default=8, ge=1, le=50)
    brand_filter: list[str] = Field(default_factory=list)
    min_score: float = Field(default=0.2, ge=0.0, le=1.0)


class StrictQuery(QueryRequest):
    variant_id: ResourceId | None = None
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    # 避免 OpenAPI 客户端将历史默认值自动填回请求。
    min_score: float = Field(default_factory=lambda: 0.2, ge=0, le=1, description="省略时不指定评分阈值")


def to_retrieval(req: QueryRequest) -> RetrievalRequest:
    return RetrievalRequest(question=req.query.strip(), mode=req.mode, top_k=req.top_k,
                            brand_filter=req.brand_filter, variant_id=req.variant_id if isinstance(req, StrictQuery) else None,
                            min_score=req.min_score if "min_score" in req.model_fields_set else None)


def _decode(value: object) -> RetrievalRequest:
    request = to_retrieval(StrictQuery.model_validate(value))
    if request.variant_id and decide(request).intent != "knowledge":
        raise ValueError("文字规格选择仅支持明确型号的参数查询")
    return request


class Citation(Contract):
    number: int = Field(ge=1, le=10)
    evidence_id: ResourceId
    document_id: ResourceId
    title: Text
    revision: Revision
    anchor: Text
    page: int | None


class QueryResponse(Contract):
    status: Literal["ok", "clarify", "no_match", "error"]
    response: Text
    mode: QueryMode
    references: list[Citation] = Field(max_length=10)
    retrieval_status: Status
    message: str
    missing_fields: list[Text]
    warnings: list[Text]
    error_code: ErrorCode | None
    request_id: ResourceId


@dataclass(frozen=True, slots=True)
class _Line:
    text: str
    ids: tuple[str, ...]
    # 产品的多个规格与配图依据不可拆开，重复原文则可保留一份完整出处。
    product_only: str = ""
    variant_count: int = 0


def _texts(r: RetrievalResult) -> list[_Line]:
    refs = {e.evidence_id: e for e in r.evidence}
    rows = {}
    for f in r.fragments:
        for eid in f.evidence_ids:
            e = refs[eid]
            if (e.document_id, e.revision, e.quote, e.completeness) != (
                    f.document_id, f.revision, f.excerpt, "complete"):
                raise ValueError("原文与出处不一致")
            rows[eid] = f.excerpt
    if r.intent == "case":
        lines = []
        for c in r.cases:
            for eid in c.evidence_ids:
                if eid in rows:
                    lines.append(_Line(f"【{c.title}】{rows[eid]}", (eid,)))
        if {line.ids[0] for line in lines} != set(rows):
            raise ValueError("案例归属不明")
        return lines
    return _knowledge(r, rows)


def _knowledge(r: RetrievalResult, rows: dict[str, str]) -> list[_Line]:
    # 只消费核心生成的适用范围、完整原文和紧随其后的确切局部编号。
    positions = {e.evidence_id: n for n, e in enumerate(r.evidence, 1)}
    rest, lines = r.answer, []
    while rows:
        label, sep, body = rest.partition("】")
        first = next(iter(rows))
        excerpt = rows[first]
        if not sep or not label.startswith("【") or "\n" in label or not body.startswith(excerpt + " "):
            raise ValueError("无法核对正文")
        rest = body[len(excerpt) + 1:]
        ids = []
        for eid, text in rows.items():
            token = f"[{positions[eid]}]"
            if text == excerpt and rest.startswith(token):
                ids.append(eid)
                rest = rest[len(token):]
        if first not in ids or (rest and not rest.startswith("\n")):
            raise ValueError("无法核对引用")
        for eid in ids:
            del rows[eid]
        lines.append(_Line(label + sep + excerpt, tuple(ids)))
        rest = rest.removeprefix("\n")
    if rest:
        raise ValueError("存在未核对的正文")
    return lines


def _lines(r: RetrievalResult) -> list[_Line]:
    if r.status not in {"ok", "partial"}:
        return [_Line(r.answer, ())]
    if r.intent == "knowledge" and r.products:
        ids = parameter_evidence(r)
        return [_Line(r.answer, ids, "已找到产品，未展开规格结论。", 1)]
    if r.intent == "drawing":
        complete = {e.evidence_id for e in r.evidence if e.completeness == "complete"}
        ids = [eid for p in r.products for eid in p.evidence_ids if eid in complete]
        if len(r.products) != 1 or not ids:
            raise ValueError("缺少唯一产品依据")
        ids.extend(eid for image in r.images for eid in image.evidence_ids)
        ids.extend(eid for image in r.images for link in image.associations for eid in link.evidence_ids)
        names = "、".join(f"{p.brand} {p.model}" for p in r.products)
        return [_Line(f"{names} {r.answer}", tuple(dict.fromkeys(ids)),
                      f"已找到产品 {names}，未展开尺寸图结论。", len(r.products[0].variant_ids))]
    if r.intent not in {"knowledge", "manual", "case"} or not r.fragments:
        raise ValueError("缺少文字依据")
    return _texts(r)


def _select(groups: list[list[_Line]]) -> set[str]:
    # 先覆盖各分项，再覆盖独立正文。已选出处可同时支持另一分项。
    ordered = [g[0] for g in groups if g] + [line for g in groups for line in g[1:]]
    selected = {g[0].ids[0] for g in groups if g and g[0].ids}
    texts = [line for line in ordered if line.ids and not line.product_only]
    for line in texts:
        if len(selected) < 10 and selected.isdisjoint(line.ids):
            selected.add(line.ids[0])
    # 优先保留覆盖更多规格的完整结论。同一规格的多份来源也不能擅自视为等价。
    products = [line for line in ordered if line.product_only]
    for line in sorted(products, key=lambda item: -item.variant_count):
        if len(selected.union(line.ids)) <= 10:
            selected.update(line.ids)
    for line in texts:
        for eid in line.ids:
            if len(selected) == 10:
                return selected
            selected.add(eid)
    return selected


def _display(hit: CompositeResult, notes: list[str]) -> tuple[str, list[Citation]]:
    groups = [_lines(p.result) for p in hit.parts]
    selected = _select(groups)
    refs: dict[str, Citation] = {}
    blocks = []
    for n, (p, group) in enumerate(zip(hit.parts, groups, strict=True), 1):
        r = p.result
        docs = {(d.document_id, d.revision): d.title for d in r.documents}
        evidence = {e.evidence_id: e for e in r.evidence}
        lines = []
        for line in group:
            text = line.text
            ids = [i for i in line.ids if i in selected]
            if len(ids) < len(line.ids):
                omitted = "完整规格依据" if r.products and r.intent == "knowledge" else "完整尺寸图依据" if line.product_only else ("补充出处" if ids else "部分正文及出处")
                notes.append(f"第{n}项受十条参考资料上限限制，已省略{omitted}。")
                if not ids:
                    continue
                if line.product_only:
                    text, ids = line.product_only, ids[:1]
            for eid in ids:
                e = evidence[eid]
                if eid not in refs:
                    refs[eid] = Citation(number=len(refs) + 1, evidence_id=eid, document_id=e.document_id,
                                         title=docs[e.document_id, e.revision], revision=e.revision,
                                         anchor=e.anchor, page=e.page)
            suffix = "".join(f"[{refs[i].number}]" for i in ids)
            lines.append((text + " " + suffix).rstrip())
        prefix = f"第{n}项（{r.status}）" if len(groups) > 1 else ""
        blocks.append(prefix + ("\n".join(lines) or "引用数量受限，未展示本项。"))
        notes.extend(prefix + warning for warning in r.warnings if warning != r.answer)
    return "\n".join(blocks), list(refs.values())


def to_response(hit: CompositeResult, query: Query | None) -> QueryResponse:
    mode = query.mode if isinstance(query, RetrievalRequest) else "hybrid"
    # 有分项时核心汇总仅复述分项答案或警告。空计划则只能从汇总取得追问。
    notes = [] if hit.parts else list(hit.warnings)
    answer, refs = _display(hit, notes)
    warnings = list(dict.fromkeys(notes))
    message = hit.message or "\n".join(warnings)
    state = hit.status
    if state in {"ok", "partial"}:
        state = "ok" if refs else "no_match"
    if not answer:
        answer = message
    elif message and state in {"ok", "no_match"} and message != answer:
        answer += "\n提示：" + message
    elif not message and hit.status != "ok":
        # 已在正文展示的澄清或未命中仍可供只读取 message 的调用方使用。
        message = next((p.result.answer for p in hit.parts if p.result.status != "ok"), "")
    return QueryResponse(status=state, retrieval_status=hit.status, response=answer, mode=mode,
                         references=refs, message=message, missing_fields=hit.missing_fields,
                         warnings=warnings, error_code=hit.error_code, request_id=hit.request_id)


def create_query_router(access: RetrievalAccess) -> APIRouter:
    router = APIRouter()
    adapter = QueryAdapter(_decode, to_response)

    @router.post("/query", response_model=QueryResponse, openapi_extra=request_schema(StrictQuery),
                 responses={code: {"model": QueryResponse} for code in (400, 401, 403, 413, 415, 422, 500, 503, 504)})
    async def query(request: Request) -> Response:
        return await handle_http(request, access, adapter)

    return router
