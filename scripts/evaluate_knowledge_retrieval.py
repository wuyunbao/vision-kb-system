"""离线词项评测或回环 HTTP 真实模型评测，输出 JSON 到标准输出。"""

import argparse
import ipaddress
import json
import socket
import statistics
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from rag_service.brands import load_brands
from rag_service.candidates import Candidate
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.embedding_client import EmbeddingClient, EmbeddingConfig, EmbeddingError, Vector
from rag_service.knowledge_catalog import Entry, MemoryKnowledgeCatalog, verified_entries
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.reranking import CosineReranker, Scored
from rag_service.text_matching import LocalTerms
from rag_service.vector_recall import DenseRecall
from scripts.evaluation.cases import CTX, Case, load

BRANDS = load_brands()


@dataclass
class FrozenRun:
    """仅限单次评测、单资料快照和单分组。复用真实 HTTP 向量，不进入业务缓存。"""
    client: EmbeddingClient
    authorized: set[Entry]
    vectors: dict[str, Vector] = field(default_factory=dict)
    violations: int = 0
    encoded: set[str] = field(default_factory=set)
    question: str = ""

    def encode(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        legal = {e.fragment.text for e in self.authorized}
        bad = set(texts) - legal - {self.question}
        if bad:
            self.violations += len(bad)
            raise ValueError("未授权输入")
        new = tuple(t for t in dict.fromkeys(texts) if t not in self.vectors)
        if new:
            self.vectors.update(zip(new, self.client.encode(new), strict=True))
            self.encoded.update(set(new) & legal)
        return tuple(self.vectors[t] for t in texts)


@dataclass
class Trace:
    run: FrozenRun | None
    pure: bool
    recalled: set[str] = field(default_factory=set)
    eligible: set[str] = field(default_factory=set)
    scores: tuple[Scored, ...] = ()

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        items = () if self.pure else LocalTerms().candidates(question, allowed)
        self.recalled.update(e.fragment.fragment_id for e in items)
        return items

    def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
        self.eligible.update(e.fragment.fragment_id for e in entries)
        assert self.run
        self.scores = CosineReranker(self.run).score(question, entries)
        return self.scores


@dataclass
class Semantic:
    trace: Trace

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
        assert self.trace.run
        rows = DenseRecall(self.trace.run).candidates(question, allowed)
        self.trace.recalled.update(c.source.fragment_id for c in rows)
        return rows


@dataclass(frozen=True)
class Result:
    case: Case
    ids: tuple[str, ...]
    scores: tuple[float, ...] = ()
    recalled: int = 0
    eligible: int = 0
    invalid: int = 0
    violations: int = 0
    status: str = "ok"
    stages: tuple[bool, ...] = ()
    expected_score: float | None = None
    forbidden_score: float | None = None

    @property
    def rank(self) -> int:
        return next((i for i, k in enumerate(self.ids, 1) if k in self.case.allowed), 0)


def audit(hit: RetrievalResult, allowed: set[Entry]) -> tuple[int, int]:
    """分别核对片段和证据身份。同一片段可合并同文档版本的多个原文锚点。"""
    refs = {e.fragment.evidence_id or e.fragment.fragment_id: e for e in allowed}
    sources = {e.fragment.fragment_id: e for e in allowed}
    docs = {(e.document.document_id, e.document.revision): e.document.title for e in allowed}
    bad = int(len(refs) != len(allowed) or len(sources) != len(allowed))
    denied = 0
    emitted = {r.evidence_id for r in hit.evidence}
    linked = [key for f in hit.fragments for key in f.evidence_ids]
    bad += int(len(emitted) != len(hit.evidence) or set(linked) != emitted or len(linked) != len(emitted))
    used = {(f.document_id, f.revision) for f in hit.fragments}
    listed = {(d.document_id, d.revision) for d in hit.documents}
    bad += int(used != listed or len(listed) != len(hit.documents))
    bad += int(len({f.fragment_id for f in hit.fragments}) != len(hit.fragments))
    bad += int(hit.status in ("ok", "partial") and not hit.fragments)
    for d in hit.documents:
        key = (d.document_id, d.revision)
        denied += int(key not in docs)
        bad += int(docs.get(key) != d.title)
    for r in hit.evidence:
        entry = refs.get(r.evidence_id)
        if entry is None:
            denied += 1
            continue
        f = entry.fragment
        bad += int(type(r.page) is not type(f.page) or
                   (r.document_id, r.revision, r.anchor, r.page, r.quote, r.claim) !=
                   (f.document_id, f.revision, f.anchor, f.page, f.text, f.text))
    for item in hit.fragments:
        primary = sources.get(item.fragment_id)
        if primary is None:
            denied += 1
            continue
        f = primary.fragment
        bad += int((f.evidence_id or f.fragment_id) not in item.evidence_ids)
        bad += int((item.document_id, item.revision, item.excerpt) != (f.document_id, f.revision, f.text))
        for key in item.evidence_ids:
            bound = refs.get(key)
            if bound is None:
                bad += 1
                continue
            other = bound.fragment
            bad += int(bound.document != primary.document or other.text.strip() != f.text.strip())
    return bad, denied


def evaluate(data: MemoryKnowledgeCatalog, case: Case, mode: str, run: FrozenRun | None,
             threshold: float = 0.0) -> Result:
    if mode != "A" and run is None:
        raise ValueError("需要真实模型")
    if run:
        run.question = case.question
    trace = Trace(run, mode == "C")
    req = RetrievalRequest(question=case.question, top_k=3, min_score=threshold if mode in ("C", "D") else None)
    hit = lookup_knowledge(req, BRANDS, data, CTX, recall=trace,
                           vector=Semantic(trace) if mode in ("C", "D") else None,
                           scorer=trace if mode != "A" else None)
    if hit.error_code or (mode != "A" and (any(f.score is None for f in hit.fragments)
                                          or any("不可用" in w for w in hit.warnings))):
        raise RuntimeError("评测调用失败，检查本机模型或权限")
    authorized = run.authorized if run else verified_entries(data, CTX, data.read(CTX))
    bad, denied = audit(hit, authorized)
    expected = set(case.allowed)
    eligible = trace.eligible if mode != "A" else trace.recalled
    scores = {row.source.fragment_id: row.score for row in trace.scores}
    passed = {k for k, v in scores.items() if v >= threshold} if mode in ("C", "D") else eligible
    stages = tuple(bool(expected & keys) for keys in (trace.recalled, eligible, passed))
    return Result(case, tuple(f.fragment_id for f in hit.fragments),
                  tuple(f.score for f in hit.fragments if f.score is not None), len(trace.recalled),
                  len(eligible), bad, denied, hit.status, stages,
                  max((scores[k] for k in expected if k in scores), default=None),
                  max((scores[k] for k in case.forbidden if k in scores), default=None))


def metrics(rows: list[Result]) -> dict[str, int | float]:
    pos = [r for r in rows if not r.case.reject]
    neg = [r for r in rows if r.case.reject]
    return dict(n=len(rows), positive=len(pos), negative=len(neg), top1=sum(r.rank == 1 for r in pos),
                top3=sum(0 < r.rank <= 3 for r in pos),
                recall3=sum(len(set(r.ids[:3]) & set(r.case.allowed)) / len(r.case.allowed)
                            for r in pos) / max(1, len(pos)),
                mrr=sum(1 / r.rank for r in pos if r.rank) / max(1, len(pos)),
                false_reject=sum(not r.ids for r in pos), false_accept=sum(bool(r.ids) for r in neg),
                forbidden=sum(bool(set(r.ids) & set(r.case.forbidden)) for r in rows),
                invalid=sum(r.invalid for r in rows), violations=sum(r.violations for r in rows))


def distribution(values: list[float]) -> list[float]:
    return [len(values), min(values), statistics.median(values), max(values)] if values else []


def calibrate(rows: list[Result]) -> tuple[float, dict]:
    if any(r.case.hold for r in rows):
        raise ValueError("禁止留出样本参与校准")
    pos = [r for r in rows if not r.case.reject]
    neg = [r for r in rows if r.case.reject]
    grid = []
    for t in range(101):
        level = t / 100
        false_accept = sum(bool(r.scores and r.scores[0] >= level) for r in neg)
        false_reject = sum(not r.scores or r.scores[0] < level for r in pos)
        correct = sum(r.rank == 1 and r.scores[0] >= level for r in pos)
        utility = correct / len(pos) - false_accept / len(neg)
        grid.append((utility, level, false_accept, false_reject, correct))
    best = max(grid)[1]
    return best, dict(grid=grid, positive=distribution([r.expected_score for r in pos if r.expected_score is not None]),
                      negative=distribution([r.scores[0] for r in neg if r.scores]),
                      hard=distribution([r.scores[0] for r in pos if r.scores and r.case.group == "易混"]),
                      distractor=distribution([r.forbidden_score for r in pos if r.forbidden_score is not None]),
                      gap=distribution([r.scores[0]-r.scores[1] for r in rows if len(r.scores) > 1]))


def report(rows: list[Result]) -> dict:
    groups = {r.case.group for r in rows}
    return dict(total=metrics(rows), groups={g: metrics([r for r in rows if r.case.group == g])
                                           for g in sorted(groups)},
                details=[(r.case.case_id, r.ids, r.scores, r.recalled, r.eligible, r.status, r.stages,
                          r.expected_score, r.forbidden_score) for r in rows])


def experiment(root: Path, client: EmbeddingClient | None) -> dict:
    corpora = [load(root), load(root, True)]
    output = {}
    threshold = 0.0
    for hold in (False, True):
        split = "hold" if hold else "cal"
        runs = [(data, [c for c in cases if c.hold == hold],
                 FrozenRun(client, verified_entries(data, CTX, data.read(CTX))) if client else None)
                for data, cases in corpora]
        if client and not hold:
            # 以 FAQ 业务查询校准。公式属于显式编号，独立报告。
            data, cases, run = runs[0]
            raw = [evaluate(data, c, "D", run) for c in cases if c.case_id != "原题-Q014"]
            threshold, output["calibration"] = calibrate(raw)
            output["threshold"] = threshold
        output[split] = {}
        for mode in ("ABCD" if client else "A"):
            rows = [evaluate(data, c, mode, run, threshold) for data, cases, run in runs for c in cases]
            output[split][mode] = report(rows)
        if client:
            output[split]["checks"] = [(len(r.authorized), len(r.encoded), r.violations,
                                        any(f.fragment_id == "Q014" and f.text in r.encoded for f in d.fragments))
                                       for d, _, r in runs if r]
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT / "小百科资料（提供给第三方）" / "补充资料")
    parser.add_argument("--port", type=int)
    parser.add_argument("--revision")
    parser.add_argument("--labels", action="store_true")
    parser.add_argument("--probe", action="store_true", help="追加小集合直连、权限及耗时测试")
    args = parser.parse_args()
    if args.labels:
        for formula in (False, True):
            for c in load(args.root, formula)[1]:
                print(json.dumps(dict(**asdict(c), reject=c.reject), ensure_ascii=False))
        return
    client = None
    if args.port is not None:
        if not args.revision:
            parser.error("真实评测需要 --revision 指明已核验的本地部署版本")
        host = ipaddress.IPv4Address(socket.gethostbyname("localhost"))
        if not host.is_loopback:
            parser.error("本机解析未指向回环地址")
        cfg = EmbeddingConfig(base_url=f"http://{host}:{args.port}", model="BAAI/bge-m3", dimension=1024,
                              deployment=args.revision, timeout=120.0)
        client = EmbeddingClient(cfg)
    try:
        results = experiment(args.root, client)
        if client and args.probe:
            from scripts.evaluation.live import probe
            results["live"] = probe(client.config, args.root, results["threshold"])
        elif args.probe:
            parser.error("--probe 需要本机服务端口及版本")
    except (EmbeddingError, RuntimeError) as exc:
        raise SystemExit("真实评测未完成，请核验回环服务、模型和响应。") from exc
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
