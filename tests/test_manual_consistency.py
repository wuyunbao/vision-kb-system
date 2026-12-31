"""受控手册快照，图号来自测试夹具，不代表厂商图片已落地。"""

from dataclasses import replace

import pytest

from knowledge_samples import MANUAL, memory
from rag_service.candidates import SourceKey
from rag_service.catalog import QueryContext
from rag_service.manual_catalog import ManualSnapshot
from test_manual_images import _call, _union
from test_manual_pairs import _coexist, _ids, _operations
from test_manual_targets import _circuits, _picture, _source


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("question,expected", [
    ("如何关闭系统防火墙的所有通知", "3"), ("关掉防火墙的全部通知", "3"),
    ("关闭系统的通知", "4"), ("如何关闭系统的通知", "4"),
    ("关闭系统的所有通知", "4"), ("开启系统防火墙界面", "1"),
    ("关掉系统防火墙", "2"), ("关闭所有通知", ""),
])
def test_notice_object(question: str, expected: str, limit: int) -> None:
    data, snap = _operations()
    h = _call(data, snap, question=question, limit=limit)
    assert _ids(h) == {f.fragment_id for f in h.fragments} == set(expected)
    if not expected:
        assert h.status == "no_match"
    elif "所有" in question or "全部" in question:
        assert h.status == "partial" and "全部通知尚未确认" in "".join(h.warnings)
    else:
        assert h.status == "ok"


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("question,targets,conflict", [
    ("GPIO和TTL输入", "45", ""), ("GPIO与TTL的输入", "45", ""),
    ("GPIO、TTL输入", "45", ""), ("GPIO与光耦输出", "36", ""),
    ("ＧＰＩＯ以及ttL输入", "45", ""), ("光耦隔离、GPIO和TTL输入", "245", ""),
    ("图2-4 TTL输入电路图以及图2-5 GPIO输入", "", "45"),
    ("图2-4 GPIO输入电路图以及图2-5 TTL输入", "45", ""),
    ("图2-4 GPIO输入电路图以及图2-5 GPIO输入", "4", "5"),
    ("图2-4 GPIO输出、图2-6 GPIO输入", "", "46"),
    ("图２－４ TTL输入与图２－５ ttL输入", "5", "4"),
])
def test_local_targets(question: str, targets: str, conflict: str, limit: int) -> None:
    h = _call(*_circuits(), question=question + "电路图", limit=limit)
    ids = _ids(h)
    assert ids == {f.fragment_id for f in h.fragments}
    assert ids <= set(targets) and len(ids) == min(len(targets), limit)
    if not targets:
        assert h.status == "no_match" and not h.evidence
    elif conflict or limit < len(targets):
        assert h.status == "partial"
        assert all("图2-" + n in "".join(h.warnings) for n in conflict)
        if limit < len(targets):
            assert "未覆盖" in "".join(h.warnings)
    else:
        assert h.status == "ok"


def _second(new: ManualSnapshot, **changes: object) -> ManualSnapshot:
    p = new.proofs[0]
    assert p.correction
    c = replace(p.correction, **changes)
    link = replace(new.links[0], link_id="independent", evidence_id="second")
    return ManualSnapshot(new.assets, (link,), (replace(p, evidence_id="second", correction=c),))


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("question", ["软件安装位置", "图4.2.3 软件安装位置"])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("mode", ["first", "last", "both"])
def test_disputed_group(limit: int, question: str, reverse: bool, mode: str) -> None:
    data, new, old = _coexist()
    extra = _second(new, image_anchors=("位置a", "位置b"))
    plain = _union(old, new) if reverse else _union(new, old)
    combined = _union(extra, plain) if reverse else _union(plain, extra)
    snapshots = [plain if mode == "last" else combined, plain if mode == "first" else combined]

    class Reader:
        def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
            return snapshots.pop(0)

    h = _call(data, question=question, limit=limit, provider=Reader())
    assert not snapshots and not h.images and h.status == "partial"
    assert data.fragments[0].text == h.fragments[0].excerpt == h.evidence[0].quote
    assert len(h.evidence) == 1
    assert any("4.1.3" in w and "4.2.3" in w and "归属" in w and "相邻图注" in w for w in h.warnings)


@pytest.mark.parametrize("change", [
    {"active": False}, {"batch": "old"}, {"scope": "private"}, {"verification": "pending"},
    {"neighbors": ()}, {"image_anchors": ("位置b",)}, {"caption_anchor": ""},
])
def test_invalid_objection(change: dict[str, object]) -> None:
    data, new, old = _coexist()
    plain = _union(new, old)
    extra = _second(new, **({"image_anchors": ("位置a", "位置b")} | change))
    assert _call(data, _union(plain, extra)) == _call(data, plain)


def test_duplicate_correction() -> None:
    data, new, old = _coexist()
    h = _call(data, _union(_union(new, old), _second(new)))
    assert h.status == "ok" and _ids(h) == {"a"}
    assert len(h.images) == 1 and len(h.images[0].associations) == 2


@pytest.mark.parametrize("field", ["revision", "document_id", "fragment_id", "anchor"])
def test_other_source(field: str) -> None:
    data, new, old = _coexist()
    key = new.proofs[0].source.model_copy(update={field: "other"})
    extra = _second(new, source=key, image_anchors=("位置a", "位置b"))
    plain = _union(new, old)
    assert _call(data, _union(plain, extra)) == _call(data, plain)


def test_dispute_only_suppresses_one_reference() -> None:
    data, new, _ = _coexist()
    f = replace(data.fragments[0], text=data.fragments[0].text + "另见图4.2.7。")
    key = _source(f)
    p = new.proofs[0]
    assert p.correction
    proof = replace(p, source=key, correction=replace(p.correction, source=key))
    updated = ManualSnapshot(new.assets, (replace(new.links[0], source=key),), (proof,))
    disputed = _union(updated, _second(updated, image_anchors=("位置a", "位置b")))
    snap = _union(disputed, _picture(f, "old", "4.1.3", "软件安装位置选择"))
    snap = _union(snap, _picture(f, "valid", "4.2.7", "软件安装位置选择"))
    other = replace(f, fragment_id="other", anchor="另外一行")
    snap = _union(snap, _picture(other, "independent", "4.1.3", "软件安装位置选择"))
    h = _call(memory((MANUAL,), (f, other)), snap)
    assert _ids(h) == {"valid", "independent"} and h.status == "partial"
    assert any("4.2.3" in w and "归属" in w for w in h.warnings)
