"""正式应用的进程内 ASGI 闭环，不加载真实模型或存储。"""
import asyncio
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import test_image_read as sample
import test_retrieval_composite as catalog
import test_retrieval_service as service
from mcp_server.image_display import manifest
from mcp_server.image_retrieval_contracts import ImageQuery
from mcp_server.image_retrieval_conversion import convert
from rag_service.image_access import ImageAccess, ImageKey, MemoryImages
from rag_service.request_context import Grant, current_context, current_identity

URL = "/images/read"
SECOND = ImageKey(asset_id=sample.KEY.asset_id, revision="V2")


def test_image_http(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP"}}
    env["WORKING_DIR"] = str(tmp_path)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   env=env, cwd=ROOT, timeout=90, check=True)


def _app(f: sample.Fixture) -> FastAPI:
    from rag_service.server import api, create_app

    service._schema(api)
    service._schema(create_app())
    assert URL not in create_app(f.access, unified_query=True).openapi()["paths"]
    assert f.access.policy
    with pytest.raises(ValueError):
        create_app(images=f.images)
    with pytest.raises(ValueError):
        create_app(f.access, images=f.images)
    with pytest.raises(ValueError):
        create_app(replace(f.access, policy=replace(f.access.policy, require_chat=False)),
                   unified_query=True, images=f.images)
    app = create_app(replace(f.access, dependencies=lambda ctx: catalog.DEPS), unified_query=True, images=f.images)
    spec = app.openapi()["paths"]
    assert set(spec) == set(service.ROUTES) | {URL}
    post = spec[URL]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["required"]) == set(schema["properties"]) == {"asset_id", "revision"}
    assert not schema["additionalProperties"]
    assert set(post["responses"]["200"]["content"]) == {"image/png", "image/jpeg"}
    return app


async def _workflow(client: httpx.AsyncClient, f: sample.Fixture) -> None:
    q = ImageQuery(question=catalog.LAMP)
    result = await client.post("/retrieve", headers=sample.headers(), json=q.model_dump(exclude_none=True))
    assert result.status_code == 200
    image = convert(result.json(), result.headers["X-Retrieval-Trace"], q)
    ref, = manifest(image).images
    key = ImageKey(asset_id=ref.asset_id, revision=ref.revision)
    assert key == sample.KEY
    for version, data, mime in [(key, sample.PNG, "image/png"), (SECOND, sample.JPEG, "image/jpeg"),
                                (key, sample.PNG, "image/png")]:
        headers = sample.headers()
        response = await client.post(URL, json=version.model_dump(), headers=headers)
        assert response.status_code == 200 and response.content == data
        assert response.headers["content-type"] == mime
        assert response.headers["x-vision-authorized"] == (
            headers["X-Vision-Delegation"] + "." + response.headers["x-retrieval-trace"])
        assert response.headers["x-retrieval-trace"] == f.audit.call_args.args[0].correlation_id
    for grant in (None, Grant(sample.GRANT.scopes, "changed"), Grant(frozenset({"other"}), "batch")):
        f.grant.return_value = grant
        denied = await client.post(URL, json=key.model_dump(), headers=sample.headers())
        assert denied.status_code == 403
    f.grant.return_value = sample.GRANT
    for data in [dict(asset_id="absent", revision="sample"), dict(asset_id="mal1", revision="old")]:
        missing = await client.post(URL, json=data, headers=sample.headers())
        assert missing.status_code == denied.status_code
        assert missing.json() | {"request_id": None} == denied.json() | {"request_id": None}
    assert f.reader.read.call_count == 3


async def _concurrent(client: httpx.AsyncClient, f: sample.Fixture) -> None:
    pairs = [("alice", "chat1"), ("bob", "chat2"), ("alice", "chat2"), ("bob", "chat1")] * 5
    permitted = {pairs[0]: sample.PNG, pairs[1]: sample.JPEG}
    calls = [client.post(URL, headers=sample.headers(user, chat),
                         json=(SECOND if chat == "chat2" else sample.KEY).model_dump()) for user, chat in pairs]
    responses = await asyncio.gather(*calls)
    traces = set()
    for pair, res in zip(pairs, responses):
        traces.add(res.headers["x-retrieval-trace"])
        if pair in permitted:
            assert res.status_code == 200 and res.content == permitted[pair]
        else:
            assert res.status_code == 403
    assert len(traces) == len(pairs)
    assert traces == {c.args[0].correlation_id for c in f.audit.call_args_list[-len(pairs):]}
    assert current_identity() is current_context() is None


async def _exercise() -> None:
    engine = service._engine()
    first = sample.row().model_copy(update={"link_id": "l_mal_1", "evidence_id": "arealight_2"})
    second = sample.row(sample.JPEG, SECOND, media="image/jpeg")
    bob = second.model_copy(update={"user": "bob", "conversation": "chat2"})
    records = {sample.KEY: (first,), SECOND: (second, bob)}
    memory = MemoryImages(records, {("batch", sample.KEY): sample.PNG, ("batch", SECOND): sample.JPEG})
    f = sample.Fixture(())
    f.reader = Mock(spec=MemoryImages, wraps=memory)
    f.images = ImageAccess(f.reader)
    app = _app(f)
    async with service._client(app) as client:
        await _workflow(client, f)
        await _concurrent(client, f)
        records[sample.KEY] = (first.model_copy(update={"active": False}),)
        retired = await client.post(URL, headers=sample.headers(), json=sample.KEY.model_dump())
        assert retired.status_code == 403 and f.reader.read.call_count == 13
    assert f.audit.call_count == 30
    assert all(c.args[0].endpoint == URL for c in f.audit.call_args_list[1:])
    engine.assert_not_called()


if __name__ == "__main__":
    asyncio.run(_exercise())
