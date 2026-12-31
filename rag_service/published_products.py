"""按型号或原图 ID 读取已发布规格。范围来自受信 Grant 中的 variant_id。"""
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any

from .brands import BrandIndex, load_brands
from .catalog import Asset, MemoryCatalog, Product, ProductImage, QueryContext, Snapshot, Source, Variant
from .contracts import RetrievalRequest, RetrievalResult
from .image_access import ImageKey, Permission, Version
from .request_context import Authorized
from .retrieval import _model_key, lookup_drawing
from .retrieval_intent import AXES, PARAMETER, UNSUPPORTED, _models, decide, Route

_SELECT = """
SELECT c.product_id,c.variant_id,c.model_raw,c.category_id,c.brand_id,c.name_zh,c.name_en,
 s.common_spec,s.spec,
 (SELECT jsonb_agg(to_jsonb(i) ORDER BY i.kind,i.interface_code)
  FROM vision.v_interfaces i WHERE i.variant_id=c.variant_id) AS interfaces,
 (SELECT jsonb_agg(to_jsonb(d) || jsonb_build_object('sha256',a.sha256,'format',a.format)
                   ORDER BY d.asset_id)
  FROM vision.v_dimensions d JOIN vision.v_image_info a USING(asset_id,storage_key)
  WHERE d.variant_id=c.variant_id AND a.purpose='dimension' AND a.format IN ('PNG','JPEG')) AS drawings
FROM vision.v_catalog c JOIN vision.v_specs s USING(product_id,variant_id)
WHERE c.variant_id IN (SELECT jsonb_array_elements_text(%s::jsonb)) AND """
_BY_MODEL = _SELECT + "c.model_search=%s ORDER BY c.variant_id"
_BY_HASH = _SELECT + """EXISTS (SELECT 1 FROM vision.v_dimensions x JOIN vision.v_image_info a USING(asset_id)
 WHERE x.variant_id=c.variant_id AND a.sha256=%s) ORDER BY c.variant_id"""
_BY_IMAGE = _SELECT + """EXISTS (SELECT 1 FROM vision.v_dimensions x
 WHERE x.variant_id=c.variant_id AND x.asset_id=%s) ORDER BY c.variant_id"""
_PORTS = {"data": "数据接口", "mount": "镜头接口", "thread": "螺纹接口", "power": "电源接口", "trigger": "触发接口"}
_FIELDS = {"width_px": ("水平分辨率", "px"), "height_px": ("垂直分辨率", "px"),
           "x_resolution_mm": ("X向分辨率", "mm"), "y_resolution_mm": ("Y向分辨率", "mm"),
           "z_resolution_mm": ("Z向分辨率", "mm"), "line_rate_hz": ("行频", "Hz"), "fps": ("帧率", "fps"),
           "pixel_um": ("像元尺寸", "μm"), "sensor_format": ("靶面", ""),
           "focal_mm": ("焦距", "mm"), "resolution_mp": ("标称分辨率", "MP"),
           "resolution_lp_mm": ("线对分辨率", "lp/mm")}
_RANGES = {"行频": ("line_rate_{}_hz", "Hz"), "焦距": ("focal_{}_mm", "mm"),
           "工作距离": ("wd_{}_mm", "mm"), "放大倍率": ("magnification_{}", "×"),
           "光圈": ("aperture_{}", "")}
Row = dict[str, Any]


