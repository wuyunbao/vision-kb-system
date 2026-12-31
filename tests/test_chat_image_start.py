"""同源代理只允许显式配置独立服务，未配置时禁止回退。"""
import secrets

import pytest

from mcp_server.image_proxy import PATH
from mcp_server.image_proxy_start import create


@pytest.mark.parametrize("fault", ["missing", "same_key", "same_base", "query", "valid"])
def test_proxy_factory(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    key = secrets.token_hex(32)
    chat = "https://chat.example.invalid"
    monkeypatch.setenv("VISION_CHAT_URL", chat)
    monkeypatch.setenv("LIGHTRAG_BASE_URL", "https://rag.example.invalid")
    monkeypatch.setenv("LIGHTRAG_API_KEY", key)
    monkeypatch.setenv("VISION_RAG_TOKEN", secrets.token_hex(32))
    if fault == "missing":
        monkeypatch.delenv("VISION_CHAT_URL")
    elif fault == "same_key":
        monkeypatch.setenv("VISION_RAG_TOKEN", key)
    elif fault == "same_base":
        monkeypatch.setenv("LIGHTRAG_BASE_URL", chat)
    elif fault == "query":
        monkeypatch.setenv("VISION_CHAT_URL", chat + "?value=" + key)
    else:
        assert [(route.path, route.methods) for route in create().routes] == [(PATH, {"POST"})]
        return
    with pytest.raises(RuntimeError) as caught:
        create()
    assert key not in str(caught.value) and chat not in str(caught.value)
