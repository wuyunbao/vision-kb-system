"""Web、小程序与原生后台历史查询、授权和事务回归。"""
import csv
from datetime import datetime
import io
import sys
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from test_phase1_postgres import db, pytestmark as requires_database, ROOT
sys.path.insert(0, str(ROOT / "admin_panel"))
import admin_http
import api_server
import api_v1
import chat_gateway
import feedback_config_service
import server
import services
from access import Principal, current_user


def test_admin_requires_verified_login(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_AUTH_REQUIRED", "false")
    monkeypatch.setattr(admin_http, "verify_librechat_jwt", lambda token: (False, ""))
    client = TestClient(api_server.app)
    for path in ["solutions", "solutions/1", "solutions/export.csv", "operation-logs"]:
        response = client.get("/api/admin/" + path, headers={"X-User-Role": "ADMIN"})
        assert response.status_code == 401


def test_merge_web_and_mini_history(monkeypatch: pytest.MonkeyPatch) -> None:
    mongo = {k: MagicMock() for k in ("vision_unified_conversations", "users", "conversations")}
    monkeypatch.setattr(chat_gateway, "_mongo_db", lambda: (MagicMock(), mongo))
    primary = mongo["vision_unified_conversations"]
    primary.find.return_value.sort.return_value.limit.return_value = [
        {"conversation_id": "shared", "updated_at": "2026-12-01T12:00:00+08:00", "client_type": "miniprogram"}]
    mongo["users"].find_one.return_value = {"_id": "owner"}
    mongo["conversations"].find.return_value.sort.return_value.limit.return_value = [
        {"conversationId": "web", "updatedAt": datetime(2026, 12, 1, 6)},
        {"conversationId": "shared", "updatedAt": datetime(2026, 12, 1, 2)}]
    rows = chat_gateway.list_unified_conversations("test@example.org", None)
    assert [r["conversation_id"] for r in rows] == ["web", "shared"]
    assert mongo["conversations"].find.call_args.args[0]["user"] == {"$in": ["owner"]}
    chat_gateway.list_unified_conversations("test@example.org", "web")
    assert primary.find.call_args.args[0]["user_id"] == "test@example.org"
    assert {"clients": "web"} in primary.find.call_args.args[0]["$or"]


@pytest.fixture
def history(db: Connection, monkeypatch: pytest.MonkeyPatch) -> Connection:
    db.execute(text("""
      INSERT INTO audit_logs(tool_name,user_email,question,solution_json,solution_category,review_note)
      SELECT 'render_and_export_solution',CASE WHEN i=1 THEN 'other@example.org' ELSE 'me@example.org' END,
             '测试要求',jsonb_build_object('title',concat('=测试,',i),'bom',
               jsonb_build_array(jsonb_build_object('unitPrice','restricted','price_tier','主流'))),
             '定位','  +备注' FROM generate_series(1,305) AS i;
      INSERT INTO audit_logs(tool_name,user_email) VALUES ('calc_vision_formula','me@example.org')
    """))
    monkeypatch.setattr(admin_http, "verify_librechat_jwt", lambda token: (True, "admin@example.org"))
    monkeypatch.setattr(services, "_ENGINE", db.engine)
    monkeypatch.setattr(api_v1, "_get_engine", lambda: db.engine)
    return db


@requires_database
def test_page_and_sync(history: Connection) -> None:
    owner = Principal("me@example.org")
    server.api.dependency_overrides[current_user] = lambda: owner
    client = TestClient(server.api)
    url = "/api/v1/vision/solutions"
    try:
        first = client.get(url + "?limit=2&user_id=other").json()["data"]
        assert first["has_more"] and first["next_cursor"] == 304
        second = client.get(url + "?limit=2&before_id=304").json()["data"]
        assert [x["id"] for x in second["items"]] == [303, 302]
        sync = client.get(url + "?after_id=0&limit=2").json()["data"]
        assert [x["id"] for x in sync["items"]] == [2, 3]
        assert client.get(url + "?before_id=2&after_id=0").status_code == 422
        assert client.get(url + "/1").json()["code"] == 4041
        assert client.get(url + "/2").json()["data"]["solution"]["bom"] == [{"price_tier": "主流"}]
        assert client.get(url + "?keyword=restricted").json()["data"]["items"] == []
        owner = Principal("me@example.org", True)
        assert client.get(url + "?before_id=2&mine=true").json()["data"]["items"] == []
        assert client.get(url + "/1").json()["code"] == 0
    finally:
        server.api.dependency_overrides.pop(current_user)


@requires_database
def test_history_export(history: Connection) -> None:
    client = TestClient(api_server.app)
    path = "/api/admin/solutions"
    page = client.get(path + "?category=定位&limit=2").json()["data"]
    assert page["has_more"] and [x["id"] for x in page["items"]] == [305, 304]
    assert client.get(path + "?before_id=304").json()["data"]["items"][0]["id"] == 303
    assert client.get(path + "?limit=x").status_code == 422
    assert client.get(path + "/1").json()["data"]["solution_json"]["title"] == "=测试,1"
    assert client.get(path + "/306").status_code == 404
    response = client.get(path + "/export.csv?user_email=me%40example.org&limit=2")
    assert response.status_code == 200 and response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == 305 and {int(r[0]) for r in rows[1:]} == set(range(2, 306))
    assert all(r[4].startswith("'=") and r[7].startswith("'  +") for r in rows[1:])
    assert "restricted" not in response.text
    logs = client.get("/api/admin/operation-logs?action=export_solutions").json()["data"]["items"]
    assert logs[0]["operator_email"] == "admin@example.org" and logs[0]["detail"]["rows"] == 304
    assert client.get("/api/admin/operation-logs?before_id=1").json()["data"]["items"] == []


@requires_database
def test_operation_history(history: Connection) -> None:
    client = TestClient(api_server.app)
    weights = "/api/admin/config/weights"
    assert client.put(weights, json={"weights": {"price": 0.3}}).status_code == 409
    def review(changes, action="preview", ticket=""):
        return client.post("/api/admin/review", json={"action": action, "ticket": ticket,
            "change": {"kind": "weights", "target": "selection_weights", "weights": changes}})
    for changes in ({"unknown": 0.1}, {"price": -1}, {}):
        assert review(changes).status_code == 422
    new = dict(resolution=0.3, compat=0.25, fps=0.25, price=0.3)
    ticket = review(new).json()["data"]["ticket"]
    assert review(new, "approve", ticket).status_code == 200
    assert client.patch("/api/admin/solutions/306", json={"review_note": "测试"}).status_code == 404
    assert client.patch("/api/admin/solutions/3", json={"review_note": "内部文字"}).status_code == 200
    logs = client.get("/api/admin/operation-logs").json()["data"]["items"]
    assert logs[1]["detail"]["changes"]["price"] == {"before": 0.2, "after": 0.3}
    assert "内部文字" not in str(logs)
    assert len(logs) == 3


@requires_database
def test_atomic_failure(history: Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import contextmanager

    @contextmanager
    def savepoint():
        with history.begin_nested():
            yield history

    monkeypatch.setattr(history.engine, "begin", savepoint)
    history.execute(text("ALTER TABLE admin_operation_logs ADD CONSTRAINT reject_all CHECK (false)"))
    with pytest.raises(SQLAlchemyError):
        feedback_config_service.save_weights(history.engine, "operator@example.org", {"price": 0.1})
    assert float(history.scalar(text("SELECT weight_value FROM selection_weights WHERE weight_key='price'"))) == 0.2


@requires_database
def test_rule_audit_has_private_and_public_views(db: Connection) -> None:
    db.execute(text("""
        INSERT INTO vision.compatibility_rule
        (rule_id,version,rule_type,subject_type,object_type,missing_action,description,evidence,status)
        VALUES ('demo','v1','hard','lens','camera','block','测试','private-source','pending');
        UPDATE vision.compatibility_rule SET status='rejected' WHERE rule_id='demo';
        DELETE FROM vision.compatibility_rule WHERE rule_id='demo'
    """))
    rows = db.execute(text("SELECT action,detail FROM admin_operation_logs ORDER BY id")).all()
    assert [r.action for r in rows] == ["rule_insert", "rule_update", "rule_delete"]
    assert rows[1].detail["previous_status"] == "pending" and "private-source" not in str(rows)
    assert db.scalar(text("SELECT before_data->>'evidence' FROM vision.audit_log WHERE action='rule_delete'")) == "private-source"
