"""仅发布持续可核验的来源。一个字节组不按产品数截断。"""

import re
from dataclasses import dataclass, field
from urllib.parse import unquote

from .case_catalog import CaseAsset, public
from .case_retrieval import _ref
from .catalog import Asset, QueryContext, Source
from .contracts import (CaseRef, DocRef, EvidenceRef, FragmentHit, ImageAssociation, ImageRef,
                        ImageResource, ProductHit, RetrievalResult)
from .manual_catalog import ManualAsset
from .manual_images import Binding, _resource
from .original_catalog import OriginalFile
from .original_sources import Citation, Drawing, Fact, Origin
from .retrieval import _model_key


@dataclass(slots=True)
class Ledger:
    docs: dict[tuple[str, str], DocRef] = field(default_factory=dict)
    refs: dict[str, EvidenceRef] = field(default_factory=dict)
    links: dict[str, ImageAssociation] = field(default_factory=dict)
    resources: dict[str, ImageResource] = field(default_factory=dict)
    products: dict[str, ProductHit] = field(default_factory=dict)
    fragments: dict[str, FragmentHit] = field(default_factory=dict)
    cases: dict[str, CaseRef] = field(default_factory=dict)

    def record(self, doc: DocRef, ref: EvidenceRef) -> None:
        if self.docs.setdefault((doc.document_id, doc.revision), doc) != doc:
            raise ValueError("文档冲突")
        if self.refs.setdefault(ref.evidence_id, ref) != ref:
            raise ValueError("证据冲突")

    def source(self, src: Source) -> None:
        self.record(*src.public())

    def link(self, link: ImageAssociation) -> None:
        link.evidence_ids.sort()
        if self.links.setdefault(link.link_id, link) != link:
            raise ValueError("关联冲突")

    def drawing(self, row: Drawing) -> None:
        m, c = row.mapping, row.candidate
        link = m.association()
        self.link(link)
        for src in (*c.sources(), *m.link.sources):
            self.source(src)
        hit = c.hit(False)
        hit.match = "hash"
        product = self.products.setdefault(hit.product_id, hit)
        if (product.model, product.brand) != (hit.model, hit.brand):
            raise ValueError("型号冲突")
        product.variant_ids = sorted(set(product.variant_ids + hit.variant_ids))
        product.evidence_ids = sorted(set(product.evidence_ids + hit.evidence_ids + link.evidence_ids))

    def citation(self, row: Citation) -> None:
        e, pic, case = row.entry, row.picture, row.case
        d, f = e.document, e.fragment
        doc = DocRef(document_id=d.document_id, title=d.title, revision=d.revision)
        ref = _ref(e)
        if not case and not f.section.strip():
            ref.claim = "手册原文"
        self.record(doc, ref)
        self.record(doc, pic.evidence() if isinstance(pic, Binding) else pic.reference())
        link = pic.association()
        self.link(link)
        hit = FragmentHit(document_id=d.document_id, revision=d.revision, fragment_id=f.fragment_id,
                          excerpt=f.text, match="hash", evidence_ids=[ref.evidence_id])
        if self.fragments.setdefault(f.fragment_id, hit) != hit:
            raise ValueError("片段冲突")
        if case:
            item = CaseRef(case_id=case.case_id, title=case.title, role="illustration",
                           match="hash", evidence_ids=link.evidence_ids)
            current = self.cases.setdefault(case.case_id, item)
            current.evidence_ids = sorted(set(current.evidence_ids + item.evidence_ids))

    def add(self, row: Fact) -> None:
        if isinstance(row, Drawing):
            self.drawing(row)
            asset = row.mapping.asset
        elif isinstance(row, Citation):
            self.citation(row)
            asset = row.picture.asset
        else:
            asset = row.asset
            doc, ref = row.source.public()
            ref.claim = f"原件出处 {asset.asset_id}（{asset.revision}）"
            self.record(doc, ref)
        self.resources[asset.asset_id] = _image_resource(asset)


def _image_resource(asset: Asset | ManualAsset | CaseAsset) -> ImageResource:
    if isinstance(asset, Asset):
        return asset.public(False)
    if isinstance(asset, ManualAsset):
        return _resource(asset, False)
    if not isinstance(asset, CaseAsset):
        raise ValueError("未知图片类型")
    return ImageResource(asset_id=asset.asset_id, revision=asset.revision, kind="case",
                         availability=asset.availability, quality=asset.quality, shared=False)


