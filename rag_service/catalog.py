"""只读目录端口。批次用于一致性读取，资源与文档版本分别用于引用。"""

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Literal, Protocol
from urllib.parse import unquote

from pydantic import TypeAdapter

from .contracts import DocRef, EvidenceRef, ImageResource, ResourceId, Revision, Verification

_ID = TypeAdapter(ResourceId)
_BATCH = TypeAdapter(Revision)
_LOCATOR = re.compile(
    r"\\|:/|(?:^|[\s=,;，。；、(（\[\"'<>])/(?!\s)|(?:^|[^\w])\.\.?/"
    r"|/[^\s/]*\.(?:png|jpe?g|gif|svg|webp|bmp|tiff?|csv|xls[xm]?|docx?|pdf|json|html?|md|txt|zip"
    r"|st(?:ep|p|l)|dw[gft]|dxf|ige?s|sld(?:prt|asm|drw))(?![a-z0-9])"
    r"|(?:folder|private|uploads|storage|dimension|assets|images|home|users|var|tmp)/[^\s/]+/"
    r"|data:|base64,|bearer\s|(?:token|signature|password|api[_-]?key|credential|authorization)\s*[:=]"
    r"|[A-Za-z0-9+/]{160,}", re.IGNORECASE,
)


def safe_label(text: str) -> bool:
    """限制公开标签中的定位符，保留型号内部的斜杠。"""
    return not _LOCATOR.search(unicodedata.normalize("NFKC", unquote(text)))


@dataclass(frozen=True, slots=True)
class QueryContext:
    request_id: str
    scopes: frozenset[str]
    batch: str

    def __post_init__(self) -> None:
        _ID.validate_python(self.request_id, strict=True)
        _BATCH.validate_python(self.batch, strict=True)
        if type(self.scopes) is not frozenset or not self.scopes:
            raise ValueError("授权域必须是非空冻结集合")
        for scope in self.scopes:
            _ID.validate_python(scope, strict=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class Record:
    scope: str
    batch: str
    active: bool = True

    def __post_init__(self) -> None:
        _ID.validate_python(self.scope, strict=True)
        _BATCH.validate_python(self.batch, strict=True)
        if type(self.active) is not bool:
            raise ValueError("记录有效状态必须为布尔值")

    def visible(self, ctx: QueryContext) -> bool:
        return self.active is True and self.batch == ctx.batch and self.scope in ctx.scopes


@dataclass(frozen=True, slots=True, kw_only=True)
class Source(Record):
    """上游可公开的出处，不接收存储定位符或原始文件内容。"""

    evidence_id: str
    document_id: str
    revision: str
    title: str
    anchor: str
    variant_id: str | None = None

    def publishable(self) -> bool:
        title = unicodedata.normalize("NFKC", unquote(self.title))
        return bool(title.strip() and self.anchor.strip() and "/" not in title
                    and safe_label(self.title) and safe_label(self.anchor))

    def public(self) -> tuple[DocRef, EvidenceRef]:
        if not self.publishable():
            raise ValueError("来源缺少安全的公开标题或定位")
        doc = DocRef(document_id=self.document_id, revision=self.revision, title=self.title)
        evidence = EvidenceRef(evidence_id=self.evidence_id, document_id=self.document_id,
                               revision=self.revision, anchor=self.anchor,
                               completeness="complete", claim="产品目录记录及其原始字段")
        return doc, evidence


@dataclass(frozen=True, slots=True, kw_only=True)
class Product(Record):
    product_id: str
    brand_id: str
    brand_raw: str
    model_raw: str
    category_id: str
    sources: tuple[Source, ...]
    category_name: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Variant(Record):
    variant_id: str
    product_id: str
    sources: tuple[Source, ...]
    attributes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Asset(Record):
    """仅尺寸图目录使用，不接收全库共享标志。"""

    asset_id: str
    revision: str
    availability: Literal["ready", "missing", "unreadable", "remote_only"]
    quality: Literal["normal", "low", "unknown"]
    content_group: str | None = None

    @property
    def group(self) -> tuple[str, ...]:
        if self.content_group:
            return ("content", self.content_group)
        return ("asset", self.asset_id, self.revision)

    def public(self, shared: bool) -> ImageResource:
        return ImageResource(asset_id=self.asset_id, revision=self.revision, kind="dimension",
                             quality=self.quality, availability=self.availability, shared=shared)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProductImage(Record):
    link_id: str
    product_id: str
    asset_id: str
    revision: str
    extent: Literal["variant", "model", "series", "category"]
    verification: Verification
    sources: tuple[Source, ...]
    variant_id: str | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    products: tuple[Product, ...]
    variants: tuple[Variant, ...]
    assets: tuple[Asset, ...]
    links: tuple[ProductImage, ...]


class Catalog(Protocol):
    def read(self, ctx: QueryContext) -> Snapshot:
        """只返回当前授权域、同一有效批次及其可公开证据。"""
        ...


@dataclass(frozen=True, slots=True)
class MemoryCatalog:
    data: Snapshot

    def read(self, ctx: QueryContext) -> Snapshot:
        visible = tuple(p for p in self.data.products if p.visible(ctx))
        ids = {p.product_id for p in visible}
        variants = tuple(replace(v, sources=src) for v in self.data.variants
                         if v.visible(ctx) and v.product_id in ids
                         and (src := _sources(v.sources, ctx, {v.variant_id})))
        owners = {(v.product_id, v.variant_id) for v in variants}
        by_product: dict[str, set[str]] = {}
        for pid, vid in owners:
            by_product.setdefault(pid, set()).add(vid)
        products = tuple(replace(p, sources=src) for p in visible
                         if (src := _sources(p.sources, ctx, by_product.get(p.product_id, set()))))
        ids = {p.product_id for p in products}
        variants = tuple(v for v in variants if v.product_id in ids)
        assets = tuple(a for a in self.data.assets if a.visible(ctx))
        keys = {(a.asset_id, a.revision) for a in assets}
        links = []
        for link in self.data.links:
            if not link.visible(ctx) or link.product_id not in ids or (link.asset_id, link.revision) not in keys:
                continue
            if (link.extent == "variant") != (link.variant_id is not None):
                continue
            if link.variant_id is not None and (link.product_id, link.variant_id) not in owners:
                continue
            eligible = _authorized(link.sources, ctx, {link.variant_id} if link.variant_id else set())
            if link.sources and not eligible:
                continue
            # 冲突可独立阻断选图，不能让标题或定位符的公开性决定是否解禁。
            public = tuple(s for s in eligible if s.publishable())
            if public or link.verification == "conflict":
                links.append(replace(link, sources=public))
        return Snapshot(products, variants, assets, tuple(links))


def _authorized(sources: tuple[Source, ...], ctx: QueryContext, variants: set[str]) -> tuple[Source, ...]:
    return tuple(s for s in sources if s.visible(ctx) and (s.variant_id is None or s.variant_id in variants))


def _sources(sources: tuple[Source, ...], ctx: QueryContext, variants: set[str]) -> tuple[Source, ...]:
    return tuple(s for s in _authorized(sources, ctx, variants) if s.publishable())
