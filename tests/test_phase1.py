"""第一阶段离线回归，使用虚构资料与临时文件。"""
import hashlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
sys.path.insert(0, str(ROOT / "scripts"))

import image_index
import server
from access import current_user, Principal
from stage_images import stage


def test_image_auth() -> None:
    client = TestClient(server.api)
    for path in ("?q=工业镜头", "/sample"):
        assert client.get("/api/v1/vision/images" + path).status_code == 401
    assert client.post("/api/v1/vision/images/match", content=b"data").status_code == 401


def test_digest_only(monkeypatch: pytest.MonkeyPatch) -> None:
    import image_api
    spy = MagicMock(return_value={"images": []})
    monkeypatch.setattr(image_api, "match_images", spy)
    monkeypatch.setattr(image_api, "MAX_UPLOAD", 5)
    server.api.dependency_overrides[current_user] = lambda: Principal("reader@example.org")
    try:
        client = TestClient(server.api)
        route = "/api/v1/vision/images/match"
        assert client.post(route, content=b"").status_code == 400
        assert client.post(route, content=b"123456").status_code == 413
        assert client.post(route, content=b"123").status_code == 200
        assert spy.call_args.args[1] == hashlib.sha256(b"123").hexdigest()
    finally:
        server.api.dependency_overrides.pop(current_user)


def test_stage_and_validate(tmp_path: Path) -> None:
    source = tmp_path / "image"
    source.write_bytes(b"fixture")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest = tmp_path / "data.csv"
    dest = tmp_path / "staged"
    manifest.write_text("asset_id,displayable,status,storage_key,sha256,format\n"
                        "b,true,pending,absent,invalid,PNG\n"
                        f"a,true,approved,image,{digest},PNG\n")
    assert stage(manifest, tmp_path, dest) == 1
    assert (dest / digest).read_bytes() == source.read_bytes()
    source.write_bytes(b"modified")
    with pytest.raises(ValueError):
        stage(manifest, tmp_path, dest)
    manifest.write_text(manifest.read_text().replace(",image,", ",../,"))
    with pytest.raises(ValueError):
        stage(manifest, tmp_path, dest)


def test_text_rag_survives_image_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIGHTRAG_BASE_URL", "https://rag.invalid")
    monkeypatch.setattr(server, "_get_engine", lambda: None)
    fake = MagicMock()
    import httpx
    fake.return_value.__enter__.return_value.post.return_value = httpx.Response(200, json={
        "status": "ok", "mode": "hybrid", "response": "查看手册",
        "references": [{"reference_id": "1", "file_path": "manual.pdf", "chunk_id": "paragraph"}]})
    monkeypatch.setattr(httpx, "Client", fake)
    result = server.search_knowledge_graph("手册")
    assert result["status"] == "ok" and result["answer"] == "查看手册"
    assert result["image_status"] == "error" and result["images"] == []
    assert image_index.match_images(None, " ")["status"] == "invalid_query"


def test_exception_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    audit = MagicMock()
    monkeypatch.setattr(server, "_write_audit", audit)

    @server.audited("trial")
    def call(question: str) -> dict[str, str]:
        raise RuntimeError("private data")

    result = call("输入")
    assert audit.call_args.args[1] == {"question": "输入"}
    assert audit.call_args.args[5] == "RuntimeError"
    assert result["status"] == "error" and "private data" not in str(audit.call_args)


def test_block_unrecorded_download(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_write_audit", lambda *args: False)

    @server.audited("render_and_export_solution")
    def export() -> dict:
        return {"status": "ok", "solution": {"title": "测试"}, "html_url": "private"}

    result = export()
    assert result["status"] == "error" and "html_url" not in result


def test_overlay_order_and_mounts() -> None:
    import yaml
    spec = yaml.safe_load((ROOT / "deploy/phase1.compose.yml").read_text())["services"]
    paths = spec["postgres"]["volumes"]
    assert len(paths) == 6 and paths == sorted(paths)
    for path in paths:
        source, target, mode = path.split(":")
        assert (ROOT / source).is_file() and mode == "ro"
        assert target.startswith("/docker-entrypoint-initdb.d/vision-")
    assert spec["mcp_server"]["volumes"] == ["./data/approved-images:/app/approved-images:ro"]


def test_trial_config() -> None:
    import yaml
    data = yaml.safe_load((ROOT / "config/librechat.yaml").read_text())
    headers = data["mcpServers"]["vision-kb"]["requestHeaders"]
    assert headers["X-Vision-Message"] == "{{LIBRECHAT_BODY_MESSAGEID}}"
    assert headers["X-Vision-Conversation"] == "{{LIBRECHAT_BODY_CONVERSATIONID}}"


def test_price_guard() -> None:
    import api_v1
    from pydantic import ValidationError
    from solution_models import BomItem
    private = {"bom": [{"price_tier": "主流", "unit_price": "restricted", "price_detail": "restricted"}]}
    assert api_v1._redact_prices_if_needed(private, "USER") == {"bom": [{"price_tier": "主流"}]}
    with pytest.raises(ValidationError):
        BomItem(brand="OPT", model="demo", price_tier="待报价")
