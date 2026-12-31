from dataclasses import replace

import pytest
from pydantic import ValidationError

from rag_service.catalog import MemoryCatalog, QueryContext, Snapshot
from rag_service.contracts import RetrievalRequest
from rag_service.retrieval import lookup_drawing
from retrieval_samples import BRANDS, CTX, query, sample


def test_exact_auto_and_no_implicit_question() -> None:
    hit = query("　ｊｌ-MAL-184-v1 ", intent="auto", min_score=1)
    assert hit.status == "ok" and hit.products[0].brand == "嘉励/jiali"
    assert hit.products[0].model == "JL-MAL-184-V1" and hit.products[0].score is None
    assert hit.images[0].resources[0].asset_id == "mal1"
    assert hit.evidence[0].anchor.startswith("第2行")
    req = RetrievalRequest(question="JL-MAL-184-V1 的图")
    assert lookup_drawing(req, BRANDS, MemoryCatalog(sample()), CTX).missing_fields == ["model"]


@pytest.mark.parametrize("term", ["OPT", "opt", "ＯＰＴ"])
def test_brand_alias(term: str) -> None:
    assert query("OPT-CO40", brand_filter=[term]).products[0].brand == "奥普特/OPT"


@pytest.mark.parametrize("term", ["海康机器人/Hikrobot", "华睿科技/Huaray", "大华/OPT"])
def test_reject_one_bad_brand_in_list(term: str) -> None:
    result = query("OPT-CO40", brand_filter=["OPT", term])
    assert result.status == "clarify" and result.missing_fields == ["brand_filter"]
    assert not result.products


def test_no_filter_widening() -> None:
    for args in ({"brand_filter": ["大华"]}, {"category_ids": ["codereader"]}, {"variant_id": "ch_C"}):
        assert query("OPT-CO40", **args).status == "no_match"
    with pytest.raises(ValidationError):
        RetrievalRequest(model="a", brand_filter=[" "])
    for model in ["OPT-CO4", "OPTCO40", "OPT-CO40(1)", "AX7C10M", "ZP-NO-SUCH-MODEL"]:
        miss = query(model)
        assert miss.status == "no_match" and miss.answer == "参数库未收录"
        assert not (miss.products or miss.images or miss.evidence)


def test_categories_before_limit() -> None:
    answer = query("MC2501A", top_k=1)
    assert answer.status == "clarify" and answer.missing_fields == ["category_ids"]
    assert "线扫镜头" in answer.answer and "普通镜头" in answer.answer
    assert len(answer.products) == 2 and not answer.images
    for category, asset in [("linescanlens", "mc1"), ("normallens", "mc2")]:
        selected = query("MC2501A", category_ids=[category])
        assert selected.status == "ok" and selected.images[0].resources[0].asset_id == asset


def test_normalized_collision_and_wrong_raw_brand() -> None:
    s = sample()
    p = s.products[0]
    evidence = replace(p.sources[0], evidence_id="synthetic", document_id="synthetic",
                       title="受控冲突样本", anchor="测试记录", variant_id=None)
    other = replace(p, model_raw=p.model_raw.lower(), product_id="other", brand_id="opt",
                    brand_raw="OPT", sources=(evidence,))
    data = replace(s, products=(other, *s.products))
    assert query(p.model_raw, data, top_k=1).missing_fields == ["brand_filter"]
    assert query(p.model_raw, data, brand_filter=["jiali"]).status == "ok"
    assert query(p.model_raw, replace(s, products=(replace(p, brand_id="opt"),))).status == "no_match"


def test_duplicate_rows_keep_two_sources() -> None:
    hit = query("R5016MG-12M-WGG01")
    assert len(hit.products) == len(hit.products[0].variant_ids) == len(hit.images) == 1
    assert set(hit.products[0].evidence_ids) == {"codereader_2", "codereader_97"}
    assert len(hit.evidence) == 2


def test_hidden_product_cannot_change_clarification_or_share() -> None:
    s = sample()
    p = next(p for p in s.products if p.product_id == "id50")
    rest = tuple(x for x in s.products if x != p)
    # 只留一个可见焦距，排除同型号多规格本身带来的共享标志。
    s = replace(s, variants=tuple(v for v in s.variants if v.product_id != "id13" or v.variant_id == "id13_6"))
    baseline = query("MV-ID3013PM", replace(s, products=rest))
    assert not baseline.images[0].resources[0].shared
    for flags in ({"scope": "private"}, {"active": False}, {"batch": "old"}):
        hidden = replace(p, **flags)
        data = replace(s, products=(hidden, *rest))
        assert query("MV-ID3013PM", data) == baseline
        assert query(p.model_raw, data) == query("NOT-PRESENT", data)
        collision = replace(hidden, model_raw="MV-ID3013PM")
        assert query("MV-ID3013PM", replace(s, products=(collision, *rest)), top_k=1) == baseline


def test_hidden_variant_or_evidence() -> None:
    s = sample()
    variants = tuple(replace(v, scope="private") if v.variant_id == "ch_M58" else v for v in s.variants)
    limited = replace(s, variants=variants)
    hit = query("MV-CH250-90YM", limited)
    assert hit.status == "ok" and "M58" not in hit.model_dump_json()
    assert "932" not in hit.model_dump_json()
    assert query("MV-CH250-90YM", limited, variant_id="ch_M58").status == "no_match"
    p = s.products[0]
    hidden = replace(p.sources[0], scope="private")
    assert query(p.model_raw, replace(s, products=(replace(p, sources=(hidden,)),))).status == "no_match"


