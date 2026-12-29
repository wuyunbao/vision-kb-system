"""审查案例回归。测试仅在临时目录生成文件，不读取客户资料。"""
import csv
import sys
from dataclasses import asdict
from pathlib import Path
from unittest.mock import MagicMock
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
import access
import api_v1
import chat_gateway
import renderer
import server
from feasibility import RequirementInput, evaluate_feasibility
from formulas import calculate_formula, FormulaSpec, FormulaResult, FORMULA_REGISTRY
from pptx_builder import _stations
from selection_guard import check_requirement
from selector import HardwareQuery, validate_query
from solution_models import BomItem, SelectedHardware, SolutionPayload


def requirement(**kwargs) -> RequirementInput:
    base = dict(fov_x_mm=100, min_defect_mm=0.1, motion_speed_mm_s=0, material="金属", oversampling_factor=3)
    return RequirementInput(**{**base, **kwargs})


@pytest.mark.parametrize("tolerance,code", [
    (0.34999, "E-205"), (0.35, "W-203"), (0.35001, "W-203"),
    (0.69999, "W-203"), (0.70, None), (0.70001, None),
])
def test_capability_boundary(tolerance, code) -> None:
    result = calculate_formula("F10", dict(tolerance_mm=tolerance, pixel_equivalent_mm=0.07))
    assert result.code == code
    req = requirement(task_type="measurement", fov_x_mm=70, min_defect_mm=None, tolerance_mm=tolerance,
                      locked_resolution_w=1000, oversampling_factor=5)
    verdict = evaluate_feasibility(req)
    assert verdict.allow_selection == (code != "E-205")
    if code:
        assert any(code in r for r in verdict.reasons)
    else:
        assert verdict.verdict == "feasible"
    assert (check_requirement(req, SolutionPayload(title="尺寸测量"))["status"] == "ok") == verdict.allow_selection


def test_near_boundary_and_motion() -> None:
    req = requirement(task_type="measurement", min_defect_mm=None, tolerance_mm=0.04996,
                      locked_resolution_w=10000, oversampling_factor=5)
    result = calculate_formula("F10", dict(tolerance_mm=0.04996, pixel_equivalent_mm=0.01))
    assert "4.996" in result.message and "4.996" in result.formatted
    assert "E-205" in check_requirement(req)["message"]
    assert "E-209" in check_requirement(requirement(motion_speed_mm_s=1000, exposure_us=100.01))["message"]
    assert "speed: 0" in chat_gateway._format_user_message("", {"speed": 0})


@pytest.mark.parametrize("args", [{"motion_speed_mm_s": -1}, {"fov_x_mm": float("inf")},
                                   {"locked_resolution_w": 0}, {"oversampling_factor": 2}])
def test_invalid_inputs(args) -> None:
    with pytest.raises(ValidationError):
        requirement(**args)


def test_formal_tools_share_gate(monkeypatch) -> None:
    monkeypatch.setattr(server, "_write_audit", MagicMock())
    payload = SolutionPayload(title="多工位线扫检测", formula_results=[{"formula_id": "F01"}])
    for req in (None, RequirementInput(), requirement(oversampling_factor=None),
                requirement(locked_resolution_w=640), requirement(fov_y_mm=90, locked_resolution_h=480)):
        assert server.query_hardware_sql(requirement=req)["status"] == "rejected"
        assert server.render_and_export_solution(payload, req)["status"] == "rejected"
    assert "3000 px" in check_requirement(requirement(locked_resolution_w=640))["message"]
    payload.layout.fov_mm = 20
    assert check_requirement(requirement(single_camera_only=False), payload)["status"] == "rejected"
    assert server.calc_vision_formula(fov_mm=100, min_defect_mm=0.5, oversampling_factor=3,
                                      params={"fov_mm": 10})["recommended_pixels"] == 600


def test_legacy_registration(monkeypatch) -> None:
    custom = FormulaSpec("TEST", "test", "test", ("x",), lambda x: FormulaResult("TEST", "test", "ok", x))
    monkeypatch.setitem(FORMULA_REGISTRY, "TEST", custom)
    assert calculate_formula("TEST", {"x": 4}).result == 4


def test_brand_contract() -> None:
    brands = set(api_v1.get_vision_schema().data["brands"])
    with (ROOT / "vision_db/reference/brand.csv").open() as file:
        assert brands == {row["name_zh"] + "/" + row["name_en"] for row in csv.DictReader(file)}
    for name in brands:
        assert validate_query(HardwareQuery(brand=name)) is None
        assert SelectedHardware(brand=name.swapcase(), model="测试").brand == name
        assert BomItem(brand=name, model="测试").brand == name
    assert validate_query(HardwareQuery(brand="Hikrobot"))


@pytest.mark.parametrize("key", ["layout", "scene_spec"])
def test_six_stations_shared(key) -> None:
    stations = [dict(name=f"检测站{i}", camera_type="linescan") for i in range(6)]
    data = {key: dict(stations=stations), "workflow_steps": [f"步骤{i}" for i in range(7)]}
    payload = SolutionPayload(title="检测", **data)
    assert [s["name"] for s in _stations(payload)] == [s["name"] for s in stations]
    html = renderer.render_html(payload, "test")
    assert "检测站5" in html and "步骤6" in html
    assert "检测站5" in renderer._docx_context(payload, "test")["topology_text"]
    stations.append({"name": "超限"})
    with pytest.raises(ValidationError):
        SolutionPayload(title="检测", **data)


