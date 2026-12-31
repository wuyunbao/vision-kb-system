"""人工手册、校准和权限快照，不访问甲方文件或图片服务。"""

from dataclasses import replace

import pytest

from knowledge_samples import MANUAL, memory
from rag_service.candidates import SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalResult
from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from rag_service.manual_catalog import ManualSnapshot
from test_manual_images import A, _call, _union
from test_manual_targets import _circuits, _corrected, _picture, _source


def _ids(hit: RetrievalResult) -> set[str]:
    return {a.asset_id for img in hit.images for a in img.resources}


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("q,expected", [
    ("光耦隔离输入与GPIO输出", "26"), ("GPIO输出及光耦输入", "26"),
    ("光耦隔离输出和ＧＰＩＯ输入", "34"), ("gpio输入、光耦输出", "34"),
    ("GPIO输入与输出", "46"), ("gpio输出和输入", "46"),
    ("TTL输入和GPIO输入", "45"), ("ＧＰＩＯ输入及ＴＴＬ输入", "45"),
    ("GPIO输出与TTL输入", "56"), ("tTl输入以及gpio输出", "56"),
])
def test_pairs(limit: int, reverse: bool, q: str, expected: str) -> None:
    data, snap = _circuits()
    if reverse:
        data = replace(data, fragments=data.fragments[::-1])
        snap = ManualSnapshot(snap.assets[::-1], snap.links[::-1], snap.proofs[::-1])
    h = _call(data, snap, question=q + "电路图", limit=limit)
    actual = _ids(h)
    assert actual <= set(expected) and len(actual) == min(limit, 2)
    assert actual == {f.fragment_id for f in h.fragments}
    assert h.status == ("partial" if limit == 1 else "ok")
    names = {"2": "光耦输入", "3": "光耦输出", "4": "GPIO输入", "5": "TTL输入", "6": "GPIO输出"}
    assert all(names[i] in "".join(h.warnings) for i in set(expected) - actual)


@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"verification": "conflict"}])
def test_missing_target(change: dict[str, object]) -> None:
    data, snap = _circuits()
    links = tuple(replace(l, **change) if l.asset_id == "5" else l for l in snap.links)
    h = _call(data, replace(snap, links=links), question="GPIO输入和TTL输入电路图", limit=1)
    assert h.status == "partial" and _ids(h) == {"4"} and "TTL输入" in "".join(h.warnings)


def test_explicit_number() -> None:
    h = _call(*_circuits(), question="图2-4 光耦输入与GPIO输出电路图")
    assert not h.images


def _operations() -> tuple[MemoryKnowledgeCatalog, ManualSnapshot]:
    rows = []
    snap = ManualSnapshot()
    for i, (body, caption) in enumerate([
        ("打开系统防火墙界面", "系统防火墙界面"),
        ("将防火墙开关切换为关闭", "关闭系统防火墙"),
        ("点击防火墙通知设置，将通知切换为关闭", "关闭防火墙通知"),
        ("将系统通知切换为关闭", "关闭系统通知"),
    ], 1):
        f = replace(A, fragment_id=str(i), section="防火墙", text=f"{body}，如图8.{i}")
        rows.append(f)
        snap = _union(snap, _picture(f, str(i), f"8.{i}", caption))
    return memory((MANUAL,), tuple(rows)), snap


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("question,expected", [
    ("关闭系统通知", "4"), ("打开系统防火墙", "1"), ("如何关闭系统防火墙", "2"),
    ("关闭防火墙通知", "3"), ("关闭系统防火墙和防火墙通知", "23"),
    ("打开系统防火墙和关闭系统通知", "14"), ("防火墙完整流程", "1234"),
])
def test_steps(limit: int, question: str, expected: str) -> None:
    data, snap = _operations()
    h = _call(data, snap, question=question, limit=limit)
    assert _ids(h) <= set(expected) and len(_ids(h)) == min(limit, len(expected))
    assert _ids(h) == {f.fragment_id for f in h.fragments}
    reversed_data = replace(data, fragments=data.fragments[::-1])
    assert _call(reversed_data, replace(snap, links=snap.links[::-1]), question=question, limit=limit) == h


def test_no_adjacent_substitution() -> None:
    data, snap = _operations()
    h = _call(data, replace(snap, proofs=snap.proofs[:-1]), question="关闭系统通知")
    assert not h.images and h.status == "partial" and h.fragments[0].fragment_id == "4"
    private = replace(data, originals=data.originals[:-1])
    assert _call(private, snap, question="关闭系统通知").status == "no_match"
    wrong = replace(snap.proofs[1], caption="图8.2 打开系统防火墙")
    assert not _call(data, replace(snap, proofs=(wrong,)), question="关闭防火墙").images


