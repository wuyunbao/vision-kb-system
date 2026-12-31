"""仅替换 HTTP 传输。测试目录与 RAG 实现无依赖。"""
import json
import secrets
from typing import Any
from unittest.mock import Mock

import httpx
import pytest

from mcp_server import retrieval_client as client

KEY = secrets.token_hex()
OLD = dict(status="ok", mode="hybrid", response="历史回答", references=[])
REF = dict(number=1, evidence_id="src", document_id="doc", title="FAQ.md", revision="V2.1", anchor="段1", page=None)
NEW = dict(status="ok", retrieval_status="ok", mode="hybrid", response="A[10] D:18.9°, H:15.1° [1]",
           references=[REF], missing_fields=[], warnings=[], message="", request_id="business", error_code=None)


@pytest.fixture()
def port(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setenv("LIGHTRAG_BASE_URL", "http://test.invalid/")
    monkeypatch.setenv("LIGHTRAG_API_KEY", KEY)
    monkeypatch.setenv("LIGHTRAG_TIMEOUT_SECONDS", "3")
    factory = httpx.Client
    handler = Mock(return_value=httpx.Response(200, json=OLD))
    monkeypatch.setattr(httpx, "Client", lambda **kw: factory(transport=httpx.MockTransport(handler), **kw))
    return handler


@pytest.mark.parametrize("mode", ["local", "global", "hybrid", "naive", "mix"])
@pytest.mark.parametrize("k,expected", [(-1, 1), (1, 1), (8, 8), (50, 50), (51, 50)])
def test_old(port: Mock, mode: str, k: int, expected: int) -> None:
    port.return_value = httpx.Response(200, json=dict(OLD, mode=mode))
    assert client.search("  问题  ", mode, k) == dict(status="ok", answer="历史回答", mode=mode,
                                                  references=[], message="知识图谱检索完成")
    port.assert_called_once()
    req = port.call_args.args[0]
    assert req.method == "POST" and str(req.url) == "http://test.invalid/query"
    assert req.headers["X-API-Key"] == KEY
    assert json.loads(req.content) == dict(query="问题", mode=mode, top_k=expected)


@pytest.mark.parametrize("field,value", [
    ("BASE_URL", ""), ("BASE_URL", "bad"), ("BASE_URL", "file:///folder"), ("BASE_URL", "http://user:pwd@x"),
    ("TIMEOUT_SECONDS", "abc"), ("TIMEOUT_SECONDS", "nan"), ("TIMEOUT_SECONDS", "inf"),
    ("TIMEOUT_SECONDS", "0"), ("TIMEOUT_SECONDS", "-3"),
])
def test_config(port: Mock, monkeypatch: pytest.MonkeyPatch, field: str, value: str) -> None:
    monkeypatch.setenv("LIGHTRAG_"+field, value)
    assert client.search("问题", "mix", 1)["error_code"] == "unavailable"
    port.assert_not_called()


@pytest.mark.parametrize("status,code", [
    (400, "invalid_request"), (401, "access_denied"), (403, "access_denied"), (413, "invalid_request"),
    (415, "invalid_request"), (422, "invalid_request"), (500, "internal"), (503, "unavailable"), (504, "timeout"),
])
def test_http(port: Mock, status: int, code: str) -> None:
    port.return_value = httpx.Response(status, text=KEY)
    out = client.search("问题", "hybrid", 8)
    assert out["status"] == "error" and out["error_code"] == code and KEY not in repr(out)
    port.assert_called_once()


@pytest.mark.parametrize("error,code", [(httpx.ConnectError, "unavailable"), (httpx.ReadTimeout, "timeout")])
def test_error(port: Mock, error: type[Exception], code: str) -> None:
    port.side_effect = error(KEY)
    assert client.search("问题", "hybrid", 8) == client.failure(code)
    port.assert_called_once()


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"null", b'"json"', b'{"mode":"mix","mode":"hybrid"}'])
def test_invalid_json(port: Mock, body: bytes) -> None:
    port.return_value = httpx.Response(200, content=body)
    assert client.search("问题", "hybrid", 1) == client.failure("invalid_response")


@pytest.mark.parametrize("key", NEW)
def test_missing(port: Mock, key: str) -> None:
    data = NEW.copy()
    del data[key]
    port.return_value = httpx.Response(200, json=data)
    assert client.search("问题", "hybrid", 1) == client.failure("invalid_response")


@pytest.mark.parametrize("key", REF)
def test_missing_ref(port: Mock, key: str) -> None:
    ref = REF.copy()
    del ref[key]
    port.return_value = httpx.Response(200, json=dict(NEW, references=[ref]))
    assert client.search("问题", "hybrid", 1) == client.failure("invalid_response")


@pytest.mark.parametrize("change", [
    dict(mode="mix"), dict(response=" "), dict(references=[]), dict(warnings="提示"), dict(error_code="timeout"),
    dict(status="clarify"), dict(retrieval_status="no_match"), dict(missing_fields=["private"]),
    dict(missing_fields=["model"]), dict(extra=True), dict(message=None), dict(references=[REF, REF]),
    dict(references=[dict(REF, number=2)]), dict(references=[dict(REF, page=0)]),
    dict(references=[dict(REF, number=True)]), dict(references=[dict(REF, path="raw")]),
    dict(references=[dict(REF, anchor="D:/synthetic/private.csv")]), dict(references=[dict(REF, title="/tmp/a.png")]),
    dict(warnings=["https://private.invalid/a?signature=x"]), dict(message="authorization: private"),
    dict(response="Traceback (most recent call last) [1]"), dict(response="iVBORw0KGgo [1]"),
    dict(response=KEY+" [1]"), dict(response="未提供标记"), dict(references=[REF]*11),
])
def test_bad_wire(port: Mock, change: dict[str, Any]) -> None:
    port.return_value = httpx.Response(200, json={**NEW, **change})
    assert client.search("问题", "hybrid", 1) == client.failure("invalid_response")


def test_valid(port: Mock) -> None:
    port.return_value = httpx.Response(200, json=NEW)
    out = client.search("问题", "hybrid", 8)
    assert out["answer"] == NEW["response"] and out["message"] == "" and out["references"] == [REF]


def test_error_wire(port: Mock) -> None:
    data = dict(NEW, status="error", retrieval_status="error", error_code="timeout", response=KEY, references=[])
    port.return_value = httpx.Response(200, json=data)
    out = client.search("问题", "hybrid", 8)
    assert out["error_code"] == "timeout" and out["retrieval_status"] == "error" and KEY not in repr(out)


def test_http_error_wire(port: Mock) -> None:
    data = dict(NEW, status="error", retrieval_status="error", error_code="access_denied", response=KEY, references=[])
    port.return_value = httpx.Response(403, json=data)
    out = client.search("问题", "hybrid", 8)
    assert out == dict(client.failure("access_denied"), retrieval_status="error")


@pytest.mark.parametrize("field", ["warnings", "missing_fields", "retrieval_status", "request_id", "error_code", "message"])
def test_no_downgrade(port: Mock, field: str) -> None:
    port.return_value = httpx.Response(200, json={**OLD, field: NEW[field]})
    assert client.search("问题", "hybrid", 8) == client.failure("invalid_response")
