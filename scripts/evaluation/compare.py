"""逐请求业务评测。可选在单一静态授权快照内复用完全相同的 HTTP 编码批次。"""

import argparse
import ipaddress
import json
import socket
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import httpx

from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.embedding_client import EmbeddingClient, EmbeddingConfig
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, verified_entries
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker
from rag_service.retrieval_policy import RetrievalPolicy
from rag_service.vector_recall import DenseRecall
from scripts.evaluate_knowledge_retrieval import BRANDS, Result, audit, metrics
from scripts.evaluation.cases import CTX, load
from scripts.evaluation.live import Silent
from scripts.evaluation.validation import Trial, trials


class BatchWire(httpx.BaseTransport):
    """每实例只服务一个目录、权限、部署和窗口。键保留整个请求体及其顺序。"""

    def __init__(self, config: EmbeddingConfig, allowed: set[Entry], reuse: bool) -> None:
        self.config = config
        self.texts = {e.fragment.text for e in allowed}
        self.reuse = reuse
        self.question = ""
        self.cache: dict[bytes, bytes] = {}
        self.transport = httpx.HTTPTransport(trust_env=False)
        self.sent = self.reused = self.denied = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if not ipaddress.ip_address(url.host).is_loopback or str(url.copy_with(path="/")).rstrip("/") != self.config.base_url:
            raise ValueError("禁止外发")
        if request.method != "POST":
            response = self.transport.handle_request(request)
            if url.path == "/health" and json.loads(response.read())["max_token_size"] != 512:
                raise ValueError("模型窗口不同")
            return response
        key = request.content
        if url.path != "/v1/embeddings" or set(json.loads(key)["input"]) - self.texts - {self.question}:
            self.denied += 1
            raise ValueError("越权编码")
        if self.reuse and key in self.cache:
            self.reused += 1
            return httpx.Response(200, content=self.cache[key])
        self.sent += 1
        response = self.transport.handle_request(request)
        if self.reuse and response.status_code == 200:
            self.cache[key] = response.read()
        return response

    def close(self) -> None:
        # EmbeddingClient 会在每次 encode 后关闭包装器，底层连接由评测快照统一释放。
        pass


@dataclass(frozen=True)
class Observation:
    result: Result
    mode: str
    supplement: tuple[str, ...]
    insufficient: tuple[str, ...]
    ms: float
    sent: int
    reused: int
    unauthorized: int


def permitted(data: MemoryKnowledgeCatalog, brands: tuple[str, ...]) -> set[Entry]:
    return {e for e in verified_entries(data, CTX, data.read(CTX))
            if not brands or not e.document.brand_ids or set(e.document.brand_ids).intersection(brands)}


def invoke(trial: Trial, mode: str, wire: BatchWire, floor: float) -> RetrievalResult:
    wire.question = trial.case.question
    client = EmbeddingClient(wire.config, wire)
    req = RetrievalRequest(question=trial.case.question, top_k=3, min_score=floor if mode in "CD" else None,
                           brand_filter=list(trial.brands))
    options = {"recall": Silent()} if mode == "C" else {}
    hit = lookup_knowledge(req, BRANDS, trial.catalog, CTX, vector=DenseRecall(client) if mode in "CDE" else None,
                           scorer=CosineReranker(client) if mode != "A" else None,
                           policy=RetrievalPolicy(floor) if mode == "E" else None, **options)
    if hit.error_code or wire.denied or any("不可用" in s for s in hit.warnings):
        raise RuntimeError("模型或授权异常，停止统计")
    return hit


def observe(trial: Trial, mode: str, wire: BatchWire, floor: float, legal: set[Entry]) -> Observation:
    sent, cached = wire.sent, wire.reused
    start = perf_counter()
    hit = invoke(trial, mode, wire, floor)
    elapsed = (perf_counter() - start) * 1000
    bad, denied = audit(hit, legal)
    ids = tuple(f.fragment_id for f in hit.fragments)
    r = Result(trial.case, ids, tuple(f.score for f in hit.fragments if f.score is not None),
               invalid=bad, violations=denied, status=hit.status)
    return Observation(r, mode, trial.supplement, trial.insufficient, elapsed,
                       wire.sent - sent, wire.reused - cached, wire.denied)


