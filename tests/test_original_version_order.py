"""版本选择看同文档授权出处，发布只看持续匹配的原件。"""

from dataclasses import replace
from hashlib import sha256

import pytest

from rag_service.catalog import Source
from rag_service.original_catalog import OriginalFile, OriginalSnapshot
from test_original_image import MANUAL, PNG, TOKEN, run
from test_original_origins import EMPTY, FILE, NEW, OLD, inventory
from test_original_review import GREEN, dynamic, versions

BASE = versions(True, True)
SRC = replace(NEW, document_id="coaxiallight")
OTHER = replace(FILE, asset=replace(FILE.asset, asset_id="second"), data=GREEN)
QUERIES = ({}, {"model": "OPT-CO40"}, {"variant_id": "co_357"})


@pytest.mark.parametrize("query", QUERIES)
@pytest.mark.parametrize("order", [f"{i:03b}" for i in range(8)])
@pytest.mark.parametrize("data", [PNG, GREEN], ids=["same", "different"])
def test_version_matrix(query: dict[str, str], order: str, data: bytes) -> None:
    both = inventory(SRC, base=BASE, file=replace(FILE, data=data))
    result = dynamic([both if bit == "1" else BASE for bit in order], **query)
    if order == "000":
        assert result == run(BASE, **query) and result.products
    elif order == "111" and data == PNG and not query:
        assert result == run(inventory(SRC))
        assert not result.products and [d.revision for d in result.documents] == ["V2.10"]
    else:
        assert result == run(EMPTY)


@pytest.mark.parametrize("reverse", [True, False])
def test_inventory_bytes(reverse: bool) -> None:
    newer = inventory(NEW, file=OTHER)
    combined = inventory(OLD, base=newer)
    if reverse:
        combined = replace(combined, files=combined.files[::-1])
    assert run(combined) == run(EMPTY)
    assert run(combined, GREEN) == run(newer, GREEN)
    assert [d.revision for d in run(combined, GREEN).documents] == ["V2.10"]


@pytest.mark.parametrize("source", [
    replace(SRC, scope="private"), replace(SRC, active=False), replace(SRC, batch="old"),
    replace(SRC, anchor="登记附件 " + TOKEN), replace(SRC, evidence_id="bad.id"),
    replace(SRC, document_id="independent"),
])
def test_irrelevant_version(source: Source) -> None:
    assert run(inventory(source, base=BASE, file=OTHER)) == run(BASE)


@pytest.mark.parametrize("change", [dict(asset_id="invalid.id"), dict(scope="private"),
                                    dict(batch="old"), dict(active=False), dict(quality="invalid")])
def test_invalid_asset(change: dict[str, object]) -> None:
    f = replace(OTHER, asset=replace(OTHER.asset, **change))
    assert run(inventory(SRC, base=BASE, file=f)) == run(BASE)


@pytest.mark.parametrize("revision", ["draft", "V2.10"])
def test_independent_survivor(revision: str) -> None:
    extra = replace(OLD, document_id="other", evidence_id="other")
    s = inventory(replace(SRC, revision=revision), base=inventory(extra, base=BASE), file=OTHER)
    assert run(s) == run(inventory(extra))
    assert dynamic([inventory(extra, base=BASE), s, inventory(extra, base=BASE)]) == run(inventory(extra))


@pytest.mark.parametrize("correct", [False, True])
def test_digest_for_nonmatching_origin(correct: bool) -> None:
    digest = sha256(GREEN if correct else PNG).hexdigest()
    asset = replace(MANUAL.files[0].asset, batch=OTHER.asset.batch, content_hash=digest)
    s = inventory(SRC, base=BASE, file=OriginalFile(asset, GREEN))
    assert run(s) == run(EMPTY if correct else BASE)
