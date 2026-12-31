"""C1 复核。全部图片均为内存生成的受控样本。"""

from dataclasses import replace
from hashlib import sha256

import pytest

from rag_service.catalog import QueryContext, Source
from rag_service.contracts import RetrievalResult
from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from rag_service.manual_catalog import ManualSnapshot
from rag_service.original_catalog import OriginalFile, OriginalSnapshot
from rag_service.original_image import lookup_original_image
from test_manual_pairs import _coexist, _operations, _union
from test_original_image import (BRANDS, CASE, CTX, DOC_CTX, MANUAL, META, PNG, REQ, SINGLE,
                                 TOKEN, directory, port, raster, run)

GREEN = raster(color="green")
QUERIES = ({}, {"top_k": 1}, {"brand_filter": ["hikvision"]}, {"category_ids": ["codereader"]},
           {"variant_id": "id13_6"}, {"model": "MV-ID3013PM"})


def dynamic(sequence: list[OriginalSnapshot], ctx: QueryContext = CTX, **kwargs: object) -> RetrievalResult:
    class Reader:
        def read(self, context: QueryContext) -> OriginalSnapshot:
            return sequence.pop(0)

    result = lookup_original_image(REQ.model_copy(update=kwargs), BRANDS, Reader(), ctx, port(ctx))
    assert RetrievalResult.model_validate_json(result.model_dump_json()) == result
    return result


def split_sources() -> OriginalSnapshot:
    s = directory("readerA", "co2")
    for field, prefix in zip(("products", "variants", "product_links"), "pvl", strict=True):
        records = tuple(replace(r, sources=tuple(replace(x, evidence_id=prefix+"_"+x.evidence_id)
                                               for x in r.sources)) for r in getattr(s, field))
        s = replace(s, **{field: records})
    return s


BASE = split_sources()


def revoke(layer: str, change: dict[str, object]) -> OriginalSnapshot:
    field = layer.removesuffix("_src")
    rows = []
    for item in getattr(BASE, field):
        if field == "files" and item.asset.asset_id == "readerA":
            item = replace(item, asset=replace(item.asset, **change))
        elif layer.endswith("_src"):
            item = replace(item, sources=tuple(replace(x, **change) if x.variant_id == "id13_6" else x
                                               for x in item.sources))
        elif getattr(item, "product_id", "") == "id13" and getattr(item, "variant_id", "id13_6") == "id13_6":
            item = replace(item, **change)
        rows.append(item)
    return replace(BASE, **{field: tuple(rows)})


@pytest.mark.parametrize("layer", ["files", "products", "variants", "product_links", "products_src",
                                  "variants_src", "product_links_src"])
@pytest.mark.parametrize("change", [dict(active=False), dict(scope="private"), dict(batch="old")])
@pytest.mark.parametrize("order", ["101", "011", "110"])
@pytest.mark.parametrize("query", QUERIES)
def test_matrix(layer: str, change: dict[str, object], order: str, query: dict[str, object]) -> None:
    reduced = revoke(layer, change)
    result = dynamic([BASE if i == "1" else reduced for i in order], **query)
    assert result == run(reduced, **query)
    if layer == "products_src":
        assert "p_codereader_39" not in result.model_dump_json()
        assert "v_codereader_39" in result.model_dump_json()


def versions(both: bool, private: bool = False) -> OriginalSnapshot:
    s = directory("co2")
    for field in ("products", "variants", "product_links"):
        rows = []
        for item in getattr(s, field):
            sources = []
            for x in item.sources:
                old = replace(x, revision="V2.9", evidence_id="old_"+x.evidence_id)
                new = replace(x, revision="V2.10", scope="private" if private else x.scope)
                sources.extend((old, new) if both else (old if x.variant_id == "co_357" else new,))
            rows.append(replace(item, sources=tuple(sources)))
        s = replace(s, **{field: tuple(rows)})
    return s


@pytest.mark.parametrize("both,private,count", [(True, False, 4), (False, False, 3), (True, True, 4)])
def test_versions(both: bool, private: bool, count: int) -> None:
    s = versions(both, private)
    r = run(s)
    assert len(r.products[0].variant_ids) == len(r.evidence) == count
    assert {d.revision for d in r.documents} == {"V2.9" if private else "V2.10"}
    assert run(s, variant_id="co_357").status == ("ok" if both else "no_match")


def book(k: MemoryKnowledgeCatalog, snap: ManualSnapshot) -> OriginalSnapshot:
    files = tuple(OriginalFile(a, GREEN if a.asset_id == "a" else PNG) for a in snap.assets)
    return OriginalSnapshot(files, knowledge=k, manual_links=snap.links, manual_proofs=snap.proofs)


@pytest.mark.parametrize("ambiguous", [True, False])
def test_correction(ambiguous: bool) -> None:
    k, new, old = _coexist(ambiguous)
    combined = book(k, _union(old, new))
    assert run(combined, ctx=DOC_CTX).status == "no_match"
    assert run(combined, GREEN, DOC_CTX).status == ("no_match" if ambiguous else "ok")
    plain = book(k, old)
    assert dynamic([plain, combined, plain], DOC_CTX).status == "no_match"


def dispute() -> OriginalSnapshot:
    k, new, _ = _coexist()
    p = new.proofs[0]
    assert p.correction
    other = ManualSnapshot((replace(new.assets[0], asset_id="b"),),
        (replace(new.links[0], link_id="second", asset_id="b", evidence_id="second", anchor="位置b"),),
        (replace(p, asset_id="b", evidence_id="second", anchor="位置b",
                 correction=replace(p.correction, image_anchors=("位置b",))),))
    return book(k, _union(new, other))


