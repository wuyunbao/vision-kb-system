from dataclasses import replace

import pytest

from rag_service.catalog import ProductImage, Snapshot
from retrieval_samples import query, sample


@pytest.mark.parametrize(("model", "pid"), [("MV-ID3013PM", "id13"), ("MV-ID3050PM", "id50")])
def test_shared_reader(model: str, pid: str) -> None:
    hit = query(model)
    assert hit.status == "ok" and [p.product_id for p in hit.products] == [pid]
    assert hit.images[0].resources[0].shared
    assert hit.images[0].resources[0].asset_id == "readerA"
    assert {a.target_id for a in hit.images[0].associations} == {pid}
    assert "系列通用示意，尺寸以参数表为准" in hit.warnings


@pytest.mark.parametrize("model", ["OPT-CO40", "raL2048-48gm"])
def test_four_variants_one_asset(model: str) -> None:
    hit = query(model)
    assert hit.status == "ok" and len(hit.images) == 1
    image = hit.images[0]
    assert len(image.associations) == len(image.evidence_ids) == 4
    assert {a.variant_id for a in image.associations} == set(hit.products[0].variant_ids)
    assert len(image.resources) == 1 and image.resources[0].shared


def test_different_drawings_and_specific_selection() -> None:
    model = "MV-CH250-90YM"
    ambiguous = query(model, top_k=1)
    assert ambiguous.status == "clarify" and ambiguous.missing_fields == ["variant_id"]
    assert "镜头接口 C" in ambiguous.answer and "M58" in ambiguous.answer and not ambiguous.images
    for variant, asset in [("ch_C", "chE"), ("ch_M58", "chF")]:
        chosen = query(model, variant_id=variant)
        assert chosen.status == "ok" and chosen.products[0].variant_ids == [variant]
        assert len(chosen.evidence) == 1
        assert [r.asset_id for img in chosen.images for r in img.resources] == [asset]


def test_incomplete_coverage_not_extended() -> None:
    s = sample()
    links = tuple(l for l in s.links if l.variant_id != "co_357")
    hit = query("OPT-CO40", replace(s, links=links))
    assert hit.status == "clarify" and "颜色" in hit.answer and not hit.images


def test_missing() -> None:
    hit = query("JL-COX2-150X120")
    assert hit.status == "partial" and hit.products and "尺寸图缺失" in hit.warnings
    assert hit.images[0].resources[0].availability == "missing"
    assert not any("示意" in warning for warning in hit.warnings)


@pytest.mark.parametrize("model", ["AX7C10M/CK250", "AX5E07M/CK250", "AX5F57M/CK250", "AX7Q00MK470"])
def test_unreadable(model: str) -> None:
    hit = query(model)
    assert hit.status == "partial" and hit.products[0].model == model
    assert hit.images[0].resources[0].availability == "unreadable"
    assert "尺寸图不可读" in hit.warnings


@pytest.mark.parametrize("model", ["WWK40-108-111V3", "WWK40-108C-111V3"])
def test_case_sensitive_mapping_from_supplier(model: str) -> None:
    s = sample()
    links = tuple(replace(l, verification="pending") for l in s.links)
    pending = query(model, replace(s, links=links))
    assert pending.status == "partial" and not pending.images
    assert query(model, s).status == "ok"


def single() -> Snapshot:
    s = sample()
    return Snapshot(s.products[:1], s.variants[:1], s.assets[:1], s.links[:1])


def test_same_content_authorized_sources_and_limits() -> None:
    s = single()
    a = replace(s.assets[0], content_group="common")
    b = replace(a, asset_id="other")
    link = replace(s.links[0], link_id="otherLink", asset_id="other")
    data = replace(s, assets=(a, b), links=(*s.links, link))
    hit = query("JL-MAL-184-V1", data, top_k=1)
    assert len(hit.images) == 1
    assert len(hit.images[0].resources) == len(hit.images[0].associations) == 2
    separate = replace(data, assets=(a, replace(b, content_group=None)))
    assert len(query("JL-MAL-184-V1", separate).images) == 2
    assert len(query("JL-MAL-184-V1", separate, top_k=1).images) == 1


@pytest.mark.parametrize("verification", ["pending", "conflict"])
def test_unverified_link_independent(verification: str) -> None:
    s = sample()
    links = tuple(replace(l, verification=verification) if l.product_id == "id50" else l for l in s.links)
    data = replace(s, links=links)
    assert query("MV-ID3013PM", data).status == "ok"
    blocked = query("MV-ID3050PM", data)
    assert blocked.status == "partial" and not blocked.images and blocked.products
    assert any(("冲突" if verification == "conflict" else "待核") in w for w in blocked.warnings)


