"""结构化型号查图入口。调用方负责提供可信上下文和已授权目录。"""

import unicodedata
from dataclasses import dataclass

from .brands import BrandIndex
from .catalog import Catalog, Product, QueryContext, Snapshot, Source, Variant, safe_label
from .contracts import DocRef, EvidenceRef, ProductHit, RetrievalRequest, RetrievalResult
from .images import DrawingSelection, select_drawings


def _model_key(model: str) -> str:
    return unicodedata.normalize("NFKC", model).strip().casefold()


@dataclass(frozen=True, slots=True)
class Candidate:
    product: Product
    canonical: str
    variants: tuple[Variant, ...]

    def hit(self, specified: bool) -> ProductHit:
        return ProductHit(product_id=self.product.product_id, brand=self.canonical, model=self.product.model_raw,
                          variant_ids=[v.variant_id for v in self.variants],
                          match="variant" if specified else "exact_model",
                          evidence_ids=list(dict.fromkeys(s.evidence_id for s in self.sources())))

    def sources(self) -> list[Source]:
        ids = {v.variant_id for v in self.variants}
        product = [s for s in self.product.sources if s.variant_id is None or s.variant_id in ids]
        return [*product, *(s for v in self.variants for s in v.sources)]


def _candidates(req: RetrievalRequest, data: Snapshot, brands: BrandIndex, allowed: set[str]) -> list[Candidate]:
    key = _model_key(req.model or "")
    matches = []
    for p in data.products:
        if _model_key(p.model_raw) != key or (allowed and p.brand_id not in allowed):
            continue
        if req.category_ids and p.category_id not in req.category_ids:
            continue
        if not safe_label(p.model_raw) or not safe_label(p.category_id):
            continue
        brand = brands.resolve(p.brand_raw)
        if not brand.canonical or brand.brand_id != p.brand_id:
            continue
        variants = tuple(v for v in data.variants if v.product_id == p.product_id
                         and (req.variant_id is None or v.variant_id == req.variant_id))
        if req.variant_id is None or variants:
            matches.append(Candidate(p, brand.canonical, variants))
    return matches


def _evidence(sources: list[Source]) -> tuple[list[DocRef], list[EvidenceRef]]:
    documents: dict[tuple[str, str], DocRef] = {}
    evidence: dict[str, EvidenceRef] = {}
    for source in sources:
        doc, ref = source.public()
        if documents.setdefault((doc.document_id, doc.revision), doc) != doc:
            raise ValueError("文档版本冲突")
        if evidence.setdefault(ref.evidence_id, ref) != ref:
            raise ValueError("证据标识冲突")
    return list(documents.values()), list(evidence.values())


def _variant_question(variants: tuple[Variant, ...]) -> str:
    options = []
    for v in variants:
        attrs = "、".join(f"{name} {value}" for name, value in v.attributes if safe_label(name) and safe_label(value))
        options.append(f"{attrs}（{v.variant_id}）" if attrs else v.variant_id)
    return "各规格可用的尺寸图不同，请确认规格：" + " 或 ".join(options) + "？"


def _ambiguity(candidates: list[Candidate]) -> tuple[str, list[str]]:
    fields = []
    if len({c.product.brand_id for c in candidates}) > 1:
        fields.append("brand_filter")
    if len({c.product.category_id for c in candidates}) > 1:
        fields.append("category_ids")
    if fields == ["category_ids"]:
        labels = []
        for c in candidates:
            name = c.product.category_name
            labels.append(name if name and safe_label(name) else c.product.category_id)
        return "该型号有多个产品类别，请确认是" + "还是".join(labels) + "？", fields
    options = "、".join(f"{c.canonical} {c.product.model_raw}（{c.product.category_id}）" for c in candidates)
    return "该型号对应多个产品，请确认品牌、类别或规格：" + options, fields or ["variant_id"]


def _result(req: RetrievalRequest, ctx: QueryContext, candidates: list[Candidate],
            selection: DrawingSelection) -> RetrievalResult:
    sources = [s for c in candidates for s in c.sources()]
    docs, evidence = _evidence(sources + selection.sources)
    missing = []
    if len(candidates) > 1:
        status = "clarify"
        answer, missing = _ambiguity(candidates)
    elif selection.clarify:
        status = "clarify"
        answer = _variant_question(candidates[0].variants)
        missing = ["variant_id"]
    elif selection.illustrative_only:
        status = "partial"
        answer = "仅有通用示意图，尚无可确认的型号或规格精确尺寸图。"
    else:
        status = "partial" if selection.degraded else "ok"
        answer = "已找到产品，部分尺寸图信息不可用。" if selection.degraded else "已找到对应的尺寸图。"
        if len(candidates[0].variants) > 1 and not selection.degraded:
            answer += "所列规格共用尺寸图，未指定单一规格。"
    return RetrievalResult(request_id=ctx.request_id, status=status, question=req.question,
                           intent="drawing", answer=answer, missing_fields=missing,
                           products=[c.hit(req.variant_id is not None) for c in candidates],
                           documents=docs, evidence=evidence, images=selection.images, warnings=selection.warnings)


def lookup_drawing(request: RetrievalRequest, brands: BrandIndex, catalog: Catalog,
                   context: QueryContext | None) -> RetrievalResult:
    """仅使用 model 字段精确查图，top_k 只限制不同图片组。"""
    if not isinstance(context, QueryContext):
        return RetrievalResult.failure("unavailable", "drawing", "access_denied")
    rid = "unavailable"
    try:
        context = QueryContext(context.request_id, context.scopes, context.batch)
        rid = context.request_id
        if not safe_label(request.question):
            request = request.model_copy(update={"question": ""})
        if request.intent not in {"auto", "drawing"}:
            return RetrievalResult.failure(rid, "drawing", "invalid_request")
        allowed: set[str] = set()
        for term in request.brand_filter:
            brand = brands.resolve(term)
            if brand.brand_id is None:
                return RetrievalResult(request_id=rid, question=request.question, intent="drawing",
                                       status="clarify", answer="品牌未知或有歧义，请确认标准品牌。",
                                       missing_fields=["brand_filter"])
            allowed.add(brand.brand_id)
        if not request.model:
            return RetrievalResult(request_id=rid, question=request.question, intent="drawing",
                                   status="clarify", answer="请提供完整产品型号。", missing_fields=["model"])
        data = catalog.read(context)
        candidates = _candidates(request, data, brands, allowed)
        if not candidates:
            return RetrievalResult(request_id=rid, question=request.question, intent="drawing",
                                   status="no_match", answer="参数库未收录")
        selection = DrawingSelection()
        if len(candidates) == 1:
            c = candidates[0]
            selection = select_drawings(data, c.product.product_id, c.variants, request.top_k)
        return _result(request, context, candidates, selection)
    except Exception:
        return RetrievalResult.failure(rid, "drawing", "unavailable")
