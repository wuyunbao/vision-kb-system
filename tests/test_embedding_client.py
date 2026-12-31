"""仅使用内存 HTTP 传输，不连接运行中的服务。"""

import json

import httpx
import pytest
from pydantic import ValidationError

from rag_service.embedding_client import EmbeddingClient, EmbeddingConfig, EmbeddingError


def config(path: str = "") -> EmbeddingConfig:
    return EmbeddingConfig(base_url="http://embedding" + path, model="test-model", dimension=2,
                           deployment="fixture", timeout=3, batch_size=2)


class Stub:
    def __init__(self, fault: str = "") -> None:
        self.calls: list[str] = []
        self.fault = fault

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req.url.path)
        fault = self.fault
        if fault == "timeout":
            raise httpx.ReadTimeout("private")
        if fault == "http":
            return httpx.Response(503, text="private")
        if req.url.path == "/health":
            return httpx.Response(200, json=dict(status="loading" if fault == "loading" else "ok",
                                  model="wrong" if fault == "health" else "test-model",
                                  dim=3 if fault == "dim" else 2))
        if req.url.path == "/v1/models":
            return httpx.Response(200, json=dict(object="list", data=[
                dict(id="wrong" if fault == "models" else "test-model", object="model")]))
        body = json.loads(req.content)
        assert body["model"] == "test-model" and body["dimensions"] == 2
        assert body["encoding_format"] == "float" and len(body["input"]) <= 2
        rows = [dict(object="embedding", index=i, embedding=[int(t), 1]) for i, t in enumerate(body["input"])]
        if fault == "missing":
            rows.pop()
        if fault == "extra":
            rows.append(rows[0])
        if fault == "no_index":
            del rows[0]["index"]
        if fault.startswith("index:"):
            rows[0]["index"] = json.loads(fault[6:])
        if fault.startswith("vec:"):
            rows[0]["embedding"] = json.loads(fault[4:])
        result = dict(object="list", model="wrong" if fault == "echo" else "test-model", data=rows[::-1])
        return httpx.Response(200, text="private" if fault == "json" else json.dumps({} if fault == "schema" else result))


@pytest.mark.parametrize("path", ["", "/", "/v1", "/v1/"])
def test_batches(path: str) -> None:
    stub = Stub()
    client = EmbeddingClient(config(path), httpx.MockTransport(stub))
    assert client.encode(()) == () and not stub.calls
    assert client.encode(("1", "2", "3")) == ((1, 1), (2, 1), (3, 1))
    assert stub.calls == ["/health", "/v1/models", "/v1/embeddings", "/v1/embeddings"]
    assert client.encode(("4",)) == ((4, 1),)


@pytest.mark.parametrize("fault", [
    "loading", "health", "models", "dim", "echo", "missing", "extra", "no_index",
    "index:1", "index:-1", "index:2", "index:true", "index:0.0", "vec:[]", "vec:[1]",
    "vec:[1,2,3]", "vec:[0,0]", "vec:[true,1]", 'vec:["1",1]', "vec:[NaN,1]",
    "vec:[Infinity,1]", "vec:[-Infinity,1]", "vec:null", "timeout", "http", "json", "schema",
])
def test_invalid(fault: str) -> None:
    stub = Stub(fault)
    client = EmbeddingClient(config(), httpx.MockTransport(stub))
    with pytest.raises(EmbeddingError) as error:
        client.encode(("1", "2"))
    assert "private" not in str(error.value) and "http" not in str(error.value)
    if fault in {"loading", "health", "models", "dim"}:
        assert "/v1/embeddings" not in stub.calls


@pytest.mark.parametrize("url", ["https://example.com", "http://user:pass@embedding", "http://embedding/v1/v1",
                                 "file:///private", "http://embedding?key=test"])
def test_reject_external_config(url: str) -> None:
    with pytest.raises(ValidationError):
        EmbeddingConfig(**{**config().model_dump(), "base_url": url})