def test_missing_context_and_catalog_error() -> None:
    class Broken:
        def read(self, ctx: QueryContext) -> Snapshot:
            raise RuntimeError("PRIVATE_DIAGNOSTIC")

    req = RetrievalRequest(model="MC2501A")
    assert lookup_drawing(req, BRANDS, Broken(), None).error_code == "access_denied"
    failure = lookup_drawing(req, BRANDS, Broken(), CTX)
    assert failure.status == "error" and not failure.question
    assert "PRIVATE_DIAGNOSTIC" not in failure.model_dump_json()


@pytest.mark.parametrize("scopes", ["demo-other", b"demo", ["demo"], frozenset(), frozenset({None}), frozenset({" "})])
def test_invalid_scope_types(scopes: object) -> None:
    with pytest.raises(ValueError):
        replace(CTX, scopes=scopes)


def test_context_and_record_validation() -> None:
    s = sample()
    for bad in (None, " ", "/bad"):
        with pytest.raises(ValueError):
            replace(CTX, batch=bad)
        with pytest.raises(ValueError):
            replace(CTX, request_id=bad)
    for bad_flag in ("false", 1, None):
        with pytest.raises(ValueError):
            replace(s.products[0], active=bad_flag)
    req = RetrievalRequest(model="JL-MAL-184-V1")
    outside = replace(CTX, scopes=frozenset({"demo-other"}))
    assert lookup_drawing(req, BRANDS, MemoryCatalog(s), outside).status == "no_match"
    assert lookup_drawing(req, BRANDS, MemoryCatalog(s), CTX).status == "ok"
    # 模拟绕过构造器传入的无效上下文，错误响应本身也必须安全。
    broken = replace(CTX)
    object.__setattr__(broken, "request_id", "/bad")
    failure = lookup_drawing(req, BRANDS, MemoryCatalog(s), broken)
    assert failure.status == "error" and "/bad" not in failure.model_dump_json()


@pytest.mark.parametrize("value", [
    "D:/synthetic/client/private.csv", r"D:\synthetic\client\private.csv",
    "image=/synthetic/client/image.png", "folder/opt/dimension/1.png", "参见：/synthetic/client/file",
    "查看 ../folder/private.pdf 的内容", "链接 https://example.invalid/photo?signature=test",
    "请看附件folder/小图.png里的接线", "输入：/var/data/image",
    "标记：token=example", "来源 folder%2Fopt%2F1.png", "附图 data:image/png;base64,AAAA",
    "Cameras/OPT/Model.step", "原图在/资料/镜头/外形.dwg", "图纸/夹具.StP",
    "CAD/Model.DXF", "参考/机械图/底板.SLDPRT的尺寸",
])
def test_locator_not_published(value: str) -> None:
    s = sample()
    product = s.products[0]
    source = product.sources[0]
    for field in ("title", "anchor"):
        unsafe = replace(source, **{field: value})
        with pytest.raises(ValueError):
            unsafe.public()
        data = replace(s, products=(replace(product, sources=(unsafe,)),))
        assert query(product.model_raw, data).status == "no_match"
    response = query(product.model_raw, question=value)
    assert response.status == "ok" and not response.question and value not in response.model_dump_json()
    variants = tuple(replace(v, attributes=(("镜头接口", value),)) for v in s.variants)
    ambiguous = query("MV-CH250-90YM", replace(s, variants=variants))
    assert ambiguous.status == "clarify" and value not in ambiguous.model_dump_json()


@pytest.mark.parametrize("question", [
    "AX7C10M/CK250 的尺寸图？", "线速 300 mm/s，镜头/光源怎么选？",
    "支持 GigE / USB3.0 吗？", "海康威视/hikvision 的相机", "PFM-DM2727W/R/G/B", "USB/IO/PLC 接口",
    "usb/io/plc 接口", "PFM-HX12030C080W/R/G/B",
])
def test_safe_technical_question(question: str) -> None:
    assert query("AX7C10M/CK250", question=question).question == question


@pytest.mark.parametrize("title,anchor", [
    ("产品.csv", "第22行 productmodel、dimension"),
    ("接口手册.pdf", "第5页 第2章 usb/io/plc"),
    ("接线说明", "USB/IO/PLC 接口"),
])
def test_public_fields_kept_independently(title: str, anchor: str) -> None:
    s = sample()
    p = s.products[0]
    src = replace(p.sources[0], document_id="guide", evidence_id="guide_part", title=title, anchor=anchor)
    path = "原图在/资料/镜头/外形.dwg"
    unsafe = replace(src, evidence_id="internal", anchor=path)
    data = replace(s, products=(replace(p, sources=(unsafe, src)),))
    hit = query(p.model_raw, data, question="usb/io/plc 支持吗？")
    assert hit.status == "ok" and hit.question == "usb/io/plc 支持吗？"
    assert any(d.title == title for d in hit.documents)
    assert any(e.anchor == anchor for e in hit.evidence)
    assert path not in hit.model_dump_json() and "internal" not in hit.model_dump_json()
    attrs = ((path, "不可见"), ("位置", path), ("接口", "usb/io/plc"))
    variants = tuple(replace(v, attributes=attrs) for v in s.variants)
    response = query("MV-CH250-90YM", replace(s, variants=variants))
    assert response.status == "clarify" and "接口 usb/io/plc" in response.answer
    assert path not in response.answer and "不可见" not in response.answer
