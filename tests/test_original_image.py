"""离线 C1。全部字节自行生成，授权、时钟及资源状态均为受控假设。"""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image

import test_case_retrieval as cases
import test_manual_images as manual
from rag_service.catalog import QueryContext, Source
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.original_catalog import (Attachment, MemoryAttachments, MemoryOriginals, OriginalFile,
                                          OriginalSnapshot, Session)
from rag_service.original_image import ImageLimits, lookup_original_image
from retrieval_samples import BRANDS, CTX, META, query, sample


def raster(fmt: str = "PNG", level: int = 6, color: str = "red") -> bytes:
    stream = BytesIO()
    Image.new("RGB", (16, 12), color).save(stream, fmt, compress_level=level)
    return stream.getvalue()


PNG = raster()
DATA = sample()
TOKEN = "opaque_attachment_462"
RECORD = Attachment(attachment_id=TOKEN, subject="alice", conversation="chat", data=PNG, expires_at=10)
REQ = RetrievalRequest(intent="upload", attachment_id=TOKEN, question="https://private.invalid/" + TOKEN)
DOC_CTX = replace(CTX, batch="batch")


def port(ctx: QueryContext = CTX, record: Attachment = RECORD) -> MemoryAttachments:
    return MemoryAttachments(Session(ctx, "alice", "chat"), (record,), lambda: 1)


def directory(*ids: str) -> OriginalSnapshot:
    files = tuple(OriginalFile(a, PNG) for a in DATA.assets if a.asset_id in ids)
    return OriginalSnapshot(files, DATA.products, DATA.variants, DATA.links)


SINGLE = directory("mal1")
MULTI = directory("mal1", "readerA")
MANUAL = OriginalSnapshot((OriginalFile(manual.ASSET, PNG),), knowledge=manual.ONE,
                          manual_links=(manual.LINK,), manual_proofs=(manual.PROOF,))
CASE = OriginalSnapshot((OriginalFile(cases.ONE.assets[0], PNG),), knowledge=cases.DATA,
                        cases=cases.CASES.cases, case_links=cases.ONE.links, case_proofs=cases.ONE.proofs)


def run(s: OriginalSnapshot = SINGLE, data: bytes = PNG, ctx: QueryContext = CTX,
        limits: ImageLimits = ImageLimits(), **kwargs: object) -> RetrievalResult:
    request = RetrievalRequest.model_validate({**REQ.model_dump(), **kwargs})
    result = lookup_original_image(request, BRANDS, MemoryOriginals(s), ctx,
                                   port(ctx, replace(RECORD, data=data)), limits=limits)
    payload = result.model_dump_json()
    assert not any(v in payload for v in (TOKEN, "private.invalid", sha256(data).hexdigest()))
    assert RetrievalResult.model_validate_json(payload) == result
    return result


def test_single_and_legacy() -> None:
    result = run(min_score=1.0)
    assert result.status == "ok" and result.products[0].model == "JL-MAL-184-V1"
    assert result.images[0].match == result.products[0].match == "hash"
    assert result.images[0].score is result.products[0].score is None
    assert result.images[0].evidence_ids == ["arealight_2"]
    assert query(result.products[0].model).images[0].match == "linked_image"


@pytest.mark.parametrize("k", [1, 3, 8])
def test_group(k: int) -> None:
    r = run(MULTI, top_k=k)
    assert r.status == "clarify" and r.missing_fields == ["model"]
    assert len(r.images) == 1 and len(r.images[0].resources) == 2
    assert all(a.shared for a in r.images[0].resources)
    assert len(r.images[0].associations) == len(r.evidence) == 8
    assert {p.product_id: len(p.variant_ids) for p in r.products} == {"mal": 1, "id13": 3, "id50": 4}
    assert r == run(replace(MULTI, files=MULTI.files[::-1], product_links=DATA.links[::-1]))


def test_filters() -> None:
    assert run(MULTI, brand_filter=["jiali"]) == run()
    assert run(MULTI, category_ids=["codereader"]).missing_fields == ["model"]
    assert run(MULTI, model="mv-id3013pm").missing_fields == ["variant_id"]
    assert run(MULTI, brand_filter=["unknown"]).status == "clarify"
    assert run(MULTI, variant_id="id13_6").products[0].variant_ids == ["id13_6"]
    assert run(MULTI, model="MV-ID3050PM", variant_id="id13_6").status == "no_match"
    assert run(directory("co2")).missing_fields == ["variant_id"]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_file_only(fmt: str) -> None:
    src = Source(**META, document_id="inventory", revision="1", evidence_id="e",
                 title="图库", anchor="原件登记第1行")
    raw = raster(fmt)
    f = replace(SINGLE.files[0], origins=(src,), data=raw)
    r = run(OriginalSnapshot((f,)), raw)
    assert r.status == "ok" and not r.products and not r.images[0].associations
    assert r.evidence[0].anchor == src.anchor
    assert run(OriginalSnapshot((replace(f, origins=()),)), raw).status == "no_match"