def test_availability_and_quality_gates() -> None:
    s = single()
    for quality in ("low", "unknown"):
        result = query("JL-MAL-184-V1", replace(s, assets=(replace(s.assets[0], quality=quality),)))
        assert result.status == "partial" and result.warnings and not result.images
    remote = replace(s.assets[0], availability="remote_only")
    hit = query("JL-MAL-184-V1", replace(s, assets=(remote,)))
    assert hit.status == "partial" and hit.images[0].resources[0].availability == "remote_only"


def test_hidden_and_broken_links_indistinguishable() -> None:
    s = single()
    model = s.products[0].model_raw
    expected = query(model, replace(s, assets=()))
    assert expected.status == "partial" and not expected.images
    for field in ("batch", "scope", "revision", "asset_id"):
        asset = replace(s.assets[0], **{field: "different"})
        assert query(model, replace(s, assets=(asset,))) == expected
    link = s.links[0]
    hidden = replace(link.sources[0], evidence_id="hidden", scope="private")
    for changed in (replace(link, variant_id="wrong"), replace(link, batch="old"),
                    replace(link, scope="private"), replace(link, sources=(hidden,))):
        assert query(model, replace(s, links=(changed,))) == expected


def test_model_scope_and_private_source_projection() -> None:
    s = single()
    link = s.links[0]
    approved = replace(link.sources[0], variant_id=None, evidence_id="model_evidence")
    hidden = replace(approved, scope="restricted", evidence_id="hidden")
    model_link = replace(link, extent="model", variant_id=None, sources=(approved, hidden))
    hit = query("JL-MAL-184-V1", replace(s, links=(model_link,)), question="https://example.invalid/private")
    assert hit.status == "ok" and not hit.question
    assert hit.images[0].associations[0].extent == "model"
    assert hit.images[0].evidence_ids == ["model_evidence"]
    assert "hidden" not in hit.model_dump_json()
    unsafe = replace(approved, title="/private/source.csv")
    blocked = query("JL-MAL-184-V1", replace(s, links=(replace(model_link, sources=(unsafe,)),)))
    assert blocked.status == "partial" and "/private" not in blocked.model_dump_json()


def test_second_authorized_source_retains_independent_evidence() -> None:
    s = single()
    source = replace(s.links[0].sources[0], document_id="second", evidence_id="row2", revision="r2")
    a = replace(s.assets[0], content_group="group")
    b = replace(a, asset_id="second", revision="r2")
    link = replace(s.links[0], link_id="other", asset_id="second", revision="r2", sources=(source,))
    hit = query("JL-MAL-184-V1", replace(s, assets=(a, b), links=(*s.links, link)))
    assert {d.document_id for d in hit.documents} == {"arealight", "second"}
    assert set(hit.images[0].evidence_ids) == {"arealight_2", "row2"}
    assert len(hit.images[0].resources) == 2


def wide(link: ProductImage, extent: str, asset_id: str) -> ProductImage:
    source = replace(link.sources[0], evidence_id="wide_" + extent, variant_id=None)
    return replace(link, link_id=source.evidence_id, extent=extent, asset_id=asset_id,
                   variant_id=None, sources=(source,))


@pytest.mark.parametrize(("high", "low"), [
    ("variant", "category"), ("variant", "series"), ("variant", "model"),
    ("model", "category"), ("series", "category"),
])
def test_priority_before_limit(high: str, low: str) -> None:
    s = single()
    link = s.links[0]
    best = link if high == "variant" else wide(link, high, "mal1")
    other = wide(link, low, "a_generic")
    data = replace(s, assets=(*s.assets, replace(s.assets[0], asset_id="a_generic")), links=(other, best))
    hit = query(s.products[0].model_raw, data, top_k=1)
    assert [a.asset_id for img in hit.images for a in img.resources] == ["mal1"]
    assert hit.status == ("partial" if high == "series" else "ok")


@pytest.mark.parametrize(("extent", "label"), [("series", "系列"), ("category", "品类")])
def test_generic_is_not_exact(extent: str, label: str) -> None:
    s = single()
    broad = wide(s.links[0], extent, "mal1")
    result = query(s.products[0].model_raw, replace(s, links=(broad,)))
    assert result.status == "partial" and "仅有通用" in result.answer
    assert result.images and any(label in w and "精确尺寸" in w for w in result.warnings)
    assert not result.images[0].resources[0].shared


