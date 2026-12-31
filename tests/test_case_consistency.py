"""受控内存案例。图片身份、图位及状态仅用于测试。"""

from dataclasses import replace

import pytest

from knowledge_samples import fragment, memory
from rag_service.case_catalog import Case, CaseSnapshot, MemoryCases, Owner
from rag_service.catalog import QueryContext
from rag_service.knowledge_catalog import Entry, Passage
from test_case_retrieval import A, B, DOC, OTHER, ROWS, call, ids, join, picture

D = replace(DOC, title="导轨外观检测")
C = replace(A, title=D.title, industry="汽车制造", task_tags=(), scenarios=())
CAT = MemoryCases((C,))
TEXT = (
    fragment(D, "detail", "段1", "需求", "外观缺陷检测包括针孔、生锈和划伤。"),
    fragment(D, "code", "段2", "需求", "可识别标签，支持标签OCR。"),
    fragment(D, "pad", "段3", "1、垫片点检：", "1、垫片点检："),
    fragment(D, "label", "段4", "2、标签识别：", "2、标签识别："),
    fragment(D, "scratch", "段5", "3、划痕检测：", "3、划痕检测："),
)
DATA = memory((D,), TEXT)
PAD, LABEL, SCRATCH = (picture(f, "asset_"+f.fragment_id) for f in TEXT[2:])
SNAP = join(PAD, LABEL, SCRATCH)
BOTH = "汽车制造导轨外观检测的标签OCR和划伤缺陷，配图"
SINGLE = "导轨标签识别图"


@pytest.mark.parametrize("question", ["电芯顶盖焊接检测的架设图", "汽车制造电芯上料架设图", "顶盖焊接检测"])
def test_protect_part(question: str) -> None:
    doc = replace(D, title="焊接工艺")
    f = fragment(doc, "a1", "段1", "方案", "电机上料和极耳焊接质量检测。")
    h = call(question, SNAP, memory((doc,), (f,)), MemoryCases((replace(C, title=doc.title),)))
    assert h.status == "no_match" and not h.images


@pytest.mark.parametrize("obj", ["漏液", "裂缝", "变色", "卷边"])
@pytest.mark.parametrize("prefix", ["托盘上料的", "托盘上料中的极性识别和", "托盘上料缺料和"])
def test_specific_evidence(obj: str, prefix: str) -> None:
    h = call(prefix + obj + "检测")
    if prefix.endswith("的"):
        assert h.status == "no_match" and not h.evidence
    else:
        assert h.status == "partial"
        assert ("极性" if "极性" in prefix else "缺料") in h.answer
        assert obj+"检测" in "".join(h.warnings) and "仅作引用" in "".join(h.warnings)


@pytest.mark.parametrize("obj", ["漏液", "裂缝", "变色", "卷边"])
def test_positive_control(obj: str) -> None:
    row = fragment(DOC, "extra", "额外", "需求", f"支持{obj}检测。")
    h = call("托盘上料的" + obj + "检测", data=memory((DOC,), ROWS[:4]+(row,)))
    assert h.status == "ok" and row.text in h.answer


@pytest.mark.parametrize("k", [1, 3, 8])
@pytest.mark.parametrize("q,expected,missing", [
    ("导轨外观检测配图", {"pad", "label", "scratch"}, ""),
    ("导轨外观检测的针孔检测图", set(), "针孔"),
    ("导轨外观检测的生锈检测图", set(), "生锈"),
    ("导轨针孔图", set(), "针孔"),
    ("导轨标签识别图和针孔检测图", {"label"}, "针孔"),
    (SINGLE, {"label"}, ""), ("导轨划痕检测图", {"scratch"}, ""),
    ("导轨垫片点检图", {"pad"}, ""), (BOTH, {"label", "scratch"}, ""),
    ("导轨外观检测的检测示意图", set(), "检测示意图"),
])
def test_scope(k: int, q: str, expected: set[str], missing: str) -> None:
    h = call(q, SNAP, DATA, CAT, top_k=k)
    assert ids(h) == {"asset_"+i for i in expected}
    assert h.status == ("partial" if missing else "ok")
    if missing:
        assert missing in "".join(h.warnings)
    if "针孔" in q or "生锈" in q:
        assert TEXT[0].text in h.answer


@pytest.mark.parametrize("lost", ["label", "scratch"])
@pytest.mark.parametrize("layer", ["assets", "links", "proofs"])
@pytest.mark.parametrize("change", [None, {"scope": "private"}, {"batch": "old"},
                                    {"active": False}, {"revision": "old"}])
