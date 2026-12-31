"""顺序 HTTP 回调改变原文权限，逐批核对实际发送的文本。"""

import json
from dataclasses import replace

import httpx
import pytest
from pydantic import ValidationError

from knowledge_samples import BRANDS, CTX, FAQ, memory
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest
from rag_service.embedding_client import EmbeddingClient, EmbeddingConfig
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, Passage
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker
from rag_service.vector_recall import DenseRecall
from test_embedding_client import Stub, config
from test_knowledge_reranking import A, B, Q

C = replace(B, fragment_id="c", anchor="丙", text="接口维护说明丙")
D = replace(B, fragment_id="d", anchor="丁", text="接口维护说明丁")


class Spy:
    def __init__(self, changes: dict[str, set[str]]) -> None:
        self.changes = changes
        self.posts: list[list[str]] = []
        self.denied: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            self.denied.update(self.changes.get(request.url.path, ()))
            return Stub()(request)
        texts = json.loads(request.content)["input"]
        self.posts.append(texts)
        self.denied.update(self.changes.get(str(len(self.posts)), ()))
        rows = [dict(index=i, object="embedding", embedding=[0, 1] if t == D.text else [1, 0])
                for i, t in enumerate(texts)]
        return httpx.Response(200, json=dict(object="list", model="test-model", data=rows[::-1]))


@pytest.mark.parametrize("mode", ["score", "dense", "both"])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("stage", ["/health", "/v1/models", "1", "none", "all", "shared", "multi", "last"])
def test_post_authorization(mode: str, reverse: bool, stage: str) -> None:
    changes = {"all": {"/v1/models": {"a", "b"}}, "shared": {"1": {"b"}},
               "multi": {"1": {"b"}, "2": {"c"}}, "last": {"1": {"a", "b"}}}
    spy = Spy(changes.get(stage, {stage: {"b"}}))
    rows = (A, B)
    expected = [[Q, A.text]]
    ids = {"a"}
    if stage in ("none", "shared"):
        expected.append([B.text])
        ids.add("b" if stage == "none" else "c")
    if stage == "shared":
        rows = (A, B, replace(C, text=B.text))
    if stage == "multi":
        rows = (A, B, C, D)
        expected.extend([[C.text], [D.text]])
        ids.add("d")
    if stage in ("all", "last"):
        ids.clear()
        if stage == "all":
            expected.clear()

    class Dynamic(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if entry.fragment.fragment_id in spy.denied:
                return None
            return super().original(context, entry)

    data = memory((FAQ,), rows[::-1] if reverse else rows)
    dynamic = Dynamic(data.documents, data.fragments, data.originals)
    client = EmbeddingClient(config(), httpx.MockTransport(spy))
    req = RetrievalRequest(question=Q, min_score=None if mode == "dense" else 0.5)
    hit = lookup_knowledge(req, BRANDS, dynamic, CTX, vector=None if mode == "score" else DenseRecall(client),
                           scorer=None if mode == "dense" else CosineReranker(client))
    assert spy.posts == expected
    assert {e.evidence_id for e in hit.evidence} == ids
    assert {f.fragment_id for f in hit.fragments} == ids
    assert hit.status == ("no_match" if not ids else "ok" if stage == "none" else "partial")
    if not ids:
        assert not hit.documents and A.text not in hit.answer and B.text not in hit.answer
    if mode != "dense":
        assert all(f.score == (0.5 if f.fragment_id == "d" else 1) for f in hit.fragments)


@pytest.mark.parametrize("url", ["https://unsupported.example/v1", "http://person:secret@unsupported.example",
                                 "http://embedding/private", "http://embedding?token=secret", "http://[broken"])
def test_redacted_config(url: str) -> None:
    with pytest.raises(ValidationError) as exc:
        EmbeddingConfig(**{**config().model_dump(), "base_url": url})
    assert all(t not in str(exc.value) for t in ("unsupported", "secret", "person", "private", "broken", url))


def test_transient_revocation_and_new_grant() -> None:
    class Flip(Spy):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            result = super().__call__(request)
            if request.url.path == "/v1/models":
                self.denied.clear()
            return result

    spy = Flip({"/health": {"b"}})
    spy.denied.add("c")

    class Dynamic(MemoryKnowledgeCatalog):
        def original(self, context: QueryContext, entry: Entry) -> Passage | None:
            if entry.fragment.fragment_id in spy.denied:
                return None
            return super().original(context, entry)

    data = memory((FAQ,), (A, B, C))
    dynamic = Dynamic(data.documents, data.fragments, data.originals)
    client = EmbeddingClient(config(), httpx.MockTransport(spy))
    hit = lookup_knowledge(RetrievalRequest(question=Q, min_score=0.5), BRANDS, dynamic, CTX,
                           vector=DenseRecall(client), scorer=CosineReranker(client))
    assert spy.posts == [[Q, A.text]]
    assert hit.status == "partial" and [e.evidence_id for e in hit.evidence] == ["a"]
