"""MCP 可选 API Key 鉴权与 CORS 响应头单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
import server as mcp_server  # noqa: E402


def test_mcp_cors_preflight_allows_post_delete_and_exposes_session_id(monkeypatch) -> None:
    monkeypatch.delenv("MCP_API_KEY", raising=False)
    client = TestClient(mcp_server.api)
    resp = client.options(
        "/mcp",
        headers={
            "Origin": "https://workbuddy.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type, Mcp-Session-Id",
        },
    )
    assert resp.status_code == 200
    allow_methods = resp.headers.get("access-control-allow-methods", "")
    assert "POST" in allow_methods and "DELETE" in allow_methods


def test_mcp_api_key_guard_blocks_unauthorized_and_allows_valid(monkeypatch) -> None:
    monkeypatch.setenv("MCP_API_KEY", "test-workbuddy-key")
    with TestClient(mcp_server.api) as client:
        assert client.get("/health").status_code == 200

        unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert unauth.status_code == 401

        wrong = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wrong-key"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert wrong.status_code == 401

        ok_bearer = client.post(
            "/mcp",
            headers={
                "Origin": "https://workbuddy.example.com",
                "Authorization": "Bearer test-workbuddy-key",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "workbuddy-test", "version": "1.0"},
                },
            },
        )
        assert ok_bearer.status_code != 401
        assert "mcp-session-id" in ok_bearer.headers.get("access-control-expose-headers", "").lower()

        ok_x_api_key = client.post(
            "/mcp",
            headers={
                "X-API-Key": "test-workbuddy-key",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "workbuddy-test", "version": "1.0"},
                },
            },
        )
        assert ok_x_api_key.status_code != 401