def test_missing_target(lost: str, layer: str, change: dict[str, object] | None) -> None:
    rows = tuple(r if r.asset_id != "asset_"+lost else replace(r, **change)
                 for r in getattr(SNAP, layer) if change or r.asset_id != "asset_"+lost)
    h = call(BOTH, replace(SNAP, **{layer: rows}), DATA, CAT)
    assert ids(h) == {"asset_label", "asset_scratch"} - {"asset_"+lost}
    assert h.status == "partial" and "asset_"+lost not in h.model_dump_json()
    assert ("划伤" if lost == "scratch" else "标签") in "".join(h.warnings)


@pytest.mark.parametrize("condition", ["conflict", "pending", "remote_only", "missing", "unreadable"])
def test_unavailable(condition: str) -> None:
    if condition in {"conflict", "pending"}:
        other = replace(SCRATCH, links=(replace(SCRATCH.links[0], verification=condition),))
    else:
        other = replace(SCRATCH, assets=(replace(SCRATCH.assets[0], availability=condition),))
    h = call(BOTH, join(PAD, LABEL, other), DATA, CAT)
    assert h.status == "partial" and "划伤" in "".join(h.warnings)
    assert "asset_label" in ids(h) and "asset_pad" not in ids(h)


def test_remote_missing() -> None:
    remote = replace(LABEL, assets=(replace(LABEL.assets[0], availability="remote_only"),))
    h = call(BOTH, join(PAD, remote), DATA, CAT)
    assert ids(h) == {"asset_label"} and h.status == "partial"
    assert "内网" in "".join(h.warnings) and "划伤" in "".join(h.warnings)
    both = call(BOTH, PAD, DATA, CAT)
    assert both.status == "partial" and not both.images
    assert all(t in "".join(both.warnings) for t in ("标签", "划伤"))


def owner(snap: CaseSnapshot) -> Owner:
    return Owner(C.case_id, snap.links[0].source)


@pytest.mark.parametrize("question", [BOTH, SINGLE])
@pytest.mark.parametrize("phase", [0, 1, 2])
@pytest.mark.parametrize("mode", ["private", "inactive", "batch", "version", "all"])
def test_monotone_owners(question: str, phase: int, mode: str) -> None:
    calls = []
    mutations = {"private": {"scope": "private"}, "inactive": {"active": False},
                 "batch": {"batch": "old"}, "version": {"revision": "older"}, "all": {"active": False}}
    limited = replace(DATA, originals=tuple(replace(o, **mutations[mode])
                      if mode == "all" or o.fragment_id == "label" else o for o in DATA.originals))

    class Changing:
        def read(self, context: QueryContext) -> tuple[Entry, ...]:
            return DATA.read(context)

        def original(self, context: QueryContext, e: Entry) -> Passage | None:
            # 只撤权一个快照，以便验证恢复也不会重新进入本次请求。
            return (limited if len(calls) == phase else DATA).original(context, e)

    class Spy:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            calls.append(owners)
            return SNAP

    h = call(question, data=Changing(), cases=CAT, port=Spy())
    initial = {owner(LABEL)} | ({owner(SCRATCH)} if question == BOTH else set())
    kept = initial - {owner(LABEL)} if mode != "all" else set()
    assert calls == [group for group in [initial]*phase + [kept]*(2-phase) if group]
    assert ids(h) == ({"asset_scratch"} if kept else set())
    if mode == "all":
        assert h.status == "no_match"
    else:
        assert h.status == "partial" and "标签" in "".join(h.warnings)
        assert TEXT[1].text in h.answer


def test_partial_case_withdrawal() -> None:
    other = replace(OTHER, title=D.title)
    case = replace(B, title=D.title, industry=C.industry)
    rows = tuple(replace(f, document_id=other.document_id, fragment_id="second"+f.fragment_id) for f in TEXT)
    data = memory((D, other), TEXT+rows)
    second = picture(rows[3], "other")
    calls = []

    class Cases:
        def read(self, context: QueryContext) -> tuple[Case, ...]:
            return (case,) if len(calls) == 1 else (C, case)

    class Spy:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            calls.append(owners)
            return join(SNAP, second)

    h = call(SINGLE, data=data, cases=Cases(), port=Spy())
    remaining = Owner(case.case_id, second.links[0].source)
    assert calls == [{owner(LABEL), remaining}, {remaining}]
    assert ids(h) == {"other"} and [c.case_id for c in h.cases] == [case.case_id]