@pytest.mark.parametrize("data", [raster(level=0), raster(color="green"), raster("JPEG")])
def test_same_file_identity_different_bytes(data: bytes) -> None:
    f = SINGLE.files[0]
    a = replace(f.asset, content_group=sha256(data).hexdigest())
    assert data != PNG and run(replace(SINGLE, files=(replace(f, asset=a),)), data).status == "no_match"


@pytest.mark.parametrize("data", [b"", b"fake", PNG[:-1], PNG[:42]+b"0"+PNG[43:], raster("GIF")])
def test_invalid_even_when_identical(data: bytes) -> None:
    s = replace(SINGLE, files=(replace(SINGLE.files[0], data=data),))
    assert run(s, data).error_code == "invalid_request"


@pytest.mark.parametrize("field", ["max_pixels", "max_side", "max_bytes", "max_decoded_bytes"])
def test_limits(field: str) -> None:
    assert run(limits=replace(ImageLimits(), **{field: 1})).error_code == "invalid_request"
    with pytest.raises(ValueError):
        replace(ImageLimits(), **{field: 0})


@pytest.mark.parametrize("change", [dict(subject="bob"), dict(conversation="not_chat"), dict(active=False),
                                    dict(expires_at=1), dict(purpose="other"), dict(attachment_id="other")])
def test_denied(change: dict[str, object]) -> None:
    catalog = MemoryOriginals(MULTI)
    denied = lookup_original_image(REQ, BRANDS, catalog, CTX, port(record=replace(RECORD, **change)))
    assert denied.error_code == "access_denied"
    assert denied == lookup_original_image(REQ, BRANDS, catalog, CTX, replace(port(), records=()))


@pytest.mark.parametrize("status", ["missing", "unreadable", "remote_only"])
def test_unusable(status: str) -> None:
    f = SINGLE.files[0]
    assert run(replace(SINGLE, files=(replace(f, asset=replace(f.asset, availability=status)),))) == run(directory())
    assert run(replace(SINGLE, files=(replace(f, data=None),))) == run(directory())


@pytest.mark.parametrize("change", [dict(batch="old"), dict(active=False), dict(scope="private")])
@pytest.mark.parametrize("layer", ["asset", "product", "variant", "link", "source"])
def test_invisible(layer: str, change: dict[str, object]) -> None:
    s = SINGLE
    if layer == "asset":
        f = s.files[0]
        s = replace(s, files=(replace(f, asset=replace(f.asset, **change)),))
    elif layer == "product":
        s = replace(s, products=(replace(DATA.products[0], **change),))
    elif layer == "variant":
        s = replace(s, variants=(replace(DATA.variants[0], **change),))
    elif layer == "link":
        s = replace(s, product_links=(replace(DATA.links[0], **change),))
    else:
        link = DATA.links[0]
        s = replace(s, product_links=(replace(link, sources=(replace(link.sources[0], **change),)),))
    assert run(s) == run(directory())


def test_conflict_and_low() -> None:
    conflict = replace(DATA.links[0], verification="conflict", sources=(), link_id="block")
    assert run(replace(MULTI, product_links=DATA.links+(conflict,))) == run(directory("readerA"))
    f = SINGLE.files[0]
    low = run(replace(SINGLE, files=(replace(f, asset=replace(f.asset, quality="low")),)))
    assert low.status == "partial" and low.images[0].resources[0].quality == "low"
    assert "清晰度较低" in low.warnings[0]


def test_numeric_version_before_hash() -> None:
    f = SINGLE.files[0]
    old = replace(f, asset=replace(f.asset, revision="V2.9"))
    new = replace(f, asset=replace(f.asset, revision="V2.10"), data=raster(color="blue"))
    s = replace(SINGLE, files=(old, new), product_links=(replace(DATA.links[0], revision="V2.9"),))
    assert run(s).status == "no_match"
    assert run(replace(s, files=(old, replace(new, asset=replace(new.asset, scope="other"))))).status == "ok"
    assert run(replace(s, files=(replace(new, data=PNG),))).status == "no_match"


