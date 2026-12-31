"""离线验证发布分区，不依赖真实引擎、服务或客户资料。"""
import asyncio
import json
from dataclasses import replace
from secrets import token_hex
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from rag_service.brands import load_brands
from rag_service.dispatcher import RetrievalDependencies
from rag_service.query_adapter import create_query_router
from rag_service.retrieval_api import RetrievalAccess, create_retrieval_router
from rag_service import manual_index as mi
from rag_service.catalog import QueryContext
from rag_service.lightrag_adapter import GraphError
from rag_service.published import PublishedRows, _build
from scripts.build_manual_index import insert

CTX = QueryContext("sample", frozenset({"guide"}), "batch")
INDEX = mi.Index(index_generation="gen", workspace="manual_test")
BODY = "安装支架位于左侧。"


def rows(**changes: object) -> PublishedRows:
    text = dict(chunk_id="one", document_id="guide", title="支架手册", doc_type="manual", version="v1",
                body=BODY, section_path="安装位置", page_from=2, brand_id=None, category_id=None,
                anchor="图 2", case_id=None)
    return PublishedRows((text | changes, text | dict(chunk_id="two", anchor="图 3")), ())


def snapshot(root: Path, monkeypatch: pytest.MonkeyPatch,
             data: PublishedRows | None = None) -> mi.ManualIndex:
    monkeypatch.setenv("VISION_BGE_DEPLOYMENT", "test")
    monkeypatch.setattr(mi, "version", lambda name: "test")
    folder = root / INDEX.workspace
    folder.mkdir()
    sources = mi.originals(_build(data or rows(), CTX).knowledge, CTX, "guide")
    body = next(iter(sources.values()))
    vectors = {"embedding_dim": 1024, "data": [{"__id__": "chunk", "content": body}]}
    for name, value in [("vdb_chunks", vectors), ("kv_store_doc_status", {}),
                       ("kv_store_text_chunks", {"chunk": {"content": body}})]:
        (folder / (name + ".json")).write_text(json.dumps(value))
    meta = mi.Manifest(index=INDEX, document="guide", batch="batch", engine="test", deployment="test",
                       chunks={"chunk": list(sources)}, files=mi.fingerprints(folder))
    (root / "sources.json").write_text(meta.model_dump_json(), encoding="utf8")
    return mi.ManualIndex(root)


@pytest.mark.parametrize("change", [{"body": "修改"}, {"anchor": "图 4"}, {"page_from": 3},
                                     {"section_path": "修订"}, {"chunk_id": "new"}])
def test_changed_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, str]) -> None:
    index = snapshot(tmp_path, monkeypatch)
    assert index.bind(CTX, _build(rows(**change), CTX).knowledge) is None


def test_permits_before_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    index = snapshot(tmp_path, monkeypatch)
    catalog = _build(rows(), CTX).knowledge
    reader = Mock(return_value=dict(status="success", metadata={}, data={"chunks": [
        {"chunk_id": "chunk", "content": BODY}]}))
    monkeypatch.setattr(index, "query", reader)
    members = index.partition.members
    for ctx in [QueryContext("req", CTX.scopes, "old"), QueryContext("req", frozenset({"else"}), CTX.batch)]:
        assert index.bind(ctx, catalog) is None
    with pytest.raises(GraphError):
        index.channel.candidates("支架", CTX, frozenset([next(iter(members))]))
    reader.assert_not_called()
    assert index.bind(CTX, catalog) is index.channel
    items, damaged = index.channel.candidates("支架", CTX, members)
    assert not damaged and {item.source.anchor for item in items} == {"图 2", "图 3"}
    reader.assert_called_once()


def test_damaged_partition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    index = snapshot(tmp_path, monkeypatch)
    folder = tmp_path / INDEX.workspace
    with pytest.raises(ValueError):
        mi.verify_members(folder, {})
    (folder / "vdb_chunks.json").write_text("{}")
    with pytest.raises(ValueError):
        mi.load(index.root)


@pytest.mark.parametrize("status", ["processed", "failed"])
def test_document_status(status: str) -> None:
    rag = Mock()
    sources = mi.originals(_build(rows(), CTX).knowledge, CTX, "guide")
    rag.ainsert = AsyncMock()
    rag.aget_docs_by_ids = AsyncMock(return_value={"doc-" + mi.digest(BODY):
                                                 dict(status=status, chunks_list=["chunk"])})
    rag.text_chunks.get_by_id = AsyncMock(return_value={"content": BODY})
    if status == "failed":
        with pytest.raises(RuntimeError):
            asyncio.run(insert(rag, sources))
    else:
        assert set(asyncio.run(insert(rag, sources))["chunk"]) == set(sources)
    rag.ainsert.assert_awaited_once()


