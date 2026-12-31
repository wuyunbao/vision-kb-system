"""案例图片资源及动态授权。哈希、状态和图位均为受控测试输入。"""

from dataclasses import replace

import pytest

from rag_service.case_catalog import Case, CaseSnapshot, Owner
from rag_service.catalog import QueryContext
from rag_service.knowledge_catalog import Entry, Passage
from test_case_retrieval import A, ALL, B, DATA, FOUR, ONE, TWO, call, ids, join


@pytest.mark.parametrize("state", ["ready", "missing", "unreadable", "remote_only"])
@pytest.mark.parametrize("quality", ["low", "normal", "unknown"])
def test_state(state: str, quality: str) -> None:
    snap = replace(ONE, assets=(replace(ONE.assets[0], availability=state, quality=quality),))
    h = call(snap=snap)
    resource = h.images[0].resources[0]
    assert resource.availability == state and resource.quality == quality
    assert h.status == ("ok" if state == "ready" and quality == "normal" else "partial")
    if quality == "low" and state == "ready":
        assert "清晰度较低" in "".join(h.warnings)
    if state == "remote_only":
        assert "内网" in "".join(h.warnings)


@pytest.mark.parametrize("field", ["assets", "links", "proofs"])
@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"batch": "old"},
                                    {"revision": "old"}, {"asset_id": "privateid"}])
def test_invisible(field: str, change: dict[str, object]) -> None:
    snap = replace(ONE, **{field: (replace(getattr(ONE, field)[0], **change),)})
    h = call(snap=join(snap, FOUR))
    assert not h.images and h.status == "partial" and h.fragments
    assert "privateid" not in h.model_dump_json()


@pytest.mark.parametrize("field", ["anchor", "section", "revision", "document_id", "fragment_id",
                                    "evidence_id", "text_hash"])
def test_wrong_source(field: str) -> None:
    source = ONE.links[0].source.model_copy(update={field: "wrong"})
    snap = replace(ONE, proofs=(replace(ONE.proofs[0], source=source),),
                   links=(replace(ONE.links[0], source=source),))
    assert not call(snap=snap).images


@pytest.mark.parametrize("field", ["case_id", "anchor", "evidence_id"])
def test_bad_proof(field: str) -> None:
    bad = replace(ONE.proofs[0], **{field: "wrong"})
    assert not call(snap=replace(ONE, proofs=(bad,))).images


@pytest.mark.parametrize("change", [{"scope": "private"}, {"batch": "old"}, {"active": False},
                                    {"revision": "old"}, {"case_id": "wrong"}, {"verification": "pending"},
                                    {"source": FOUR.links[0].source}])
def test_irrelevant_conflicts(change: dict[str, object]) -> None:
    bad = replace(ONE.links[0], **({"verification": "conflict", "evidence_id": "unknown"} | change))
    assert call(snap=join(ALL, CaseSnapshot(links=(bad,)))) == call()


def test_conflict_no_proof() -> None:
    bad = replace(ONE.links[0], verification="conflict", evidence_id="unknown")
    both = join(ONE, TWO, CaseSnapshot(links=(bad,)))
    h = call(snap=both)
    assert h.status == "partial" and ids(h) == {"two"}
    assert call(snap=replace(both, links=both.links[::-1])) == h


def test_pending_only_sibling() -> None:
    pending = replace(ONE.links[0], verification="pending")
    h = call(snap=join(TWO, replace(ONE, links=(pending,))))
    assert h.status == "partial" and ids(h) == {"two"}


@pytest.mark.parametrize("anchor", ["D:/secret/image.png", "https://hidden.example/test",
                                     "sig=SECRET", "Bearer SECRET", ""])
def test_leak(anchor: str) -> None:
    snap = replace(ONE, links=(replace(ONE.links[0], anchor=anchor),),
                   proofs=(replace(ONE.proofs[0], anchor=anchor),))
    h = call(snap=snap)
    assert h.status == "partial" and not h.images and (not anchor or anchor not in h.model_dump_json())


def test_content_hash() -> None:
    both = join(ONE, FOUR)
    snap = replace(both, assets=tuple(replace(a, content_hash="a"*64) for a in both.assets))
    h = call("托盘案例", snap)
    assert len(h.images) == 1 and ids(h) == {"one", "four"}
    assert len(h.images[0].associations) == 2 and all(r.shared for r in h.images[0].resources)
    assert not call("托盘案例", snap, top_k=1).images[0].resources[0].shared
    assert len(call("托盘案例", both).images) == 2


def test_shared_asset() -> None:
    shared = replace(FOUR, assets=ONE.assets, links=(replace(FOUR.links[0], asset_id="one"),),
                     proofs=(replace(FOUR.proofs[0], asset_id="one"),))
    h = call("托盘案例", join(ONE, shared))
    assert len(h.images) == 1 and h.images[0].resources[0].shared
    assert {l.target_id for l in h.images[0].associations} == {A.case_id, B.case_id}


@pytest.mark.parametrize("step", [1, 2])
@pytest.mark.parametrize("mode", ["raise", "empty", "conflict"])
def test_two_reads(step: int, mode: str) -> None:
    calls = []

    class Port:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            calls.append(owners)
            if len(calls) != step:
                return ONE
            if mode == "raise":
                raise RuntimeError("secret path")
            if mode == "conflict":
                return join(ONE, CaseSnapshot(links=(replace(ONE.links[0], verification="conflict"),)))
            return CaseSnapshot()

    h = call(port=Port())
    assert len(calls) == 2 and h.status == "partial" and not h.images and h.fragments
    assert "secret" not in h.model_dump_json()


@pytest.mark.parametrize("step", [1, 2])
@pytest.mark.parametrize("layer", ["case", "original", "all"])
def test_shrink(step: int, layer: str) -> None:
    calls = []

    class Catalog:
        def read(self, context: QueryContext) -> tuple[Case, ...]:
            if len(calls) == step and layer != "original":
                return (B,) if layer == "case" else ()
            return A, B

    class Text:
        def read(self, context: QueryContext) -> tuple[Entry, ...]:
            return DATA.read(context)

        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if len(calls) == step and layer == "original" and entry.document.document_id == "a":
                return None
            return DATA.original(context, entry)

    class Port:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            calls.append(owners)
            return ALL

    h = call("托盘案例", port=Port(), data=Text(), cases=Catalog())
    if layer == "all":
        assert h.status == "no_match" and len(calls) == step
    else:
        assert ids(h) == {"four"} and [c.case_id for c in h.cases] == [B.case_id]
        if step == 1:
            assert {o.case_id for o in calls[1]} == {B.case_id}
    assert "极性" not in h.model_dump_json()
