"""只读联调。python -m scripts.verify_local_rag ROOT -d 相对文件 -q 问题 [--reviewed SHA256]"""
import argparse
from dataclasses import dataclass, replace
from pathlib import Path
import re
from unicodedata import normalize
from uuid import uuid4

from rag_service.brands import load_brands
from rag_service.case_catalog import MemoryCases
from rag_service.catalog import QueryContext, Variant
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.dispatcher import RetrievalDependencies, retrieve, _check_result
from rag_service.knowledge_catalog import KnowledgeFragment, MemoryKnowledgeCatalog
from rag_service.retrieval_intent import decide, _models
from rag_service.reranking import CosineReranker
from rag_service.vector_recall import DenseRecall
from rag_service.embedding_client import Encoder
from scripts.local_documents import Library, read_documents
from scripts.local_products import Row, catalog, load_rows, SPEC, UNSUPPORTED, labels_for, matches, qualifiers, missing_options


@dataclass(frozen=True)
class Result:
    route: str
    hit: RetrievalResult
    specs: tuple[Variant, ...] = ()


def _scope(data: MemoryKnowledgeCatalog, rows: list[KnowledgeFragment]) -> MemoryKnowledgeCatalog:
    ids = {x.fragment_id for x in rows}
    return MemoryKnowledgeCatalog(data.documents, tuple(rows), tuple(o for o in data.originals if o.fragment_id in ids))


def _manual_name(title: str) -> str:
    return re.split(r"系列|软件|使用手册|用户手册", title)[0].strip()


def _wiring(text: str, rows: list[KnowledgeFragment]) -> list[KnowledgeFragment]:
    # 型号已在文档范围中核验，方向和接线对象必须由同一图注支持。
    query = normalize("NFKC", text).upper()
    query = re.sub(r"图\s*\d+(?:[.-]\d+)+|接线图|请给我看|请问|查询|查看|提供|展示|全部|所有|在哪里|在哪|有哪些|怎么找|的|相机|[？?。: ]", "", query)
    alternatives = re.split(r"和|或|及|、|/|与|,", query)
    output = []
    for row in rows:
        caption = re.sub(r"\s+", "", normalize("NFKC", row.text).upper())
        numbered = re.match(r"图\d", caption) and "接线图" in caption
        if not numbered and not ("接线图" in row.section and caption.endswith("接线:")):
            continue
        for part in alternatives:
            terms = re.findall(r"[A-Z0-9]+|输入|输出|光耦隔离|编码器触发|帧触发|.", part)
            if (part or not query) and all(t in caption for t in terms):
                output.append(row)
                break
    return output


def _documents(q: str, lib: Library, deps: RetrievalDependencies, ctx: QueryContext,
               threshold: float | None) -> Result:
    data = lib.knowledge()
    intent = decide(RetrievalRequest(question=q), deps.brands).intent
    text = q.replace("视觉案例", "案例") if intent == "case" else q
    if intent == "case":
        text = re.sub(r"^(?:请)?(?:给我看|帮我查|展示一下)", "", text).replace("方案示意图", "架设示意图")
    names = {d.document_id: _manual_name(d.title) for d in data.documents if d.kind == "manual"}
    matched = {i: n for i, n in names.items() if n and n.casefold() in q.casefold()}
    if len(matched) == 1:
        ident, name = next(iter(matched.items()))
        intent = "manual"
        rows = [f for f in data.fragments if f.document_id == ident]
        text = re.sub(re.escape(name), "", q, flags=re.I).strip()
        text = re.sub(r"^(系列|软件|相机|的|\s)+", "", text) or q
        text = normalize("NFKC", text).replace("怎样", "如何")
        if "接线图" in text:
            rows = _wiring(text, rows)
        elif "图" in text:
            captions = [f for f in rows if re.match(r"图\s*\d", f.text) and
                        any(x in f.text for x in re.findall(r"[\u4e00-\u9fff]{2}图", text))]
            if not captions and (topic := re.fullmatch(r"([\u4e00-\u9fff]{2,})图[？?]?", text)):
                captions = [f for f in rows if re.match(r"图\s*\d", f.text) and topic[1] in f.text]
                if captions:
                    text = name + " " + topic[1] + " 配图"
            rows = captions or rows
        elif "如何" in text or "怎么" in text:
            steps = [f for f in rows if re.match(r"^1\s", f.text) and re.search(r"\s2\s", f.text)
                     and any(x in q for x in re.findall(r"[\u4e00-\u9fff]{2,}", f.section))]
            rows = steps or rows
        data = _scope(data, rows)
    elif intent == "knowledge":
        # 原理类问题优先定位用户明确点名的章节，避免通用词把无关 FAQ 推到前面。
        subjects = {f.section: re.sub(r"^[\d.]+\s+", "", f.section) for f in data.fragments}
        exact = {s for s, term in subjects.items() if len(term) >= 4 and term in q}
        if exact and re.search("什么是|有哪些|有什么|原理|定义", q):
            data = _scope(data, [f for f in data.fragments if f.section in exact])
            if re.search(r"(?:有哪些|有什么|如何|怎么)", q):
                text = re.sub(r"有哪些|有什么|基本|方法", " ", q)
    deps = replace(deps, knowledge=data)
    req = RetrievalRequest(question=text, intent=intent, min_score=threshold if intent == "knowledge" else None)
    return Result(intent, retrieve(req, ctx, deps))


