"""人工原文、图片与权限快照。验证用户目标不会随证据可用性改变。"""

from dataclasses import replace
from itertools import permutations

import pytest

from knowledge_samples import fragment, memory
from rag_service.case_catalog import CaseSnapshot, Owner
from rag_service.case_targets import picture_targets, targets
from rag_service.catalog import QueryContext
from rag_service.knowledge_catalog import Entry, Passage
from test_case_consistency import CAT, C, DATA, LABEL, PAD, SCRATCH, SNAP, TEXT, owner
from test_case_retrieval import A, DOC, ROWS, call, ids, join


@pytest.mark.parametrize("obj", ["漏液", "卷边", "变色", "裂缝"])
@pytest.mark.parametrize("form", [
    "能检测{}吗？", "可以检测{}吗?", "是否能检测{}", "如何检测{}", "的{}检测",
    "请问可以检测{}吗！", "能否检测{}呢？", "能 检测 {} 吗？",
])
def test_question_forms(obj: str, form: str) -> None:
    q = DOC.title + form.format(obj)
    assert [t.label for t in targets(q, A)] == [obj + "检测"]
    negative = call(q)
    assert negative.status == "no_match" and not negative.images and not negative.evidence
    f = fragment(DOC, "extra", "新段落", "功能", f"本段支持{obj}检测。")
    positive = call(q, data=memory((DOC,), ROWS[:4]+(f,)))
    assert positive.status == "ok" and f.text in positive.answer
    assert any(e.quote == f.text and e.anchor == f.anchor for e in positive.evidence)


@pytest.mark.parametrize("order", list(permutations(("缺料", "漏液", "卷边"))) + [
    ("缺料", "漏液"), ("漏液", "缺料"), ("卷边", "缺料"), ("变色", "漏液"),
])
@pytest.mark.parametrize("front", [True, False])
@pytest.mark.parametrize("sep", ["和", "、", "及"])
def test_shared_action(order: tuple[str, ...], front: bool, sep: str) -> None:
    f = fragment(DOC, "extra", "新段落", "功能", "检查卷边。")
    text = sep.join(order)
    q = DOC.title + ("能检测" + text + "吗？" if front else "的" + text + "检测")
    assert {t.label for t in targets(q, A)} == {o + "检测" for o in order}
    h = call(q, data=memory((DOC,), ROWS[:4]+(f,)))
    supported = set(order) & {"缺料", "卷边"}
    if not supported:
        assert h.status == "no_match" and not h.images
        return
    assert h.status == ("partial" if "漏液" in order else "ok")
    assert ("漏液检测" in "".join(h.warnings)) == ("漏液" in order)
    assert all(any(o in (e.quote or "") for e in h.evidence) for o in supported)


@pytest.mark.parametrize("obj", ["针孔", "生锈"])
@pytest.mark.parametrize("suffix", ["图", "图片", "配图", "检测图", "检测图片", "检测配图"])
def test_no_fallback(obj: str, suffix: str) -> None:
    q = C.title + "的" + obj + suffix
    assert [t.obj for t in picture_targets(q, C, ())] == [obj]
    h = call(q, SNAP, DATA, CAT)
    assert h.status == "partial" and TEXT[0].text in h.answer and not h.images
    assert obj in "".join(h.warnings)


@pytest.mark.parametrize("parts", list(permutations(("标签识别图", "划痕图", "针孔图"))) + [
    ("标签识别图", "针孔图"), ("针孔图", "标签识别图"), ("划痕图", "标签图"),
    ("标签图", "划痕图"), ("标签图片", "划痕检测图"), ("标签图片", "划痕图片"),
    ("垫片图", "标签图", "划痕图"), ("生锈配图", "针孔图片"),
])
@pytest.mark.parametrize("sep", ["和", "、", "以及"])
def test_mixed_picture_targets(parts: tuple[str, ...], sep: str) -> None:
    q = "导轨" + sep.join(parts)
    wanted = {part[:2] for part in parts}
    assert {t.obj for t in picture_targets(q, C, ())} == wanted
    h = call(q, SNAP, DATA, CAT, top_k=1)
    names = {"垫片": "asset_pad", "标签": "asset_label", "划痕": "asset_scratch"}
    assert ids(h) == {names[o] for o in wanted if o in names}
    missing = wanted - names.keys()
    assert h.status == ("partial" if missing else "ok")
    assert all(o in "".join(h.warnings) for o in missing)


@pytest.mark.parametrize("state", ["remote_only", "unreadable", "missing", "private", "unverified"])
def test_short_target_coverage(state: str) -> None:
    if state == "private":
        snap = replace(LABEL, links=(replace(LABEL.links[0], scope="private"),))
    elif state == "unverified":
        snap = replace(LABEL, proofs=())
    else:
        snap = replace(LABEL, assets=(replace(LABEL.assets[0], availability=state),))
    h = call("导轨标签图片和划痕图", join(PAD, snap, SCRATCH), DATA, CAT)
    assert h.status == "partial" and "标签" in "".join(h.warnings)
    assert "asset_scratch" in ids(h) and "asset_pad" not in ids(h)
    if state in {"private", "unverified"}:
        assert "asset_label" not in h.model_dump_json()
    else:
        assert any(r.availability == state for image in h.images for r in image.resources)


@pytest.mark.parametrize("q", ["导轨标签图片", "导轨标签配图和划痕图"])
@pytest.mark.parametrize("phase", [0, 1, 2])
@pytest.mark.parametrize("change", [{"scope": "private"}, {"batch": "old"}, {"active": False}])
def test_short_target_owners(q: str, phase: int, change: dict[str, object]) -> None:
    calls = []
    limited = replace(DATA, originals=tuple(replace(o, **change) if o.fragment_id == "label" else o
                                            for o in DATA.originals))

    class Changing:
        def read(self, context: QueryContext) -> tuple[Entry, ...]:
            return DATA.read(context)

        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            return (limited if len(calls) == phase else DATA).original(context, entry)

    class Spy:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            calls.append(owners)
            return SNAP

    h = call(q, data=Changing(), cases=CAT, port=Spy())
    kept = {owner(SCRATCH)} if "划痕" in q else set()
    first = kept | {owner(LABEL)}
    assert calls == [g for g in [first]*phase + [kept]*(2-phase) if g]
    assert ids(h) == ({"asset_scratch"} if kept else set())
    assert h.status == "partial" and TEXT[1].text in h.answer
    assert "标签" in "".join(h.warnings) and "asset_label" not in h.model_dump_json()