def compare(group: list[Trial], cfg: EmbeddingConfig, reuse: bool, floor: float) -> list[Observation]:
    output = []
    legal = permitted(group[0].catalog, group[0].brands)
    wire = BatchWire(cfg, legal, reuse)
    try:
        for trial in group:
            if trial.catalog is not group[0].catalog or trial.brands != group[0].brands:
                raise ValueError("授权范围改变，禁止复用")
            for mode in "ABCDE":
                output.append(observe(trial, mode, wire, floor, legal))
    finally:
        wire.transport.close()
    return output


def summarize(observations: list[Observation]) -> dict:
    rows = [o.result for o in observations]
    times = sorted(o.ms for o in observations)
    values = metrics(rows)
    values["false_reject"] = sum(not r.case.reject and r.status == "no_match" for r in rows)
    return dict(**values, no_match=sum(r.status == "no_match" for r in rows),
                clarify=sum(r.status == "clarify" for r in rows),
                wrong=sum(bool(r.ids) and not r.case.reject and not r.rank for r in rows),
                wrong_first=sum(bool(r.ids) and not r.case.reject and r.rank != 1 for r in rows),
                supplemental=sum(bool(set(o.result.ids) & set(o.supplement)) for o in observations),
                insufficient=sum(bool(set(o.result.ids) & set(o.insufficient)) for o in observations),
                unauthorized=sum(o.unauthorized for o in observations), sent=sum(o.sent for o in observations),
                reused=sum(o.reused for o in observations), mean=mean(times), p50=median(times),
                p95=times[(95*len(times)-1)//100])


def report(observations: list[Observation]) -> dict:
    result = {}
    for mode in "ABCDE":
        obs = [o for o in observations if o.mode == mode]
        groups = sorted({o.result.case.group for o in obs})
        result[mode] = dict(total=summarize(obs),
                            groups={g: summarize([o for o in obs if o.result.case.group == g]) for g in groups},
                            details=[dict(id=o.result.case.case_id, sources=o.result.ids, scores=o.result.scores,
                                          status=o.result.status, ms=o.ms, rank=o.result.rank) for o in obs])
    return result


def experiment(root: Path, cfg: EmbeddingConfig, reuse: bool, floor: float) -> dict:
    historical, validation = [], []
    for formula in (False, True):
        data, cases = load(root, formula)
        historical.extend(compare([Trial(c, data) for c in cases], cfg, reuse, floor))
    groups: dict[tuple[int, tuple[str, ...]], list[Trial]] = {}
    for trial in trials(root):
        groups.setdefault((id(trial.catalog), trial.brands), []).append(trial)
    for group in groups.values():
        validation.extend(compare(group, cfg, reuse, floor))
    return dict(reuse=reuse, floor=floor, deployment=cfg.deployment, batch=cfg.batch_size,
                development=report(historical), hold=report([o for o in historical if o.result.case.hold]),
                validation=report(validation))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("小百科资料（提供给第三方）") / "补充资料")
    parser.add_argument("--port", type=int)
    parser.add_argument("--revision")
    parser.add_argument("--floor", type=float)
    parser.add_argument("--reuse-batches", action="store_true")
    parser.add_argument("--labels", action="store_true")
    args = parser.parse_args()
    if args.labels:
        for t in trials(args.root):
            print(json.dumps(dict(**asdict(t.case), supplement=t.supplement, insufficient=t.insufficient,
                                  brands=t.brands, reject=t.case.reject), ensure_ascii=False))
        return
    host = ipaddress.IPv4Address(socket.gethostbyname("localhost"))
    if not (host.is_loopback and args.port and args.revision and args.floor is not None):
        parser.error("需要回环端口、部署版本和实验阈值")
    cfg = EmbeddingConfig(base_url=f"http://{host}:{args.port}", model="BAAI/bge-m3", dimension=1024,
                          deployment=args.revision, timeout=120.0)
    print(json.dumps(experiment(args.root, cfg, args.reuse_batches, args.floor), ensure_ascii=False))


if __name__ == "__main__":
    main()