def _safe(value: str, attachment: str) -> bool:
    if not isinstance(value, str):
        return False
    # 短引用只匹配完整标识，避免把型号内部的相同字符当作凭据。
    if any(attachment in text and (len(attachment) >= 12 or
           re.search(r"(?<![\w-])" + re.escape(attachment) + r"(?![\w-])", text))
           for text in (value, unquote(value))):
        return False
    return public(value) and not re.search(r"[a-f0-9]{64}|(?:^|\W)(?:iVBORw0KGgo|/9j/)|(?:^|\s)\w+://", value, re.I)


def _allowed_origin(row: Origin, attachment: str) -> bool:
    src = row.source
    if not all(_safe(v, attachment) for v in (src.document_id, src.evidence_id, src.revision,
                                               src.title, src.anchor, row.asset.asset_id, row.asset.revision)):
        return False
    try:
        src.public()
        _image_resource(row.asset)
        return True
    except ValueError:
        return False


def allowed_origins(files: tuple[OriginalFile, ...], ctx: QueryContext, attachment: str) -> set[Origin]:
    # 先隔离无法公开的单条出处，避免其参与文档版本裁决。
    return {row for f in files for src in f.origins if src.visible(ctx) and src.variant_id is None
            and _allowed_origin(row := Origin(f.asset, src), attachment)}


def _clarify(rows: set[Fact], products: list[ProductHit], attachment: str) -> tuple[list[str], str]:
    models = {_model_key(p.model): p.model for p in products}
    if len(models) > 1:
        return ["model"], "请确认型号，可选" + "、".join(sorted(models.values())) + "。"
    brands = {p.brand for p in products}
    if len(brands) > 1:
        return ["brand_filter"], "请确认品牌，可选" + "、".join(sorted(brands)) + "。"
    labels = {"linescanlens": "线扫镜头", "normallens": "普通镜头", "macrolens": "微距镜头"}
    categories = {}
    for row in rows:
        if isinstance(row, Drawing):
            p = row.candidate.product
            label = p.category_name or labels.get(p.category_id, p.category_id)
            if _safe(label, attachment):
                categories[p.category_id] = label
            else:
                categories[p.category_id] = "类别待核对"
    if len(categories) > 1:
        return ["category_ids"], "请确认产品类别，可选" + "、".join(sorted(categories.values())) + "。"
    if len({v for p in products for v in p.variant_ids}) > 1:
        return ["variant_id"], "多个规格共用此图，请确认规格。"
    return [], ""


def publish(rid: str, rows: set[Fact], attachment: str) -> RetrievalResult:
    if not rows:
        return RetrievalResult(request_id=rid, intent="upload", question="", status="no_match",
                               answer="当前范围内未找到可核验的相同原图。")
    book = Ledger()
    for row in rows:
        book.add(row)
    products = [book.products[i] for i in sorted(book.products)]
    resources = [book.resources[i] for i in sorted(book.resources)]
    multiple = any(len(p.variant_ids) > 1 for p in products)
    for r in resources:
        r.shared = multiple or len(products) + len(book.fragments) > 1 or len(resources) > 1
    image = ImageRef(match="hash", resources=resources, evidence_ids=sorted(book.refs),
                     associations=[book.links[i] for i in sorted(book.links)])
    warnings = []
    if any(r.quality == "low" for r in resources):
        warnings.append("该图片清晰度较低，仅供参考，具体参数请以产品手册或原始规格资料为准。")
    if any(r.quality == "unknown" for r in resources):
        warnings.append("图片质量尚未核实。")
    answer = "已核对相同原图。文档及案例配图仅证明引用关系。"
    missing, prompt = _clarify(rows, products, attachment)
    answer += prompt
    result = RetrievalResult(request_id=rid, intent="upload", question="", answer=answer,
        status="clarify" if missing else "partial" if warnings else "ok", warnings=warnings,
        missing_fields=missing, images=[image], products=products,
        fragments=[book.fragments[i] for i in sorted(book.fragments)],
        cases=[book.cases[i] for i in sorted(book.cases)],
        documents=[book.docs[i] for i in sorted(book.docs)], evidence=[book.refs[i] for i in sorted(book.refs)])
    for item in [*products, *resources, *image.associations, *result.documents, *result.evidence,
                 *result.fragments, *result.cases]:
        for value in item.model_dump().values():
            fields = value if isinstance(value, list) else [value]
            if any(not _safe(v, attachment) for v in fields if isinstance(v, str)):
                raise ValueError("非公开字段")
    return RetrievalResult.model_validate_json(result.model_dump_json())
