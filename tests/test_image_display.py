"""展示引用只来自已通过客户端核验的 display，使用受控目录。"""
from dataclasses import replace
from unittest.mock import Mock

import pytest

import test_manual_targets as manual
import test_mcp_retrieval_service as service
import test_retrieval_composite as s
from mcp_server.image_display import Manifest
from mcp_server.image_retrieval_contracts import ImageQuery, ImageResult
from mcp_server.image_tool import summary
from rag_service.composite_merge import index
from rag_service.catalog import Snapshot
from rag_service.manual_catalog import MemoryManualCatalog
from test_image_retrieval_client import port as port, replay
from test_image_retrieval_review import _call, _run


def check(result: ImageResult) -> tuple[str, Manifest]:
    text, wire = summary(result).split("\nVISION_IMAGES:")
    view = Manifest.model_validate_json(wire)
    assert view.status == result.status
    assert [(x.intent, x.status) for x in view.parts] == [(p.intent, p.status) for p in result.parts]
    assert [(x.asset_id, x.revision, x.parts) for x in view.images] == [
        (d.asset_id, d.revision, d.parts) for d in result.display]
    for key in ("request_id", "retrieval_trace", "evidence", "claim", "anchor", "verified_links",
                "category_ids", "variant_id", "brand_filter", "ch_M58", "ch_C"):
        assert key not in text + wire
    return text, view


@pytest.mark.parametrize("q,phrase,count", [
    (s.LAMP, "未读取图片", 1), (s.PAIR, "共享", 1), ("OPT-CO40尺寸图", "多个规格共图", 1),
    (service.CATEGORY, "线扫镜头还是普通镜头", 0), (service.QUESTIONS[4], "C 还是 M58", 0),
    (service.MISSING, "图片缺失", 0), (s.UNKNOWN, "未找到可信匹配", 0),
    (s.FIGURE, "手册", 1), (s.RIG, "不证明设备型号", 2), (s.FAQ, "文字命中", 0),
    (s.LAMP + "；" + s.UNKNOWN, "部分结果可用", 1),
])
def test_public_output(port: Mock, q: str, phrase: str, count: int) -> None:
    request = ImageQuery(question=q)
    out = _call(port, request, _run(request))
    text, view = check(out)
    assert phrase in text and len(view.images) == count
    if q == s.PAIR:
        assert view.images[0].parts == [1, 2] and view.images[0].shared
    if q == "OPT-CO40尺寸图":
        assert view.images[0].illustrative and view.images[0].multiple_specs


def test_specific(port: Mock) -> None:
    request = ImageQuery(model="OPT-CO40", variant_id="co_357")
    text, view = check(_call(port, request, _run(request)))
    assert not view.images[0].multiple_specs and "多个规格共图" not in text


def test_version(port: Mock) -> None:
    hit = s.run(s.LAMP)
    image = hit.parts[0].result.images[0]
    image.resources.append(image.resources[0].model_copy(update={"revision": "V2"}))
    image.associations.append(image.associations[0].model_copy(update={"revision": "V2", "link_id": "b"}))
    hit.sources = index(hit.parts)
    out = replay(port, hit.model_dump())
    assert {x.revision for x in check(out)[1].images} == {"sample", "V2"}
    out.display.clear()
    assert not check(out)[1].images


@pytest.mark.parametrize("state", ["unreadable", "remote_only"])
def test_not_ready(port: Mock, state: str) -> None:
    assets = (replace(s.SNAP.assets[0], availability=state), *s.SNAP.assets[1:])
    deps = replace(s.DEPS, products=s.MemoryCatalog(replace(s.SNAP, assets=assets)))
    text, view = check(replay(port, s.run(s.LAMP, deps=deps).model_dump()))
    assert not view.images and ("不可读取" if state == "unreadable" else "未本地化") in text


@pytest.mark.parametrize("verification", ["pending", "conflict", "verified"])
def test_quality(port: Mock, verification: str) -> None:
    hit = s.run(s.FIGURE)
    image = hit.parts[0].result.images[0]
    image.resources[0].quality = "low"
    image.associations[0].verification = verification
    text, view = check(replay(port, hit.model_dump()))
    assert bool(view.images) == (verification == "verified")
    assert "清晰度较低" in text


def test_untrusted_note(port: Mock) -> None:
    out = replay(port, s.run(service.CATEGORY).model_dump())
    out.warnings = ["第1项（clarify）该型号有多个产品类别，请确认是内部路径/private还是其他？"]
    text, _ = check(out)
    assert "请确认产品类别" in text and "private" not in text


def test_generic() -> None:
    out = ImageResult(status="clarify", missing_fields=["model", "brand_filter", "variant_id"])
    text, _ = check(out)
    assert all(word in text for word in ("完整产品型号", "品牌", "产品规格"))
    assert "镜头接口" not in text
    assert "无权访问" in check(ImageResult(status="error", error_code="access_denied"))[0]


