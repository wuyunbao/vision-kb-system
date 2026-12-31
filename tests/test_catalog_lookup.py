"""纯型号参数直查工具与护栏单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))

from catalog_lookup import detect_outside_brand, lookup_product_spec


def test_detect_outside_brand() -> None:
    assert detect_outside_brand("康耐视 DataMan 280") == "康耐视"
    assert detect_outside_brand("Keyence CV-X") == "keyence"
    assert detect_outside_brand("海康威视 MV-CS050-10GM") is None


def test_lookup_rejects_outside_brand_without_db() -> None:
    res = lookup_product_spec(engine=None, model="Cognex DM280")  # type: ignore[arg-type]
    assert res["status"] == "outside_brand"
    assert "严禁编造" in res["message"]


def test_lookup_requires_at_least_one_filter() -> None:
    res = lookup_product_spec(engine=None)  # type: ignore[arg-type]
    assert res["status"] == "missing_fields"
    assert "model_or_brand_or_category" in res["missing_fields"]
