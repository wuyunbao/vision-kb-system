"""启动配置错误必须在访问数据库、创建委托前被拒绝。"""
import json
from pathlib import Path
import secrets

import pytest

from mcp_server.retrieval_identity import published_policy
from rag_service.published_start import _grants, create


def test_missing_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_READ_DSN", raising=False)
    with pytest.raises(RuntimeError, match="VISION_READ_DSN"):
        create()


@pytest.mark.parametrize("fault", ["empty", "duplicate", "scope", "identity"])
def test_invalid_grants(tmp_path: Path, fault: str) -> None:
    path = tmp_path / "grants.json"
    row = dict(user="user", conversation="chat", scopes=["variant"])
    path.write_text(json.dumps([row]), encoding="utf8")
    grants = _grants(path, "batch")
    assert grants["user", "chat"].scopes == {"variant"} and ("user", "other") not in grants
    cases = {"empty": [], "duplicate": [row, row], "scope": [dict(row, scopes=[])],
             "identity": [dict(row, conversation="")]}
    path.write_text(json.dumps(cases[fault]), encoding="utf8")
    with pytest.raises(RuntimeError, match="VISION_GRANTS_FILE"):
        _grants(path, "batch")


def test_distinct_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    token = secrets.token_hex(32)
    for key in ("VISION_MCP_TOKEN", "VISION_RAG_TOKEN", "LIGHTRAG_API_KEY"):
        monkeypatch.setenv(key, token)
    with pytest.raises(RuntimeError, match="VISION_MCP_TOKEN"):
        published_policy()
    monkeypatch.setenv("VISION_MCP_TOKEN", secrets.token_hex(32))
    monkeypatch.setenv("VISION_RAG_TOKEN", secrets.token_hex(32))
    monkeypatch.delenv("LIGHTRAG_BASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="LIGHTRAG_BASE_URL"):
        published_policy()
