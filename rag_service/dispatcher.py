"""知识库与图片检索的单路编排。仅注入受信端口，不创建任何外部连接。"""

import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from .brands import BrandIndex
from .text_matching import subject
from .candidates import VectorRecall
from .case_catalog import CaseCatalog, CasePictures, MemoryCases, public
from .case_retrieval import lookup_cases
from .catalog import Catalog, QueryContext
from .contracts import Intent, RetrievalRequest, RetrievalResult
from .knowledge_catalog import KnowledgeCatalog, MemoryKnowledgeCatalog
from .knowledge_retrieval import Channels, Scope, _assemble, _checked, lookup_knowledge
from .manual_index import Graphs
from .manual_catalog import ManualCatalog, ManualSnapshot, MemoryManualCatalog
from .manual_images import manual_targets
from .manual_targets import numbers, requested, supported_targets, version_query
from .original_catalog import AttachmentReader, OriginalCatalog
from .original_image import ImageLimits, lookup_original_image
from .original_results import _safe
from .reranking import Scorer
from .retrieval import lookup_drawing
from .retrieval_intent import CASE_NUMBER, Route, _models, decide
from .published_products import ProductViews, drawing_route
from .retrieval_policy import RetrievalPolicy
from .text_matching import LocalTerms, Recall


@dataclass(frozen=True, slots=True, kw_only=True)
class RetrievalDependencies:
    brands: BrandIndex
    products: Catalog | None = None
    knowledge: KnowledgeCatalog | None = None
    manual_images: ManualCatalog | None = None
    cases: CaseCatalog | None = None
    case_pictures: CasePictures | None = None
    originals: OriginalCatalog | None = None
    attachments: AttachmentReader | None = None
    recall: Recall = field(default_factory=LocalTerms)
    vector: VectorRecall | None = None
    graph: Graphs = None
    scorer: Scorer | None = None
    policy: RetrievalPolicy | None = None
    limits: ImageLimits = field(default_factory=ImageLimits)
    product_views: ProductViews | None = None
    case_chunks: tuple[tuple[str, str], ...] | None = None


def _mapped_case(req: RetrievalRequest, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
    # 上游合集共用文档版本，进入一文一案入口前必须同时缩小片段及案例目录。
    if not isinstance(deps.knowledge, MemoryKnowledgeCatalog) or not deps.cases:
        return RetrievalResult.failure(ctx.request_id, req.intent, "unavailable")
    numbers = CASE_NUMBER.findall(req.question)
    if numbers and _models(req.question):
        return RetrievalResult(request_id=ctx.request_id, intent=req.intent, question=req.question,
                               status="no_match", answer="已发布资料缺少该型号的案例采用依据。")
    cases = [c for c in deps.cases.read(ctx) if c.visible(ctx) and
             (not numbers or re.findall(r"案例\s*(\d+)", c.title) == numbers)]
    owners = {case.case_id for case in cases}
    pairs = tuple((owner, cid) for owner, cid in deps.case_chunks or () if owner in owners)
    ids = {cid for owner, cid in pairs}
    data = deps.knowledge
    subset = MemoryKnowledgeCatalog(data.documents, tuple(f for f in data.fragments if f.fragment_id in ids),
                                    tuple(o for o in data.originals if o.fragment_id in ids))
    return lookup_cases(req, deps.brands, subset, ctx, MemoryCases(tuple(cases), pairs),
                        deps.case_pictures, deps.graph)


def _manual_text(req: RetrievalRequest, ctx: QueryContext, deps: RetrievalDependencies,
                 catalog: KnowledgeCatalog) -> RetrievalResult:
    """复用 B1 的授权快照、批量原文核验和选版顺序，不触发图片读取。"""
    if req.min_score is not None and deps.scorer is None:
        return RetrievalResult.failure(ctx.request_id, req.intent, "unavailable")
    selected = set()
    for term in req.brand_filter:
        brand = deps.brands.resolve(term).brand_id
        if not brand:
            return RetrievalResult(request_id=ctx.request_id, question=req.question, intent=req.intent,
                                   status="clarify", answer="品牌未知或存在歧义，请确认品牌。",
                                   missing_fields=["brand_filter"])
        selected.add(brand)
    scope = Scope(frozenset(selected), frozenset(req.category_ids), True, req.question)
    names = {b.brand_id: b.canonical for b in deps.brands.config.brands}
    figures = numbers(req.question)
    targets = requested(req.question)
    explicit = bool(figures or targets or "电路图" in req.question)
    channels = Channels(deps.recall, deps.vector, deps.graph, deps.scorer, deps.policy, explicit)
    text = req.model_copy(update={"question": version_query(req.question) or req.question})
    result = _checked(text, catalog, ctx, scope, names, channels)
    if explicit:
        result.rows = manual_targets(req.question, result.rows, set())
    hit = _assemble(req, ctx, result, names)
    if hit.fragments and (len(targets) > 1 or len(figures) > 1):
        # 只按最终发布的正文计算覆盖，避免 top_k 截断后仍声称已回答全部目标。
        missing = set(targets)
        missing_figures = set(figures)
        for fragment in hit.fragments:
            missing.difference_update(supported_targets(fragment.excerpt))
            missing_figures.difference_update(numbers(fragment.excerpt))
        missing.update("图" + number for number in missing_figures)
        if missing:
            hit.status = "partial"
            hit.warnings.append("返回的手册原文未覆盖：" + "、".join(sorted(missing)) + "。")
    return hit


def _dispatch(req: RetrievalRequest, ctx: QueryContext, deps: RetrievalDependencies,
              route: Route) -> RetrievalResult:
    unavailable = RetrievalResult.failure(ctx.request_id, req.intent, "unavailable")
    if deps.brands is None:
        return unavailable
    if req.intent == "upload":
        if deps.originals is None or deps.attachments is None:
            return unavailable
        return lookup_original_image(req, deps.brands, deps.originals, ctx, deps.attachments, limits=deps.limits)
    if deps.product_views is not None and req.intent in {"drawing", "knowledge"}:
        result = deps.product_views.lookup(req, ctx, deps.brands)
        if result is not None:
            return result
    if req.intent == "knowledge" and req.variant_id:
        return unavailable
    if req.intent == "drawing":
        if deps.products is None:
            return unavailable
        return lookup_drawing(req, deps.brands, deps.products, ctx)
    if deps.knowledge is None:
        return unavailable
    if req.intent == "case":
        if deps.case_chunks is not None:
            return _mapped_case(req, ctx, deps)
        if deps.cases is None:
            return unavailable
        return lookup_cases(req, deps.brands, deps.knowledge, ctx, deps.cases, deps.case_pictures)
    catalog = deps.knowledge
    pictures = None
    if route.pictures:
        pictures = deps.manual_images if deps.manual_images is not None else MemoryManualCatalog(ManualSnapshot())
    elif req.intent == "manual":
        return _manual_text(req, ctx, deps, catalog)
    return lookup_knowledge(req, deps.brands, catalog, ctx, recall=deps.recall, vector=deps.vector,
                              graph=deps.graph, scorer=deps.scorer, policy=deps.policy, manual_images=pictures)


def _public(value: str, key: str | None) -> bool:
    if key:
        return _safe(value, key)
    return public(value) and not re.search(r"[0-9a-f]{64}|iVBORw0KGgo|/9j/", value, re.I)


def _check_result(result: RetrievalResult, req: RetrievalRequest, ctx: QueryContext) -> RetrievalResult:
    checked = RetrievalResult.model_validate_json(result.model_dump_json(warnings="error"))
    if checked.intent != req.intent or checked.request_id != ctx.request_id:
        raise ValueError("响应归属错误")
    # 各通道独立核验证据。编排层只拦截不可公开的返回字段，不改写证据。
    # 固定协议枚举已经过严格契约校验，不能把 ok、upload 等字面量当作附件泄漏。
    fixed = {"schema_version", "status", "intent", "error_code", "match", "score_kind", "completeness",
             "role", "kind", "availability", "quality", "target_kind", "extent", "verification"}
    stack: list[object] = [checked.model_dump()]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            stack.extend(v for name, v in value.items() if name not in fixed)
        elif isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, str) and value:
            if not _public(value, req.attachment_id):
                raise ValueError("响应包含受限信息")
    return checked