def _tag(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Drawing:
    asset: Asset
    link: ProductImage
    digest: str
    name: str
    media: str
    notice: str
    shared: bool


def _attributes(row: Row) -> tuple[tuple[str, str], ...]:
    values = []
    for port in row["interfaces"] or ():
        label = _PORTS.get(port["kind"], port["kind"] + "接口")
        values.append((label, port["interface_code"]))
    for key, (label, unit) in _FIELDS.items():
        value = (row["spec"] or {}).get(key)
        if value is not None:
            values.append((label, f"{value} {unit}".strip()))
    for name, (field, unit) in _RANGES.items():
        for side, prefix in (("min", "最小"), ("max", "最大")):
            value = (row["spec"] or {}).get(field.format(side))
            if value is not None:
                values.append((prefix + name, f"{value} {unit}".strip()))
    return tuple(values)


def _catalog_source(batch: str, vid: str, pid: str) -> Source:
    return Source(scope=vid, batch=batch, document_id="v_catalog", title="已发布产品目录",
                  revision=batch, evidence_id="p_" + _tag(pid), anchor=f"product_id={pid}")


def _source(view: str, batch: str, vid: str, anchor: str) -> Source:
    return Source(scope=vid, batch=batch, variant_id=vid, document_id=view, title="已发布规格 · " + view,
                  revision=batch, anchor=anchor, evidence_id="e_" + _tag(view, vid, anchor))


def _drawing(row: Row, ctx: QueryContext, pid: str, vid: str) -> Drawing:
    aid = row["asset_id"]
    code = _tag(ctx.batch, pid, vid, aid, row["sha256"])
    common = dict(scope=vid, batch=ctx.batch, asset_id=aid, revision="dim_" + code)
    asset = Asset(**common, availability="ready", quality="normal", content_group=row["sha256"])
    source = _source("v_dimensions", ctx.batch, vid, f"variant_id={vid}，asset_id={aid}")
    link = ProductImage(**common, product_id=pid, variant_id=vid, extent="variant", verification="verified",
                        sources=(source,), link_id="l_" + code)
    return Drawing(asset, link, row["sha256"], row["storage_key"], "image/" + row["format"].lower(),
                   row["notice"] or "", row["is_shared"])


@dataclass(frozen=True)
class Selection:
    catalog: MemoryCatalog
    drawings: tuple[Drawing, ...]


def _selection(rows: list[Row], ctx: QueryContext, brands: BrandIndex) -> Selection:
    products: dict[str, Product] = {}
    variants, drawings = [], []
    for row in rows:
        vid, pid = row["variant_id"], row["product_id"]
        brand = row["name_zh"] + "/" + row["name_en"]
        if vid not in ctx.scopes or brands.resolve(brand).brand_id != row["brand_id"]:
            continue
        common = dict(scope=vid, batch=ctx.batch, product_id=pid)
        source = _catalog_source(ctx.batch, vid, pid)
        products.setdefault(pid, Product(**common, brand_id=row["brand_id"], brand_raw=brand,
                                         model_raw=row["model_raw"], category_id=row["category_id"], sources=(source,)))
        sources = [_source("v_specs", ctx.batch, vid, f"variant_id={vid}")]
        if row["interfaces"]:
            sources.append(_source("v_interfaces", ctx.batch, vid, f"variant_id={vid}"))
        variants.append(Variant(**common, variant_id=vid, attributes=_attributes(row), sources=tuple(sources)))
        drawings.extend(_drawing(d, ctx, pid, vid) for d in row["drawings"] or ())
    data = Snapshot(tuple(products.values()), tuple(variants), tuple(d.asset for d in drawings),
                    tuple(d.link for d in drawings))
    return Selection(MemoryCatalog(data), tuple(drawings))


def _interval(target: str, variant: Variant) -> str:
    name = re.sub("^(?:最大|最小)|(?:范围|上限|下限)$", "", target)
    attrs = dict(variant.attributes)
    lo, hi = attrs.get("最小" + name), attrs.get("最大" + name)
    if target.startswith(("最大", "最小")) or target.endswith(("上限", "下限")):
        value = hi if target.startswith("最大") or target.endswith("上限") else lo
        return target + " " + (value or "参数库未收录")
    if lo and hi:
        return target + " " + (lo if lo == hi else f"{lo} 至 {hi}")
    if lo or hi:
        side, missing = ("最小", "最大") if lo else ("最大", "最小")
        return f"{side}{name} {lo or hi}、{missing}{name} 参数库未收录"
    if target == name and name in attrs:
        return name + " " + attrs[name]
    return target + " 参数库未收录"


def _expand_bounds(text: str) -> str:
    # 前置与后置修饰均绑定到相邻的同一参数，不跨字段分配端点。
    names = "|".join(_RANGES)
    bound = r"最大值?|最小值?|上限|下限"
    join = r"(?:以及|[和及与、,，])"
    pair = rf"(?:{bound}){join}(?:{bound})"
    text = text.replace("上下限", "上限和下限").replace("下上限", "下限和上限")

    def expand(match: re.Match[str]) -> str:
        field = match["before"] or match["after"]
        return "、".join(("最大" if item.startswith(("上", "最大")) else "最小") + field
                        for item in re.findall(bound, match[0]))

    text = re.sub(rf"(?P<before>{names})的?{pair}(?!的?(?:{names}))|{pair}的?(?P<after>{names})", expand, text)
    text = re.sub(rf"({names})的?(最大|最小)值?(?!的?(?:{names}))", r"\2\1", text)
    return re.sub(rf"({names})的(上限|下限|范围)", r"\1\2", text)


def _answer(question: str, variant: Variant) -> str:
    labels = [*_PORTS.values(), *(name for name, _ in _FIELDS.values())]
    interval = r"(?:最大|最小)?(?:" + "|".join(_RANGES) + r")(?:范围|上限|下限)?"
    pattern = "|".join([interval, *labels, "接口", "分辨率"])
    text = re.sub(r"\s+", "", question.upper()).replace("像元大小", "像元尺寸")
    text = AXES.sub(lambda m: "、".join(axis + "向分辨率" for axis in re.findall("[XYZ]", m[0])), text)
    port = "(?:" + "|".join(p[:-2] for p in _PORTS.values()) + ")"
    series = rf"{port}(?:(?:以及|[和及与、，,]){port})+接口"
    text = re.sub(series, lambda m: "、".join(p + "接口" for p in re.findall(port, m[0])), text)
    text = _expand_bounds(text)
    targets = re.findall(pattern, text)
    parts = []
    for target in dict.fromkeys(targets):
        if re.fullmatch(interval, target):
            parts.append(_interval(target, variant))
            continue
        values = [f"{label} {value}" for label, value in variant.attributes
                  if label == target or (target in {"接口", "分辨率"} and label.endswith(target))]
        parts.extend(values or [target + " 参数库未收录"])
    for other in dict.fromkeys(UNSUPPORTED.findall(text)):
        if other in {"视野", "视场范围", "景深"}:
            parts.append(other + " 需结合成像条件核算，暂不支持直接查询")
        else:
            parts.append(other + " 暂不支持查询，请核对产品规格书")
    return "、".join(dict.fromkeys(parts)) or "参数库未收录"


def parameter_evidence(hit: RetrievalResult) -> tuple[str, ...]:
    if len(hit.products) != 1 or hit.images or hit.cases or hit.fragments:
        raise ValueError("产品参数归属不明")
    product = hit.products[0]
    if len(product.variant_ids) != 1 or product.match not in {"exact_model", "variant"}:
        raise ValueError("缺少唯一规格")
    pid, vid = product.product_id, product.variant_ids[0]
    versions = {doc.revision for doc in hit.documents}
    if len(versions) != 1:
        raise ValueError("规格版本不一致")
    batch = versions.pop()
    sources = [_catalog_source(batch, vid, pid), _source("v_specs", batch, vid, f"variant_id={vid}")]
    if any(e.document_id == "v_interfaces" for e in hit.evidence):
        sources.append(_source("v_interfaces", batch, vid, f"variant_id={vid}"))
    elif re.search(r"接口 (?!参数库未收录)", hit.answer):
        raise ValueError("缺少接口依据")
    expected = [s.public() for s in sources]
    ids = tuple(e.evidence_id for _, e in expected)
    if (len(hit.documents) != len(ids) or len(hit.evidence) != len(ids)
            or any(d not in hit.documents or e not in hit.evidence for d, e in expected)
            or sorted(product.evidence_ids) != sorted(ids)):
        raise ValueError("产品与规格依据不一致")
    return ids


_MOUNT = re.compile(r"(?<=\s)([CF](?=口)|M\d{2,3})口?\s*(?=的?(?:尺寸图|外形图))", re.I)


def drawing_route(req: RetrievalRequest, brands: BrandIndex | None) -> Route:
    """仅处理型号和图名之间独立的卡口词，不删除型号内部的字符。"""
    if req.intent in {"auto", "drawing"} and not req.attachment_id and _MOUNT.search(req.question):
        clean = _MOUNT.sub("", req.question)
        return decide(req.model_copy(update={"question": clean}), brands)
    return decide(req, brands)


def _choose_mount(request: RetrievalRequest, selection: Selection, ctx: QueryContext) -> RetrievalRequest | RetrievalResult:
    match = _MOUNT.search(request.question)
    if not match:
        return request
    variants = [v for v in selection.catalog.read(ctx).variants
                if (not request.variant_id or request.variant_id == v.variant_id)
                and any(k == "镜头接口" and s.casefold() == match[1].casefold() for k, s in v.attributes)]
    if len(variants) == 1:
        return request.model_copy(update={"variant_id": variants[0].variant_id})
    if variants:
        return RetrievalResult(request_id=ctx.request_id, question=request.question, intent="drawing", status="clarify",
                               missing_fields=["variant_id"], answer="该卡口有多条规格，请补充规格编号。")
    return RetrievalResult(request_id=ctx.request_id, question=request.question, intent="drawing", status="no_match",
                           answer="未找到符合该型号和卡口的已发布规格。")


@dataclass(frozen=True)
class ProductViews:
    connect: Callable[[], Any]
    batch: str

    def select(self, ctx: QueryContext, brands: BrandIndex, target: str, image: bool = False) -> Selection:
        return self._read(ctx, brands, target, _BY_IMAGE if image else _BY_MODEL)

    def by_digest(self, ctx: QueryContext, digest: str) -> Selection:
        return self._read(ctx, load_brands(), digest, _BY_HASH)

    def _read(self, ctx: QueryContext, brands: BrandIndex, target: str, sql: str) -> Selection:
        if ctx.batch != self.batch:
            raise PermissionError
        with closing(self.connect()) as conn, closing(conn.cursor()) as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(sql, (json.dumps(sorted(ctx.scopes)), target))
            names = [desc[0] for desc in cursor.description]
            return _selection([dict(zip(names, row, strict=True)) for row in cursor.fetchall()], ctx, brands)

    def lookup(self, req: RetrievalRequest, ctx: QueryContext, brands: BrandIndex) -> RetrievalResult | None:
        drawing = req.intent == "drawing"
        model = req.model
        if not drawing:
            tokens = _models(req.question)
            if len(tokens) != 1 or not PARAMETER.search(req.question):
                return None
            model = next(iter(tokens.values()))
        if not model:
            return None
        data = self.select(ctx, brands, _model_key(model))
        if not drawing and not req.model and re.search(r"\s[XYZ]$", model, re.I):
            if (re.search(re.escape(model) + r"\s+分辨率", req.question, re.I)
                    and not any(_model_key(p.model_raw) == _model_key(model) for p in data.catalog.read(ctx).products)):
                model = model[:-1].strip()
                data = self.select(ctx, brands, _model_key(model))
        request = req.model_copy(update={"model": model, "intent": "drawing"})
        if drawing:
            choice = _choose_mount(request, data, ctx)
            if isinstance(choice, RetrievalResult):
                return choice
            request = choice
        hit = lookup_drawing(request, brands, data.catalog, ctx)
        if drawing:
            notices = {d.asset.revision: d for d in data.drawings}
            for image in hit.images:
                for resource in image.resources:
                    meta = notices[resource.revision]
                    resource.shared = resource.shared or meta.shared
                    if meta.notice and meta.notice not in hit.warnings:
                        hit.warnings.append(meta.notice)
            return hit
        hit.intent = req.intent
        if not hit.products or len(hit.products) > 1:
            return hit
        ids = hit.products[0].variant_ids
        variants = [v for v in data.catalog.read(ctx).variants if v.variant_id in ids]
        question = re.sub(re.escape(model), " ", req.question, count=1, flags=re.I)
        answers = [_answer(question, v) for v in variants]
        hit.images = []
        hit.warnings = []
        used = set(hit.products[0].evidence_ids)
        hit.evidence = [e for e in hit.evidence if e.evidence_id in used]
        hit.documents = [d for d in hit.documents if any(e.document_id == d.document_id for e in hit.evidence)]
        if len(variants) > 1:
            hit.status, hit.missing_fields = "clarify", ["variant_id"]
            hit.answer = "请确认规格：" + "；".join(f"{v.variant_id}（{a}）" for v, a in zip(variants, answers))
        else:
            hit.answer = answers[0] if answers else "参数库未收录"
            missing = "参数库未收录" in hit.answer
            hit.status = "partial" if missing or "暂不支持" in hit.answer else "ok"
            if missing:
                hit.warnings.append("已找到型号，指定参数未收录。")
            if "暂不支持" in hit.answer:
                hit.warnings.append("部分参数尚未接入查询，请核对产品规格书。")
        return hit

    def bindings(self, auth: Authorized, key: ImageKey) -> tuple[Drawing, ...]:
        selected = self.select(auth.context, load_brands(), key.asset_id, image=True)
        return tuple(d for d in selected.drawings
                     if d.asset.asset_id == key.asset_id and d.asset.revision == key.revision)

    def permissions(self, auth: Authorized, key: ImageKey) -> tuple[Permission, ...]:
        return tuple(Permission(resource=Version(**key.model_dump(), kind="dimension", digest=d.digest,
                                                  media_type=d.media, availability="ready", quality="normal",
                                                  shared=d.shared), scope=d.asset.scope, batch=self.batch,
                                user=auth.actor.user, conversation=auth.actor.conversation, active=True,
                                link_id=d.link.link_id, evidence_id=d.link.sources[0].evidence_id,
                                verification="verified", displayable=True) for d in self.bindings(auth, key))
