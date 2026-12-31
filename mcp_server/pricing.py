"""BOM 核价、预算比选与单价权限隔离（RBAC）模块（对接 vision.v_quote_prices）。

业务铁律：
- 仅使用客户审核通过的 vision.v_quote_prices 报价记录，未录报价严禁编造金额，显式返回“参数库未收录”；
- 普通用户（USER）全链路默认隐藏具体单价与总价金额，仅返回价格档位（经济/主流/高端）与预算合规提示；
- 仅管理员（ADMIN）或显式授权角色可查看单价明细、币种、税率与合计金额。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from sqlalchemy import Engine, text

from selector import NOT_FOUND_MESSAGE

SortStrategy = Literal["balanced", "performance", "budget"]
PRICE_SENSITIVE_KEYS = frozenset({"unit_price", "subtotal", "total", "total_price", "tax_rate", "price_version"})


def is_price_privileged(role: str | None) -> bool:
    return (role or "").strip().upper() in {"ADMIN", "PRICE_VIEWER", "SALES_ADMIN"}


def sanitize_solution_for_role(payload: dict[str, Any], role: str | None) -> dict[str, Any]:
    """根据用户角色对方案或核价结果做单价脱敏，防止越权泄露具体金额。"""
    if is_price_privileged(role):
        return payload
    cleaned = {k: v for k, v in payload.items() if k not in PRICE_SENSITIVE_KEYS}
    for list_key in ("bom", "lines", "items"):
        raw_list = cleaned.get(list_key)
        if isinstance(raw_list, list):
            cleaned[list_key] = [
                {k: v for k, v in item.items() if k not in PRICE_SENSITIVE_KEYS}
                if isinstance(item, dict)
                else item
                for item in raw_list
            ]
    cleaned["price_visibility"] = "tier_only"
    return cleaned


def derive_price_tier(unit_price: float | None) -> str:
    """将已核准单价归档为对外价格档位（仅作档位映射，绝不反推具体金额）。"""
    if unit_price is None:
        return NOT_FOUND_MESSAGE
    if unit_price < 3000:
        return "经济"
    if unit_price <= 15000:
        return "主流"
    return "高端"


def rank_candidates_by_strategy(
    candidates: list[dict[str, Any]],
    strategy: SortStrategy = "balanced",
    budget_limit: float | None = None,
) -> list[dict[str, Any]]:
    """按性价比（balanced）/性能优先（performance）/预算优先（budget）排序并执行预算限额过滤。"""
    filtered = list(candidates)
    if budget_limit is not None and budget_limit > 0:
        filtered = [
            c for c in filtered
            if c.get("unit_price") is None or float(c["unit_price"]) <= budget_limit
        ]

    def _key(item: dict[str, Any]) -> tuple[float, float]:
        perf = float(item.get("score") or 0.5)
        price = item.get("unit_price")
        price_val = float(price) if price is not None and float(price) > 0 else 1e9
        if strategy == "performance":
            return (-perf, price_val)
        if strategy == "budget":
            return (price_val, -perf)
        # balanced: 性价比 = 性能得分 / log10(价格 + 10)
        ratio = perf / (1.0 + (price_val / 10000.0)) if price is not None else perf * 0.4
        return (-ratio, price_val)

    return sorted(filtered, key=_key)


def _lookup_quote_line(
    engine: Engine,
    model_raw: str,
    qty: int,
    customer_ref: str,
    quote_date: date,
    variant_id: str = "",
) -> dict[str, Any] | None:
    sql = text(
        "SELECT q.price_id, q.variant_id, c.name_zh || '/' || c.name_en AS brand, c.model_raw, "
        "q.price_version, q.unit, q.currency, q.tax_included, q.tax_rate, q.unit_price "
        "FROM vision.v_quote_prices q "
        "JOIN vision.v_catalog c USING (variant_id) "
        "WHERE lower(c.model_raw) = lower(:exact) AND (:vid='' OR q.variant_id=:vid) "
        "  AND q.customer_ref IN (:customer_ref, 'default') "
        "  AND q.min_qty <= :qty AND (q.max_qty IS NULL OR q.max_qty >= :qty) "
        "  AND q.valid_from <= :qdate AND (q.valid_to IS NULL OR q.valid_to >= :qdate) "
        "ORDER BY CASE WHEN q.customer_ref = :customer_ref THEN 0 ELSE 1 END, "
        "         CASE WHEN lower(c.model_raw) = lower(:exact) THEN 0 ELSE 1 END, "
        "         q.valid_from DESC LIMIT 1"
    )
    with engine.connect() as conn:
        if not conn.scalar(text("SELECT has_table_privilege('vision.v_quote_prices', 'SELECT')")):
            return None
        row = conn.execute(
            sql,
            {
                "exact": model_raw.strip(),
                "vid": variant_id,
                "customer_ref": customer_ref.strip() or "default",
                "qty": max(1, int(qty)),
                "qdate": quote_date,
            },
        ).mappings().first()
    return dict(row) if row else None


def evaluate_bom_pricing(
    engine: Engine,
    bom_items: list[dict[str, Any]],
    user_role: str = "USER",
    customer_ref: str = "default",
    budget_limit: float | None = None,
    strategy: SortStrategy = "balanced",
) -> dict[str, Any]:
    """对 BOM 清单进行核价与预算评估，严格按角色决定是否暴露单价明细。"""
    if not bom_items:
        return {"status": "missing_fields", "message": "请提供至少一条 BOM 硬件清单项", "missing_fields": ["bom_items"]}

    privileged = is_price_privileged(user_role)
    today = date.today()
    lines: list[dict[str, Any]] = []
    priced_count = 0
    total_amount = 0.0
    currencies: set[str] = set()
    versions: set[str] = set()

    for idx, raw in enumerate(bom_items, start=1):
        model = str(raw.get("model") or raw.get("model_code") or "").strip()
        qty = max(1, int(raw.get("quantity") or 1))
        category = str(raw.get("category") or "硬件")
        quote = _lookup_quote_line(engine, model, qty, customer_ref, today,
                                   str(raw.get("variant_id") or "")) if model else None
        if quote:
            unit_price = float(quote["unit_price"])
            subtotal = round(unit_price * qty, 2)
            priced_count += 1
            total_amount = round(total_amount + subtotal, 2)
            currencies.add(str(quote["currency"]))
            versions.add(str(quote["price_version"]))
            line = {
                "line_no": idx,
                "category": category,
                "brand": str(quote["brand"]),
                "model": str(quote["model_raw"]),
                "quantity": qty,
                "price_tier": derive_price_tier(unit_price),
                "quote_available": True,
                "unit_price": unit_price,
                "subtotal": subtotal,
                "currency": str(quote["currency"]),
                "tax_included": bool(quote["tax_included"]),
                "price_version": str(quote["price_version"]),
            }
        else:
            line = {
                "line_no": idx,
                "category": category,
                "brand": str(raw.get("brand") or NOT_FOUND_MESSAGE),
                "model": model or NOT_FOUND_MESSAGE,
                "quantity": qty,
                "price_tier": NOT_FOUND_MESSAGE,
                "quote_available": False,
                "note": "报价表未收录该型号，严禁编造金额，请联系商务补录",
            }
        lines.append(line)

    if priced_count == len(lines):
        quote_status = "complete"
    elif priced_count > 0:
        quote_status = "partial"
    else:
        quote_status = "unpriced"

    within_budget: bool | None = None
    if budget_limit is not None and budget_limit > 0 and quote_status == "complete" and len(currencies) == 1:
        within_budget = total_amount <= float(budget_limit)

    result: dict[str, Any] = {
        "status": "ok",
        "quote_status": quote_status,
        "priced_items": priced_count,
        "total_items": len(lines),
        "strategy": strategy,
        "within_budget": within_budget,
        "price_visibility": "full_admin" if privileged else "tier_only",
        "currency": next(iter(currencies)) if len(currencies) == 1 else ("MULTI" if currencies else None),
        "price_version": next(iter(versions)) if len(versions) == 1 else None,
        "total": total_amount if quote_status == "complete" and len(currencies) == 1 else None,
        "lines": lines,
        "message": (
            f"核价完成（{quote_status}，已命中 {priced_count}/{len(lines)} 项报价）"
            if privileged
            else f"已完成价格档位与预算评估（{quote_status}，普通用户视图已隐藏具体单价，仅展示价格档位）"
        ),
    }
    return sanitize_solution_for_role(result, user_role)