def retrieve(request: RetrievalRequest, context: QueryContext | None,
             dependencies: RetrievalDependencies) -> RetrievalResult:
    """每次最多调用一个检索入口。任何拒答、异常或降级结果均不触发跨路重试。"""
    intent: Intent = "auto"
    try:
        if not isinstance(context, QueryContext):
            return RetrievalResult.failure("unavailable", intent, "access_denied")
        ctx = QueryContext(context.request_id, context.scopes, context.batch)
    except (TypeError, ValueError, AttributeError):
        return RetrievalResult.failure("unavailable", intent, "access_denied")
    rid = ctx.request_id
    try:
        if type(request) is not RetrievalRequest:
            return RetrievalResult.failure(rid, intent, "invalid_request")
        try:
            req = RetrievalRequest.model_validate(vars(request))
        except ValidationError:
            return RetrievalResult.failure(rid, intent, "invalid_request")
        intent = req.intent
        if not _public(rid, req.attachment_id):
            return RetrievalResult.failure("unavailable", intent, "invalid_request")
        if req.attachment_id and intent not in {"auto", "upload"}:
            return RetrievalResult.failure(rid, intent, "invalid_request")
        if req.question.strip() and intent != "upload" and not req.attachment_id and not public(req.question):
            return RetrievalResult.failure(rid, intent, "invalid_request")
        if req.model and not public(req.model):
            return RetrievalResult.failure(rid, intent, "invalid_request")
        if intent in {"manual", "case"} and (req.model or req.variant_id):
            return RetrievalResult.failure(rid, intent, "invalid_request")
        original = req.question
        if original.strip() and not req.attachment_id and intent != "upload":
            body = subject(original)
            if not body:
                return RetrievalResult(request_id=rid, intent=intent, status="clarify", question=original,
                                       answer="请补充具体检索对象。", missing_fields=["question"])
            req = req.model_copy(update={"question": body})
        route = (drawing_route if dependencies.product_views else decide)(req, dependencies.brands)
        intent = route.intent
        if route.field:
            return RetrievalResult(request_id=rid, intent=intent, status="clarify", question="",
                                   answer=route.prompt, missing_fields=[route.field])
        if intent in {"manual", "knowledge", "case"} and (req.model or req.variant_id) and not route.model:
            return RetrievalResult.failure(rid, intent, "invalid_request")
        filters = req.brand_filter or ([route.brand] if route.brand else [])
        routed = req.model_copy(update={"intent": intent, "model": route.model, "brand_filter": filters})
        result = _dispatch(routed, ctx, dependencies, route)
        if original != req.question and result.question == req.question:
            result = result.model_copy(update={"question": original})
        return _check_result(result, routed, ctx)
    except TimeoutError:
        return RetrievalResult.failure(rid, intent, "timeout")
    except Exception:
        return RetrievalResult.failure(rid, intent, "unavailable")