def test_unusable_exact_and_mixed_content_ranking() -> None:
    s = single()
    a = replace(s.assets[0], content_group="z")
    b = replace(a, asset_id="b")
    c = replace(a, asset_id="a", content_group="a")
    category = wide(s.links[0], "category", "b")
    model = wide(s.links[0], "model", "a")
    data = replace(s, assets=(a, b, c), links=(category, model, *s.links))
    hit = query("JL-MAL-184-V1", data, top_k=1)
    assert {l.extent for l in hit.images[0].associations} == {"variant", "category"}
    assert set(hit.images[0].evidence_ids) == {"arealight_2", "wide_category"}
    blocked = replace(data, assets=(replace(a, availability="missing"), b, c))
    hit = query("JL-MAL-184-V1", blocked, top_k=1)
    assert hit.images[0].resources[0].asset_id == "a"


def test_conflict_precedes_selection_in_both_orders() -> None:
    s = single()
    link = s.links[0]
    conflict = replace(link, link_id="contradiction", verification="conflict")
    for links in [(link, conflict), (conflict, link)]:
        hit = query("JL-MAL-184-V1", replace(s, links=links))
        assert hit.status == "partial" and hit.products and not hit.images
        assert "尺寸图映射存在冲突" in hit.warnings
    pending = replace(conflict, verification="pending")
    hit = query("JL-MAL-184-V1", replace(s, links=(link, pending)))
    assert hit.images and "尺寸图映射待核验" in hit.warnings


@pytest.mark.parametrize("extent", ["model", "series", "category"])
def test_conflict_cannot_be_bypassed(extent: str) -> None:
    s = sample()
    bad = next(l for l in s.links if l.variant_id == "ch_M58")
    conflict = replace(bad, verification="conflict")
    data = replace(s, links=(conflict, wide(bad, extent, bad.asset_id)))
    hit = query("MV-CH250-90YM", data, variant_id="ch_M58")
    assert hit.status == "partial" and not hit.images
    assert query("MV-CH250-90YM", data, variant_id="ch_C").images
    assert query("MV-CH250-90YM", data).status == "clarify"


def test_conflict_isolated_by_version_resource_scope_and_batch() -> None:
    s = single()
    original = s.links[0]
    bad = replace(original, link_id="bad", verification="conflict")
    baseline = query("JL-MAL-184-V1", s)
    for ignored in [replace(bad, batch="old"), replace(bad, scope="hidden"), replace(bad, active=False)]:
        assert query("JL-MAL-184-V1", replace(s, links=(original, ignored))) == baseline
    for other in [replace(s.assets[0], revision="new"), replace(s.assets[0], asset_id="other")]:
        link = replace(original, link_id="valid", asset_id=other.asset_id, revision=other.revision)
        data = replace(s, assets=(*s.assets, other), links=(original, bad, link))
        hit = query("JL-MAL-184-V1", data, top_k=1)
        assert hit.status == "partial" and hit.images[0].associations[0].link_id == "valid"
        assert len(hit.images[0].resources) == 1


def test_conflict_isolated_on_shared_asset() -> None:
    s = sample()
    bad = next(l for l in s.links if l.variant_id == "id13_6")
    data = replace(s, links=(*s.links, replace(bad, link_id="bad", verification="conflict")))
    assert query("MV-ID3050PM", data).status == "ok"
    assert query("MV-ID3013PM", data, variant_id="id13_12").status == "ok"
    assert not query("MV-ID3013PM", data, variant_id="id13_6").images
    assert query("MV-ID3013PM", data).status == "clarify"


def test_model_level_shared_flag_respects_authorized_variants() -> None:
    s = sample()
    link = next(l for l in s.links if l.product_id == "co")
    s = replace(s, links=(wide(link, "model", link.asset_id),))
    for vid in (None, link.variant_id):
        hit = query("OPT-CO40", s, variant_id=vid)
        assert hit.images[0].resources[0].shared and hit.warnings
    restricted = tuple(v if v.variant_id == link.variant_id else replace(v, scope="private") for v in s.variants)
    hit = query("OPT-CO40", replace(s, variants=restricted))
    assert hit.status == "ok" and not hit.images[0].resources[0].shared and not hit.warnings
    single_hit = query("JL-MAL-184-V1")
    assert not single_hit.images[0].resources[0].shared