def test_recommended_pixels_in_files(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    result = calculate_formula("F01", dict(fov_mm=100.05, min_defect_mm=0.5, oversampling_factor=3))
    assert result.result == 600.3 and result.formatted == "601 px"
    payload = SolutionPayload(title="金属检测", formula_results=[asdict(result)])
    files = renderer.render_solution(payload)["files"]
    assert "601 px" in Path(files["html"]).read_text()
    for ext, prefix in (("docx", "word/document"), ("pptx", "ppt/slides/slide")):
        with ZipFile(files[ext]) as archive:
            content = "".join(archive.read(n).decode() for n in archive.namelist()
                              if n.startswith(prefix) and n.endswith(".xml"))
        assert "601 px" in content and "600 px" not in content and "600.3 px" not in content


def test_partial_export_audit(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(renderer, "render_pptx", MagicMock(side_effect=renderer.PptxExportError("PPT 失败")))
    monkeypatch.setattr(server, "_get_engine", MagicMock())
    audit = MagicMock()
    monkeypatch.setattr(server, "_write_audit", audit)
    payload = SolutionPayload(title="检测", formula_results=[{"formula_id": "F01"}])
    token = server._CURRENT_USER_EMAIL.set("test@example.org")
    try:
        result = server.render_and_export_solution(solution=payload, requirement=requirement())
    finally:
        server._CURRENT_USER_EMAIL.reset(token)
    assert result["status"] == "partial"
    record = audit.call_args.args[4]
    assert audit.call_args.args[5] and record["pptx_url"] is None
    for ext in ("html", "docx", "xlsx"):
        assert record[ext + "_url"] and Path(result["files"][ext]).is_file()


def test_rest_identity(monkeypatch) -> None:
    client = TestClient(server.api)
    base = "/api/v1/vision/"
    headers = {"X-User-Role": "ADMIN", "X-User-Id": "other@example.org"}
    for path in ("conversations", "conversations/a", "solutions", "solutions/1"):
        assert client.get(base + path, headers=headers).status_code == 401
    assert client.get("/exports/test.pptx", headers=headers).status_code == 401
    assert client.post(base + "chat", json={"message": "检测"}, headers=headers).status_code == 401
    monkeypatch.setenv("LIBRECHAT_INTERNAL_URL", "https://login.example.org")
    monkeypatch.setattr(access.httpx, "get", MagicMock(return_value=httpx.Response(
        200, json={"email": "A@example.org", "role": "USER"})))
    listing = MagicMock(return_value=[])
    monkeypatch.setattr(api_v1, "list_unified_conversations", listing)
    headers["Authorization"] = "Bearer test"
    assert client.get(base+"conversations?user_id=other", headers=headers).status_code == 200
    listing.assert_called_once_with("a@example.org", None, 20)
    assert api_v1._without_prices({"bom": [{"unit_price": 1, "price_tier": "主流"}]}) == {
        "bom": [{"price_tier": "主流"}]}


def test_conversation_owner_on_read_write(monkeypatch) -> None:
    db = {"vision_unified_conversations": MagicMock(), "users": MagicMock()}
    monkeypatch.setattr(chat_gateway, "_mongo_db", lambda: (MagicMock(), db))
    col = db["vision_unified_conversations"]
    col.find_one.return_value = db["users"].find_one.return_value = None
    assert not chat_gateway.get_unified_conversation_detail("id", "a@example.org")
    owner = {"conversation_id": "id", "user_id": "a@example.org"}
    assert col.find_one.call_args.args[0] == owner
    with pytest.raises(api_v1.HTTPException) as exc:
        chat_gateway.run_unified_chat("检测", "a@example.org", "web", "id")
    assert exc.value.status_code == 404 and not col.update_one.called
    assert col.find_one.call_args.args[0] == owner
    chat_gateway._save_turn("id", "a@example.org", "web", "", "", "")
    assert col.update_one.call_args.args[0] == owner


def test_chat_blocks_before_calling_model(monkeypatch) -> None:
    monkeypatch.setattr(chat_gateway, "_save_turn", MagicMock())
    req = requirement(locked_resolution_w=640)
    result = chat_gateway.run_unified_chat("检测", "a@example.org", "web", requirement=req)
    assert result["verdict"] == "infeasible" and "3000 px" in result["reply_markdown"]


def test_degraded_chat_persists_turn_and_requirement_accepts_multi_station(monkeypatch) -> None:
    save = MagicMock()
    monkeypatch.setattr(chat_gateway, "_save_turn", save)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    result = chat_gateway.run_unified_chat("检测", "a@example.org", "miniprogram")
    assert result["degraded"] is True and save.called

    req = requirement(scene_mode="multi_station")
    verdict = evaluate_feasibility(req)
    assert verdict.allow_selection and verdict.verdict == "feasible"
