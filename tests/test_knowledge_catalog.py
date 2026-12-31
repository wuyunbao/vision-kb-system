"""人工权限与适用性样本，不描述任何厂商实际能力。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory, sample, search
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog
from rag_service.knowledge_retrieval import lookup_knowledge


def synthetic() -> MemoryKnowledgeCatalog:
    docs = tuple(replace(FAQ, document_id=key, applicability=kind, category_ids=("camera",),
                         brand_ids=(key,) if kind == "specific" else ()) for key, kind in (
                             ("hikvision", "specific"), ("basler", "specific"),
                             ("public", "general"), ("unsure", "unknown")))
    texts = tuple(fragment(d, d.document_id, "测试段", "接口维护流程" if d.document_id == "basler" else "接口维护",
                           "人工样本 接口维护 " + d.document_id) for d in docs)
    return memory(docs, texts)


def test_specific_general_unknown() -> None:
    data = synthetic()
    h = search("接口维护流程", data, brand_filter=["海康威视"], category_ids=["camera"])
    assert [f.fragment_id for f in h.fragments] == ["hikvision", "public"]
    assert "通用知识" in h.answer and "海康威视/hikvision" in h.answer
    assert "basler" not in h.model_dump_json()
    assert search("接口维护流程", data, brand_filter=["hikvision"], top_k=1).fragments[0].fragment_id == "hikvision"
    assert search("接口维护流程", data, category_ids=["lens"], brand_filter=["hikvision"]).status == "no_match"
    assert "适用范围未确认" in search("接口维护", data).answer
    assert "通用知识" in search("接口维护", data, brand_filter=["opt"]).answer


@pytest.mark.parametrize("brand", ["unknown", "海康威视/basler"])
def test_invalid_brand(brand: str) -> None:
    assert search("接口维护", synthetic(), brand_filter=["hikvision", brand]).status == "clarify"


@pytest.mark.parametrize("field", ["documents", "fragments"])
@pytest.mark.parametrize("change", [{"scope": "secret"}, {"batch": "history"}, {"active": False}])
def test_before_recall(field: str, change: dict[str, object]) -> None:
    data = synthetic()
    records = getattr(data, field)
    hidden = replace(data, **{field: (records[0], replace(records[1], **change))})
    only = memory(data.documents[:1], data.fragments[:1])

    class Spy:
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
            assert allowed == only.read(CTX)
            return allowed

    req = RetrievalRequest(question="接口维护流程", top_k=1)
    hit = lookup_knowledge(req, BRANDS, hidden, CTX, recall=Spy())
    assert hit.status == "ok" and hit == lookup_knowledge(req, BRANDS, only, CTX)
    assert "basler" not in hit.model_dump_json()


def test_denied_and_absent() -> None:
    data = sample()
    req = RetrievalRequest(question="偏暗")
    assert lookup_knowledge(req, BRANDS, data, None).error_code == "access_denied"
    hidden = replace(CTX, scopes=frozenset({"other"}))
    assert lookup_knowledge(req, BRANDS, data, hidden) == search("偏暗", memory((), ()))


class Capture:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        self.seen.extend(e.fragment.fragment_id for e in allowed)
        return allowed


@pytest.mark.parametrize("brand,category,expected", [
    ("hikvision", "camera", ["a"]), ("basler", "lens", ["b"]),
    ("hikvision", "lens", []), ("basler", "camera", []),
])
def test_mixed_before_recall(brand: str, category: str, expected: list[str]) -> None:
    doc = replace(FAQ, applicability="specific", brand_ids=("hikvision", "basler"),
                  category_ids=("camera", "lens"))
    a = replace(fragment(doc, "a", "第一章", "接口维护", "接口维护甲"),
                brand_ids=("hikvision",), category_ids=("camera",))
    b = replace(a, fragment_id="b", text="接口维护乙", brand_ids=("basler",), category_ids=("lens",))
    missing = replace(a, fragment_id="missing", brand_ids=())
    outside = replace(a, fragment_id="outside", brand_ids=("opt",))
    spy = Capture()
    req = RetrievalRequest(question="接口维护", brand_filter=[brand], category_ids=[category])
    h = lookup_knowledge(req, BRANDS, memory((doc,), (outside, missing, b, a)), CTX, recall=spy)
    assert spy.seen == expected == [f.fragment_id for f in h.fragments]
    if expected:
        assert brand.casefold() in h.answer.casefold() and category in h.answer
        assert ("lens" if category == "camera" else "camera") not in h.answer
    else:
        assert h.status == "no_match"


@pytest.mark.parametrize("field", ["brand_ids", "category_ids"])
def test_scope_fields_require_id_tuples(field: str) -> None:
    for obj in (FAQ, sample().fragments[0]):
        for value in ("camera", ("bad/path",), (None,), ["camera"]):
            with pytest.raises(ValueError):
                replace(obj, **{field: value})


@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"batch": "old"}])
def test_original_filtered_before_recall(change: dict[str, object]) -> None:
    s = synthetic()
    baseline = memory(s.documents[:1], s.fragments[:1])
    data = replace(s, originals=(s.originals[0], replace(s.originals[1], **change)),
                   fragments=s.fragments[:2])
    spy = Capture()
    req = RetrievalRequest(question="接口维护流程")
    hit = lookup_knowledge(req, BRANDS, data, CTX, recall=spy)
    assert spy.seen == ["hikvision"] and hit == lookup_knowledge(req, BRANDS, baseline, CTX)
    assert hit.status == "ok" and "basler" not in hit.model_dump_json()


class BodySpy:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.calls: list[tuple[Entry, ...]] = []

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        self.calls.append(allowed)
        self.texts.extend(e.fragment.text for e in allowed)
        return allowed


@pytest.mark.parametrize("change", [{"scope": "private"}, {"active": False}, {"batch": "history"}])
@pytest.mark.parametrize("step", [1, -1])
@pytest.mark.parametrize("case", ["mismatch", "duplicate", "valid"])
def test_same_key_cannot_authorize_other_text(change: dict[str, object], step: int, case: str) -> None:
    a = fragment(FAQ, "a", "第一节", "接口维护", "人工公开接口维护原文甲")
    b = replace(a, fragment_id="b", text="人工受限接口维护原文乙")
    data = memory((FAQ,), (a, b))
    first, second = data.originals
    public = replace(second, passage=replace(second.passage, text="人工公开接口维护原文丙"))
    req = RetrievalRequest(question="接口维护")
    visible = replace(b, text=public.passage.text)
    fragments = {"mismatch": (a, b), "duplicate": (a, b, visible), "valid": (a, visible)}[case]
    baseline = replace(data, fragments=fragments, originals=(first, public))
    trial = replace(baseline, originals=(*baseline.originals, replace(second, **change))[::step])
    control, spy = BodySpy(), BodySpy()
    expected = lookup_knowledge(req, BRANDS, baseline, CTX, recall=control)
    hit = lookup_knowledge(req, BRANDS, trial, CTX, recall=spy)
    assert spy.calls == control.calls
    assert spy.texts == ([a.text, visible.text] if case == "valid" else [a.text])
    assert hit == expected
    assert b.text not in hit.model_dump_json()
    assert hit.status == ("partial" if case == "mismatch" else "ok")
    assert [f.fragment_id for f in hit.fragments] == (["a", "b"] if case == "valid" else ["a"])
    if case == "valid":
        assert hit == search(req.question, memory((FAQ,), (a, visible)))


def test_visible_conflict_rejected_before_spy() -> None:
    s = sample()
    first = s.originals[0]
    conflict = replace(first, passage=replace(first.passage, text="人工冲突"))
    spy = BodySpy()
    req = RetrievalRequest(question="掉线")
    hit = lookup_knowledge(req, BRANDS, replace(s, originals=(*s.originals, conflict)), CTX, recall=spy)
    assert first.passage.text not in spy.texts and conflict.passage.text not in spy.texts
    assert hit.status == "no_match" and not hit.evidence
