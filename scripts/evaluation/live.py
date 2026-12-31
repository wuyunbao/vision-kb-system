"""小样本回环探针，使用实际 HTTP 传输，输出中不包含正文或服务地址。"""

import ipaddress
import json
import math
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import httpx

from rag_service.brands import load_brands
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.embedding_client import EmbeddingClient, EmbeddingConfig, EmbeddingError
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, verified_entries
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, normalized_cosine
from rag_service.vector_recall import DenseRecall
from scripts.evaluation.cases import CTX, load

BRANDS = load_brands()


class ReadOnlyWire(httpx.BaseTransport):
    """试验运行前固定允许正文，真实 POST 发出前再核对。"""

    def __init__(self, texts: set[str]) -> None:
        self.texts = texts
        self.counts: list[int] = []
        self.blocked = 0
        self.transport = httpx.HTTPTransport(trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not ipaddress.ip_address(request.url.host).is_loopback:
            raise ValueError("仅允许本机回环")
        if request.method == "POST":
            batch = json.loads(request.content)["input"]
            if set(batch) - self.texts:
                self.blocked += 1
                raise ValueError("请求超出授权快照")
            self.counts.append(len(batch))
        return self.transport.handle_request(request)

    def close(self) -> None:
        self.transport.close()


class Silent:
    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        return ()


def timed(action: Callable[[], object], repeats: int = 5) -> dict[str, float]:
    ms = []
    for _ in range(repeats):
        start = perf_counter()
        action()
        ms.append((perf_counter() - start) * 1000)
    return dict(n=len(ms), mean=mean(ms), p50=median(ms), p95=sorted(ms)[math.ceil(.95 * len(ms)) - 1])


def direct(cfg: EmbeddingConfig, data: MemoryKnowledgeCatalog, question: str, mode: str,
           threshold: float, brand: str = "", expected: set[str] | None = None) -> dict:
    legal = verified_entries(data, CTX, data.read(CTX))
    texts = {e.fragment.text for e in legal if expected is None or e.fragment.fragment_id in expected}
    wire = ReadOnlyWire(texts | {question})
    client = EmbeddingClient(cfg, wire)
    req = RetrievalRequest(question=question, brand_filter=[brand] if brand else [],
                           min_score=threshold if mode in "CD" else None, top_k=8 if brand else 3)

    def call() -> RetrievalResult:
        options = {"recall": Silent()} if mode == "C" else {}
        h = lookup_knowledge(req, BRANDS, data, CTX, vector=DenseRecall(client) if mode in "CD" else None,
                             scorer=CosineReranker(client) if mode != "A" else None, **options)
        if h.error_code or wire.blocked or any("不可用" in w for w in h.warnings):
            raise RuntimeError("真实链路核验失败")
        return h

    first = call()
    counts = wire.counts.copy()
    ids = [e.evidence_id for e in first.evidence]
    if expected is not None and (set(ids) != expected or ids[0] != "a"):
        raise RuntimeError("授权来源不一致")
    return dict(ids=ids, scores=[h.score for h in first.fragments], batches=counts, blocked=wire.blocked,
                status=first.status, timing=timed(call, 3) if not brand else None)


def access(cfg: EmbeddingConfig, base: MemoryKnowledgeCatalog) -> dict:
    doc = base.documents[0]
    docs, rows, originals = [], [], []
    for key in "abcdefgh":
        brand = {"a": "hikvision", "b": "basler"}.get(key)
        d = replace(doc, document_id="versioned" if key in "cd" else key, revision=key,
                    applicability="specific" if brand else "general", brand_ids=(brand,) if brand else ())
        text = "接口维护人工样本" + ("共同原文" if key in "cd" else key)
        f = replace(base.fragments[0], document_id=d.document_id, revision=key, fragment_id=key, text=text,
                    section="接口维护", anchor="人工样本" + key)
        o = replace(base.originals[0], document_id=d.document_id, revision="prior" if key == "h" else key,
                    fragment_id=key, scope="private" if key == "e" else doc.scope,
                    active=key != "g", batch="old" if key == "f" else CTX.batch,
                    passage=replace(base.originals[0].passage, anchor=f.anchor, text=text, section=f.section))
        docs.append(d)
        rows.append(f)
        originals.append(o)
    data = MemoryKnowledgeCatalog(tuple(docs), tuple(rows), tuple(originals))
    return direct(cfg, data, "接口维护", "D", 0.0, "hikvision", {"a", "c", "d"})


def protocol(cfg: EmbeddingConfig) -> dict:
    with httpx.Client(base_url=cfg.base_url, trust_env=False, timeout=10) as conn:
        health = conn.get("/health").raise_for_status().json()
        models = conn.get("/v1/models").raise_for_status().json()
        invalid = conn.post("/v1/embeddings", json={"input": None}).status_code
    client = EmbeddingClient(cfg)
    samples = ("GigE 工业相机 MV-CL022-91GM", "镜头 XF-MDT2X110", "光源 JL-AR4390", "运动拖影 F06 D = V×Texp")
    a = client.encode(samples[:1])[0]
    b = client.encode((*samples, samples[0]))
    c = client.encode(samples[:1])[0]
    long = "相机系统 " * int(health["max_token_size"])
    tail = client.encode((long + "甲",))[0], client.encode((long + "乙",))[0]
    timeout = False
    try:
        EmbeddingClient(cfg.model_copy(update={"timeout": 1e-6})).encode(("临时超时测试",))
    except EmbeddingError:
        timeout = True
    return dict(health=health, model=models["data"][0]["id"], dimension=len(a), invalid=invalid,
                timeout=timeout, norms=[math.hypot(*v) for v in (a, *b, c)], duplicates=b[0] == b[-1],
                repeat=a == c, batch_cos=2 * normalized_cosine(a, b[0]) - 1, tail_same=tail[0] == tail[1],
                short=timed(lambda: client.encode(samples[:1])), batch=timed(lambda: client.encode(samples)),
                longer=timed(lambda: client.encode(("镜头成像质量" * 35,))))


def probe(cfg: EmbeddingConfig, root: Path, threshold: float) -> dict:
    if not ipaddress.ip_address(httpx.URL(cfg.base_url).host).is_loopback:
        raise ValueError("仅允许回环")
    data, cases = load(root)
    results = {"protocol": protocol(cfg), "access": access(cfg, data)}
    for count in (4, 12):
        group = replace(data, fragments=data.fragments[:count], originals=data.originals[:count])
        for mode in "ABCD":
            results[f"{count}-{mode}"] = direct(cfg, group, cases[1].question, mode, threshold)
    return results
