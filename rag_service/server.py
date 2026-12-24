"""机器视觉知识图谱可控引擎服务（Python 内嵌 lightrag-hku + FastAPI）。

设计目的（拆盒模式）：
- 替代官方黑盒镜像，直接通过 Python API 掌控 LightRAG；
- 支持 /kg/custom 直接调用 ainsert_custom_kg() 零误差批量注入品牌/型号/接口与兼容互斥三元组；
- 支持 /query 查询前后的 14 品牌护栏与重排置信度阈值扩展钩子；
- 完全兼容 mcp_server (/query) 与 admin_panel (/documents/text) 的 HTTP 协议。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import numpy as np
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from lightrag import LightRAG, QueryParam
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc
from pydantic import BaseModel, ConfigDict, Field

from brand_catalog import ALLOWED_BRANDS, canonical_brand
QueryMode = Literal["local", "global", "hybrid", "naive", "mix"]
_RAG: LightRAG | None = None


class InsertTextRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1)
    file_source: str = Field(default="manual-input.txt", min_length=1)


class CustomChunk(BaseModel):
    content: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    file_path: str = Field(default="custom_kg.json", min_length=1)


class CustomEntity(BaseModel):
    entity_name: str = Field(min_length=1)
    entity_type: str = Field(default="hardware", min_length=1)
    description: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    file_path: str = Field(default="custom_kg.json", min_length=1)


class CustomRelationship(BaseModel):
    src_id: str = Field(min_length=1)
    tgt_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    keywords: str = Field(default="compatible", min_length=1)
    weight: float = Field(default=1.0, gt=0.0)
    source_id: str = Field(min_length=1)
    file_path: str = Field(default="custom_kg.json", min_length=1)


class CustomKGRequest(BaseModel):
    chunks: list[CustomChunk] = Field(default_factory=list)
    entities: list[CustomEntity] = Field(default_factory=list)
    relationships: list[CustomRelationship] = Field(default_factory=list)


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    query: str = Field(min_length=1)
    mode: QueryMode = "hybrid"
    top_k: int = Field(default=8, ge=1, le=50)
    brand_filter: list[str] = Field(default_factory=list)
    min_score: float = Field(default=0.2, ge=0.0, le=1.0)


def _verify_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    expected = os.getenv("LIGHTRAG_API_KEY", "").strip()
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid X-API-Key")


async def _llm_func(
    prompt: str,
    system_prompt: str | None = None,
    history_messages: list[dict[str, Any]] | None = None,
    **kwargs: Any,
) -> str:
    return await openai_complete_if_cache(
        model=os.environ["LLM_MODEL"],
        prompt=prompt,
        system_prompt=system_prompt,
        history_messages=history_messages or [],
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ["LLM_BASE_URL"],
        **kwargs,
    )


async def _embed_texts(texts: list[str]) -> np.ndarray:
    return await openai_embed.func(
        texts=texts,
        model=os.environ["EMBEDDING_MODEL"],
        api_key=os.getenv("EMBEDDING_API_KEY", "local-embedding-no-key"),
        base_url=os.environ["EMBEDDING_BASE_URL"],
    )


def _create_rag() -> LightRAG:
    working_dir = Path(os.getenv("WORKING_DIR", "/app/data/rag_storage"))
    working_dir.mkdir(parents=True, exist_ok=True)
    dim = int(os.getenv("EMBEDDING_DIM", "1024"))
    max_token_size = int(os.getenv("EMBEDDING_MAX_TOKEN_SIZE", "8192"))
    chunk_token_size = int(os.getenv("CHUNK_TOKEN_SIZE", "700"))
    chunk_overlap = int(os.getenv("CHUNK_OVERLAP_TOKEN_SIZE", "100"))
    embed_fn = EmbeddingFunc(
        embedding_dim=dim,
        max_token_size=max_token_size,
        func=_embed_texts,
        model_name=os.environ["EMBEDDING_MODEL"],
    )
    return LightRAG(
        working_dir=str(working_dir),
        llm_model_func=_llm_func,
        llm_model_name=os.environ["LLM_MODEL"],
        embedding_func=embed_fn,
        chunk_token_size=chunk_token_size,
        chunk_overlap_token_size=chunk_overlap,
        addon_params={"language": os.getenv("SUMMARY_LANGUAGE", "Chinese")},
        cosine_better_than_threshold=float(os.getenv("COSINE_THRESHOLD", "0.2")),
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _RAG
    _RAG = _create_rag()
    await _RAG.initialize_storages()
    try:
        yield
    finally:
        if _RAG is not None:
            await _RAG.finalize_storages()


api = FastAPI(title="Vision KB Embedded LightRAG Service", lifespan=lifespan)


def _require_rag() -> LightRAG:
    if _RAG is None:
        raise HTTPException(status_code=503, detail="LightRAG engine not initialized")
    return _RAG


@api.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "healthy" if _RAG is not None else "starting",
        "mode": "embedded-python-library",
        "llm_model": os.getenv("LLM_MODEL", ""),
        "embedding_model": os.getenv("EMBEDDING_MODEL", ""),
        "embedding_dim": int(os.getenv("EMBEDDING_DIM", "1024")),
        "embedding_max_token_size": int(os.getenv("EMBEDDING_MAX_TOKEN_SIZE", "8192")),
        "chunk_token_size": int(os.getenv("CHUNK_TOKEN_SIZE", "700")),
    }


@api.get("/documents/status_counts", dependencies=[Depends(_verify_api_key)])
async def document_status_counts() -> dict[str, Any]:
    rag = _require_rag()
    counts = await rag.doc_status.get_all_status_counts()
    return {"status_counts": counts}


@api.get("/kg/stats", dependencies=[Depends(_verify_api_key)])
async def kg_stats() -> dict[str, Any]:
    rag = _require_rag()
    graph = await rag.chunk_entity_relation_graph._get_graph()
    nodes = list(graph.nodes())
    return {
        "status": "ok",
        "node_count": len(nodes),
        "edge_count": graph.number_of_edges(),
        "sample_entities": nodes[:15],
    }


@api.post("/documents/text", dependencies=[Depends(_verify_api_key)])
async def insert_text(req: InsertTextRequest) -> dict[str, Any]:
    rag = _require_rag()
    track_id = await rag.ainsert(req.text, file_paths=[req.file_source])
    return {"status": "success", "track_id": track_id, "file_source": req.file_source}


@api.post("/kg/custom", dependencies=[Depends(_verify_api_key)])
async def insert_custom_kg(req: CustomKGRequest) -> dict[str, Any]:
    """零误差直接注入精准实体与兼容/互斥三元组（不经过 LLM 抽取）。"""
    rag = _require_rag()
    await rag.ainsert_custom_kg(req.model_dump())
    return {
        "status": "success",
        "chunks": len(req.chunks),
        "entities": len(req.entities),
        "relationships": len(req.relationships),
    }


def _apply_brand_guardrail(req: QueryRequest) -> str:
    invalid = [b for b in req.brand_filter if not canonical_brand(b)]
    if invalid:
        raise HTTPException(status_code=400, detail=f"包含非标准品牌: {', '.join(invalid)}")
    if not req.brand_filter:
        return "仅基于已知知识图谱与参数事实回答，严禁编造参数或具体金额单价；涉及品牌时只允许以下标准品牌。" + "、".join(ALLOWED_BRANDS)
    allowed = "、".join(canonical_brand(b) or "" for b in req.brand_filter)
    return f"严格限定在以下品牌范围内回答：{allowed}。若知识库无对应记录请明确说明“知识库未收录”，严禁编造。"


@api.post("/query", dependencies=[Depends(_verify_api_key)])
async def query_kg(req: QueryRequest) -> dict[str, Any]:
    rag = _require_rag()
    guardrail_prompt = _apply_brand_guardrail(req)
    param = QueryParam(
        mode=req.mode,
        top_k=req.top_k,
        user_prompt=guardrail_prompt,
        include_references=True,
    )
    answer = await rag.aquery(req.query.strip(), param=param)
    return {
        "status": "ok",
        "mode": req.mode,
        "response": answer if isinstance(answer, str) else str(answer),
        "references": [],
    }


if __name__ == "__main__":
    host = os.getenv("RAG_HOST", "0.0.0.0")
    port = int(os.getenv("RAG_PORT", "9621"))
    uvicorn.run(api, host=host, port=port)
