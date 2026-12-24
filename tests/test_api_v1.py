"""Web 与微信小程序统一 REST/JSON 接口契约（api_v1）测试。"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from api_v1 import router as vision_v1_router  # noqa: E402

_app = FastAPI()
_app.include_router(vision_v1_router)
client = TestClient(_app)


def test_get_vision_schema_returns_14_brands_and_formulas() -> None:
    resp = client.get("/api/v1/vision/schema")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    assert len(body["data"]["brands"]) == 14
    assert len(body["data"]["formulas"]) >= 8
    assert "表面缺陷检测" in body["data"]["task_categories"]


def test_validate_and_calc_ok_and_missing_fields() -> None:
    ok_resp = client.post(
        "/api/v1/vision/validate-and-calc",
        json={"formula_id": "F01", "params": {"fov_mm": 100, "min_defect_mm": 0.5, "oversampling_factor": 3}},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["code"] == 0
    assert ok_resp.json()["data"]["recommended_pixels"] == 600

    miss_resp = client.post(
        "/api/v1/vision/validate-and-calc",
        json={"formula_id": "F01", "params": {"fov_mm": 100}},
    )
    assert miss_resp.status_code == 200
    assert miss_resp.json()["code"] == 4001
    assert "min_defect_mm" in miss_resp.json()["data"]["missing_fields"]
