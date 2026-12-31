"""评测来源映射与完整批次复用边界。"""

import json
import socket
from dataclasses import replace

import httpx
import pytest

from knowledge_samples import CTX, FAQ, memory
from rag_service.knowledge_catalog import verified_entries
from scripts.evaluate_knowledge_retrieval import audit
from scripts.evaluation.compare import BatchWire
from test_embedding_client import config
from test_knowledge_candidates import lookup
from test_knowledge_reranking import A, B, Q
from test_source_mapping import corpus


def test_independent_ids_and_shared_text() -> None:
    data = corpus()
    h = lookup(data, Q)
    allowed = verified_entries(data, CTX, data.read(CTX))
    assert len(h.fragments) == 3 and len(h.evidence) == 4
    assert audit(h, allowed) == (0, 0)
    assert audit(h, set())[1] > 0


@pytest.mark.parametrize("field,value", [
    ("excerpt", "篡改"), ("fragment_id", "b"), ("evidence_ids", ["ev_b"]),
    ("claim", "伪造"), ("quote", "修改"), ("page", True), ("anchor", "错误"),
    ("document_id", "missing"), ("revision", "old"), ("evidence_id", "missing"),
])
def test_binding(field: str, value: object) -> None:
    data = memory((FAQ,), (replace(A, evidence_id="ev_a", page=1), replace(B, evidence_id="ev_b")))
    allowed = verified_entries(data, CTX, data.read(CTX))
    h = lookup(data, Q)
    assert audit(h, allowed) == (0, 0)
    rows = h.fragments if field in {"excerpt", "fragment_id", "evidence_ids"} else h.evidence
    rows[0] = rows[0].model_copy(update={field: value})
    assert sum(audit(h, allowed)) > 0


def test_missing_document_or_reference() -> None:
    data = corpus()
    h = lookup(data, Q)
    allowed = verified_entries(data, CTX, data.read(CTX))
    for field in ("documents", "fragments", "evidence"):
        assert sum(audit(h.model_copy(update={field: []}), allowed)) > 0


def test_complete_batch_key() -> None:
    def response(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=json.loads(req.content))

    cfg = config().model_copy(update={"base_url": "http://" + socket.gethostbyname("localhost")})
    wire = BatchWire(cfg, set(), True)
    wire.transport.close()
    wire.transport = httpx.MockTransport(response)
    wire.texts = {"a", "b"}
    for strings in [["a", "b"], ["a", "b"], ["b", "a"], ["a"], ["b"]]:
        req = httpx.Request("POST", cfg.base_url + "/v1/embeddings", json={"input": strings})
        assert wire.handle_request(req).json()["input"] == strings
    assert (wire.sent, wire.reused) == (4, 1)
    with pytest.raises(ValueError):
        wire.handle_request(httpx.Request("POST", cfg.base_url + "/v1/embeddings", json={"input": ["hidden"]}))
    assert wire.denied == 1
