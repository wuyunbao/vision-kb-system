"""检索、反哺及商业明细的边界，所有记录均为合成数据。"""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import StaticPool

from test_solution_quote import OWNER, PATH, VIEWER, client, engine, grants, record, stock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "admin_panel"))
import access
import api_server
import api_v1
import publication
import review
import services
from solution_quote import _items


@pytest.mark.parametrize("profile", [
    {"email": OWNER}, {"email": OWNER, "role": "other"}, {"email": OWNER, "role": ["USER"]},
    {"email": VIEWER}, {"email": VIEWER, "role": None}, {"email": "@", "role": "USER"},
    {"email": ["example"], "role": "ADMIN"}, {"email": "a@@example", "role": "USER"},
])
def test_incomplete_profile(profile: dict[str, Any], engine: MagicMock, grants: Path,
                            monkeypatch: pytest.MonkeyPatch) -> None:
    config = json.loads(grants.read_text())
    config[OWNER]["detail_access"] = "own"
    grants.write_text(json.dumps(config))
    monkeypatch.setenv("LIBRECHAT_INTERNAL_URL", "https://example.invalid")
    app = FastAPI()
    app.include_router(api_v1.router)
    web = TestClient(app, headers={"Authorization": "Bearer " + uuid4().hex, "X-Role": "ADMIN"})
    with patch.object(access.httpx, "get", return_value=httpx.Response(200, json=profile)):
        for route in (PATH, "/api/v1/vision/solution-files/demo.html/quote", PATH[:-6], PATH.rsplit("/", 2)[0]):
            response = web.get(route)
            assert response.status_code == 401 and "unit_price" not in response.text
    engine.connect.assert_not_called()


def test_controller_bindings(record: dict[str, Any], engine: MagicMock) -> None:
    data = record["solution_json"]
    data["layout"]["camera_count"] = 2
    for item in data["bom"]:
        if item["slots"] != ["v1_controller"]:
            item["quantity"] = 2
            item["slots"].append(item["slots"][0].replace("v1_", "v2_"))
    shared = next(item for item in data["bom"] if "v1_controller" in item["slots"])
    shared["note"] = "v1_controller → 视角1、2"
    assert sum(i.quantity for i in _items(data, record["reference"])) == 7
    original = deepcopy(data["selected_hardware"])
    data["selected_hardware"].append({"slots": ["v2_controller"]})
    assert client().get(PATH).status_code == 422
    data["selected_hardware"] = original + [{"reason": "v2_controller → 视角2"}]
    assert client().get(PATH).status_code == 422
    assert engine.connect.call_count == 2
    shared.update(quantity=2, slots=["v1_controller", "v2_controller"], note="")
    assert sum(i.quantity for i in _items(data, record["reference"])) == 8


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setitem(sqlite3.converters, "TESTJSON", json.loads)
    db = create_engine("sqlite://", poolclass=StaticPool, connect_args={
        "check_same_thread": False, "detect_types": sqlite3.PARSE_DECLTYPES,
    })
    monkeypatch.setattr(api_v1, "_get_engine", lambda: db)
    monkeypatch.setattr(api_server, "get_engine", lambda: db)
    with db.begin() as conn:
        conn.execute(text("""CREATE TABLE audit_logs(id INTEGER PRIMARY KEY, user_email TEXT,
            question TEXT, tool_name TEXT DEFAULT 'render_and_export_solution', created_at TEXT,
            solution_json TESTJSON, solution_category TEXT, issue_category TEXT, review_note TEXT,
            review_status TEXT, missing_fields TEXT, result_summary TEXT, error_message TEXT)"""))
        for i, feature in enumerate(["直角边", "圆弧", "直角边"], 1):
            data = dict(summary="共同概述", requirements=["共轴照明", feature],
                        selected_hardware=[dict(brand="合成品牌", model="镜头X")],
                        bom=[dict(model="相机Y", quantity=2, key_params="行频参数", unit_price="私有商业标记")],
                        algorithm_recommendations=[dict(task="对齐", region=feature, method=feature+"拟合",
                                                        decision="位移复核")],
                        html_url="私有链接", selection_ref="内部引用", grant="私有授权")
            conn.execute(text("INSERT INTO audit_logs(id,user_email,solution_json) VALUES(:i,:u,:s)"),
                         dict(i=i, u=OWNER if i < 3 else VIEWER, s=json.dumps(data, ensure_ascii=False)))
    return db


def test_search_technical_fields(audit: Engine) -> None:
    for term in ("共轴照明", "合成品牌", "镜头X", "相机Y", "行频参数", "位移复核", "私有商业标记", "私有授权"):
        expected = [] if term.startswith("私有") else [3, 2, 1]
        for query in (services.query_solutions, services.query_audit_logs):
            assert [row["id"] for row in query(audit, keyword=term)] == expected
        result = api_v1.list_solutions(user=access.Principal(OWNER), keyword=term)
        assert [row["id"] for row in result.data["items"]] == expected[1:]
    result = api_v1.list_solutions(user=access.Principal(OWNER), keyword="直角边", limit=1)
    assert [row["id"] for row in result.data["items"]] == [1]


def test_review_inputs(audit: Engine) -> None:
    browser = TestClient(api_server.app)
    with audit.begin() as conn:
        conn.execute(text("CREATE TABLE admin_operation_logs(operator_email,action,target,detail)"))
        conn.execute(text("UPDATE audit_logs SET review_status='pending'"))
    old = publication.Snapshot("0", "", "授权测试", "batch")
    with (patch.object(publication, "_publish_text") as sink,
          patch.object(review, "snapshot", return_value=old), patch.object(api_server, "write_admin_op_log"),
          patch.object(api_server, "_require_admin", return_value=(VIEWER, None)),
          patch.object(api_server, "generate_diff_attribution_advice", return_value="local") as diff):
        for i, feature in enumerate(["直角边", "圆弧"], 1):
            response = browser.post("/api/admin/feedback/upload", data={"action": "diff_advice", "ref_id": i},
                                    files={"file": ("review.txt", b"local")})
            assert response.status_code == 200
            body = diff.call_args.args[0]
            assert all(word in body for word in (feature+"拟合", "位移复核", "相机Y", "× 2"))
            assert not any(word in body for word in ("私有", "内部引用", "unit_price"))
            change = dict(kind="knowledge", target="checked", value=body, feedback=i, source="已复核")
            preview = browser.post("/api/admin/review", json=dict(action="preview", change=change))
            assert preview.status_code == 200 and sink.call_count == i - 1
            ticket = preview.json()["data"]["ticket"]
            approved = browser.post("/api/admin/review", json=dict(action="approve", ticket=ticket, change=change))
            assert approved.status_code == 200
            published = sink.call_args.args[1]
            assert body in published.value
            assert published.source != f"audit-log-{i}.txt"
            assert not any(word in published.value for word in ("私有", "内部引用", "unit_price"))
