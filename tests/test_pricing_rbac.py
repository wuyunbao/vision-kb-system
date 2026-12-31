"""BOM 核价、预算排序与普通用户/管理员单价权限隔离（RBAC）单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))

from pricing import (
    derive_price_tier,
    is_price_privileged,
    rank_candidates_by_strategy,
    sanitize_solution_for_role,
)


def test_role_privilege_and_sanitization() -> None:
    assert is_price_privileged("ADMIN") is True
    assert is_price_privileged("USER") is False
    assert is_price_privileged("") is False

    raw = {
        "status": "ok",
        "total": 12500.0,
        "currency": "CNY",
        "lines": [
            {"model": "MV-CS050-10GM", "price_tier": "主流", "unit_price": 4500.0, "subtotal": 4500.0},
            {"model": "OPT-RI9000", "price_tier": "经济", "unit_price": 800.0, "subtotal": 800.0},
        ],
    }
    user_view = sanitize_solution_for_role(raw, "USER")
    assert "total" not in user_view
    assert user_view["price_visibility"] == "tier_only"
    assert all("unit_price" not in line and "subtotal" not in line for line in user_view["lines"])
    assert user_view["lines"][0]["price_tier"] == "主流"

    admin_view = sanitize_solution_for_role(raw, "ADMIN")
    assert admin_view["total"] == 12500.0
    assert admin_view["lines"][0]["unit_price"] == 4500.0


def test_rank_by_budget_and_strategy() -> None:
    items = [
        {"model": "A", "score": 0.95, "unit_price": 18000},
        {"model": "B", "score": 0.80, "unit_price": 4000},
        {"model": "C", "score": 0.60, "unit_price": 1500},
    ]
    perf = rank_candidates_by_strategy(items, strategy="performance")
    assert [x["model"] for x in perf] == ["A", "B", "C"]

    budget = rank_candidates_by_strategy(items, strategy="budget", budget_limit=10000)
    assert [x["model"] for x in budget] == ["C", "B"]

    assert derive_price_tier(1200) == "经济"
    assert derive_price_tier(8500) == "主流"
    assert derive_price_tier(25000) == "高端"
    assert derive_price_tier(None) == "参数库未收录"


def test_resolve_mcp_role_prevents_escalation_and_allows_trusted_downgrade(monkeypatch) -> None:
    import access

    class DummyReq:
        def __init__(self, headers: dict[str, str]) -> None:
            self.headers = headers

    # 1. 无受信任邮箱 -> 无论请求头怎么伪造，强制 USER
    assert access.resolve_mcp_role(DummyReq({"x-vision-user-role": "ADMIN"}), "") == "USER"

    # 2. 数据库确认为 USER -> 请求头伪造 ADMIN 仍必须返回 USER
    monkeypatch.setattr(access, "_lookup_role_from_mongo", lambda email: "USER")
    assert access.resolve_mcp_role(DummyReq({"x-vision-user-role": "ADMIN"}), "u@visionkb.local") == "USER"

    # 3. 数据库确认为 ADMIN -> 默认返回 ADMIN，但受信任调用方显式传 USER 可安全降级
    monkeypatch.setattr(access, "_lookup_role_from_mongo", lambda email: "ADMIN")
    assert access.resolve_mcp_role(DummyReq({}), "admin@visionkb.local") == "ADMIN"
    assert access.resolve_mcp_role(DummyReq({"x-vision-user-role": "USER"}), "admin@visionkb.local") == "USER"
