"""机器视觉知识图谱可控引擎服务（Python 内嵌 lightrag-hku + FastAPI）。

设计目的（拆盒模式）：
- 替代官方黑盒镜像，直接通过 Python API 掌控 LightRAG；
- 支持 /kg/custom 直接调用 ainsert_custom_kg() 零误差批量注入品牌/型号/接口与兼容互斥三元组；
- 支持 /query 查询前后的 14 品牌护栏与重排置信度阈值扩展钩子；
- 完全兼容 mcp_server (/query) 与 admin_panel (/documents/text) 的 HTTP 协议。
"""

from __future__ import annotations

from importlib.util import find_spec
import os
import sys
from collections.abc import AsyncIterator
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from lightrag import LightRAG, QueryParam
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc
from pydantic import BaseModel, ConfigDict, Field

if not __package__:
    # 直接运行 server.py 时，解释器的搜索路径仅包含包目录。
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rag_service.brands import BrandConfigError, load_brands
from rag_service.catalog import QueryContext
from rag_service.dispatcher import RetrievalDependencies
from rag_service.image_access import ImageAccess
from rag_service.image_read_api import create_image_router
from rag_service.query_adapter import QueryMode as QueryMode, QueryRequest, create_query_router
from rag_service.retrieval_api import RetrievalAccess, create_retrieval_router, reject_legacy_delegation
from rag_service.request_context import delegated

ALLOWED_BRANDS = tuple(item.canonical for item in load_brands().config.brands)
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
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    global _RAG
    _RAG = _create_rag()
    await _RAG.initialize_storages()
    try:
        yield
    finally:
        if _RAG is not None:
            await _RAG.finalize_storages()


_legacy = APIRouter()
_old_query = APIRouter()


def _require_rag() -> LightRAG:
    if _RAG is None:
        raise HTTPException(status_code=503, detail="LightRAG engine not initialized")
    return _RAG


@_legacy.get("/health")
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


@_legacy.get("/documents/status_counts", dependencies=[Depends(_verify_api_key)])
async def document_status_counts() -> dict[str, Any]:
    rag = _require_rag()
    counts = await rag.doc_status.get_all_status_counts()
    return {"status_counts": counts}


@_legacy.get("/kg/stats", dependencies=[Depends(_verify_api_key)])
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


@_legacy.post("/documents/text", dependencies=[Depends(_verify_api_key)])
async def insert_text(req: InsertTextRequest) -> dict[str, Any]:
    rag = _require_rag()
    track_id = await rag.ainsert(req.text, file_paths=[req.file_source])
    return {"status": "success", "track_id": track_id, "file_source": req.file_source}


@_legacy.post("/kg/custom", dependencies=[Depends(_verify_api_key)])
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
    try:
        index = load_brands()
    except BrandConfigError:
        raise HTTPException(status_code=503, detail="品牌配置不可用") from None
    try:
        if (Path(__file__).resolve().parents[1] / "mcp_server" / "brand_catalog.py").is_file():
            from mcp_server import brand_catalog as catalog
        elif find_spec("brand_catalog") is not None:
            import brand_catalog as catalog
        elif os.getenv("TERMINOLOGY_PATH"):
            raise ValueError
        else:
            catalog = None
        if catalog is None:
            names = [index.resolve(value).canonical for value in req.brand_filter]
        else:
            # 旧接口沿用团队默认文件和别名，不向发布检索的品牌索引追加术语。
            configured = os.getenv("TERMINOLOGY_PATH")
            if configured and Path(configured).resolve() != catalog._PATH.resolve():
                raise ValueError
            if set(catalog.ALLOWED_BRANDS) != index.canonical_names:
                raise ValueError
            names = [catalog.canonical_brand(value) for value in req.brand_filter]
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(status_code=503, detail="团队品牌配置不可用或不一致") from None
    if None in names:
        raise HTTPException(status_code=400, detail="品牌为空、未收录或存在歧义")
    if not req.brand_filter:
        return "仅基于已知知识图谱与参数事实回答，严禁编造参数或具体金额单价；涉及品牌时只允许以下标准品牌。" + "、".join(sorted(index.canonical_names))
    allowed = "、".join(name for name in names if name)
    return f"严格限定在以下品牌范围内回答：{allowed}。若知识库无对应记录请明确说明“知识库未收录”，严禁编造。"


def _extract_references_from_answer(answer: str) -> tuple[str, list[dict[str, str]]]:
    """解析 LightRAG 返回文本末尾的 References 引用段，结构化输出文档名/来源路径。"""
    refs: list[dict[str, str]] = []
    match = re.search(r"(?:^|\n)#{1,4}\s*References\s*\n([\s\S]+)$", answer, flags=re.IGNORECASE)
    if not match:
        return answer, refs
    ref_block = match.group(1)
    for line in ref_block.splitlines():
        cleaned = line.strip()
        m = re.match(r"^[-*•]?\s*\[?(\d+)\]?\s*[:.]?\s*(.+)$", cleaned)
        if m:
            refs.append({"reference_id": m.group(1), "file_path": m.group(2).strip()})
    return answer[:match.start()].strip() or answer, refs