@pytest.mark.parametrize("raw", [GREEN, PNG])
def test_dispute(raw: bytes) -> None:
    assert run(dispute(), raw, DOC_CTX).status == "no_match"


def opposite() -> OriginalSnapshot:
    k, snap = _operations()
    return book(k, replace(snap, proofs=(replace(snap.proofs[1], caption="图8.2 打开系统防火墙"),)))


def test_opposite() -> None:
    assert run(opposite(), ctx=DOC_CTX).status == "no_match"


def collision(s: OriginalSnapshot) -> OriginalSnapshot:
    field = "manual" if s is MANUAL else "case"
    links, proofs = getattr(s, field+"_links"), getattr(s, field+"_proofs")
    other = OriginalFile(replace(s.files[0].asset, asset_id="another"), GREEN)
    return replace(s, files=s.files+(other,), **{
        field+"_links": links+(replace(links[0], asset_id="another", evidence_id="another"),),
        field+"_proofs": proofs+(replace(proofs[0], asset_id="another", evidence_id="another"),)})


@pytest.mark.parametrize("s", [MANUAL, CASE])
def test_link_conflict(s: OriginalSnapshot) -> None:
    conflict = collision(s)
    assert run(conflict, ctx=DOC_CTX).status == "no_match"
    assert dynamic([s, conflict, s], DOC_CTX).status == "no_match"
    f, other = conflict.files
    hidden = replace(other, asset=replace(other.asset, scope="private"))
    assert run(replace(conflict, files=(f, hidden)), ctx=DOC_CTX) == run(s, ctx=DOC_CTX)


@pytest.mark.parametrize("s", [MANUAL, CASE])
@pytest.mark.parametrize("raw", [PNG, GREEN])
def test_digest(s: OriginalSnapshot, raw: bytes) -> None:
    a = replace(s.files[0].asset, content_hash=sha256(raw).hexdigest().upper())
    assert run(replace(s, files=(OriginalFile(a, PNG),)), ctx=DOC_CTX).status == (
        "ok" if raw == PNG else "no_match")


@pytest.mark.parametrize("anchor", [TOKEN, sha256(PNG).hexdigest(), "iVBORw0KGgoabc"])
def test_bad_origin(anchor: str) -> None:
    src = Source(**META, document_id="inv", revision="1", evidence_id="extra", title="图库", anchor=anchor)
    f = OriginalFile(replace(SINGLE.files[0].asset, asset_id="extra"), PNG, (src,))
    assert run(replace(SINGLE, files=SINGLE.files+(f,))) == run()


@pytest.mark.parametrize("brand,field", [(False, "category_ids"), (True, "brand_filter")])
def test_actual_difference(brand: bool, field: str) -> None:
    s = directory("mc1", "mc2")
    if brand:
        p = SINGLE.products[0]
        s = replace(s, products=tuple(replace(x, brand_id=p.brand_id, brand_raw=p.brand_raw)
                                     if x.product_id == "line" else x for x in s.products))
    r = run(s, model="MC2501A", top_k=1)
    assert len(r.products) == 2 and r.missing_fields == [field]


@pytest.mark.parametrize("change", [dict(active=False), dict(scope="private"), dict(batch="old"),
                                    dict(verification="pending")])
def test_unapproved_objection(change: dict[str, object]) -> None:
    s = dispute()
    a, b = s.manual_proofs
    assert b.correction
    other = replace(b, correction=replace(b.correction, **change))
    r = run(replace(s, manual_proofs=(a, other)), GREEN, DOC_CTX)
    assert r.status == "ok" and [x.asset_id for x in r.images[0].resources] == ["a"]


def test_independent_origin_survives_dispute() -> None:
    s = dispute()
    src = Source(scope="demo", batch="batch", document_id="inv", revision="1",
                 evidence_id="inventory", title="独立图库", anchor="登记第5行")
    a, b = s.files
    mixed = replace(s, files=(a, replace(b, origins=(src,))))
    r = run(mixed, ctx=DOC_CTX)
    assert r.status == "ok" and not r.fragments and not r.images[0].associations
    assert [x.evidence_id for x in r.evidence] == ["inventory"]


def test_distinct_documents_and_unordered_revisions() -> None:
    s = directory("readerA", "co2")
    for field in ("products", "variants", "product_links"):
        rows = []
        for item in getattr(s, field):
            refs = tuple(replace(x, revision="draft" if x.variant_id == "co_357" else "V2.9")
                         for x in item.sources)
            rows.append(replace(item, sources=refs))
        s = replace(s, **{field: tuple(rows)})
    result = run(s)
    assert {d.document_id for d in result.documents} == {"codereader"}
    assert len(result.evidence) == 7
    assert run(replace(s, products=s.products[::-1], variants=s.variants[::-1])) == result


def test_bad_digest_preserves_other_asset() -> None:
    src = Source(scope="demo", batch="batch", document_id="inv", revision="1",
                 evidence_id="inventory", title="独立图库", anchor="登记第5行")
    f = MANUAL.files[0]
    bad = OriginalFile(replace(f.asset, asset_id="independent", content_hash=sha256(GREEN).hexdigest()),
                       PNG, (src,))
    assert run(replace(MANUAL, files=(f, bad)), ctx=DOC_CTX) == run(MANUAL, ctx=DOC_CTX)