@dataclass
class Session:
    drawings: Path
    rows: list[Row]
    library: Library
    reviewed: frozenset[str] = frozenset()
    encoder: Encoder | None = None
    threshold: float | None = None

    def parts(self, question: str, ctx: QueryContext) -> tuple[Result, ...]:
        """独立子问按显式分号拆分，各自保留来源，不推测共享条件。"""
        return tuple(self.query(part.strip(), ctx) for part in re.split("[；;]", question) if part.strip())

    def query(self, question: str, ctx: QueryContext) -> Result:
        deps = RetrievalDependencies(brands=load_brands(), cases=MemoryCases(tuple(self.library.cases)),
                                     case_pictures=self.library.illustrations(), manual_images=self.library.manuals())
        if "local" not in ctx.scopes or ctx.batch != "snapshot":
            return Result("local", RetrievalResult.failure(ctx.request_id, "auto", "access_denied"))
        if self.encoder:
            deps = replace(deps, vector=DenseRecall(self.encoder), scorer=CosineReranker(self.encoder))
        req = RetrievalRequest(question=question)
        intent = decide(req, deps.brands).intent
        spec = SPEC.search(question) or UNSUPPORTED.search(question)
        if not spec and re.search("多少|是什么|多大|多重", question):
            known = _models(question)
            spec = any(r.product.model_raw.casefold() in known for r in self.rows)
        if spec and intent not in {"manual", "case", "drawing"}:
            question = normalize("NFKC", question)
            # 仅在已知完整型号后拆分独立接口标识，不拆开型号自身。
            tokens = _models(question)
            for token in tokens.values():
                model, _, suffix = token.rpartition(" ")
                if model and qualifiers(suffix) and any(r.product.model_raw == model for r in self.rows):
                    req = RetrievalRequest(question=question.replace(token, model, 1))
        if intent != "drawing" and (not spec or not _models(question) or intent in {"manual", "case"}):
            return _documents(question, self.library, deps, ctx, self.threshold)
        req = req.model_copy(update={"intent": "drawing"})
        route = decide(req, deps.brands)
        if route.field or not route.model:
            return Result("product", retrieve(req, ctx, deps))
        products = catalog(self.rows, self.drawings, route.model, self.reviewed, pictures=intent == "drawing")
        hit = retrieve(req, ctx, replace(deps, products=products))
        if not spec or intent == "drawing" or not hit.products:
            return Result("drawing" if intent == "drawing" else "product", hit)
        if hit.status == "clarify":
            return Result("product", hit)
        return self._parameters(question, req, ctx, deps, hit)

    def _parameters(self, question: str, req: RetrievalRequest, ctx: QueryContext,
                    deps: RetrievalDependencies, hit: RetrievalResult) -> Result:
        model = hit.products[0].model
        tail = re.sub(re.escape(model), "", question, count=1, flags=re.I)
        if UNSUPPORTED.search(tail) or not SPEC.search(tail):
            return Result("product", RetrievalResult(request_id=ctx.request_id, intent="auto", question=question,
                          status="clarify", answer="本地适配器暂不支持该字段，请核对原始参数表。",
                          missing_fields=["parameter"]))
        conditions = qualifiers(tail)
        ids = {i for p in hit.products for i in p.variant_ids}
        selected = [r for r in self.rows if r.variant.variant_id in ids and matches(r, conditions)]
        if not selected:
            return Result("product", RetrievalResult(request_id=ctx.request_id, intent="auto", question=question,
                          status="no_match", answer="当前型号未找到对应规格。"))
        if conditions:
            products = catalog(selected, self.drawings, model, pictures=False)
            hit = retrieve(req, ctx, replace(deps, products=products))
        specs = tuple(row.variant for row in selected)
        if hit.status in {"partial", "ok"} and specs:
            labels = labels_for(tail, selected[0].columns)
            if "接口" in tail and not any(x in tail for x in labels if x.endswith("接口")):
                available = {k for v in specs for k, _ in v.attributes}
                interfaces = {k for k in labels if k.endswith("接口")}
                if interfaces & available:
                    labels -= interfaces - available
            if len(specs) > 1:
                attrs = [dict(v.attributes) for v in specs]
                labels.update(k for k in ("颜色", "镜头接口", "焦距")
                              if len({a.get(k) for a in attrs}) > 1 and labels)
            values = [dict(v.attributes) for v in specs]
            warnings = []
            if any(not v or labels - v.keys() for v in values):
                warnings.append("部分参数库未收录")
            if missing_options(selected, conditions):
                labels.update(conditions)
                warnings.append("部分指定规格未匹配，仅展示已核验的规格")
            lines = ["、".join(f"{k}={v.get(k, '参数库未收录')}" for k in sorted(labels or v.keys()))
                     or "参数库未收录" for v in values]
            hit = RetrievalResult(request_id=ctx.request_id, question=question, intent="auto",
                                  status="partial" if warnings else "ok", answer="；".join(lines),
                                  products=hit.products, documents=hit.documents, evidence=hit.evidence,
                                  warnings=warnings)
            try:
                hit = _check_result(hit, RetrievalRequest(question=question), ctx)
            except ValueError:
                return Result("product", RetrievalResult.failure(ctx.request_id, "auto", "unavailable"))
        return Result("product", hit, specs)


