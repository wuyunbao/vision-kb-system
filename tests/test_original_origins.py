"""C1 独立出处的公开边界、版本裁决与持续授权。"""

from dataclasses import replace

import pytest

from rag_service.catalog import QueryContext, Source
from rag_service.contracts import RetrievalResult
from rag_service.original_catalog import MemoryOriginals, OriginalFile, OriginalSnapshot
from rag_service.original_image import lookup_original_image
from test_original_image import (BRANDS, CASE, CTX, DOC_CTX, MANUAL, META, PNG, RECORD, REQ, SINGLE,
                                 TOKEN, port, run)
from test_original_review import dynamic, versions

EMPTY = OriginalSnapshot(())
OLD = Source(**META, document_id="inventory", revision="V2.9", evidence_id="e9",
             title="图库", anchor="登记第1行")
NEW = replace(OLD, revision="V2.10", evidence_id="e10")
FILE = OriginalFile(replace(SINGLE.files[0].asset, asset_id="inventory_pic"), PNG)


def inventory(*sources: Source, base: OriginalSnapshot = EMPTY, file: OriginalFile = FILE) -> OriginalSnapshot:
    return replace(base, files=base.files+(replace(file, origins=sources),))


def lookup(s: OriginalSnapshot, key: str) -> RetrievalResult:
    request = REQ.model_copy(update={"attachment_id": key})
    reader = port(record=replace(RECORD, attachment_id=key))
    result = lookup_original_image(request, BRANDS, MemoryOriginals(s), CTX, reader)
    assert RetrievalResult.model_validate_json(result.model_dump_json()) == result
    return result


@pytest.mark.parametrize("key", ["att_4567890", "ref_123", "r_a-1234", "z", TOKEN, "z"*128])
@pytest.mark.parametrize("template", ["{}", "登记附件 {} 第1行", "登记附件（{}）", "附件ID={}", "登记[{}]"])
def test_reference(key: str, template: str) -> None:
    s = inventory(replace(NEW, anchor=template.format(key)), base=SINGLE)
    result = lookup(s, key)
    assert result == lookup(SINGLE, key)
    if len(key) > 1:
        assert key not in result.model_dump_json()


@pytest.mark.parametrize("key", ["L", "MAL", "jia", "a", "1", "ref_123"])
def test_normal_substring(key: str) -> None:
    s = inventory(replace(OLD, anchor="登记第1行 normal camera xref_1234"), base=SINGLE)
    result = lookup(s, key)
    assert result == run(s)
    assert len(result.products) == 1 and len(result.images[0].resources) == 2


@pytest.mark.parametrize("base,ctx", [(SINGLE, CTX), (MANUAL, DOC_CTX), (CASE, DOC_CTX)])
@pytest.mark.parametrize("change", [dict(asset_id="inv.photo-1"), dict(revision="1.0 cn"), dict(quality="bad")])
def test_isolate_resource(base: OriginalSnapshot, ctx: QueryContext, change: dict[str, str]) -> None:
    asset = replace(FILE.asset, batch=ctx.batch, **change)
    file = replace(FILE, asset=asset)
    src = replace(NEW, batch=ctx.batch)
    assert run(inventory(src, file=file, base=base), ctx=ctx) == run(base, ctx=ctx)
    assert run(inventory(src, file=file), ctx=ctx) == run(EMPTY, ctx=ctx)


@pytest.mark.parametrize("kind", ["dimension", "case", "invalid"])
def test_invalid_manual_type(kind: str) -> None:
    asset = replace(MANUAL.files[0].asset, asset_id="extra", kind=kind)
    s = inventory(replace(NEW, batch=DOC_CTX.batch), base=MANUAL, file=OriginalFile(asset, PNG))
    assert run(s, ctx=DOC_CTX) == run(MANUAL, ctx=DOC_CTX)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("revision", ["V2.9", "draft"])
def test_version_order(reverse: bool, revision: str) -> None:
    sources = (replace(OLD, revision=revision), NEW)
    s = inventory(*(sources[::-1] if reverse else sources))
    assert run(s) == run(inventory(NEW) if revision == "V2.9" else EMPTY)


@pytest.mark.parametrize("change", [dict(active=False), dict(scope="private"), dict(batch="old"),
                                    dict(anchor="附件ID=ref_123"), dict(title="登记（ref_123）"),
                                    dict(evidence_id="bad.id"), dict(anchor="")])
def test_ignored_version(change: dict[str, object]) -> None:
    s = inventory(OLD, replace(NEW, **change))
    assert lookup(s, "ref_123") == lookup(inventory(OLD), "ref_123")


def test_invalid_asset_cannot_elect_new_version() -> None:
    bad = replace(FILE, asset=replace(FILE.asset, asset_id="bad.id"))
    assert run(inventory(NEW, file=bad, base=inventory(OLD))) == run(inventory(OLD))


def test_independent_documents() -> None:
    other = replace(OLD, document_id="second", evidence_id="second", revision="draft")
    r = run(inventory(NEW, OLD, other))
    assert {e.evidence_id for e in r.evidence} == {"e10", "second"}
    assert run(inventory(replace(NEW, revision="draft"), OLD, other)) == run(inventory(other))


@pytest.mark.parametrize("private", [False, True])
def test_product_document(private: bool) -> None:
    base = versions(True, private)
    src = replace(NEW if private else OLD, document_id="coaxiallight")
    s = inventory(src, base=base)
    if private:
        assert run(s) == run(inventory(src))
        assert run(s, model="OPT-CO40").status == "no_match"
    else:
        assert run(s) == run(base)
    assert run(inventory(replace(src, scope="private"), base=base)) == run(base)


@pytest.mark.parametrize("order", ["101", "011", "110"])
def test_revocation(order: str) -> None:
    full = inventory(OLD, NEW, base=SINGLE)
    reduced = inventory(OLD, replace(NEW, active=False), base=SINGLE)
    result = dynamic([full if i == "1" else reduced for i in order])
    assert result == run(SINGLE)


def test_real_evidence_collision() -> None:
    s = inventory(replace(NEW, evidence_id="arealight_2"), base=SINGLE)
    r = run(s)
    assert r.error_code == "unavailable" and not r.images and not r.evidence
