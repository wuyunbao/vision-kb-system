"""每个发布文档或案例一个不可变分区。只有构建进程允许调用抽取模型。"""
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from collections import defaultdict
import re
from hashlib import file_digest
from importlib.metadata import version
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict

from .candidates import Candidate, ChunkKey, Index, SourceKey, digest
from .catalog import QueryContext
from .embedding_client import EmbeddingClient, EmbeddingConfig
from .knowledge_catalog import Entry, KnowledgeCatalog, MemoryKnowledgeCatalog, verified_entries
from .lightrag_adapter import GraphChannel, GraphError
from .manual_targets import versions
from .source_mapping import MappingRecord, MemoryMapping, Partition

if TYPE_CHECKING:
    from .knowledge_retrieval import Scope

LOG = logging.getLogger(__name__)


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    index: Index
    document: str
    batch: str
    engine: str
    deployment: str
    chunks: dict[str, list[SourceKey]]
    files: dict[str, str]
    children: dict[str, str] | None = None


def pieces(text: str) -> tuple[str, ...]:
    """父原文不变。按 UTF-8 保守预算保留完整行，超长行依次退到句、单元格、字符。"""
    result = []
    remaining = text.strip()
    while remaining:
        window = remaining[:500].encode()[:500].decode("utf8", errors="ignore")
        end = len(window)
        if end < len(remaining):
            for boundary in (r"\n+", r"[。！？；]", r"[|，、\s]"):
                cuts = [m.end() for m in re.finditer(boundary, window) if m.end() >= end // 2]
                if cuts:
                    end = cuts[-1]
                    break
        result.append(remaining[:end].strip())
        remaining = remaining[end:].lstrip()
    return tuple(result)


def grouped(rows: dict[SourceKey, str]) -> dict[str, list[SourceKey]]:
    groups = defaultdict(list)
    for key, text in rows.items():
        if digest(text) != key.text_hash or not text.strip():
            raise ValueError("父原文无效")
        for part in dict.fromkeys(pieces(text)):
            groups[part].append(key)
    return dict(groups)


def agrees(meta: Manifest, rows: dict[SourceKey, str]) -> bool:
    if meta.children is None:
        return {s for sources in meta.chunks.values() for s in sources} == rows.keys()
    expected = {digest(body): set(keys) for body, keys in grouped(rows).items()}
    actual = {meta.children[k]: set(keys) for k, keys in meta.chunks.items()}
    return len(actual) == len(meta.chunks) and actual == expected


def originals(catalog: KnowledgeCatalog, ctx: QueryContext, document: str) -> dict[SourceKey, str]:
    entries = verified_entries(catalog, ctx, catalog.read(ctx))
    return {SourceKey.of(e): e.fragment.text for e in entries if e.fragment.scope == document
            and (e.document.kind == "case" or e.document.document_id == document)}


def fingerprints(folder: Path) -> dict[str, str]:
    result = {}
    for path in folder.glob("*.json"):
        if path.name.startswith(("vdb_chunks", "kv_store_text_chunks", "kv_store_doc_status")):
            with path.open("rb") as stream:
                result[path.name] = file_digest(stream, "sha256").hexdigest()
    if not {"vdb_chunks.json", "kv_store_text_chunks.json"} <= result.keys():
        raise ValueError("缺少完整引擎快照")
    return result


def verify_members(folder: Path, chunks: dict[str, list[SourceKey]], children: dict[str, str] | None = None) -> None:
    # 既核对物理分区的全集，也核对一块多出处。不能让缺失映射缩小授权检查集合。
    vectors = json.loads((folder / "vdb_chunks.json").read_bytes())
    texts = json.loads((folder / "kv_store_text_chunks.json").read_bytes())
    rows = vectors["data"]
    if (vectors["embedding_dim"] != 1024 or len(rows) != len(chunks)
            or {r["__id__"] for r in rows} != chunks.keys() or texts.keys() != chunks.keys()):
        raise ValueError("物理分区与来源清单不一致")
    if children is not None and (children.keys() != chunks.keys() or len(set(children.values())) != len(chunks)):
        raise ValueError("子块清单不完整")
    for row in rows:
        key = row["__id__"]
        body = texts[key]["content"]
        if (not chunks[key] or row["content"] != body
                or (children[key] != digest(body) if children is not None else
                    any(source.text_hash != digest(body) for source in chunks[key]))):
            raise ValueError("向量与原文不一致")


def load(root: Path) -> Manifest:
    meta = Manifest.model_validate_json((root / "sources.json").read_bytes())
    if (meta.engine != version("lightrag-hku") or meta.deployment != os.environ["VISION_BGE_DEPLOYMENT"]
            or not meta.chunks or meta.files != fingerprints(root / meta.index.workspace)):
        raise ValueError("手册索引版本或内容不符")
    verify_members(root / meta.index.workspace, meta.chunks, meta.children)
    return meta


class Characters:
    """仅用于完整短切片的引擎计数，BGE 使用自身 tokenizer。"""
    def encode(self, content: str, **kwargs: Any) -> list[int]:
        return list(map(ord, content))

    def decode(self, tokens: list[int]) -> str:
        return "".join(map(chr, tokens))


async def _disabled(*args: Any, **kwargs: Any) -> str:
    raise RuntimeError("只读检索禁止生成")


def engine(root: Path, index: Index, *, write: bool = False) -> Any:
    from lightrag import LightRAG
    from lightrag.utils import EmbeddingFunc, Tokenizer
    from .server import _llm_func

    cfg = EmbeddingConfig(base_url=os.environ["EMBEDDING_BASE_URL"], model="BAAI/bge-m3",
                          deployment=os.environ["VISION_BGE_DEPLOYMENT"], dimension=1024, timeout=30.0)
    client = EmbeddingClient(cfg)
    threshold = float(os.environ["VISION_MANUAL_COSINE"])
    if not 0 < threshold <= 1:
        raise ValueError("需要明确的原始余弦阈值")

    async def encode(texts: list[str], **kwargs: Any) -> Any:
        import numpy as np
        vectors = await asyncio.to_thread(client.encode, tuple(texts))
        LOG.info("manual embedding write=%s count=%d", write, len(vectors))
        return np.asarray(vectors, dtype=np.float32)

    return LightRAG(working_dir=str(root), workspace=index.workspace,
                    tokenizer=Tokenizer("characters", Characters()),
                    embedding_func=EmbeddingFunc(embedding_dim=1024, max_token_size=512,
                                                 func=encode, model_name=cfg.model),
                    llm_model_func=_llm_func if write else _disabled,
                    llm_model_name=os.environ["LLM_MODEL"] if write else "disabled",
                    max_parallel_insert=1, llm_model_max_async=1, entity_extract_max_gleaning=0,
                    enable_llm_cache=False, addon_params={"language": "Chinese"},
                    cosine_better_than_threshold=threshold)


class ManualIndex:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.meta = load(root)
        m = self.meta
        records = tuple(MappingRecord(scope=m.document, batch=m.batch, source=s, child_hash=m.children[cid] if m.children else None,
                                      key=ChunkKey(index=m.index, engine_chunk_id=cid))
                        for cid, sources in m.chunks.items() for s in sources)
        members = frozenset(r.source for r in records)
        if (len(records) != len(set(records)) or (not m.children and len(records) != len(members)) or not members or not all(m.chunks.values())
                or (not m.children and any(s.document_id != m.document for s in members))):
            raise ValueError("手册映射不完整")
        self.partition = Partition(scope=m.document, batch=m.batch, index=m.index, members=members)
        self.channel = GraphChannel(self, MemoryMapping(records), self.partition)

    def bind(self, ctx: QueryContext, catalog: KnowledgeCatalog) -> GraphChannel | None:
        if self.partition.visible(ctx) and agrees(self.meta, originals(catalog, ctx, self.meta.document)):
            return self.channel
        return None

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        self.loop = asyncio.get_running_loop()
        self.rag = engine(self.root, self.meta.index)
        await self.rag.initialize_storages()
        try:
            yield
        finally:
            await self.rag.finalize_storages()

    def query(self, question: str, index: Index) -> object:
        from lightrag import QueryParam

        if index != self.meta.index:
            raise GraphError("partition")
        # 正式 HTTP 入口在工作线程调用同步业务层，存储始终使用启动时的事件循环。
        params = QueryParam(mode="naive", chunk_top_k=8, enable_rerank=False)
        future = asyncio.run_coroutine_threadsafe(self.rag.aquery_data(question, params), self.loop)
        try:
            result = future.result(timeout=35)
        except TimeoutError:
            future.cancel()
            raise GraphError("unavailable") from None
        LOG.info("manual naive chunks=%d", len(result.get("data", {}).get("chunks", [])))
        return result


def filtered_manual(graph: GraphChannel | None, catalog: KnowledgeCatalog, ctx: QueryContext,
                    scope: "Scope", names: dict[str, str], selected: dict[SourceKey, Entry]) -> bool:
    """仅在同一不可变授权快照能证明整本手册被业务条件排除时跳过索引。"""
    if not isinstance(graph, GraphChannel) or not isinstance(graph.reader, ManualIndex):
        return False
    if type(catalog) is not MemoryKnowledgeCatalog or graph is not graph.reader.channel:
        return False
    members = graph.reader.partition.members
    if not members.isdisjoint(selected):
        return False
    entries = {SourceKey.of(e): e for e in catalog.read(ctx)
               if e.fragment.scope == graph.reader.meta.document and e.accessible(ctx)
               and all(b in names for b in e.document.brand_ids)}
    if entries.keys() != members or graph.reader.bind(ctx, catalog) is not graph:
        return False
    accepted = {key: e for key, e in entries.items() if scope.accepts(e.document)}
    return not (versions(accepted, scope.picture_query) if scope.picture_query else accepted)


class PublishedIndexes:
    """父目录下每个子目录是一份完整授权分区，仍接受旧单目录。"""
    def __init__(self, root: Path) -> None:
        roots = [root] if (root / "sources.json").is_file() else sorted(p.parent for p in root.glob("*/sources.json"))
        self.indexes = [ManualIndex(path) for path in roots]
        if (not roots or len({i.meta.document for i in self.indexes}) != len(roots)
                or len({i.meta.index.workspace for i in self.indexes}) != len(roots)):
            raise ValueError("缺少索引或有重复分区")

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for index in self.indexes:
                await stack.enter_async_context(index.lifespan(app))
            yield

    def bind(self, ctx: QueryContext, catalog: KnowledgeCatalog) -> tuple[GraphChannel, ...] | None:
        return tuple(g for i in self.indexes if (g := i.bind(ctx, catalog))) or None


Graphs = GraphChannel | tuple[GraphChannel, ...] | None


def applicable(graph: Graphs, catalog: KnowledgeCatalog, ctx: QueryContext, scope: "Scope",
               names: dict[str, str], selected: dict[SourceKey, Entry]) -> Graphs:
    if isinstance(graph, tuple):
        return tuple(g for g in graph if not filtered_manual(g, catalog, ctx, scope, names, selected)) or None
    return None if filtered_manual(graph, catalog, ctx, scope, names, selected) else graph


def recall(graph: Graphs, question: str, ctx: QueryContext,
           allowed: frozenset[SourceKey]) -> tuple[list[Candidate], bool]:
    items = []
    damaged = False
    for channel in graph if isinstance(graph, tuple) else (graph,):
        if not isinstance(channel, GraphChannel):
            raise GraphError("partition")
        candidates, invalid = channel.candidates(question, ctx, allowed)
        items.extend(candidates)
        damaged |= invalid
    return items, damaged


def focused(rows: list[Entry], query: set[str]) -> list[Entry]:
    """各分区各自的第一名不可直接并列。优先明确系列名，再核对正文主题。"""
    from .text_matching import terms

    if len({e.document.document_id for e in rows}) < 2:
        return rows
    names = {word for word in query if word.isascii() and len(word) >= 3}
    named = [e for e in rows if names.intersection(terms(e.document.title))]
    if named:
        return named
    topic = query - {"手册", "册中", "在哪", "哪里", "查阅", "配图", "说明", "文档", "资料"}
    scored = [(e, len(topic & terms(e.fragment.section + " " + e.fragment.text))) for e in rows]
    best = max(score for _, score in scored)
    return [e for e, score in scored if score == best] if best else rows