@_old_query.post("/query", dependencies=[Depends(_verify_api_key)], response_model=dict[str, Any])
async def query_kg(req: QueryRequest, request: Request) -> dict[str, Any] | Response:
    if delegated(request):
        return await reject_legacy_delegation(request.app.state.retrieval_audit)
    rag = _require_rag()
    guardrail_prompt = _apply_brand_guardrail(req)
    expanded_query, normalized_terms = req.query.strip(), []
    if (Path(__file__).resolve().parents[1] / "mcp_server" / "brand_catalog.py").is_file():
        from mcp_server.brand_catalog import expand_query_terms
        expanded_query, normalized_terms = expand_query_terms(expanded_query)
    elif find_spec("brand_catalog") is not None:
        from brand_catalog import expand_query_terms
        expanded_query, normalized_terms = expand_query_terms(expanded_query)
    param = QueryParam(
        mode=req.mode,
        top_k=req.top_k,
        user_prompt=guardrail_prompt,
        include_references=True,
    )
    raw_answer = await rag.aquery(expanded_query, param=param)
    text_answer = raw_answer if isinstance(raw_answer, str) else str(raw_answer)
    text_answer, references = _extract_references_from_answer(text_answer)
    # 兜底：若模型未按 Markdown References 段输出，调用 aquery_data/chunks_vdb 提取 Top 来源路径
    if not references and getattr(rag, "chunks_vdb", None) is not None:
        try:
            hits = await rag.chunks_vdb.query(expanded_query, top_k=min(req.top_k, 6))
            seen: set[str] = set()
            for idx, h in enumerate(hits or [], start=1):
                fp = str(h.get("file_path") or h.get("full_doc_id") or "").strip()
                score = float(h.get("distance") or h.get("score") or 1.0)
                if fp and fp not in seen and score >= req.min_score:
                    seen.add(fp)
                    references.append({
                        "reference_id": str(idx),
                        "file_path": fp,
                        **({"chunk_id": h["id"]} if isinstance(h.get("id"), str) else {}),
                        "snippet": str(h.get("content") or "")[:160],
                    })
        except Exception:  # noqa: BLE001 - 溯源降级不影响主回答
            pass
    return {
        "status": "ok",
        "mode": req.mode,
        **({"normalized_terms": normalized_terms} if normalized_terms else {}),
        "response": text_answer,
        "references": [dict(ref, file_path=re.split(r"[/\\\\]", ref["file_path"])[-1]) for ref in references[:10]],
    }


def _published_health() -> dict[str, str]:
    return {"status": "healthy", "mode": "published"}


def create_app(access: RetrievalAccess | None = None, *, unified_query: bool = False,
               images: ImageAccess | None = None, published_only: bool = False) -> FastAPI:
    """装配服务级提供器，用户身份仍由受信端口逐请求解析。"""
    configured = access if access is not None else RetrievalAccess()
    if configured.policy is not None and unified_query is not True:
        raise ValueError("启用可信委托必须同时启用统一查询，禁止保留无身份的旧查询路径")

    def resolve(ctx: QueryContext) -> RetrievalDependencies | None:
        if configured.dependencies is None:
            return None
        # 在授权后读取发布文件，配置失败只影响本次检索，不阻断旧引擎生命周期。
        brands = load_brands()
        deps = configured.dependencies(ctx)
        return replace(deps, brands=brands) if isinstance(deps, RetrievalDependencies) else None

    if published_only:
        if not unified_query or configured.policy is None or images is None or not configured.dependencies:
            raise ValueError("发布视图入口缺少授权或检索依赖")
        app = FastAPI(title="Vision KB Published Retrieval")
        app.add_api_route("/health", _published_health, methods=["GET"])
    else:
        app = FastAPI(title="Vision KB Embedded LightRAG Service", lifespan=lifespan)
        app.include_router(_legacy)
    bound = replace(configured, dependencies=resolve)
    app.state.retrieval_audit = bound.audit
    app.include_router(create_query_router(bound) if unified_query is True else _old_query)
    app.include_router(create_retrieval_router(bound))
    if images is not None:
        app.include_router(create_image_router(bound, images))
    return app


api = create_app()


if __name__ == "__main__":
    host = os.getenv("RAG_HOST", "0.0.0.0")
    port = int(os.getenv("RAG_PORT", "9621"))
    uvicorn.run(api, host=host, port=port)
