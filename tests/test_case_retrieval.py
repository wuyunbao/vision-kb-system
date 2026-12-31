"""人工案例、标签和内存图片引用。无网络、模型及文件资料依赖。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, MANUAL, fragment, memory
from rag_service.candidates import SourceKey
from rag_service.case_catalog import (
    Case, CaseAsset, CaseCatalog, CaseLink, CasePictures, CaseProof, CaseSnapshot,
    MemoryCases, MemoryPictures, Owner,
)
from rag_service.case_retrieval import lookup_cases
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.knowledge_catalog import Entry, KnowledgeCatalog, KnowledgeFragment

DOC = replace(FAQ, document_id="a", kind="case", title="托盘上料")
OTHER = replace(DOC, document_id="b", title="托盘测量")
A = Case(scope="demo", batch="batch", case_id="feed", document_id="a", revision=DOC.revision,
         title=DOC.title, industry="锂电", scenarios=("机械臂搬运",), task_tags=("定位", "检测"))
B = replace(A, case_id="measure", document_id="b", title=OTHER.title, industry="汽车制造",
            scenarios=(), task_tags=("测量",))
CASES = MemoryCases((A, B))
ROWS = (
    fragment(DOC, "a1", "段1", "方案优势", "定位并识别极性朝向。"),
    fragment(DOC, "a2", "段2", "方案描述", "检查缺料并检测倾倒，输出抓取坐标。"),
    fragment(DOC, "a3", "段3", "架设示意图", "架设示意图"),
    fragment(DOC, "a4", "段4", "说明", "文中提到相机 AB-123。"),
    fragment(OTHER, "b1", "段1", "方案描述", "托盘宽度测量。"),
    fragment(OTHER, "b2", "段3", "架设示意图", "架设示意图"),
    fragment(FAQ, "faq", "段1", "架设示意图", "托盘上料定位检测。"),
    fragment(MANUAL, "manual", "段1", "架设示意图", "托盘上料定位检测。"),
)
DOCS = (DOC, OTHER, FAQ, MANUAL)
DATA = memory(DOCS, ROWS)
QUESTION = "托盘上料如何定位、检测并配图"


def picture(row: KnowledgeFragment, asset: str) -> CaseSnapshot:
    case, doc = (A, DOC) if row.document_id == "a" else (B, OTHER)
    a = CaseAsset(scope="demo", batch="batch", asset_id=asset, revision="img1",
                  availability="ready", quality="normal")
    source = SourceKey.of(Entry(doc, row))
    p = CaseProof(scope="demo", batch="batch", case_id=case.case_id, source=source,
                  asset_id=asset, revision=a.revision, evidence_id="ev"+asset, anchor="图位"+asset)
    l = CaseLink(scope="demo", batch="batch", case_id=case.case_id, source=source, asset_id=asset,
                 revision=a.revision, evidence_id=p.evidence_id, anchor=p.anchor, link_id="l"+asset,
                 verification="verified")
    return CaseSnapshot((a,), (l,), (p,))


def join(*items: CaseSnapshot) -> CaseSnapshot:
    return CaseSnapshot(tuple(a for s in items for a in s.assets), tuple(l for s in items for l in s.links),
                        tuple(p for s in items for p in s.proofs))


ONE = picture(ROWS[2], "one")
TWO = picture(ROWS[2], "two")
THREE = picture(ROWS[1], "three")
FOUR = picture(ROWS[5], "four")
ALL = join(ONE, TWO, THREE, FOUR)


def call(q: str = QUESTION, snap: CaseSnapshot = ALL, data: KnowledgeCatalog = DATA,
         cases: CaseCatalog = CASES, port: CasePictures | None = None, **kw: object) -> RetrievalResult:
    h = lookup_cases(RetrievalRequest(question=q, intent="case", **kw), BRANDS, data, CTX,
                     cases, port or MemoryPictures(snap))
    assert RetrievalResult.model_validate_json(h.model_dump_json()) == h
    assert not h.products and all(c.role == "illustration" and not c.solution_revision for c in h.cases)
    for image in h.images:
        for l in image.associations:
            assert l.target_kind == l.extent == "case"
            case = next(c for c in h.cases if c.case_id == l.target_id)
            assert l.evidence_ids[0] in case.evidence_ids
            refs = [e for e in h.evidence if e.evidence_id in l.evidence_ids]
            assert len(refs) == 2 and len({(e.document_id, e.revision) for e in refs}) == 1
    return h


def ids(h: RetrievalResult) -> set[str]:
    return {r.asset_id for i in h.images for r in i.resources}


@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("q,expected", [
    (QUESTION, {"one", "two", "three"}), ("托盘上料架设图", {"one", "two"}),
    ("托盘上料方案描述图片", {"three"}), ("托盘测量架设示意图", {"four"}),
    ("机械臂搬运案例", {"one", "two", "three"}), ("汽车制造案例", {"four"}),
    ("极性识别及缺料检测", {"one", "two", "three"}),
])
def test_scoped(q: str, expected: set[str], limit: int) -> None:
    h = call(q, top_k=limit)
    assert h.status == "ok" and ids(h) == expected and len(h.cases) == 1
    assert {f.document_id for f in h.fragments} == ({"b"} if "four" in expected else {"a"})
    if q == QUESTION:
        assert {f.fragment_id for f in h.fragments} == {"a1", "a2"}
        assert all(r.text in h.answer for r in ROWS[:2])
    assert call(q, join(FOUR, THREE, TWO, ONE), memory(DOCS[::-1], ROWS[::-1]),
                MemoryCases((B, A)), top_k=limit) == h


@pytest.mark.parametrize("q", ["天气预报", "锂电托盘测量", "航空发动机叶片裂纹检测", "托盘上料 XY-999",
                                "托盘上料激光雕刻", "架设示意图"])
def test_no_match(q: str) -> None:
    assert call(q).status == "no_match"


def test_mention() -> None:
    h = call("托盘上料图中可见 AB-123 吗")
    assert "AB-123" in h.answer and h.status == "partial" and "不能确认" in "".join(h.warnings)


@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"batch": "old"}])
@pytest.mark.parametrize("layer", ["case", "document", "fragment", "original"])
def test_access(change: dict[str, object], layer: str) -> None:
    data, cases = DATA, CASES
    if layer == "case":
        cases = MemoryCases((replace(A, **change), B))
    else:
        name = layer + "s"
        data = replace(DATA, **{name: tuple(replace(v, **change) if v.document_id == "a" else v
                                            for v in getattr(DATA, name))})
    assert call(data=data, cases=cases).status == "no_match"


def test_version_and_title_only() -> None:
    assert call(cases=MemoryCases((A, replace(A, revision="other")))).status == "no_match"
    assert call(data=memory((DOC,), (fragment(DOC, "title", "段1", "标题", DOC.title),))).status == "no_match"
    assert call(cases=MemoryCases((replace(A, document_id="faq"),))).status == "no_match"


def test_unverified_body() -> None:
    bad = replace(DATA.originals[0], passage=replace(DATA.originals[0].passage, text="篡改"))
    h = call(data=replace(DATA, originals=(bad,) + DATA.originals[1:]))
    assert h.status == "partial" and "极性" not in h.answer and "定位" in "".join(h.warnings)


def test_filter_before_image_read() -> None:
    seen = []

    class Spy:
        def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
            seen.append(owners)
            return ALL

    call("托盘上料架设图", port=Spy())
    assert len(seen) == 2 and all(group == {Owner(A.case_id, ONE.links[0].source)} for group in seen)


def test_request_guards() -> None:
    assert call("https://invalid.example/file").error_code == "invalid_request"
    assert call(min_score=0.2).error_code == "unavailable"
    assert call(brand_filter=["unknown-xyz"]).status == "clarify"
    assert call(category_ids=["other"]).status == "no_match"
    req = RetrievalRequest(intent="case", question=QUESTION)
    assert lookup_cases(req, BRANDS, DATA, None, CASES).error_code == "access_denied"
    assert lookup_cases(req, BRANDS, DATA, CTX, CASES).status == "partial"


def test_specific_brand_and_category() -> None:
    brand, other = BRANDS.config.brands[:2]
    doc = replace(DOC, applicability="specific", brand_ids=(brand.brand_id,), category_ids=("test",))
    data = memory((doc,), ROWS[:4])
    asset = replace(ONE.assets[0], brand_ids=doc.brand_ids, category_ids=doc.category_ids)
    snap = replace(ONE, assets=(asset,))
    assert ids(call(data=data, snap=snap, brand_filter=[brand.canonical], category_ids=["test"])) == {"one"}
    assert call(data=data, snap=snap, brand_filter=[other.canonical]).status == "no_match"
    assert not call(data=data, snap=ONE).images


def test_mixed_sections() -> None:
    labels = ("1、标签识别：", "2、划痕检测：", "3、垫片点检：")
    rows = tuple(fragment(DOC, "s"+str(i), "段"+str(i), label, label)
                 for i, label in enumerate(labels, 5))
    data = memory((DOC,), ROWS[:2] + rows)
    snap = join(*(picture(f, f.fragment_id) for f in rows))
    assert ids(call("托盘上料标签识别和划伤检测配图", snap, data)) == {"s5", "s6"}
    assert not call("托盘上料架设示意图", snap, data).images


@pytest.mark.parametrize("question", ["托盘上料焊接检测", "托盘打标案例", "汽车制造托盘上料检测"])
def test_unmatched_process(question: str) -> None:
    assert call(question).status == "no_match"


def test_order_and_limit() -> None:
    h = call("托盘案例")
    assert len(h.cases) == 2
    assert h == call("托盘案例", data=memory(DOCS[::-1], ROWS[::-1]), cases=MemoryCases((B, A)))
    assert call("托盘案例", top_k=1).cases == h.cases[:1]
