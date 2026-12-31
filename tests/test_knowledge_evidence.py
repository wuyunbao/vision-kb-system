from dataclasses import replace

import pytest

from knowledge_samples import BRANDS, CTX, FAQ, fragment, memory, sample, search
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge


def copies() -> MemoryKnowledgeCatalog:
    docs = (FAQ, replace(FAQ, revision="second"), replace(FAQ, document_id="other"))
    return memory(docs, tuple(fragment(d, k, "第一节", "接口维护", "人工样本 接口维护")
                              for d, k in zip(docs, "abc", strict=True)))


def test_duplicate_and_versions() -> None:
    data = copies()
    h = search("接口维护", data)
    shuffled = replace(data, documents=data.documents[::-1], fragments=data.fragments[::-1] * 2)
    assert h == search("接口维护", shuffled)
    assert h.answer.count("人工样本") == 1 and "[1][2][3]" in h.answer
    assert len(h.documents) == len(h.fragments) == len(h.evidence) == 3
    for f, e in zip(h.fragments, h.evidence, strict=True):
        assert (f.document_id, f.revision) == (e.document_id, e.revision)
        assert f.evidence_ids == [e.evidence_id]


@pytest.mark.parametrize("change", [
    {"anchor": "错误章节"}, {"text": "篡改接口维护"}, {"page": 8}, {"origin": "ocr"},
    {"document_id": "absent"}, {"revision": "old"},
])
def test_invalid_first(change: dict[str, object]) -> None:
    data = copies()
    bad = replace(data.fragments[0], **change)
    hit = search("接口维护", replace(data, fragments=(bad, *data.fragments[1:])), top_k=1)
    assert [f.fragment_id for f in hit.fragments] == ["b"]
    assert len(hit.documents) == len(hit.evidence) == 1
    if "anchor" in change or "text" in change or "page" in change:
        assert hit.status == "partial"


def test_corrupt_recall_and_duplicate() -> None:
    class Corrupt:
        def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
            first = allowed[0]
            forged = replace(first, fragment=replace(first.fragment, text="伪造接口维护"))
            return forged, allowed[1], allowed[1]

    req = RetrievalRequest(question="接口维护")
    h = lookup_knowledge(req, BRANDS, copies(), CTX, recall=Corrupt())
    assert h.status == "partial" and "伪造" not in h.model_dump_json()
    assert [f.fragment_id for f in h.fragments] == ["b"]


def test_unavailable_and_conflicting_originals() -> None:
    s = sample()
    o = s.originals[2]
    conflict = replace(o, passage=replace(o.passage, text="其他内容"))
    for rows in ((), (o, conflict), (replace(o, active=False),), (replace(o, scope="other"),)):
        h = search("偏暗", replace(s, originals=rows))
        assert h.status == "no_match" and not h.evidence and not h.documents


@pytest.mark.parametrize("field", ["title", "anchor", "text", "question", "blank"])
def test_non_public(field: str) -> None:
    path = "D:/synthetic/private.csv"
    d = replace(FAQ, title=path) if field == "title" else FAQ
    f = fragment(d, "x", "第3行", "接口维护", "人工样本 接口维护")
    if field in {"anchor", "text"}:
        f = replace(f, **{field: path})
    if field == "blank":
        f = replace(f, anchor=" ")
    h = search(path if field == "question" else "接口维护", memory((d,), (f,)))
    assert h.status in {"no_match", "error"} and path not in h.model_dump_json()


def test_source_failure() -> None:
    class Broken(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            raise RuntimeError("D:/private/secret.csv")

    s = sample()
    h = search("偏暗", Broken(s.documents, s.fragments, s.originals))
    assert h.error_code == "unavailable" and "secret" not in h.model_dump_json()


def test_duplicate_id_and_document_conflicts() -> None:
    data = copies()
    bad_id = replace(data.fragments[1], fragment_id="a")
    forged_title = replace(data.documents[0], title="矛盾标题")
    for corrupted in (replace(data, fragments=(*data.fragments, bad_id)),
                      replace(data, documents=(*data.documents, forged_title))):
        assert search("接口维护", corrupted, top_k=1).fragments[0].fragment_id == "b"


def test_page_and_case_scope() -> None:
    doc = replace(FAQ, kind="case")
    f = replace(fragment(doc, "example", "第二章", "定位工位", "人工样本 定位工位"), page=3)
    h = search("定位工位", memory((doc,), (f,)))
    assert h.evidence[0].page == 3 and "仅限本案例" in h.answer


def test_multiple_anchors_one_version() -> None:
    first = fragment(FAQ, "a", "第一章", "接口维护", "人工样本 接口维护")
    other = replace(first, fragment_id="b", anchor="第二章", page=2)
    h = search("接口维护", memory((FAQ,), (other, first, first)), top_k=1)
    assert len(h.fragments) == 1 and h.fragments[0].evidence_ids == ["a", "b"]
    assert [(e.anchor, e.page) for e in h.evidence] == [("第一章", None), ("第二章", 2)]
    assert h.answer.count(first.text) == 1 and "[1][2]" in h.answer
    assert type(h).model_validate_json(h.model_dump_json()) == h


def test_unique_content_before_secondary_versions() -> None:
    s = copies()
    a, b, c = s.fragments
    c = replace(c, text="接口维护 另一项")
    for order in ((a, b, c), (c, b, a)):
        data = memory(s.documents, order)
        hit = search("接口维护", data, top_k=2)
        assert [f.fragment_id for f in hit.fragments] == ["a", "c"]
        assert [e.evidence_id for e in hit.evidence] == ["a", "c"]
        assert "[1]" in hit.answer and "[2]" in hit.answer and "[3]" not in hit.answer
        full = search("接口维护", data, top_k=3)
        assert full.answer.count(a.text) == 1 and len(full.fragments) == 3
        assert full.answer.index("[1][2]") < full.answer.index("[3]")
        for f in full.fragments:
            refs = [e for e in full.evidence if e.evidence_id in f.evidence_ids]
            assert len(refs) == 1 and refs[0].revision == f.revision and refs[0].document_id == f.document_id