def _drawing(port: Mock, snapshot: Snapshot, query: ImageQuery) -> ImageResult:
    deps = replace(s.DEPS, products=s.MemoryCatalog(snapshot))
    hit = s.retrieve_composite(s.Q(**query.model_dump()), s.DOC_CTX, deps)
    return _call(port, query, hit)


@pytest.mark.parametrize("extent", ["series", "category"])
def test_mixed_extent(port: Mock, extent: str) -> None:
    lamp = s.SNAP.links[0]
    extra = replace(lamp, extent=extent, variant_id=None, link_id="extra", asset_id="extra",
                    sources=(replace(lamp.sources[0], variant_id=None, evidence_id="extra"),))
    assets = (*s.SNAP.assets, replace(s.SNAP.assets[0], asset_id="extra"))
    snap = replace(s.SNAP, links=(lamp, extra), assets=assets)
    _, view = check(_drawing(port, snap, ImageQuery(question=s.LAMP)))
    assert {i.asset_id: i.illustrative for i in view.images} == {"mal1": False, "extra": True}


@pytest.mark.parametrize("variant,expected", [(None, True), ("co_357", False)])
def test_model_scope(port: Mock, variant: str | None, expected: bool) -> None:
    link = next(l for l in s.SNAP.links if l.product_id == "co")
    broad = replace(link, extent="model", variant_id=None,
                    sources=(replace(link.sources[0], variant_id=None, evidence_id="model"),))
    query = ImageQuery(model="OPT-CO40", variant_id=variant)
    _, view = check(_drawing(port, replace(s.SNAP, links=(broad,)), query))
    ref, = view.images
    assert ref.shared and ref.illustrative and ref.multiple_specs is expected


def test_visible_variants_only(port: Mock) -> None:
    links = tuple(l for l in s.SNAP.links if l.product_id == "co")
    variants = tuple(v for v in s.SNAP.variants if v.variant_id == "co_357")
    snap = replace(s.SNAP, variants=variants, links=links)
    _, view = check(_drawing(port, snap, ImageQuery(model="OPT-CO40")))
    assert not view.images[0].multiple_specs


def test_shared_single_variants(port: Mock) -> None:
    queries = []
    for p in s.run(s.PAIR).parts:
        product = p.result.products[0]
        queries.append(s.Q(model=product.model, variant_id=product.variant_ids[0]))
    hit = s.retrieve_composite(s.CompositeRequest(queries=queries), s.DOC_CTX, s.DEPS)
    _, view = check(replay(port, hit.model_dump()))
    ref, = view.images
    assert ref.shared and ref.parts == [1, 2] and not ref.multiple_specs


def test_color(port: Mock) -> None:
    links = tuple(l for l in s.SNAP.links if l.variant_id != "co_360")
    out = _drawing(port, replace(s.SNAP, links=links), ImageQuery(model="OPT-CO40"))
    text, view = check(out)
    assert not view.images and "颜色" in text and all(c in text for c in "白红蓝绿")
    assert "co_" not in text and "镜头接口" not in text
    out.warnings[0] = out.warnings[0].replace("颜色 白", "颜色 白/private")
    text, _ = check(out)
    assert "产品规格" in text and "private" not in text and "镜头接口" not in text


@pytest.mark.parametrize("state,reason", [
    ("low", "清晰度不足"), ("unknown", "质量待核"), ("pending", "映射待核验"),
    ("conflict", "映射存在冲突"), ("empty", "无可核对的尺寸图映射"),
])
def test_degraded_drawing(port: Mock, state: str, reason: str) -> None:
    snap = s.SNAP
    if state in {"low", "unknown"}:
        snap = replace(snap, assets=(replace(snap.assets[0], quality=state),))
    else:
        links = () if state == "empty" else (replace(snap.links[0], verification=state),)
        snap = replace(snap, links=links)
    out = _drawing(port, snap, ImageQuery(question=s.LAMP))
    out.parts[0].warnings.append("尺寸图缺失 /private?sig=test")
    text, view = check(out)
    assert reason in text and "private" not in text and not view.images


def test_missing_figure(port: Mock) -> None:
    kb, snap = manual._circuits()
    deps = replace(s.DEPS, knowledge=kb, manual_images=MemoryManualCatalog(snap))
    query = ImageQuery(question="手册图2-4、2-6电路图", top_k=1)
    hit = s.retrieve_composite(s.Q(**query.model_dump()), s.DOC_CTX, deps)
    out = _call(port, query, hit)
    text, view = check(out)
    assert "未核验到指定配图：图2-6" in text and [i.asset_id for i in view.images] == ["4"]
    out.parts[0].warnings = ["未核验到指定配图：图2-6、图3.5.7.11", "未核验到指定配图：图9-9 /private",
                             "未核验到指定配图：图1-2?token=test"]
    text, _ = check(out)
    assert "图2-6、图3.5.7.11" in text and not any(s in text for s in ("图9-9", "private", "token"))
