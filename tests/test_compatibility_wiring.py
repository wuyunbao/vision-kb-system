"""兼容互斥校验接入测试：方案适配 / MCP 工具 / REST 接口 / 导出前校验。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import api_v1  # noqa: E402
import server  # noqa: E402
from compat_guard import apply_compatibility_notes, items_from_payload, run_compatibility_tool  # noqa: E402
from compatibility import check_compatibility  # noqa: E402
from feasibility import RequirementInput  # noqa: E402
from solution_models import SolutionPayload  # noqa: E402

_app = FastAPI()
_app.include_router(api_v1.router)
client = TestClient(_app)


def _camera_attrs() -> dict:
    return {
        "camera_type": "area_2d", "lens_mount": "C", "sensor_diagonal_mm": 11.1,
        "resolution_mp": 5.0, "width_px": 2448, "height_px": 2048, "fps": 15,
        "bit_depth": 8, "interface_bandwidth_mbps": 1000,
    }


def _lens_attrs(**overrides) -> dict:
    return {
        "lens_mount": "C", "lens_type": "fa", "image_circle_mm": 17.6, "resolution_mp": 5.0,
        "min_wd_mm": 100, "max_wd_mm": 1000, **overrides,
    }


def _items() -> list[dict]:
    return [
        {"category": "工业相机", "brand": "海康威视/hikvision", "model": "MV-CA050-12GM", "attrs": _camera_attrs()},
        {"category": "工业镜头", "brand": "长步道/CHIOPT", "model": "FA 25mm", "attrs": _lens_attrs()},
        {"category": "光源", "brand": "奥普特/OPT", "model": "环形明场", "attrs": {"lighting": "brightfield_ring", "power_w": 12}},
        {"category": "光源控制器", "brand": "奥普特/OPT", "model": "4 通道控制器", "attrs": {"channel_power_w": 30}},
    ]


def _payload(camera=None, lens=None, light=None) -> SolutionPayload:
    return SolutionPayload(
        title="兼容校验联调方案",
        formula_results=[{"formula_id": "F01"}],
        selected_hardware=[
            {"category": "工业相机", "brand": "海康威视/hikvision", "model": "MV-CA050-12GM",
             "price_tier": "主流", "attrs": camera or _camera_attrs()},
            {"category": "工业镜头", "brand": "长步道/CHIOPT", "model": "FA 25mm",
             "price_tier": "主流", "attrs": lens or _lens_attrs()},
        ],
        bom=[
            {"category": "光源", "brand": "奥普特/OPT", "model": "环形明场", "price_tier": "经济",
             "attrs": light or {"lighting": "brightfield_ring", "power_w": 12}},
            {"category": "光源控制器", "brand": "奥普特/OPT", "model": "4 通道控制器", "price_tier": "经济",
             "attrs": {"channel_power_w": 30}},
        ],
    )


def _requirement(**overrides) -> RequirementInput:
    data = dict(fov_x_mm=100, min_defect_mm=0.5, oversampling_factor=3, material="金属",
                motion_speed_mm_s=0, wd_mm=300, shots_per_part=1)
    data.update(overrides)
    return RequirementInput(**data)


def test_items_from_payload_dedup_and_merge_attrs() -> None:
    payload = SolutionPayload(
        title="去重测试",
        formula_results=[{"formula_id": "F01"}],
        selected_hardware=[
            {"category": "工业相机", "brand": "海康威视/hikvision", "model": "MV-CA050-12GM", "attrs": {"lens_mount": "C"}},
            {"category": "工业镜头", "model": "FA 25mm", "attrs": {}},
        ],
        bom=[
            {"category": "工业相机", "brand": "海康威视/hikvision", "model": "MV-CA050-12GM",
             "attrs": {"sensor_diagonal_mm": 11.1}, "note": "BOM 补充"},
            {"category": "光源", "model": "环形明场", "attrs": {"lighting": "brightfield_ring"}},
        ],
    )
    items = items_from_payload(payload)
    assert len(items) == 3
    camera = next(i for i in items if i["category"] == "工业相机")
    assert camera["attrs"] == {"lens_mount": "C", "sensor_diagonal_mm": 11.1}
    assert camera["brand"] == "海康威视/hikvision"


def test_missing_attrs_reported_without_guessing() -> None:
    payload = SolutionPayload(
        title="缺参测试", formula_results=[{"formula_id": "F01"}],
        selected_hardware=[{"category": "工业相机", "model": "未知型号"}],
        bom=[{"category": "工业镜头", "model": "未知镜头"}],
    )
    result = run_compatibility_tool(items_from_payload(payload), {"wd_mm": 300})
    assert result["status"] == "ok" and result["verdict"] == "pass"
    assert result["rules_checked"] == 0 or result["skipped_rules"]
    first = check_compatibility(items_from_payload(payload), {"wd_mm": 300})
    apply_compatibility_notes(payload, first)
    notes = [n for n in payload.notes if n.startswith("[兼容校验]")]
    assert notes and "未用默认值猜测" in notes[0]
    assert apply_compatibility_notes(payload, first) == []
    assert len([n for n in payload.notes if n.startswith("[兼容校验]")]) == 1


def test_mcp_tool_blocks_incompatible_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    audit = MagicMock()
    monkeypatch.setattr(server, "_write_audit", audit)
    items = _items()
    items[1]["attrs"] = _lens_attrs(lens_mount="CS", image_circle_mm=8.0)
    result = server.check_compatibility(items, _requirement())
    assert result["status"] == "blocked"
    assert result["verdict"] == "block" and result["allow_selection"] is False
    codes = {c["code"] for c in result["conflicts"]}
    assert {"E-301", "E-302"} <= codes
    assert "E-301" in result["message"]
    assert audit.call_args.args[0] == "check_compatibility"


def test_rest_compatibility_endpoint_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    ok_resp = client.post("/api/v1/vision/compatibility/check",
                          json={"items": _items(), "requirement": _requirement().model_dump()})
    body = ok_resp.json()
    assert ok_resp.status_code == 200 and body["code"] == 0
    assert body["data"]["verdict"] == "pass" and body["data"]["allow_selection"] is True

    bad_items = _items()
    bad_items[1]["attrs"] = _lens_attrs(lens_mount="CS")
    blocked = client.post("/api/v1/vision/compatibility/check", json={"items": bad_items}).json()
    assert blocked["code"] == 4003 and blocked["data"]["verdict"] == "block"

    monkeypatch.setattr(api_v1, "_get_engine", lambda: None)
    error = client.post("/api/v1/vision/compatibility/check",
                        json={"items": _items(), "source": "db"}).json()
    assert error["code"] == 4004 and "规则" in error["message"]


def test_render_blocks_incompatible_payload(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_write_audit", MagicMock())
    monkeypatch.setattr(server, "_get_engine", MagicMock())
    payload = _payload(lens=_lens_attrs(lens_mount="CS", image_circle_mm=8.0))
    result = server.render_and_export_solution(solution=payload, requirement=_requirement())
    assert result["status"] == "rejected"
    assert result["compatibility"]["verdict"] == "block"
    assert "E-301" in result["message"]
    assert not list(tmp_path.iterdir())


def test_render_warns_and_records_compatibility(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_write_audit", MagicMock())
    monkeypatch.setattr(server, "_get_engine", MagicMock())
    payload = _payload(light={"lighting": "backlight", "power_w": 12})
    token = server._CURRENT_USER_EMAIL.set("test@example.org")
    try:
        result = server.render_and_export_solution(solution=payload, requirement=_requirement())
    finally:
        server._CURRENT_USER_EMAIL.reset(token)
    assert result["status"] == "ok"
    assert result["compatibility"]["verdict"] == "warning"
    assert any(n.startswith("[兼容校验][W-304]") for n in payload.notes)
    assert Path(result["files"]["html"]).is_file()
    assert "[兼容校验][W-304]" in Path(result["files"]["html"]).read_text(encoding="utf-8")