QUESTION = "手册中相机安装位置在哪里"
TARGET = "【测试】通过相机尺寸图查看外形和安装位置。"
OTHER = "【测试】相机安装位置在检查台右侧。"


def client_for(data: PublishedRows, index: mi.ManualIndex | None) -> httpx.AsyncClient:
    ctx = replace(CTX, scopes=frozenset({"guide", "otherguide"}))
    catalog = _build(data, ctx).knowledge
    key = token_hex(24)

    def dependencies(context: QueryContext) -> RetrievalDependencies:
        graph = index.bind(context, catalog) if index else None
        assert not index or graph is index.channel
        return RetrievalDependencies(brands=load_brands(), knowledge=catalog, graph=graph)

    access = RetrievalAccess(service_key=lambda: key, context=lambda: ctx, dependencies=dependencies)
    app = FastAPI()
    app.include_router(create_query_router(access))
    app.include_router(create_retrieval_router(access))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"X-API-Key": key})


@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("route,filters", [
    (route, filters) for route in ("/retrieve", "/query")
    for filters in ({"question": "V2.0" + QUESTION}, {"brand_filter": ["巴斯勒"]})
] + [("/retrieve", {"category_ids": ["linescancamera"]})])
def test_manual_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str,
                        filters: dict[str, object], second: bool) -> None:
    first = rows(version="test-1", body=TARGET).texts[0]
    other = dict(first, document_id="otherguide", chunk_id="otherguide_2", version="V2.0",
                 brand_id="basler", category_id="linescancamera", page_from=6, anchor="图 8", body=OTHER)
    data = PublishedRows((first, other) if second else (first,), ())
    index = snapshot(tmp_path, monkeypatch, data)
    spy = Mock(side_effect=AssertionError)
    monkeypatch.setattr(index, "query", spy)

    async def post(enabled: mi.ManualIndex | None) -> httpx.Response:
        body = {"question": QUESTION} | filters
        if route == "/query":
            body["query"] = body.pop("question")
        async with client_for(data, enabled) as client:
            return await client.post(route, json=body)

    results = []
    for enabled in (None, index):
        response = asyncio.run(post(enabled))
        payload = response.json()
        state = payload.get("retrieval_status", payload["status"])
        result = payload["parts"][0]["result"] if payload.get("parts") else payload
        answer = result.get("answer", result.get("response"))
        refs = result.get("evidence", result.get("references", []))
        results.append((response.status_code, state, answer, refs, result.get("warnings")))
    spy.assert_not_called()
    assert results[0] == results[1]
    code, state, answer, refs, _ = results[0]
    assert (code, state) == (200, "ok" if second else "no_match")
    assert TARGET not in answer
    if second:
        ref, = refs
        assert OTHER in answer and ref["document_id"] == "otherguide" and ref["revision"] == "V2.0"
        assert (ref["evidence_id"], ref["page"], ref["anchor"]) == ("otherguide_2", 6, "图 8")
    else:
        assert not refs


@pytest.mark.parametrize("failure", [False, True])
def test_applicable_manual_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: bool) -> None:
    data = PublishedRows((rows(version="V2.0", body=TARGET, brand_id="basler",
                               category_id="linescancamera").texts[0],), ())
    index = snapshot(tmp_path, monkeypatch, data)
    spy = Mock(return_value=dict(status="success", metadata={}, data={"chunks": [
        {"chunk_id": "chunk", "content": TARGET}]}), side_effect=TimeoutError if failure else None)
    monkeypatch.setattr(index, "query", spy)

    async def post() -> httpx.Response:
        async with client_for(data, index) as client:
            return await client.post("/retrieve", json={"question": "V2.0手册中机身外观如何查阅",
                                                       "brand_filter": ["巴斯勒"], "category_ids": ["linescancamera"]})

    response = asyncio.run(post())
    spy.assert_called_once()
    if failure:
        assert response.status_code == 503 and response.json()["error_code"] == "unavailable"
    else:
        assert response.status_code == 200 and response.json()["status"] == "ok"
        hit = response.json()["parts"][0]["result"]
        assert hit["fragments"][0]["match"] == "graph" and hit["evidence"][0]["quote"] == TARGET