def _coexist(ambiguous: bool = False) -> tuple[MemoryKnowledgeCatalog, ManualSnapshot, ManualSnapshot]:
    f, snap, c = _corrected()
    if ambiguous:
        c = replace(c, image_anchors=("位置a", "位置b"))
    new = replace(snap, proofs=(replace(snap.proofs[0], correction=c),))
    return memory((MANUAL,), (f,)), new, _picture(f, "old", c.original, "软件安装位置选择")


@pytest.mark.parametrize("ambiguous", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("number", ["", "图4.1.3", "图4.2.3"])
def test_coexist(ambiguous: bool, reverse: bool, number: str) -> None:
    data, new, old = _coexist(ambiguous)
    h = _call(data, _union(old, new) if reverse else _union(new, old), question=number + "软件安装位置")
    expected = not ambiguous and number != "图4.1.3"
    assert _ids(h) == ({"a"} if expected else set())
    assert h.status == ("ok" if expected else "partial")
    assert h.evidence[0].quote == data.fragments[0].text
    if expected:
        assert "4.1.3" in h.evidence[-1].claim and "4.2.3" in h.evidence[-1].claim
    if ambiguous and number != "图4.1.3":
        assert "归属" in "".join(h.warnings)


@pytest.mark.parametrize("change", [
    {"active": False}, {"scope": "private"}, {"batch": "old"}, {"verification": "pending"},
    {"neighbors": ()}, {"image_anchors": ("错误",)}, {"original": "4.1.9"},
])
def test_unusable_correction(change: dict[str, object]) -> None:
    data, new, old = _coexist()
    proof = new.proofs[0]
    bad = replace(proof, correction=replace(proof.correction, **change))
    assert _call(data, _union(old, replace(new, proofs=(bad,)))) == _call(data, old)


def test_other_number_and_source() -> None:
    data, new, old = _coexist()
    f = replace(data.fragments[0], text=data.fragments[0].text + "另见图4.2.7。")
    key = _source(f)
    p = new.proofs[0]
    new = replace(new, links=(replace(new.links[0], source=key),),
                  proofs=(replace(p, source=key, correction=replace(p.correction, source=key)),))
    other = replace(f, fragment_id="other", anchor="另外一行")
    snap = _union(new, _picture(f, "bad", "4.1.3", "软件安装位置选择"))
    snap = _union(snap, _picture(f, "ok", "4.2.7", "软件安装位置选择"))
    snap = _union(snap, _picture(other, "other", "4.1.3", "软件安装位置选择"))
    assert _ids(_call(memory((MANUAL,), (f, other)), snap)) == {"a", "ok", "other"}


def test_resource_version_and_conflict() -> None:
    data, new, old = _coexist()
    old = ManualSnapshot((replace(old.assets[0], asset_id="a", revision="older"),),
                         (replace(old.links[0], asset_id="a", revision="older"),),
                         (replace(old.proofs[0], asset_id="a", revision="older"),))
    both = _union(new, old)
    h = _call(data, both)
    assert [a.revision for i in h.images for a in i.resources] == [new.assets[0].revision]
    other = _picture(data.fragments[0], "b", "4.2.3", "软件安装位置选择")
    c = replace(new.proofs[0].correction, image_anchors=("位置b",))
    disputed = replace(other, proofs=(replace(other.proofs[0], correction=c),))
    assert not _call(data, _union(both, disputed)).images


@pytest.mark.parametrize("reverse", [True, False])
def test_permission_change(reverse: bool) -> None:
    data, new, old = _coexist()
    snapshots = [old, _union(new, old)]
    if reverse:
        snapshots.reverse()

    class Changing:
        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            return snapshots.pop(0)

    h = _call(data, provider=Changing())
    assert not snapshots and not h.images and h.status == "partial"


@pytest.mark.parametrize("field", ["document_id", "revision"])
def test_correction_document_boundary(field: str) -> None:
    data, new, old = _coexist()
    other = replace(MANUAL, **{field: "other"})
    f = replace(data.fragments[0], fragment_id="other", **{field: "other"})
    independent = _picture(f, "independent", "4.1.3", "软件安装位置选择")
    h = _call(memory((MANUAL, other), data.fragments + (f,)), _union(_union(old, new), independent))
    assert _ids(h) == {"a", "independent"}


def test_numbered_workflow() -> None:
    data, snap = _operations()
    rows = tuple(replace(f, text=f"{i} {f.text}") for i, f in enumerate(data.fragments, 1))
    updated = ManualSnapshot()
    for f, p in zip(rows, snap.proofs, strict=True):
        updated = _union(updated, _picture(f, f.fragment_id, p.figure, p.caption.split(" ", 1)[1]))
    h = _call(memory((MANUAL,), rows[::-1]), updated, question="防火墙完整流程", limit=3)
    assert [f.fragment_id for f in h.fragments] == ["1", "2", "3"]
    assert h.status == "partial" and "覆盖" in "".join(h.warnings)
