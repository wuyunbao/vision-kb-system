"""正式组合清单、核价与明细访问权限独立验证。"""

from decimal import Decimal
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_selection_plan import Stock, delivery, stock, work
from test_selection_budget import rate

import api_v1
from access import Principal, current_user
from selection_budget import Budget, load_book

OWNER = "owner@example.invalid"
VIEWER = "viewer@example.invalid"
PATH = "/api/v1/vision/solutions/1/quote"


@pytest.fixture
def record(stock: Stock) -> dict[str, Any]:
    result, payload = delivery.prepare(work(), MagicMock())
    assert payload
    ref = result["selection_ref"]
    return dict(owner=OWNER, reference=ref, solution_json=payload.model_dump() |
                dict(selection_ref=ref, export_status="partial", html_url="/exports/demo.html"))


@pytest.fixture
def grants(record: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "grants.json"
    monkeypatch.setenv("VISION_QUOTE_GRANTS", str(path))
    grant = dict(customer_ref="lab", price_version="draft", currency="CNY", tax_included=True,
                 as_of="today", units={v["variant_id"]: "台" for v in record["solution_json"]["bom"]})
    path.write_text(json.dumps({OWNER: grant, VIEWER: grant | {"detail_access": "admin"}}))
    return path


@pytest.fixture
def engine(record: dict[str, Any], grants: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    db = MagicMock()
    rows = db.connect.return_value.__enter__.return_value.execute.return_value.mappings.return_value
    rows.all.return_value = [record]
    rows.__iter__.return_value = [vars(rate(row["variant_id"])) for row in record["solution_json"]["bom"]]
    monkeypatch.setattr(api_v1, "_get_engine", lambda: db)
    return db


def client(email: str = VIEWER, admin: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1.router)
    app.dependency_overrides[current_user] = lambda: Principal(email, admin)
    return TestClient(app)


@pytest.mark.parametrize("field,value", [
    ("customer_ref", "other"), ("price_version", "unknown"), ("tax_included", False),
    ("currency", "USD"), ("as_of", "2001-01-01"), ("units", {}), ("detail_access", "own"),
    ("detail_access", "none"), ("detail_access", True),
])
def test_denied_before_prices(engine: MagicMock, grants: Path, field: str, value: Any) -> None:
    config = json.loads(grants.read_text())
    config[VIEWER][field] = value
    grants.write_text(json.dumps(config))
    response = client().get(PATH + "?admin=true&role=ADMIN&email=owner")
    assert response.status_code == 403
    assert engine.connect.call_count == 1
    assert "no-store" in response.headers["cache-control"]


def test_legacy_calculation_show_revoke(engine: MagicMock, grants: Path) -> None:
    config = json.loads(grants.read_text())
    keys = set(config[OWNER]["units"])
    budget = Budget(preference="value")
    before = load_book(engine, OWNER, budget, keys)
    assert before.grant and before.rates
    user = client(OWNER, False)
    assert user.get(PATH).status_code == 403
    assert client(admin=False).get(PATH).status_code == 403
    config[OWNER]["detail_access"] = "own"
    grants.write_text(json.dumps(config))
    assert before.seal(OWNER, keys) == load_book(engine, OWNER, budget, keys).seal(OWNER, keys)
    reply = user.get(PATH)
    assert "no-store" in reply.headers["cache-control"]
    data = reply.json()["data"]
    assert data == client().get("/api/v1/vision/solution-files/demo.html/quote").json()["data"]
    assert data["status"] == "complete"
    assert Decimal(data["total"]) == sum(Decimal(row["subtotal"]) for row in data["lines"])
    assert "price_id" not in reply.text and "customer_ref" not in reply.text
    grants.unlink()
    assert user.get(PATH).status_code == 403


@pytest.mark.parametrize("change", [
    {"variant_id": ""}, {"product_id": " "}, {"quantity": True}, {"quantity": 0}, {"quantity": 2},
    {"slots": ["v1_controller"]}, {"adoption": "alternative"}, {"source": "manual"},
])
def test_untrusted_list(engine: MagicMock, record: dict[str, Any], change: dict[str, Any]) -> None:
    record["solution_json"]["bom"][0].update(change)
    assert client().get(PATH).status_code == 422
    assert engine.connect.call_count == 1


def test_provenance(engine: MagicMock, record: dict[str, Any]) -> None:
    record["reference"] = None
    assert client().get(PATH).status_code == 422
    engine.connect.return_value.__enter__.return_value.execute.return_value.mappings.return_value.all.return_value = [
        record, record
    ]
    assert client().get("/api/v1/vision/solution-files/demo.html/quote").status_code == 404


def test_timeouts(engine: MagicMock) -> None:
    engine.connect.side_effect = [engine.connect.return_value, TimeoutError("private")]
    response = client().get(PATH)
    assert response.status_code == 503 and "private" not in response.text
    assert response.json()["code"] == 503 and "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize("role", ["USER", "ADMIN"])
def test_general_solution(role: str) -> None:
    safe = dict(price_tier="经济", quantity=2, width_px=800, budget={"limit": "user"}, quote_status="partial")
    source = safe | {"unitPrice": "hidden", "行小计": "hidden", "总金额": "hidden", "line_total": "hidden"}
    assert api_v1._redact_prices_if_needed({"bom": [source]}, role) == {"bom": [safe]}


def test_bypass_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "admin_panel"))
    monkeypatch.setenv("ADMIN_AUTH_REQUIRED", "false")
    monkeypatch.delenv("LIBRECHAT_INTERNAL_URL", raising=False)
    import api_server

    admin = TestClient(api_server.app, headers={"X-User-Email": VIEWER, "X-Role": "ADMIN"})
    assert admin.get("/api/admin/overview").status_code == 401
    assert admin.patch("/api/admin/users/role", json={"email": OWNER, "role": "ADMIN"}).status_code == 401