@pytest.mark.parametrize("snapshot", [MANUAL, CASE])
def test_original_proofs(snapshot: OriginalSnapshot) -> None:
    r = run(snapshot, ctx=DOC_CTX)
    assert r.status == "ok" and len(r.fragments) == 1 and len(r.evidence) == 2
    assert not r.products
    if snapshot is CASE:
        assert r.cases[0].role == "illustration" and not r.cases[0].solution_revision
    else:
        assert r.images[0].associations[0].target_id == manual.A.fragment_id
    for s in (replace(snapshot, manual_proofs=(), case_proofs=()),
              replace(snapshot, knowledge=replace(snapshot.knowledge, originals=())),
              replace(snapshot, files=(replace(snapshot.files[0], asset=replace(snapshot.files[0].asset,
                                                                                revision="old")),))):
        assert run(s, ctx=DOC_CTX).status == "no_match"


@pytest.mark.parametrize("middle", [SINGLE, directory()])
def test_only_shrink(middle: OriginalSnapshot) -> None:
    steps = iter((MULTI, middle, MULTI))

    class Changing:
        def read(self, context: QueryContext) -> OriginalSnapshot:
            return next(steps)

    assert lookup_original_image(REQ, BRANDS, Changing(), CTX, port()) == run(middle)


def test_attachment_revocation() -> None:
    ticks = iter((0, 1, 2, 10))
    result = lookup_original_image(REQ, BRANDS, MemoryOriginals(SINGLE), CTX, replace(port(), clock=ticks.__next__))
    assert result.error_code == "access_denied"


def test_failure() -> None:
    class Broken:
        def read(self, context: QueryContext) -> OriginalSnapshot:
            raise RuntimeError(TOKEN)

    r = lookup_original_image(REQ, BRANDS, Broken(), CTX, port())
    assert r.error_code == "unavailable" and TOKEN not in r.model_dump_json()


def test_shrink_one_of_two_records() -> None:
    src = DATA.links[0].sources[0]
    both = (src, replace(src, evidence_id="second", anchor="第3行"))
    expanded = replace(SINGLE, products=(replace(DATA.products[0], sources=both),),
                       variants=(replace(DATA.variants[0], sources=both),),
                       product_links=(replace(DATA.links[0], sources=both),))
    assert len(run(expanded).evidence) == 2
    steps = iter((expanded, SINGLE, expanded))

    class Changing:
        def read(self, context: QueryContext) -> OriginalSnapshot:
            return next(steps)

    assert lookup_original_image(REQ, BRANDS, Changing(), CTX, port()) == run()


def test_mixed_citations() -> None:
    a, b = MANUAL.knowledge, CASE.knowledge
    k = replace(a, documents=a.documents+b.documents, fragments=a.fragments+b.fragments,
                originals=a.originals+b.originals)
    mixed = replace(CASE, files=CASE.files+MANUAL.files, knowledge=k,
                    manual_links=MANUAL.manual_links, manual_proofs=MANUAL.manual_proofs)
    result = run(mixed, ctx=DOC_CTX, top_k=1)
    assert len(result.images) == 1 and len(result.images[0].resources) == 2
    assert len(result.evidence) == 4 and len(result.fragments) == 2 and not result.products
    for s in (replace(mixed, cases=()), replace(mixed, case_proofs=()),
              replace(mixed, case_links=()), replace(mixed, knowledge=a)):
        assert run(s, ctx=DOC_CTX) == run(MANUAL, ctx=DOC_CTX)


def test_latest_document_same_fragment_id() -> None:
    d = manual.MANUAL
    docs = tuple(replace(d, revision=v) for v in ("V2.9", "V2.10"))
    k = manual.memory(docs, tuple(replace(manual.A, revision=d.revision) for d in docs))
    for rev in ("V2.9", "V2.10"):
        key = manual.KA.model_copy(update={"revision": rev})
        s = replace(MANUAL, knowledge=k, manual_links=(replace(manual.LINK, source=key),),
                    manual_proofs=(replace(manual.PROOF, source=key),))
        assert run(s, ctx=DOC_CTX).status == ("ok" if rev == "V2.10" else "no_match")


@pytest.mark.parametrize("anchor", ["D:/private/source.csv", "https://private.invalid/file", TOKEN,
                                    sha256(PNG).hexdigest(), "token=secret", "iVBORw0KGgoabc"])
def test_unsafe_origin(anchor: str) -> None:
    src = Source(**META, document_id="inventory", revision="1", evidence_id="e",
                 title="图库", anchor=anchor)
    result = run(OriginalSnapshot((replace(SINGLE.files[0], origins=(src,)),)))
    assert result.status in {"no_match", "error"} and anchor not in result.model_dump_json()
