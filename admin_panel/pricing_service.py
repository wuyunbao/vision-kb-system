"""管理后台报价与计价规则维护服务（对接 vision.pricing_rule / product_price / v_price_conflicts）。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import Engine, text

from services import safe_str, write_admin_op_log


def _has_vision_schema(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT to_regnamespace('vision') IS NOT NULL")).scalar())


def list_pricing_overview(engine: Engine, keyword: str | None = None, limit: int = 100) -> dict[str, Any]:
    if not _has_vision_schema(engine):
        return {"schema_ready": False, "rules": [], "prices": [], "conflicts": []}

    clauses = ["1 = 1"]
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 300))}
    if keyword and keyword.strip():
        clauses.append("(p.model_raw ILIKE :kw OR pr.customer_ref ILIKE :kw OR pr.price_version ILIKE :kw)")
        params["kw"] = f"%{keyword.strip()}%"

    with engine.connect() as conn:
        rules = conn.execute(
            text(
                "SELECT pricing_rule_id, version, description, parameters, evidence, status, approved_by, approved_at "
                "FROM vision.pricing_rule ORDER BY version DESC, pricing_rule_id LIMIT 50"
            )
        ).mappings().all()
        prices = conn.execute(
            text(
                "SELECT pr.price_id, pr.variant_id, b.name_zh || '/' || b.name_en AS brand, p.model_raw, "
                "pr.customer_ref, pr.price_version, pr.unit, pr.currency, pr.tax_included, pr.tax_rate, "
                "pr.unit_price, pr.min_qty, pr.max_qty, pr.valid_from, pr.valid_to, pr.evidence, "
                "pr.status, pr.approved_by, pr.approved_at "
                "FROM vision.product_price pr "
                "JOIN vision.variant v USING (variant_id) "
                "JOIN vision.product p USING (product_id) "
                "JOIN vision.brand b USING (brand_id) "
                "WHERE " + " AND ".join(clauses) + " "
                "ORDER BY pr.valid_from DESC, pr.price_id DESC LIMIT :limit"
            ),
            params,
        ).mappings().all()
        conflicts = conn.execute(
            text("SELECT first_id, second_id FROM vision.v_price_conflicts LIMIT 50")
        ).mappings().all()

    return {
        "schema_ready": True,
        "rules": [
            {
                "pricing_rule_id": safe_str(r["pricing_rule_id"]),
                "version": safe_str(r["version"]),
                "description": safe_str(r["description"]),
                "parameters": r["parameters"] if isinstance(r["parameters"], dict) else {},
                "evidence": safe_str(r["evidence"]),
                "status": safe_str(r["status"]),
                "approved_by": safe_str(r["approved_by"]),
                "approved_at": safe_str(r["approved_at"])[:19],
            }
            for r in rules
        ],
        "prices": [
            {
                "price_id": safe_str(r["price_id"]),
                "variant_id": safe_str(r["variant_id"]),
                "brand": safe_str(r["brand"]),
                "model_raw": safe_str(r["model_raw"]),
                "customer_ref": safe_str(r["customer_ref"]),
                "price_version": safe_str(r["price_version"]),
                "unit": safe_str(r["unit"]),
                "currency": safe_str(r["currency"]),
                "tax_included": bool(r["tax_included"]),
                "tax_rate": float(r["tax_rate"]) if r["tax_rate"] is not None else None,
                "unit_price": float(r["unit_price"]),
                "min_qty": int(r["min_qty"]),
                "max_qty": int(r["max_qty"]) if r["max_qty"] is not None else None,
                "valid_from": safe_str(r["valid_from"]),
                "valid_to": safe_str(r["valid_to"]),
                "evidence": safe_str(r["evidence"]),
                "status": safe_str(r["status"]),
                "approved_by": safe_str(r["approved_by"]),
                "approved_at": safe_str(r["approved_at"])[:19],
            }
            for r in prices
        ],
        "conflicts": [{"first_id": safe_str(c["first_id"]), "second_id": safe_str(c["second_id"])} for c in conflicts],
    }


def create_pricing_rule(
    engine: Engine,
    operator_email: str,
    version: str,
    description: str,
    parameters: dict[str, Any],
    evidence: str,
    approve: bool = True,
) -> tuple[bool, str, str]:
    if not _has_vision_schema(engine):
        return False, "vision 数据表未初始化", ""
    rule_id = f"pr_{uuid.uuid4().hex[:12]}"
    status = "approved" if approve else "pending"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO vision.pricing_rule "
                "(pricing_rule_id, version, description, parameters, evidence, status, approved_by, approved_at) "
                "VALUES (:rid, :ver, :desc, CAST(:params AS jsonb), :ev, :st, "
                "CASE WHEN :st = 'approved' THEN :op ELSE NULL END, "
                "CASE WHEN :st = 'approved' THEN now() ELSE NULL END)"
            ),
            {
                "rid": rule_id,
                "ver": version.strip() or "v1",
                "desc": description.strip(),
                "params": json.dumps(parameters or {}, ensure_ascii=False),
                "ev": evidence.strip() or "管理员后台录入",
                "st": status,
                "op": operator_email,
            },
        )
    write_admin_op_log(engine, operator_email, "create_pricing_rule", rule_id, {"version": version, "status": status})
    return True, "计价规则已创建", rule_id


def create_product_price(
    engine: Engine,
    operator_email: str,
    model_raw: str,
    customer_ref: str,
    price_version: str,
    unit_price: float,
    currency: str,
    tax_included: bool,
    tax_rate: float | None,
    min_qty: int,
    max_qty: int | None,
    valid_from: str,
    valid_to: str | None,
    evidence: str,
    approve: bool = True,
) -> tuple[bool, str, str]:
    if not _has_vision_schema(engine):
        return False, "vision 数据表未初始化", ""
    if unit_price < 0:
        return False, "单价不能为负数", ""
    if min_qty <= 0 or (max_qty is not None and max_qty < min_qty):
        return False, "数量段不合法（min_qty 必须 > 0 且 <= max_qty）", ""

    price_id = f"pp_{uuid.uuid4().hex[:12]}"
    status = "approved" if approve else "pending"
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT variant_id, model_raw FROM vision.v_catalog "
                    "WHERE lower(model_raw) = lower(:exact) OR model_raw ILIKE :like "
                    "ORDER BY CASE WHEN lower(model_raw) = lower(:exact) THEN 0 ELSE 1 END LIMIT 1"
                ),
                {"exact": model_raw.strip(), "like": f"%{model_raw.strip()}%"},
            ).mappings().first()
            if not row:
                return False, f"未在已核准参数库中找到型号「{model_raw}」", ""

            conn.execute(
                text(
                    "INSERT INTO vision.product_price "
                    "(price_id, variant_id, customer_ref, price_version, unit, currency, tax_included, "
                    "tax_rate, unit_price, min_qty, max_qty, valid_from, valid_to, evidence, status, approved_by, approved_at) "
                    "VALUES (:pid, :vid, :cref, :pver, '台/套', :cur, :tax_inc, :tax_rate, :uprice, "
                    ":minq, :maxq, CAST(:vfrom AS date), CAST(:vto AS date), :ev, :st, "
                    "CASE WHEN :st = 'approved' THEN :op ELSE NULL END, "
                    "CASE WHEN :st = 'approved' THEN now() ELSE NULL END)"
                ),
                {
                    "pid": price_id,
                    "vid": str(row["variant_id"]),
                    "cref": customer_ref.strip() or "default",
                    "pver": price_version.strip() or "2026Q1",
                    "cur": (currency.strip().upper() or "CNY")[:3],
                    "tax_inc": bool(tax_included),
                    "tax_rate": tax_rate,
                    "uprice": unit_price,
                    "minq": min_qty,
                    "maxq": max_qty,
                    "vfrom": valid_from.strip(),
                    "vto": valid_to.strip() if valid_to and valid_to.strip() else None,
                    "ev": evidence.strip() or "管理员后台录入",
                    "st": status,
                    "op": operator_email,
                },
            )
            conflict = conn.execute(text("SELECT first_id, second_id FROM vision.v_price_conflicts LIMIT 1")).first()
            if conflict:
                raise ValueError(f"日期与数量区间和已有核准报价重叠（{conflict[0]} vs {conflict[1]}），已回滚")
    except ValueError as exc:
        return False, str(exc), ""
    except Exception as exc:  # noqa: BLE001
        return False, f"保存报价失败：{type(exc).__name__} - {exc}", ""

    write_admin_op_log(
        engine, operator_email, "create_product_price", price_id,
        {"model": model_raw.strip(), "customer_ref": customer_ref, "status": status},
    )
    return True, f"报价记录 {price_id} 已保存（{status}）", price_id


def update_price_status(engine: Engine, operator_email: str, price_id: str, new_status: str) -> tuple[bool, str]:
    if new_status not in ("approved", "rejected", "retired", "pending"):
        return False, "状态仅支持 approved / rejected / retired / pending"
    try:
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    "UPDATE vision.product_price SET status = :st, "
                    "approved_by = CASE WHEN :st = 'approved' THEN :op ELSE approved_by END, "
                    "approved_at = CASE WHEN :st = 'approved' THEN now() ELSE approved_at END "
                    "WHERE price_id = :pid"
                ),
                {"st": new_status, "op": operator_email, "pid": price_id},
            )
            if res.rowcount == 0:
                return False, "未找到对应报价记录"
            if new_status == "approved":
                conflict = conn.execute(text("SELECT first_id, second_id FROM vision.v_price_conflicts LIMIT 1")).first()
                if conflict:
                    raise ValueError(f"审批后与已有报价区间冲突（{conflict[0]} vs {conflict[1]}），已拒绝激活")
    except ValueError as exc:
        return False, str(exc)
    write_admin_op_log(engine, operator_email, "update_price_status", price_id, {"status": new_status})
    return True, f"报价 {price_id} 状态已更新为 {new_status}"