@pytest.mark.parametrize(("model", "focal"), [
    ("MV-ID3013PM", {"6": 39, "12": 173, "13.6": 174}),
    ("MV-ID3050PM", {"8": 66, "12": 129, "17": 130, "27": 131}),
])
def test_reader_focal_lengths(model: str, focal: dict[str, int]) -> None:
    s = sample()
    hit = query(model, s)
    assert hit.status == "ok" and len(hit.images) == len(hit.images[0].resources) == 1
    assert len(hit.products[0].variant_ids) == len(hit.images[0].associations) == len(focal)
    assert {e.evidence_id for e in hit.evidence} == {f"codereader_{n}" for n in focal.values()}
    for v in s.variants:
        if v.variant_id not in hit.products[0].variant_ids:
            continue
        line = focal[dict(v.attributes)["focallength"]]
        one = query(model, s, variant_id=v.variant_id)
        assert one.status == "ok" and one.images[0].resources[0].shared
        assert one.products[0].variant_ids == [v.variant_id]
        assert [e.evidence_id for e in one.evidence] == [f"codereader_{line}"]
        assert [l.variant_id for l in one.images[0].associations] == [v.variant_id]


def test_model_conflict_blocks_same_version_but_not_other_products() -> None:
    s = sample()
    link = next(l for l in s.links if l.product_id == "id13")
    model = wide(link, "model", link.asset_id)
    conflict = replace(model, verification="conflict", link_id="disputed")
    others = tuple(l for l in s.links if l.product_id == "id50")
    data = replace(s, links=(model, conflict, *others))
    hit = query("MV-ID3013PM", data)
    assert hit.status == "partial" and not hit.images
    assert query("MV-ID3050PM", data).status == "ok"


def test_only_visible_variant_is_not_shared_even_with_hidden_conflict() -> None:
    s = sample()
    first = next(l for l in s.links if l.variant_id == "id13_6")
    second = next(l for l in s.links if l.variant_id == "id13_12")
    data = replace(s, links=(first, replace(second, verification="conflict")))
    hit = query("MV-ID3013PM", data, variant_id="id13_6")
    assert hit.status == "ok" and not hit.images[0].resources[0].shared
    assert not hit.warnings


@pytest.mark.parametrize("field", ["normal", "anchor", "title", "blank", "absent"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("extra", [False, True])
def test_conflict_before_publication_and_limit(field: str, reverse: bool, extra: bool) -> None:
    s = single()
    link = s.links[0]
    path = "D:/synthetic/client/private.csv"
    source = replace(link.sources[0], evidence_id="blocked_row", anchor="line 22")
    if field in {"anchor", "title"}:
        source = replace(source, **{field: path})
    if field == "blank":
        source = replace(source, anchor="")
    block = replace(link, link_id="block", verification="conflict",
                    sources=() if field == "absent" else (source,))
    links = (link, block, wide(link, "model", link.asset_id))
    if extra:
        s = replace(s, assets=(*s.assets, replace(s.assets[0], asset_id="z_other")))
        links += (replace(link, link_id="other", asset_id="z_other"),)
    data = replace(s, links=links[::-1] if reverse else links)
    hit = query(s.products[0].model_raw, data, variant_id=link.variant_id, top_k=1)
    assert hit.status == "partial" and hit.products and "尺寸图映射存在冲突" in hit.warnings
    assert [r.asset_id for i in hit.images for r in i.resources] == (["z_other"] if extra else [])
    assert path not in hit.model_dump_json() and "blocked_row" not in hit.model_dump_json()


@pytest.mark.parametrize("target", ["link", "source", "asset"])
@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"batch": "old"}])
def test_non_public_conflict_respects_access(target: str, change: dict[str, object]) -> None:
    s = single()
    link = s.links[0]
    src = replace(link.sources[0], anchor="Cameras/OPT/Model.step")
    if target == "source":
        src = replace(src, **change)
    block = replace(link, link_id="block", verification="conflict", sources=(src,))
    if target == "link":
        block = replace(block, **change)
    if target == "asset":
        s = replace(s, assets=(replace(s.assets[0], **change),))
    model = s.products[0].model_raw
    assert query(model, replace(s, links=(link, block))) == query(model, s)


def test_non_public_source_cannot_verify_or_veto_pending() -> None:
    s = single()
    link = s.links[0]
    hidden = replace(link, link_id="hidden", sources=(replace(link.sources[0], anchor=""),))
    model = s.products[0].model_raw
    assert not query(model, replace(s, links=(hidden,))).images
    pending = replace(hidden, verification="pending")
    assert query(model, replace(s, links=(link, pending))) == query(model, s)
