"""仅从指定授权手册构建新一代索引。调用抽取前需独立批准每份合成正文的摘要。"""
import argparse
import asyncio

from importlib.metadata import version
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from rag_service.candidates import Index, SourceKey, digest
from rag_service.catalog import QueryContext
from rag_service.manual_index import Manifest, agrees, grouped, engine, fingerprints, load, originals, verify_members
from rag_service.published import Published
from rag_service.published_start import _connection, _grants, _required


def snapshot(document: str, user: str, conversation: str) -> dict[SourceKey, str]:
    batch = _required("VISION_BATCH")
    grant = _grants(Path(_required("VISION_GRANTS_FILE")), batch).get((user, conversation))
    if not grant or document not in grant.scopes:
        raise PermissionError("手册未获授权")
    ctx = QueryContext("index", frozenset({document}), batch)
    dsn = _required("VISION_READ_DSN")
    source = Published.from_postgres(lambda: _connection(dsn), Path(_required("VISION_IMAGE_ROOT")), batch)
    return originals(source._load(ctx).knowledge, ctx, document)


async def insert(rag: Any, rows: dict[SourceKey, str]) -> dict[str, list[SourceKey]]:
    groups = grouped(rows)
    chunks = {}
    for text, sources in groups.items():
        doc = "doc-" + digest(text)
        await rag.ainsert(text, ids=[doc], file_paths=[doc + ".txt"])
        state = (await rag.aget_docs_by_ids([doc])).get(doc)
        if not isinstance(state, dict) or state.get("status") != "processed" or len(state.get("chunks_list") or []) != 1:
            raise RuntimeError("文档处理失败或发生二次切分，禁止发布")
        cid, = state["chunks_list"]
        chunk = await rag.text_chunks.get_by_id(cid)
        if not chunk or chunk["content"] != text or cid in chunks:
            raise RuntimeError("无法核对原块")
        chunks[cid] = sources
    return chunks


async def local_insert(rag: Any, groups: dict[str, list[SourceKey]]) -> dict[str, list[SourceKey]]:
    """只写向量和原文，不向抽取模型发送内容。使用引擎自身的块标识算法。"""
    from lightrag.utils import compute_mdhash_id

    rows = [{"content": text, "source_id": digest(text)} for text in groups]
    await rag.ainsert_custom_kg({"chunks": rows, "entities": [], "relationships": []})
    return {compute_mdhash_id(text, prefix="chunk-"): keys for text, keys in groups.items()}


async def build(args: argparse.Namespace) -> None:
    root = Path(_required("VISION_MANUAL_INDEX"))
    batch = _required("VISION_BATCH")
    rows = snapshot(args.document, args.user, args.conversation)
    if not rows or (not args.local_only and {s.text_hash for s in rows} != set(args.approved_sha256)):
        raise ValueError("未获批准的正文，停止外部抽取")
    groups = grouped(rows)
    if (root / "sources.json").exists():
        old = load(root)
        if old.batch != batch or old.document != args.document or not agrees(old, rows):
            raise ValueError("已有不同快照，请指定新目录")
        print("reused", len(old.chunks), "inserted 0")
        return
    if not args.local_only and os.environ["LLM_MODEL"] != "deepseek-flash":
        raise ValueError("抽取模型不符")
    root.mkdir(parents=True, exist_ok=True)
    index = Index(index_generation=uuid4().hex, workspace="manual_" + uuid4().hex)
    rag = engine(root, index, write=not args.local_only)
    await rag.initialize_storages()
    try:
        chunks = await local_insert(rag, groups) if args.local_only else await insert(rag, rows)
    finally:
        await rag.finalize_storages()
    if rows != snapshot(args.document, args.user, args.conversation):
        raise RuntimeError("发布资料已变化")
    if len(chunks) != len(groups):
        raise ValueError("子块身份冲突")
    children = {cid: digest(text) for cid, text in zip(chunks, groups, strict=True)}
    verify_members(root / index.workspace, chunks, children)
    meta = Manifest(index=index, document=args.document, batch=batch, engine=version("lightrag-hku"),
                    deployment=_required("VISION_BGE_DEPLOYMENT"), chunks=chunks, children=children,
                    files=fingerprints(root / index.workspace))
    with (root / "sources.json").open("x", encoding="utf8") as stream:
        stream.write(meta.model_dump_json(indent=2))
    print("processed", len(chunks), "failed 0 mappings", len(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("document", "user", "conversation"):
        parser.add_argument(name)
    parser.add_argument("--approved-sha256", nargs="+", default=[])
    parser.add_argument("--local-only", action="store_true")
    asyncio.run(build(parser.parse_args()))
