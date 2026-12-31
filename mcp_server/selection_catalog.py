"""消费上游已授权的产品快照；不分配身份，不对原始资料做去重或选型。"""
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

if __package__:
    from .selection_brands import BrandResolver, resolve_brand
    from .selection_facts import Contract, Evidence, Id, Revision, Text, Verification, register_evidence
else:
    from selection_brands import BrandResolver, resolve_brand
    from selection_facts import Contract, Evidence, Id, Revision, Text, Verification, register_evidence


FieldName = Annotated[Text, StringConstraints(pattern=r"^\S(?:.*\S)?$")]


def _missing(raw: str | None) -> bool:
    return raw is None or raw.strip() in {"", "-", "[null]", "参数库未收录"}


class Attribute(Contract):
    name: FieldName
    raw: Text | None = None
    unit: Text | None = None
    state: Literal["verified", "pending", "conflict", "not_recorded"]

    @property
    def display_value(self) -> str | None:
        return "参数库未收录" if self.state == "not_recorded" else self.raw

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if self.state == "not_recorded" and self.raw is not None:
            raise ValueError("参数库未收录的字段不可赋值")
        if self.state == "verified" and _missing(self.raw):
            raise ValueError("参数库未收录")
        return self


class Record(Contract):
    product_id: Id
    batch: Revision
    revision: Revision
    active: bool
    verification: Verification
    sources: Annotated[tuple[Evidence, ...], Field(min_length=1)]


class Product(Record):
    brand_id: Id
    brand_raw: Text
    category_id: Id
    model_raw: Text

    @model_validator(mode="after")
    def valid_model(self) -> Self:
        if _missing(self.model_raw):
            raise ValueError("缺项不能作为真实型号")
        return self


class Variant(Record):
    variant_id: Id
    attributes: tuple[Attribute, ...]
    required_fields: tuple[FieldName, ...] = ()

    @model_validator(mode="after")
    def fields_unique(self) -> Self:
        if len({a.name for a in self.attributes}) != len(self.attributes):
            raise ValueError("冲突属性应保留冲突状态与来源")
        return self


class ProductRef(Contract):
    product_id: Id
    variant_id: Id
    batch: Revision
    product_revision: Revision
    variant_revision: Revision


class Snapshot(Contract):
    batch: Revision
    products: tuple[Product, ...]
    variants: tuple[Variant, ...]


@dataclass(frozen=True, slots=True, init=False)
class Catalog:
    snapshot: Snapshot

    def __init__(self, snapshot: Snapshot, resolver: BrandResolver) -> None:
        data = Snapshot.model_validate(snapshot)
        products = {p.product_id: p for p in data.products}
        if len(products) != len(data.products) or len({v.variant_id for v in data.variants}) != len(data.variants):
            raise ValueError("同一快照内产品或规格身份重复")
        for product in data.products:
            match = resolve_brand(resolver, product.brand_raw)
            if match.status != "matched" or match.brand_id != product.brand_id:
                raise ValueError("原始品牌与正式品牌身份不一致")
        self._check_sources(data, set(products))
        object.__setattr__(self, "snapshot", data)

    @staticmethod
    def _check_sources(data: Snapshot, products: set[str]) -> None:
        evidence: dict[str, Evidence] = {}
        for record in (*data.products, *data.variants):
            if record.batch != data.batch or record.product_id not in products:
                raise ValueError("记录批次或所属产品不一致")
            for source in record.sources:
                register_evidence(evidence, source)

    def verify(self, ref: ProductRef) -> tuple[Product, Variant]:
        ref = ProductRef.model_validate(ref)
        product = next((p for p in self.snapshot.products if p.product_id == ref.product_id), None)
        variant = next((v for v in self.snapshot.variants if v.variant_id == ref.variant_id), None)
        if not product or not variant or variant.product_id != product.product_id:
            raise ValueError("产品与规格归属不一致")
        if (ref.batch != self.snapshot.batch or ref.product_revision != product.revision
                or ref.variant_revision != variant.revision):
            raise ValueError("引用不属于当前批次或产品规格版本")
        if any(not r.active or r.verification != "verified" for r in (product, variant)):
            raise ValueError("产品或规格无效、待核验或冲突")
        if any(a.state == "conflict" for a in variant.attributes):
            raise ValueError("存在规格冲突")
        known = {a.name for a in variant.attributes if a.state == "verified"}
        if not known or not known.issuperset(variant.required_fields):
            raise ValueError("必要规格待核验或参数库未收录")
        return product, variant