class OfflineEncoder:
    """只在显式指定本地缓存时加载，禁止回源下载。"""

    def __init__(self, cache: Path) -> None:
        import os
        os.environ["HF_HUB_OFFLINE"] = "1"
        from huggingface_hub import constants
        if not constants.HF_HUB_OFFLINE:
            raise RuntimeError("模型仓库未处于离线模式，请使用独立离线进程")
        from embedding_service.server import OnnxBgeM3Embedder
        self.model = OnnxBgeM3Embedder(str(cache), max_length=512, batch_size=8)

    def encode(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        return tuple(tuple(row.tolist()) for row in self.model.embed(list(texts)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("-d", action="append", default=[])
    parser.add_argument("-q", action="append", required=True)
    parser.add_argument("--reviewed", action="append", default=[])
    parser.add_argument("--offline-cache", type=Path)
    parser.add_argument("--min-score", type=float)
    parser.add_argument("--package", action="store_true", help="仅核查离线联调包，不发布待审资料")
    parser.add_argument('--internal-cases', type=Path)
    args = parser.parse_args()
    if args.internal_cases and not args.package:
        parser.error('内部案例快照仅供离线包核查')
    if args.package:
        import json
        from scripts.local_package import Package

        if args.d or args.reviewed or args.offline_cache or args.min_score is not None:
            parser.error("联调包仅允许使用原审核状态和离线词项检索")
        package = Package.load(args.root)
        if args.internal_cases:
            package = package.with_cases(args.internal_cases)
        for question in args.q:
            print(json.dumps(package.query(question), ensure_ascii=False, default=str))
        return
    if bool(args.offline_cache) != (args.min_score is not None):
        parser.error("向量实验需同时指定缓存与实验阈值")
    root = args.root
    lib = read_documents(root, [root / n for n in args.d])
    session = Session(root / "_尺寸图", load_rows(root / "产品csv", load_brands()), lib, frozenset(args.reviewed))
    if args.offline_cache:
        session.encoder = OfflineEncoder(args.offline_cache)
        session.threshold = args.min_score
    for question in args.q:
        for out in session.parts(question, QueryContext(uuid4().hex, frozenset({"local"}), "snapshot")):
            print(out.route, out.hit.model_dump_json(exclude_none=True))


if __name__ == "__main__":
    main()
