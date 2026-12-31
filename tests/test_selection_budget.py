"""受控报价仅在夹具内构造。复用真实技术校验与统一设备位。"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from test_selection_plan import work, component, Stock, Plan, delivery
from test_selection_fix import double
from selection_budget import Book, Budget, Grant, Rate, load_book
from feasibility import detect_out_of_scope_text


import test_selection_plan as fixtures

stock = fixtures.stock


def ceiling(amount: Decimal) -> Budget:
    return Budget(limit=str(amount), unit="元")


def rate(key: str, factor: int = 1) -> Rate:
    amount = Decimal("0.123456789012") * factor
    return Rate("private_" + key, key, "台", 1, None, date.today(), None, amount, None, None)


@pytest.fixture
def book(stock: Stock, monkeypatch: pytest.MonkeyPatch) -> Book:
    keys = set(stock.parts) | {"other", "weak", "alt"}
    grant = Grant(
        customer_ref="private_customer",
        price_version="private_version",
        currency="CNY",
        tax_included=True,
        as_of="today",
        units=dict.fromkeys(keys, "台"),
    )
    data = Book(date.today(), grant, {key: [rate(key)] for key in keys})
    monkeypatch.setattr(delivery, "load_book", Mock(return_value=data))
    return data


def camera(stock: Stock, key: str = "other", fps: int = 30) -> None:
    spec = stock.parts["cam"].specs | {"fps": fps}
    stock.parts[key] = component(key, "camera", "normalcamera", **spec)
    stock.links[key, "lens"] = "other-lens"
    stock.links[key, "lamp"] = "other-lamp"


def pick(budget: Budget | None, plan: Plan | None = None) -> delivery.Reply:
    p = plan or work()
    p.budget = budget
    result, payload = delivery.prepare(p, Mock(), email="a@example.invalid")
    if payload:
        assert payload.model_dump()["bom"] == result["bom"] and result["selection_ref"]
        assert "private_" not in payload.model_dump_json()
    else:
        assert "selection_ref" not in result
    assert "private_" not in json.dumps(result)
    return result


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-1", "1e2", "", True, 0.1, "2,000", " 1"])
def test_limit_input(bad: object) -> None:
    with pytest.raises(ValidationError):
        Budget.model_validate(dict(limit=bad, unit="元"))


@pytest.mark.parametrize(
    "key", ["price_version", "customer_ref", "as_of", "tax_included", "unit_price", "role", "discount"]
)
def test_only_server_sets_scope(key: str) -> None:
    with pytest.raises(ValidationError):
        Plan.model_validate(work().model_dump() | {"budget": {key: "forged"}})


@pytest.mark.parametrize(
    "request_data",
    [
        {},
        dict(limit="1"),
        dict(limit="1", unit="major"),
        dict(unit="万元", currency="USD", limit="1"),
        dict(preference="performance"),
        dict(preference="value"),
        dict(preference="value", metric="fps", view=3),
        dict(preference="performance", metric="line_rate_hz"),
    ],
)
def test_question(request_data: dict[str, str]) -> None:
    assert pick(Budget.model_validate(request_data))["status"] == "clarify"


def test_shared_tiers(stock: Stock, book: Book) -> None:
    value = rate("cam").unit_price
    for k in ("cam", "lens", "lamp"):
        book.rates[k] = [replace(rate(k, 3), max_qty=1), replace(rate(k), min_qty=2, max_qty=2)]
    assert pick(ceiling(7 * value))["budget"]["budget_status"] == "over"
    p = double()
    result = pick(ceiling(7 * value), p)
    assert result["budget"]["checked_items"] == 4
    assert [i["quantity"] for i in result["bom"]] == [2, 2, 2, 1]
    assert pick(Budget(preference="value", metric="fps"), p)["status"] == "clarify"
    assert "视角2" in pick(Budget(preference="performance", metric="fps", view=2), p)["message"]


@pytest.mark.parametrize("delta,expected", [(-1, "over"), (0, "within"), (1, "within")])
def test_boundary(stock: Stock, book: Book, delta: int, expected: str) -> None:
    limit = rate("cam").unit_price * 4 + Decimal(delta).scaleb(-12)
    result = pick(ceiling(limit))
    assert result["budget"]["budget_status"] == expected
    assert ("selection_ref" in result) == (delta >= 0)
    assert Budget(limit="1.001", unit="万元").ceiling == Budget(limit="10010", unit="元").ceiling


@pytest.mark.parametrize("missing", [True, False])
def test_fallback(stock: Stock, book: Book, missing: bool) -> None:
    camera(stock)
    assert pick(None)["bom"][0]["variant_id"] == "cam"
    delivery.load_book.assert_not_called()
    book.rates["cam"] = [] if missing else [rate("cam", 2)]
    a = pick(ceiling(rate("cam").unit_price * 4))
    assert a["bom"][0]["variant_id"] == "other" and sum(x["quantity"] for x in a["bom"]) == 4
    assert a["pairing_evidence"][0][:2] == ["other-lens", "other-lamp"]
    assert ("未核清" in a["message"]) == missing
    delivery.load_book.assert_called_once()


def test_s072(stock: Stock, book: Book) -> None:
    p = work()
    v = p.views[0]
    v.fov_x_mm, v.fov_y_mm = 80, 60
    v.tasks[0].defect_mm = 0.1
    camera(stock, "weak")
    for key, w in (("cam", 2400), ("weak", 2048)):
        stock.parts[key].specs.update(width_px=w, height_px=w * 3 // 4, sensor_width_mm=8, sensor_height_mm=6)
    book.rates["weak"] = [rate("weak", 0)]
    result = pick(Budget(preference="cost"), p)
    assert any("划痕" in task and "2400×1800" in task for task in result["tasks"])
    assert result["bom"][0]["variant_id"] == "cam"
    assert "weak" not in delivery.load_book.call_args.args[-1]


def test_light_substitution(stock: Stock, book: Book) -> None:
    lamp = stock.parts["lamp"]
    lamp.specs.update(active_length_mm=120, active_width_mm=80, color="红")
    stock.parts["z"] = component("z", "light", "striplight", **lamp.specs)
    stock.links["cam", "z"] = "light2"
    stock.links["z", "ctrl"] = "compatible"
    book.grant.units["z"] = "台"
    book.rates["z"] = [rate("z", 0)]
    limit = ceiling(rate("cam").unit_price * 3)
    assert "亮度" in pick(limit)["message"]
    for k in ["lamp", "z"]:
        stock.parts[k].specs.update(photometry_condition="同光路距离", illuminance_lux=700)
    stock.parts["z"].specs["active_length_mm"] = 50
    assert pick(limit)["budget"]["budget_status"] == "unknown"
    stock.parts["z"].specs["active_length_mm"] = 120
    assert pick(limit)["bom"][2]["variant_id"] == "z"


def test_value_and_limits(stock: Stock, book: Book) -> None:
    camera(stock)
    book.rates["cam"] = [rate("cam", 2)]
    value = Budget(preference="value", metric="fps")
    assert pick(value)["bom"][0]["variant_id"] == "other"
    stock.parts["cam"].specs["fps"] = 60
    assert pick(value)["status"] == "clarify"
    assert pick(Budget(preference="cost"))["bom"][0]["variant_id"] == "other"
    perf = Budget(preference="performance", metric="fps")
    assert pick(perf)["bom"][0]["variant_id"] == "cam"
    capped = perf.model_copy(update={"limit": str(rate("cam").unit_price * 4), "unit": "元"})
    assert pick(capped)["bom"][0]["variant_id"] == "other"
    book.rates["cam"] = [rate("cam")]
    assert pick(value)["bom"][0]["variant_id"] == "cam"


def test_technical_blocks(stock: Stock, book: Book) -> None:
    camera(stock)
    second = stock.parts["other"]
    stock.parts["other"] = replace(second, item=replace(second.item, product_id="p_cam"))
    assert pick(ceiling(Decimal(0)))["status"] == "clarify"
    stock.blocked.add(frozenset(("lens", "lamp")))
    assert pick(ceiling(Decimal(0)))["status"] != "ok"
    delivery.load_book.assert_not_called()


def test_search_limit(stock: Stock, book: Book, monkeypatch: pytest.MonkeyPatch) -> None:
    camera(stock)
    monkeypatch.setattr(delivery, "_SEARCH_LIMIT", 1)
    result = pick(ceiling(Decimal(0)))
    assert result["budget"]["budget_status"] == "unknown" and "搜索" in result["message"]
    assert "搜索" in pick(ceiling(rate("cam", 4).unit_price))["message"]


@pytest.mark.parametrize("problem", ["missing", "rule", "ambiguous", "unit", "no_unit", "package"])
def test_unpriced(book: Book, problem: str) -> None:
    row = rate("ctrl")
    book.rates["ctrl"] = {
        "missing": [],
        "rule": [replace(row, pricing_rule_id="private_rule")],
        "ambiguous": [row, row],
        "unit": [replace(row, unit="套")],
    }.get(problem, [row])
    if problem == "no_unit":
        book.grant.units.clear()
    if problem == "package":
        book.grant.units["ctrl"] = "箱"
        book.rates["ctrl"] = [replace(row, unit="箱")]
    result = pick(ceiling(rate("cam", 9).unit_price))
    assert result["budget"]["budget_status"] == "unknown"
    assert result["budget"]["quote_status"] == ("unpriced" if problem == "no_unit" else "partial")
    assert pick(Budget(preference="value", metric="fps"))["selection_ref"]


def test_ref_and_privacy(stock: Stock, book: Book) -> None:
    old, payload = delivery.prepare(work(), Mock())
    content = [work().model_dump(exclude={"budget"}), payload.model_dump(), old["bom"]]
    assert (
        old["selection_ref"]
        == sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    )
    stock.parts["cam"].specs.update(unit_price=998877, discount=998877)
    limit = ceiling(rate("cam", 6).unit_price)
    first = pick(limit)
    raw = json.dumps(first)
    assert "998877" not in raw and str(limit.limit) not in raw and str(rate("cam").unit_price) not in raw
    book.rates["cam"] = [rate("cam", 2)]
    assert first["selection_ref"] != pick(limit)["selection_ref"]
    assert pick(None)["selection_ref"] == old["selection_ref"]


def test_no_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_QUOTE_GRANTS", raising=False)
    engine = Mock()
    assert load_book(engine, "a@example.invalid", Budget(), {"cam"}).issue
    engine.connect.assert_not_called()


@pytest.mark.parametrize("question", ["有没有设备型号及报价？", "相机多少钱", "给个底价", "能打几折", "交货期几天"])
def test_business(question: str) -> None:
    assert not detect_out_of_scope_text(question).allow_selection
    assert detect_out_of_scope_text("检测和定位，整套设备不能超过预算上限") is None


def test_interleaved_variants(stock: Stock, book: Book) -> None:
    # 按技术顺序为 cam、other、weak，首尾是同型号的不同规格。
    camera(stock)
    camera(stock, "weak", 60)
    stock.parts["cam"].specs["fps"] = 60
    twin = stock.parts["weak"]
    stock.parts["weak"] = replace(twin, item=replace(twin.item, product_id="p_cam", model="LAB-cam"))
    for key in ("cam", "weak"):
        book.rates[key] = [rate(key, 3)]
    cap = ceiling(rate("cam", 4).unit_price)
    assert pick(None)["status"] == "clarify"
    delivery.load_book.assert_not_called()
    for budget in (
        cap,
        Budget(preference="cost"),
        cap.model_copy(update={"preference": "performance", "metric": "fps"}),
    ):
        delivery.load_book.reset_mock()
        selected = pick(budget)
        assert selected["selection_ref"] and selected["bom"][0]["variant_id"] == "other"
        delivery.load_book.assert_called_once()
    assert pick(Budget(preference="performance", metric="fps"))["status"] == "clarify"
    book.rates["weak"] = [rate("weak")]
    assert pick(cap)["status"] == "clarify"
    stock.blocked.add(frozenset(("weak", "lens")))
    assert pick(cap)["bom"][0]["variant_id"] == "other"


@pytest.mark.parametrize(
    "tail,allowed",
    [
        ("型号及价格档位", True),
        ("型号及报价档位", True),
        ("型号和报价 档位", True),
        ("型号及报价单", False),
        ("型号和报价", False),
        ("型号及报价档位和具体单价", False),
        ("型号及报价档位，多少钱一台", False),
        ("型号及报价档位，交期多久", False),
        ("型号及报价档位，能打几折", False),
    ],
)
def test_tier_vs_quote(tail: str, allowed: bool) -> None:
    plan = work()
    output = "OK/NG，附" + tail
    plan.views[0].tasks[0].output = output
    verdict = detect_out_of_scope_text(output)
    assert (verdict is None) == allowed
    result, _ = delivery.prepare(plan, None, evaluate=True)
    assert (result["status"] == "ok") == allowed
    assert "selection_ref" not in result


def test_limit_is_not_a_budget(stock: Stock, book: Book, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from unittest.mock import patch
    from test_mcp_retrieval_service import _load

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with patch.dict(sys.modules), patch.object(sys, "path", list(sys.path)):
        sys.modules.pop("server", None)
        server = _load()
    monkeypatch.setattr(server, "_get_engine", Mock(return_value=Mock()))
    monkeypatch.setattr(server, "_write_audit", Mock())
    plan = work()
    for budget in (None, ceiling(rate("cam", 4).unit_price)):
        plan.budget = budget
        mixed = server.query_hardware_sql(plan=plan, limit=1)
        assert mixed["status"] == "clarify" and "selection_ref" not in mixed
        assert "plan.budget.limit" in mixed["message"] and "单位" in mixed["message"]
    server._get_engine.assert_not_called()
    assert server.query_hardware_sql(plan=plan, limit=5)["selection_ref"]
    plan.budget = ceiling(Decimal(0))
    over = server.query_hardware_sql(plan=plan)
    assert over["status"] == "no_match" and "selection_ref" not in over
    with (
        patch.object(
            server, "check_requirement", return_value={"status": "ok", "computed_metrics": {"required_pixels_x": 1}}
        ),
        patch.object(server, "query_hardware") as query,
    ):
        query.return_value.to_dict.return_value = {"status": "ok"}
        req = Mock(locked_interface=None, locked_resolution_w=None, locked_resolution_h=None)
        assert server.query_hardware_sql(requirement=req, limit=2)["status"] == "ok"
        assert query.call_args.args[1].limit == 2


@pytest.mark.parametrize("suffix", ["单价是多少？", "并给出单价", "折扣是多少？"])
def test_tier_followed_by_direct_request(suffix: str) -> None:
    test_tier_vs_quote("型号及报价档位，" + suffix, False)


@pytest.mark.parametrize("missing,status,verdict", [(False, "no_match", "over"), (True, "partial", "unknown")])
def test_failed_comparison_has_no_proposed_variant(
    stock: Stock, book: Book, missing: bool, status: str, verdict: str
) -> None:
    camera(stock)
    camera(stock, "weak")
    twin = stock.parts["weak"]
    stock.parts["weak"] = replace(twin, item=replace(twin.item, product_id="p_cam", model="LAB-cam"))
    if missing:
        book.rates["cam"] = []
    result = pick(ceiling(rate("cam", 3).unit_price))
    assert result["status"] == status and result["budget"]["budget_status"] == verdict
    assert "selection_ref" not in result and "确认接口" not in result["message"]
    assert "预算" in result["message"]
