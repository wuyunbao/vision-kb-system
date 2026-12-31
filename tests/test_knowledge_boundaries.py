"""顺序回调的授权变化、精确业务目标和来源身份。语义召回为人工指定。"""

from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory, sample
from rag_service.candidates import Candidate, SourceKey
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from test_knowledge_candidates import PRIVATE, QUESTION, Reader, Vector, channel, lookup, response
from test_source_mapping import INDEX, TEXT, corpus


class Silent:
    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        return ()


@pytest.mark.parametrize("stage", ["text", "vector", "none", "all", "grant"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("scope", ["demo", "second"])
def test_channel_boundaries(stage: str, reverse: bool, scope: str) -> None:
    a = fragment(FAQ, "a", "甲", "接口维护", "人工时限内容甲，接口维护。")
    b = replace(a, fragment_id="b", anchor="乙", text="始终可见内容乙，接口维护。")
    data = memory((FAQ,), (b, a) if reverse else (a, b))
    ctx = replace(CTX, scopes=frozenset({"demo", scope}))
    denied = {"a"} if stage == "grant" else set()

    class Dynamic(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if entry.fragment.fragment_id in denied:
                return None
            return super().original(context, entry)

    class Text:
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
            if stage == "grant":
                denied.clear()
            if stage in ("text", "all"):
                denied.update("ab" if stage == "all" else "a")
            return allowed

    class Spy(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            if stage == "vector":
                denied.add("a")
            return super().candidates(question, allowed)

    reader = Reader(response(a.text))
    spy = Spy()
    graph = replace(channel(data, {}), reader=reader)
    originals = tuple(replace(o, scope=scope) if o.fragment_id == "a" else o for o in data.originals)
    dynamic = Dynamic(data.documents, data.fragments, originals)
    hit = lookup_knowledge(RetrievalRequest(question="接口维护"), BRANDS, dynamic, ctx,
                           recall=Text(), vector=spy, graph=graph)
    expected = [a.text, b.text] if stage in ("none", "vector") else [b.text]
    assert [e.fragment.text for call in spy.calls for e in call] == ([] if stage == "all" else expected)
    assert reader.calls == ([INDEX] if stage == "none" else [])
    if stage == "none":
        assert hit.status == "ok" and {e.quote for e in hit.evidence} == {a.text, b.text}
        return
    assert a.text not in hit.model_dump_json()
    if stage == "all":
        assert not hit.fragments and not hit.evidence and b.text not in hit.model_dump_json()
        return
    assert hit.status == "partial" and b.text in hit.answer
    assert [(e.quote, e.anchor) for e in hit.evidence] == [(b.text, b.anchor)]


def test_scope_change_only_in_read() -> None:
    data = corpus()
    moved = False

    class Changing(MemoryKnowledgeCatalog):
        def read(self, context: QueryContext) -> tuple[Entry, ...]:
            if not moved:
                return data.read(context)
            originals = tuple(replace(o, scope="private") if o.fragment_id == "a" else o
                              for o in data.originals)
            return replace(data, originals=originals).read(context)

        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            return data.original(context, entry)

    class Text:
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
            nonlocal moved
            moved = True
            return allowed

    spy = Vector()
    reader = Reader(response(TEXT))
    dynamic = Changing(data.documents, data.fragments, data.originals)
    h = lookup(dynamic, "接口维护", recall=Text(), vector=spy, graph=replace(channel(data, {}), reader=reader))
    assert [e.fragment.fragment_id for e in spy.calls[0]] == ["b", "c", "d"]
    assert not reader.calls and h.status == "partial" and "ev_a" not in h.model_dump_json()


# 合成公式片段，保留编号、单位与交叉引用边界。
F03 = fragment(FAQ, "a", "第63行", "## F03 接口带宽需求",
               "算例中的计算式为 `B = W × H × fps × bit ÷ 8 × 1.15`，示例系数取 1.15。")
F06 = fragment(FAQ, "b", "第101行", "## F06 运动拖影", "算例中的计算式为 `D = V × Texp`")
F16 = fragment(FAQ, "c", "第194行", "## F16 算力与节拍",
               "- 模拟节拍：`t = 区域像素数 × 单像素耗时(ns/px) ÷ 1e6`（ms）")


@pytest.mark.parametrize("limit", [1, 8])
@pytest.mark.parametrize("code", ["F03", "F06", "Ｆ０６", "F16"])
def test_formula_scope(code: str, limit: int) -> None:
    data = memory((FAQ,), (F03, F06))
    req = RetrievalRequest(question=code + " 怎么计算？", top_k=limit)
    target = {"F03": F03, "F06": F06, "Ｆ０６": F06}.get(code)
    for options in ({}, dict(vector=Vector()), dict(graph=channel(data, response(F03.text)))):
        h = lookup_knowledge(req, BRANDS, data, CTX, **options)
        assert [e.quote for e in h.evidence] == ([target.text] if target else [])
        assert h.status == ("ok" if target else "no_match")
    only = lookup_knowledge(req, BRANDS, data, CTX, recall=Silent(), graph=channel(data, response(F03.text)))
    assert only.status == ("ok" if code == "F03" else "no_match")
    if code == "F16":
        h = lookup_knowledge(req, BRANDS, memory((FAQ,), (F03, F06, F16)), CTX)
        assert [e.quote for e in h.evidence] == [F16.text]


@pytest.mark.parametrize("code", ["F06", "Ｆ０６"])
def test_reference_is_not_calculation(code: str) -> None:
    data = sample()
    assert [f.fragment_id for f in lookup(data, code).fragments] == ["Q006"]
    for opts in (dict(vector=Vector()), dict(graph=channel(data, response(data.fragments[1].text)))):
        assert lookup(data, code + " 怎么计算？", **opts).status == "no_match"
    assert "B =" in lookup(data, "F03 怎么计算？").answer


@pytest.mark.parametrize("question,heading,body,unrelated", [
    ("相机掉线怎么排查？", "设备断连", "人工样本，检查供电与网络链路。", "运动模糊"),
    ("图像拖影怎么办？", "运动模糊", "人工样本，缩短曝光或采用频闪。", "设备断连"),
])
def test_fault_labels(question: str, heading: str, body: str, unrelated: str) -> None:
    for section, status in ((heading, "ok"), (unrelated, "no_match")):
        data = memory((FAQ,), (fragment(FAQ, "a", "甲", section, body),))
        assert lookup(data, question).status == "no_match"
        for opts in (dict(vector=Vector()), dict(graph=channel(data, response(body)))):
            h = lookup(data, question, **opts)
            assert h.status == status
            assert [e.quote for e in h.evidence] == ([body] if status == "ok" else [])


@pytest.mark.parametrize("field,value", [
    ("text_hash", "0" * 64), ("revision", "old"), ("anchor", PRIVATE), ("fragment_id", "unknown"),
])
def test_bad_identity(field: str, value: str) -> None:
    class Broken(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            key = SourceKey.of(allowed[0]).model_copy(update={field: value})
            return (Candidate(channel="vector", source=key, rank=1),)

    data = corpus()
    bad = lookup(data, vector=Broken())
    assert bad == lookup(data, graph=channel(data, response("无法核验")))
    assert bad.status == "error" and bad.error_code == "unavailable"
    assert not bad.evidence and PRIVATE not in bad.model_dump_json()
    text = lookup(data, "接口维护", vector=Broken())
    graph = lookup(data, graph=channel(data, response(TEXT)), vector=Broken())
    for h in (text, graph):
        assert h.status == "partial" and TEXT in h.answer and h.warnings
        assert PRIVATE not in h.model_dump_json()


def test_empty_or_off_target() -> None:
    class Empty(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            return ()

    assert lookup(corpus(), QUESTION, vector=Empty()).status == "no_match"
    assert lookup(corpus(), "F06 怎么计算？", vector=Vector()).status == "no_match"


def test_invalid_vector_cannot_take_only_place() -> None:
    class Mixed(Vector):
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
            key = SourceKey.of(allowed[0])
            invalid = key.model_copy(update={"anchor": PRIVATE})
            return (Candidate(channel="vector", source=invalid, rank=1),
                    Candidate(channel="vector", source=key, rank=2))

    h = lookup_knowledge(RetrievalRequest(question=QUESTION, top_k=1), BRANDS, corpus(), CTX, vector=Mixed())
    assert h.status == "partial" and [e.evidence_id for e in h.evidence] == ["ev_a"]
    assert PRIVATE not in h.model_dump_json()
