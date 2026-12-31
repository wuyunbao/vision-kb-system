"""B1 人工手册与受控资源。无外链访问，无真实图片读取。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, MANUAL, fragment, memory, sample
from rag_service.candidates import SourceKey
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import Entry, KnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.manual_catalog import (
    FigureLink, FigureProof, ManualAsset, ManualCatalog, ManualSnapshot, MemoryManualCatalog,
)
from rag_service.catalog import QueryContext
from retrieval_samples import query

QUESTION = "软件安装位置"
A = fragment(MANUAL, "a", "第10行", QUESTION, "选择软件安装位置，如图1.4.3所示。")
B = replace(A, fragment_id="b", anchor="第20行", evidence_id="originalB")
ONE = memory((MANUAL,), (A,))
TWO = memory((MANUAL,), (A, B))
KA = SourceKey.of(Entry(MANUAL, A))
KB = SourceKey.of(Entry(MANUAL, B))
ASSET = ManualAsset(scope="demo", batch="batch", asset_id="img", revision="image-v2",
                    kind="installation", availability="ready", quality="normal")
LINK = FigureLink(scope="demo", batch="batch", link_id="li", source=KA, asset_id="img",
                  revision="image-v2", evidence_id="ev", verification="verified", anchor="第11行", figure="1.4.3")
PROOF = FigureProof(scope="demo", batch="batch", source=KA, asset_id="img", revision="image-v2",
                    evidence_id="ev", anchor="第11行", page=4, caption="图1.4.3 选择安装位置", figure="1.4.3")
BASE = ManualSnapshot((ASSET,), (LINK,), (PROOF,))


def _call(data: KnowledgeCatalog = ONE, snapshot: ManualSnapshot = BASE, *, question: str = QUESTION,
          limit: int = 8, provider: ManualCatalog | None = None) -> RetrievalResult:
    req = RetrievalRequest(intent="manual", question=question, top_k=limit)
    h = lookup_knowledge(req, BRANDS, data, CTX, manual_images=provider or MemoryManualCatalog(snapshot))
    assert RetrievalResult.model_validate_json(h.model_dump_json()) == h
    assert h.status != "error"
    for img in h.images:
        assert img.match == "linked_image" and img.score is None
        for link in img.associations:
            target = next(f for f in h.fragments if f.fragment_id == link.target_id)
            assert link.target_kind == link.extent == "fragment"
            assert link.evidence_ids[0] in target.evidence_ids
            refs = [e for e in h.evidence if e.evidence_id in link.evidence_ids]
            assert len(refs) == 2 and all((e.document_id, e.revision) == (target.document_id, target.revision)
                                           for e in refs)
    return h


def _pair(key: SourceKey, asset: ManualAsset = ASSET) -> ManualSnapshot:
    return ManualSnapshot((asset,), (replace(LINK, source=key, link_id="li2", evidence_id="ev2",
                                             asset_id=asset.asset_id, revision=asset.revision),),
                          (replace(PROOF, source=key, evidence_id="ev2", asset_id=asset.asset_id,
                                   revision=asset.revision),))


def _union(x: ManualSnapshot, y: ManualSnapshot) -> ManualSnapshot:
    return ManualSnapshot(x.assets + y.assets, x.links + y.links, x.proofs + y.proofs)


def test_one() -> None:
    h = _call()
    assert h.status == "ok" and h.evidence[-1].quote == PROOF.caption and h.evidence[-1].page == 4
    assert h.images[0].resources[0].revision == "image-v2" != h.fragments[0].revision
    assert h.images[0].resources[0].kind == "installation"
    assert not h.images[0].resources[0].shared


@pytest.mark.parametrize("kind", ["manual", "optical", "wiring", "other"])
def test_many(kind: str) -> None:
    other = replace(ASSET, asset_id="other", kind=kind)
    h = _call(snapshot=_union(BASE, _pair(KA, other)), limit=1)
    assert {i.resources[0].kind for i in h.images} == {"installation", kind}
    assert len(h.fragments) == 1


def test_only_second() -> None:
    h = _call(TWO, _pair(KB), limit=1)
    assert [f.fragment_id for f in h.fragments] == ["b"]
    assert h.images[0].associations[0].target_id == "b"
    assert set(h.fragments[0].evidence_ids) == {"originalB", "a"}
    assert h.answer.count(A.text) == 1 and "[1][2]" in h.answer


@pytest.mark.parametrize("same", [True, False])
def test_multiple_anchors(same: bool) -> None:
    extra = ASSET if same else replace(ASSET, asset_id="other")
    snap = _union(BASE, _pair(KB, extra))
    h = _call(TWO, snap)
    assert h.answer.count(A.text) == 1 and len(h.images) == (1 if same else 2)
    assert {l.target_id for i in h.images for l in i.associations} == {"a", "b"}
    assert all(i.resources[0].shared == same for i in h.images)
    limited = _call(TWO, snap, limit=1)
    assert len(limited.fragments) == 1 and len(limited.images[0].associations) == 1
    assert not limited.images[0].resources[0].shared and len(limited.fragments[0].evidence_ids) == 2


def test_hash_and_permissions() -> None:
    a = replace(ASSET, content_hash="a" * 64)
    b = replace(a, asset_id="other")
    public = replace(BASE, assets=(a,))
    h = _call(TWO, _union(public, _pair(KB, b)))
    assert len(h.images) == 1 and len(h.images[0].resources) == 2
    assert all(r.shared for r in h.images[0].resources)
    hidden = _union(public, _pair(KB, replace(b, scope="private")))
    assert _call(TWO, hidden) == _call(TWO, public)


@pytest.mark.parametrize("field", ["revision", "document_id"])
def test_same_text_distinct_documents(field: str) -> None:
    d = replace(MANUAL, **{field: "second"})
    b = replace(B, **{field: "second"})
    data = memory((MANUAL, d), (A, b))
    snap = _pair(SourceKey.of(Entry(d, b)))
    hit = _call(data, snap)
    assert len(hit.documents) == 2 and hit.images[0].associations[0].target_id == "b"
    assert not _call(data, _pair(KB)).images
    assert not _call(data, snap, limit=1).images


@pytest.mark.parametrize("state", ["missing", "unreadable", "remote_only"])
def test_availability(state: str) -> None:
    h = _call(snapshot=replace(BASE, assets=(replace(ASSET, availability=state),)))
    assert h.status == "partial" and h.images[0].resources[0].availability == state
    assert A.text in h.answer and h.evidence[0].quote == A.text


@pytest.mark.parametrize("quality", ["low", "unknown"])
def test_quality(quality: str) -> None:
    h = _call(snapshot=replace(BASE, assets=(replace(ASSET, quality=quality),)))
    assert h.status == "partial" and h.images and len(h.warnings) > 1


@pytest.mark.parametrize("records", ["assets", "links", "proofs"])
@pytest.mark.parametrize("change", [
    {"active": False}, {"scope": "private"}, {"batch": "retired"}, {"revision": "old"}, {"asset_id": "wrong"},
])
def test_scope(records: str, change: dict[str, str | bool]) -> None:
    item = replace(getattr(BASE, records)[0], **change)
    snap = replace(BASE, **{records: (item,)})
    h = _call(snapshot=snap)
    assert h == _call(snapshot=ManualSnapshot()) and h.status == "partial" and not h.images
    assert A.text in h.answer and "private" not in h.model_dump_json()


@pytest.mark.parametrize("change", [
    {"anchor": "邻行"}, {"page": 2}, {"revision": "v0"}, {"document_id": "unknown"},
    {"fragment_id": "b"}, {"text_hash": "0" * 64}, {"evidence_id": "different"},
])
def test_evidence_identity(change: dict[str, str | int]) -> None:
    wrong = KA.model_copy(update=change)
    assert not _call(snapshot=replace(BASE, proofs=(replace(PROOF, source=wrong),))).images
    assert not _call(snapshot=_pair(wrong)).images


@pytest.mark.parametrize("proof", [
    replace(PROOF, caption="图1.3.2 操作说明"), replace(PROOF, figure="1.3.2"),
    replace(PROOF, anchor="第12行"), replace(PROOF, caption="https://invalid.example/img.png"),
    replace(PROOF, caption="D:/manual/test.png"), replace(PROOF, caption="data:image/png;base64,ABCD"),
    replace(PROOF, caption="token=private"), replace(PROOF, page=0),
])
def test_bad_proof(proof: FigureProof) -> None:
    assert _call(snapshot=replace(BASE, proofs=(proof,))) == _call(snapshot=ManualSnapshot())


@pytest.mark.parametrize("status", ["pending", "conflict"])
def test_unconfirmed(status: str) -> None:
    other = replace(LINK, link_id="other", verification=status)
    assert not _call(snapshot=replace(BASE, links=(other,))).images
    h = _call(snapshot=replace(BASE, links=(LINK, other)))
    assert bool(h.images) == (status == "pending")
    assert _call(snapshot=replace(BASE, links=(LINK, replace(other, scope="private")))) == _call()


def test_unlabelled_anchor() -> None:
    row = replace(A, text="软件安装位置如下图所示。")
    data = memory((MANUAL,), (row,))
    snap = _pair(SourceKey.of(Entry(MANUAL, row)))
    snap = replace(snap, links=(replace(snap.links[0], figure=None),),
                   proofs=(replace(snap.proofs[0], caption="位置说明", figure=None),))
    assert _call(data, snap).images
    assert not _call(data, replace(snap, links=())).images


@pytest.mark.parametrize("attr", ["brand_ids", "category_ids"])
def test_brand_and_category(attr: str) -> None:
    d = replace(MANUAL, applicability="specific", brand_ids=("opt",), category_ids=("cam",))
    a = replace(ASSET, brand_ids=d.brand_ids, category_ids=d.category_ids)
    data = memory((d,), (A,))
    assert _call(data, replace(BASE, assets=(a,))).images
    other = replace(a, **{attr: ("other",)})
    assert not _call(data, replace(BASE, assets=(other,))).images


@pytest.mark.parametrize("field", ["documents", "fragments", "originals"])
def test_no_text(field: str) -> None:
    private = replace(getattr(ONE, field)[0], scope="private")
    data = replace(ONE, **{field: (private,)})
    h = _call(data)
    assert h.status == "no_match" and not h.images and not h.evidence


def test_shrinking() -> None:
    class Revoked:
        calls = 0

        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            assert sources == {KA}
            self.calls += 1
            return BASE if self.calls == 1 else ManualSnapshot()

    assert _call(provider=Revoked()) == _call(snapshot=ManualSnapshot())


def test_revoke_text_during_read() -> None:
    class Changing:
        catalog = ONE

        def read(self, ctx: QueryContext) -> tuple[Entry, ...]:
            return self.catalog.read(ctx)

        def original(self, ctx: QueryContext, entry: Entry) -> Passage | None:
            return self.catalog.original(ctx, entry)

    data = Changing()

    class Revoke:
        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            data.catalog = replace(ONE, originals=())
            return BASE

    h = _call(data, provider=Revoke())
    assert h.status == "no_match" and not h.images and not h.evidence


def test_circuit_distinction() -> None:
    rows = tuple(replace(row, text=f"{kind}输入电路图", section=f"{kind}输入电路图")
                 for kind, row in zip(("GPIO", "TTL"), (A, B)))
    data = memory((MANUAL,), rows)
    for f in rows:
        base = _pair(SourceKey.of(Entry(MANUAL, f)))
        snap = replace(base, proofs=(replace(base.proofs[0], caption="图1.4.3 " + f.text),))
        hit = _call(data, snap, question=f.text)
        assert [i.fragment_id for i in hit.fragments] == [f.fragment_id]
        assert hit.images[0].associations[0].target_id == f.fragment_id


def test_opt_in_only() -> None:
    req = RetrievalRequest(question=QUESTION, intent="manual")
    h = lookup_knowledge(req, BRANDS, ONE, CTX)
    assert h.status == "ok" and not h.images
    req = RetrievalRequest(question="相机掉线", intent="knowledge")
    assert lookup_knowledge(req, BRANDS, sample(), CTX) == lookup_knowledge(
        req, BRANDS, sample(), CTX, manual_images=MemoryManualCatalog(BASE))


def test_drawing_route() -> None:
    _call()
    h = query("OPT-CO40")
    assert h.status == "ok" and h.images[0].resources[0].kind == "dimension"
    assert all(l.target_kind == "product" for l in h.images[0].associations)


def test_multi_circuit_paragraph() -> None:
    row = replace(A, text="GPIO与TTL输入电路图见图2-4和图2-5。")
    key = SourceKey.of(Entry(MANUAL, row))
    snap = ManualSnapshot()
    for name, number in [("GPIO", "2-4"), ("TTL", "2-5")]:
        image = replace(ASSET, asset_id=name, kind="wiring")
        link = replace(LINK, source=key, asset_id=name, link_id=name, evidence_id=name, figure=number, anchor=number)
        proof = replace(PROOF, source=key, asset_id=name, evidence_id=name, figure=number, anchor=number,
                        caption=f"图{number} {name}输入电路图")
        snap = _union(snap, ManualSnapshot((image,), (link,), (proof,)))
    for name in ("GPIO", "TTL"):
        h = _call(memory((MANUAL,), (row,)), snap, question=f"{name}输入电路图")
        assert [i.resources[0].asset_id for i in h.images] == [name]


@pytest.mark.parametrize("records", ["assets", "links", "proofs"])
def test_overbroad_provider(records: str) -> None:
    class Provider:
        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            restricted = replace(getattr(BASE, records)[0], scope="private")
            return replace(BASE, **{records: (restricted,)})

    assert _call(provider=Provider()) == _call(snapshot=ManualSnapshot())


def test_broken_provider() -> None:
    class Failing:
        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            raise TimeoutError("D:/private/manual.jpg")

    assert _call(provider=Failing()) == _call(snapshot=ManualSnapshot())


def test_duplicate_identifiers() -> None:
    bad = replace(LINK, evidence_id="a")
    assert not _call(snapshot=ManualSnapshot((ASSET,), (bad,), (replace(PROOF, evidence_id="a"),))).images
    other = _pair(KB)
    duplicate = replace(other, links=(replace(other.links[0], link_id="li"),))
    assert not _call(TWO, _union(BASE, duplicate)).images


def test_untrusted_page() -> None:
    f = replace(A, page=1)
    key = SourceKey.of(Entry(MANUAL, f)).model_copy(update={"page": True})
    assert not _call(memory((MANUAL,), (f,)), _pair(key)).images


def test_brand_filter_before_read() -> None:
    d = replace(MANUAL, brand_ids=("opt",), applicability="specific")
    req = RetrievalRequest(question=QUESTION, intent="manual", brand_filter=["Basler"])
    h = lookup_knowledge(req, BRANDS, memory((d,), (A,)), CTX, manual_images=MemoryManualCatalog(BASE))
    assert h.status == "no_match" and not h.images


def test_no_model_bypass() -> None:
    assert _call(question="OPT-CC1 软件安装位置").status == "no_match"
