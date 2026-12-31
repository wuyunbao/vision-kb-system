"""行号和规格均为合成示例，产品 ID、规格 ID 与版本仅为内存测试定位符。"""
import pytest

from mcp_server.selection_catalog import Attribute, Catalog, Product, ProductRef, Snapshot, Variant
from mcp_server.selection_facts import Evidence
from rag_service.brands import load_brands

INDEX = load_brands()


def source(doc: str, row: int) -> Evidence:
    return Evidence(evidence_id=f"{doc}_{row}", document_id=doc, revision="doc1", anchor=f"line {row}")


def product(pid: str, model: str, brand: str, category: str, row: int) -> Product:
    return Product(product_id=pid, brand_id=brand, brand_raw=INDEX.resolve(brand).canonical,
                   category_id=category, model_raw=model, sources=(source(category, row),),
                   batch="b1", revision="P1", active=True, verification="verified")


def variant(p: Product, rows: tuple[int, ...], **attrs: str) -> Variant:
    return Variant(product_id=p.product_id, variant_id=f"{p.product_id}_{rows[0]}",
                   sources=tuple(source(p.category_id, i) for i in rows),
                   attributes=tuple(Attribute(name=k, raw=v, state="verified") for k, v in attrs.items()),
                   required_fields=tuple(attrs), batch=p.batch, revision="V1", active=True, verification="verified")


def ref(v: Variant) -> ProductRef:
    return ProductRef(product_id=v.product_id, variant_id=v.variant_id, batch="b1",
                      product_revision="P1", variant_revision="V1")


CAM = product("cam", "DEMO2048-48gm", "basler", "linescancamera", 2)
LIGHT = product("led", "OPT-DEMO40", "opt", "coaxiallight", 357)
READER = product("reader", "DEMO16MG-12M-X01", "dahua", "codereader", 2)
CAMERAS = tuple(variant(CAM, (i,), lensinterface=k) for i, k in [(2, "M42"), (3, "M58"), (194, "F"), (256, "C")])
LIGHTS = tuple(variant(LIGHT, (i,), color=k, power=w + "W@24V")
               for i, k, w in [(357, "白色", "4.1"), (358, "红色", "2.6"), (359, "蓝色", "4.1"), (360, "绿色", "4.1")])
CODE = variant(READER, (2, 187), focallength="14")
DATA = Snapshot(batch="b1", products=(CAM, LIGHT, READER), variants=CAMERAS + LIGHTS + (CODE,))
CAT = Catalog(DATA, INDEX)


def test_real_values_and_duplicates() -> None:
    assert [CAT.verify(ref(v))[1].attributes[0].raw for v in CAMERAS] == ["M42", "M58", "F", "C"]
    assert [tuple(a.raw for a in CAT.verify(ref(v))[1].attributes) for v in LIGHTS] == [
        ("白色", "4.1W@24V"), ("红色", "2.6W@24V"), ("蓝色", "4.1W@24V"), ("绿色", "4.1W@24V")]
    assert len([v for v in DATA.variants if v.product_id == READER.product_id]) == 1
    assert [e.anchor for e in CAT.verify(ref(CODE))[1].sources] == ["line 2", "line 187"]


@pytest.mark.parametrize("field,bad", [
    ("product_id", "led"), ("variant_id", "absent"), ("batch", "b0"),
    ("product_revision", "P0"), ("variant_revision", "V0"),
])
def test_ref(field: str, bad: str) -> None:
    with pytest.raises(ValueError):
        CAT.verify(ref(CAMERAS[0]).model_copy(update={field: bad}))


@pytest.mark.parametrize("field,bad", [
    ("active", False), ("verification", "pending"), ("verification", "conflict"), ("batch", "b0"),
])
@pytest.mark.parametrize("kind", ["product", "variant"])
def test_ineligible(kind: str, field: str, bad: object) -> None:
    p, v = CAM, CAMERAS[0]
    if kind == "product":
        p = p.model_copy(update={field: bad})
    else:
        v = v.model_copy(update={field: bad})
    with pytest.raises(ValueError):
        Catalog(Snapshot(batch="b1", products=(p,), variants=(v,)), INDEX).verify(ref(v))


@pytest.mark.parametrize("bad", ["奥普特/OPT", "大华/OPT", "华睿科技/Huaray", " "])
def test_wrong_raw_brand(bad: str) -> None:
    with pytest.raises(ValueError):
        Catalog(DATA.model_copy(update={"products": (CAM.model_copy(update={"brand_raw": bad}), LIGHT, READER)}), INDEX)


@pytest.mark.parametrize("state", ["conflict", "pending", "not_recorded"])
def test_missing_or_conflicted_attribute(state: str) -> None:
    attr = Attribute(name="lensinterface", state=state)
    changed = CAMERAS[0].model_copy(update={"attributes": (attr,)})
    catalog = Catalog(Snapshot(batch="b1", products=(CAM,), variants=(changed, CAMERAS[1])), INDEX)
    with pytest.raises(ValueError):
        catalog.verify(ref(changed))
    assert catalog.verify(ref(CAMERAS[1]))[1].attributes[0].raw == "M58"


def test_identity_collision() -> None:
    with pytest.raises(ValueError):
        Catalog(DATA.model_copy(update={"variants": DATA.variants + (variant(CAM, (2,), lensinterface="C"),)}), INDEX)
    with pytest.raises(ValueError):
        Catalog(DATA.model_copy(update={"products": DATA.products + (CAM,)}), INDEX)
    with pytest.raises(ValueError):
        Catalog(DATA.model_copy(update={"products": (CAM,)}), INDEX)


def test_empty_specification() -> None:
    empty = variant(CAM, (2,))
    assert Attribute(name="接口", state="not_recorded").display_value == "参数库未收录"
    with pytest.raises(ValueError, match="参数库未收录"):
        Catalog(Snapshot(batch="b1", products=(CAM,), variants=(empty,)), INDEX).verify(ref(empty))
