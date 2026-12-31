"""B1 定向回归。均为人工内存标识和状态；电路图标题取自 CC1，未读取外链。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, MANUAL, fragment, memory
from rag_service.candidates import SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import Entry, KnowledgeFragment, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.manual_catalog import FigureCorrection, ManualSnapshot, MemoryManualCatalog
from rag_service.manual_targets import correction_reason, numbers
from retrieval_samples import query
from test_manual_images import A, ASSET, BASE, KA, KB, LINK, ONE, PROOF, TWO, _call, _pair, _union


def _source(f: KnowledgeFragment) -> SourceKey:
    return SourceKey.of(Entry(replace(MANUAL, revision=f.revision), f))


def _picture(f: KnowledgeFragment, asset: str, number: str, caption: str,
             state: str = "ready") -> ManualSnapshot:
    a = replace(ASSET, asset_id=asset, availability=state, kind="manual")
    l = replace(LINK, source=_source(f), link_id="l" + asset, evidence_id="e" + asset,
                figure=number, asset_id=asset, anchor="位置" + asset)
    p = replace(PROOF, source=l.source, evidence_id=l.evidence_id, anchor=l.anchor, asset_id=asset,
                figure=number, caption=f"图{number} {caption}")
    return ManualSnapshot((a,), (l,), (p,))


@pytest.mark.parametrize("text,expected", [
    ("图1.2.3、1.2.4和1.2.5", {"1.2.3", "1.2.4", "1.2.5"}),
    ("图1、2、3所示", {"1", "2", "3"}),
    ("图 ２ － ３，２ ‑ ４ 及 图２–５", {"2-3", "2-4", "2-5"}),
    ("图1.2与图2.8、图2-3", {"1.2", "2.8", "2-3"}),
    ("图2-4, 2-5", {"2-4", "2-5"}),
    ("图2.5，2.6mm，2.7节", {"2.5"}),
    ("V2.3.4 第2.3.5节 2026-12-18 5V 10-20 mm", set()),
    ("图3-2，10-20 mm，V3-4，2026-12-18", {"3-2"}),
])
def test_lists(text: str, expected: set[str]) -> None:
    assert numbers(text) == expected


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("state", ["ready", "remote_only"])
@pytest.mark.parametrize("q,expected", [
    ("窗口操作", {"a", "b", "c"}), ("图7.2.1", {"a"}), ("图7.2.2", {"b"}),
    ("图7.2.1、7.2.3", {"a", "c"}), ("图7.2.2、7.2.8", {"b"}),
    ("图7.2.8 窗口操作", set()), ("图7.2.1 全屏窗口", set()), ("全屏窗口", {"b"}),
])
def test_parallel(q: str, expected: set[str], state: str, limit: int) -> None:
    f = replace(A, section="窗口操作", text="窗口操作包括预览窗口、全屏窗口和显示设置，见图7.2.1、7.2.2、7.2.3。")
    snap = ManualSnapshot()
    for i, caption in enumerate(("预览窗口", "全屏窗口", "显示设置"), 1):
        snap = _union(snap, _picture(f, "abc"[i-1], f"7.2.{i}", caption, state))
    h = _call(memory((MANUAL,), (f,)), snap, question=q, limit=limit)
    assert {a.asset_id for g in h.images for a in g.resources} == expected
    if expected:
        assert h.status == ("partial" if state == "remote_only" or "7.2.8" in q else "ok")
    if "7.2.8" in q and expected:
        assert "7.2.8" in "".join(h.warnings)


def _circuits() -> tuple[MemoryKnowledgeCatalog, ManualSnapshot]:
    rows = []
    snap = ManualSnapshot()
    for i, title in enumerate(("光耦隔离输入", "光耦隔离输出", "GPIO输入", "使用5V TTL逻辑电平输入", "GPIO输出"), 2):
        section = "GPIO输入" if i == 5 else title
        f = fragment(MANUAL, str(i), f"位置{i}", section, f"图2-{i} {title}电路图")
        rows.append(f)
        snap = _union(snap, _picture(f, str(i), f"2-{i}", title + "电路图"))
    return memory((MANUAL,), tuple(rows)), snap


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("q,expected", [
    ("gpio输入", "4"), ("ＧＰＩＯ输出", "6"), ("ＴＴＬ输入", "5"), ("ttL输入", "5"),
    ("光耦隔离输入", "2"), ("光耦隔离输出", "3"), ("图2-4 输入", "4"), ("图2-5 输入", "5"),
    ("图2-4 TTL输入", ""), ("图2-9 输入", ""), ("图2-4 输出", ""),
    ("GPIO输入与输出", "46"), ("图2-4、2-6", "46"),
])
def test_circuits(q: str, expected: str, limit: int) -> None:
    h = _call(*_circuits(), question=q + "电路图", limit=limit)
    ids = {r.asset_id for i in h.images for r in i.resources}
    assert ids <= set(expected) and len(ids) == min(limit, len(expected))
    assert {f.fragment_id for f in h.fragments} == ids
    if limit == 1 and len(expected) > 1:
        assert h.status == "partial"


def test_anchor_only() -> None:
    f = replace(A, text="软件安装位置如下图。")
    snap = _pair(_source(f))
    snap = replace(snap, proofs=(replace(snap.proofs[0], figure=None, caption="安装位置"),))
    assert not _call(memory((MANUAL,), (f,)), snap, question="软件安装位置图1.4.3").images


@pytest.mark.parametrize("change,blocked", [
    ({}, True), ({"verification": "pending"}, False), ({"scope": "hidden"}, False),
    ({"active": False}, False), ({"batch": "old"}, False), ({"revision": "old"}, False),
    ({"source": KB}, False),
])
def test_conflict(change: dict[str, object], blocked: bool) -> None:
    second = _pair(KA, replace(ASSET, asset_id="second"))
    both = _union(BASE, second)
    conflict = replace(LINK, link_id="conf", evidence_id="absent", verification="conflict")
    for links in (both.links + (replace(conflict, **change),), (replace(conflict, **change),) + both.links):
        assert _call(TWO, replace(both, links=links)) == _call(TWO, second if blocked else both)


@pytest.mark.parametrize("all_revoked", [True, False])
def test_between_reads(all_revoked: bool) -> None:
    class Text:
        data = TWO

        def read(self, ctx: QueryContext) -> tuple[Entry, ...]:
            return self.data.read(ctx)

        def original(self, ctx: QueryContext, e: Entry) -> Passage | None:
            return self.data.original(ctx, e)

    class Images:
        def read(self, ctx: QueryContext, keys: frozenset[SourceKey]) -> ManualSnapshot:
            calls.append(keys)
            text.data = replace(TWO, originals=() if all_revoked else TWO.originals[1:])
            return _union(BASE, _pair(KB))

    calls = []
    text = Text()
    h = _call(text, provider=Images())
    assert calls == ([{KA, KB}] if all_revoked else [{KA, KB}, {KB}])
    assert [i.fragment_id for i in h.fragments] == ([] if all_revoked else ["b"])
    if not all_revoked:
        assert h.images[0].associations[0].target_id == "b" and not h.images[0].resources[0].shared


def _corrected() -> tuple[KnowledgeFragment, ManualSnapshot, FigureCorrection]:
    f = replace(A, section="# 4.2 系统选项", text="软件安装位置选择，如图4.1.3。")
    snap = _picture(f, "a", "4.2.3", "软件安装位置选择")
    c = FigureCorrection(scope="demo", batch="batch", original="4.1.3", corrected="4.2.3",
                         source=_source(f), chapter=f.section, chapter_anchor="第1行",
                         neighbors=(("第2行", "图4.2.1 选项"), ("第4行", "图4.2.2 配置")),
                         caption_anchor="第12行", image_anchors=("位置a",), verification="verified")
    return f, snap, c


@pytest.mark.parametrize("change", [
    {"scope": "private"}, {"verification": "pending"}, {"chapter": "# 9.1 选项"},
    {"image_anchors": ("位置a", "位置b")}, {"image_anchors": ("其他",)}, {"neighbors": ()},
    {"source": KA}, {"corrected": "4.2.4"}, {"original": "4.1.4"},
])
def test_insufficient(change: dict[str, object]) -> None:
    f, snap, c = _corrected()
    p = replace(snap.proofs[0], correction=replace(c, **change))
    assert not _call(memory((MANUAL,), (f,)), replace(snap, proofs=(p,))).images


def test_auditable_correction() -> None:
    f, snap, c = _corrected()
    p = replace(snap.proofs[0], correction=c)
    data = memory((MANUAL,), (f,))
    assert not _call(data, snap).images
    h = _call(data, replace(snap, proofs=(p,)), question="软件安装位置图4.2.3")
    assert h.images and h.evidence[0].quote == f.text and h.evidence[-1].quote == p.caption
    assert all(token in h.evidence[-1].claim for token in ("4.1.3", "4.2.3", "第2行", "第12行"))
    assert correction_reason(p, Entry(MANUAL, f), CTX)


@pytest.mark.parametrize("q,expected", [("软件安装位置", "new"), ("V2.9 软件安装位置", "old"),
                                       ("软件安装位置 Ｖ２．１０", "new"), ("V2.8 软件安装位置", "")])
def test_versions(q: str, expected: str) -> None:
    docs = tuple(replace(MANUAL, revision=v) for v in ("V2.9", "V2.10"))
    rows = tuple(replace(A, revision=d.revision, fragment_id=i) for d, i in zip(docs, ("old", "new")))
    data = memory(docs, rows)
    old, new = (_picture(f, f.fragment_id, "1.4.3", "安装位置") for f in rows)
    h = _call(data, _union(old, new), question=q)
    assert [r.asset_id for i in h.images for r in i.resources] == ([expected] if expected else [])
    assert not _call(data, old).images
    for change in ({"scope": "hidden"}, {"active": False}):
        restricted = replace(data, documents=(docs[0], replace(docs[1], **change)))
        assert _call(restricted, old).fragments[0].fragment_id == "old"


def test_legacy_and_low_quality() -> None:
    h = _call(snapshot=replace(BASE, assets=(replace(ASSET, quality="low"),)))
    assert h.images[0].resources[0].availability == "ready" and h.images[0].resources[0].quality == "low"
    assert "该图片清晰度较低，仅供参考，具体参数请以产品手册或原始规格资料为准。" in h.warnings
    assert query("OPT-CO40").images[0].resources[0].kind == "dimension"
    req = RetrievalRequest(intent="manual", question="软件安装位置")
    assert lookup_knowledge(req, BRANDS, ONE, CTX).status == "ok"
    empty = MemoryManualCatalog(ManualSnapshot())
    assert lookup_knowledge(req, BRANDS, ONE, CTX, manual_images=empty).status == "partial"


def test_uncertain_anchor_and_negative_action() -> None:
    f, snap, c = _corrected()
    c = replace(c, image_anchors=("位置a", "位置b"))
    p = replace(snap.proofs[0], correction=c)
    hit = _call(memory((MANUAL,), (f,)), replace(snap, proofs=(p,)), question="软件安装位置图4.2.3")
    assert hit.status == "partial" and not hit.images and f.text in hit.answer
    assert any("4.2.3" in w and "4.1.3" in w and "归属" in w for w in hit.warnings)
    f = replace(f, text="打开软件安装位置，见图4.1.3")
    c = replace(c, source=_source(f))
    p = replace(p, correction=c, source=c.source, caption="图4.2.3 关闭软件安装位置")
    assert correction_reason(p, Entry(MANUAL, f), CTX) is None


def test_failed_second_read() -> None:
    class Failed:
        calls = 0

        def read(self, ctx: QueryContext, keys: frozenset[SourceKey]) -> ManualSnapshot:
            self.calls += 1
            if self.calls == 2:
                raise TimeoutError("D:/private")
            return BASE

    h = _call(provider=Failed())
    assert h.status == "partial" and not h.images and "private" not in h.model_dump_json()


def test_shared_text_and_explicit_subset() -> None:
    a = replace(A, text="窗口操作如图7-1、7-2所示")
    b = replace(a, fragment_id="b", anchor="第20行")
    both = _union(_picture(a, "first", "7-1", "预览窗口"), _picture(b, "second", "7-2", "全屏窗口"))
    h = _call(memory((MANUAL,), (a, b)), both, question="图7-2 全屏窗口", limit=1)
    assert h.fragments[0].fragment_id == h.images[0].associations[0].target_id == "b"
    assert len(h.images) == 1 and h.images[0].resources[0].asset_id == "second"
