"""仅供浏览器主动查看的当前报价，禁止回写到方案、工具结果或审计。"""

from decimal import Decimal
import re
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import Engine, text

from access import Principal
from selection_budget import Book, load_book
from selection_delivery import ExactItem


class DetailLine(BaseModel):
    category: str
    brand: str
    model: str
    variant_id: str
    quantity: int
    unit: str | None
    unit_price: str | None
    subtotal: str | None
    reason: str


class Detail(BaseModel):
    status: str
    as_of: str
    currency: str
    tax_included: bool
    lines: list[DetailLine]
    total: str | None


def _amount(number: Decimal | None) -> str | None:
    return format(number, "f") if number is not None else None


def _check_controllers(solution: dict[str, Any], items: list[ExactItem]) -> None:
    # 旧版组合方案将设备位映射序列化到两个独立字段。箭头左侧是实物位，右侧可有多个视角。
    binding = re.compile(r"(?<![a-zA-Z0-9_])v\d+_controller(?=\s*→)")
    actual = {slot for item in items for slot in item.slots if slot.endswith("_controller")}
    hardware = solution.get("selected_hardware")
    for row in hardware if isinstance(hardware, list) else ():
        if not isinstance(row, dict):
            continue
        slots = row.get("slots")
        recorded = set(binding.findall(str(row.get("reason", ""))))
        if isinstance(slots, list):
            recorded.update(s for s in slots if isinstance(s, str) and re.fullmatch(r"v\d+_controller", s))
        if not recorded <= actual:
            raise ValueError
    for item in items:
        recorded = set(binding.findall(item.note))
        if recorded and recorded != set(item.slots):
            raise ValueError


def _items(solution: dict[str, Any], reference: str | None) -> list[ExactItem]:
    if (not isinstance(reference, str) or not re.fullmatch("[0-9a-f]{24}", reference)
            or solution.get("selection_ref") != reference
            or solution.get("export_status") not in ("ok", "partial")):
        raise ValueError
    layout = solution.get("layout")
    count = layout.get("camera_count") if isinstance(layout, dict) else None
    if type(count) is not int or not 1 <= count <= 6 or not isinstance(solution.get("bom"), list):
        raise ValueError
    needed = {f"v{i}_{part}" for i in range(1, count + 1) for part in ("camera", "lens", "light")}
    controllers = {f"v{i}_controller" for i in range(1, count + 1)}
    used: set[str] = set()
    products: dict[str, tuple[str, str, str]] = {}
    items: dict[str, ExactItem] = {}
    for row in solution["bom"]:
        if not isinstance(row, dict) or type(row.get("quantity")) is not int:
            raise ValueError
        item = ExactItem.model_validate(row, strict=True)
        identity = (item.category, item.brand, item.model)
        if not item.category.strip() or products.setdefault(item.product_id, identity) != identity:
            raise ValueError
        slots = set(item.slots)
        if (item.source != "vision.v_catalog / v_specs" or item.adoption != "selected"
                or not all(x.strip() for x in (item.brand, item.model, item.product_id, item.variant_id))
                or item.variant_id in items or len(slots) != item.quantity or len(item.slots) != item.quantity
                or len({s.partition("_")[2] for s in slots}) != 1 or used & slots):
            raise ValueError
        used.update(slots)
        items[item.variant_id] = item
    if not needed <= used <= needed | controllers or "v1_controller" not in used:
        raise ValueError
    result = list(items.values())
    _check_controllers(solution, result)
    return result


def _details(book: Book, items: list[ExactItem]) -> Detail:
    if not book.grant:
        if "超时" in book.issue or "暂不可用" in book.issue:
            raise HTTPException(503, "核价服务暂不可用，请稍后重试")
        raise HTTPException(403, "当前无有效价格明细权限")
    lines = []
    for item in items:
        price, reason = book._line(item.variant_id, item.quantity)
        # 行小计与整套总额均走同一 Decimal 累加器。
        subtotal = book.quote([item.model_dump()]).total
        lines.append(DetailLine(category=item.category, brand=item.brand, model=item.model,
                                variant_id=item.variant_id, quantity=item.quantity,
                                unit=book.grant.units.get(item.variant_id), unit_price=_amount(price),
                                subtotal=_amount(subtotal), reason=reason))
    quote = book.quote([item.model_dump() for item in items])
    return Detail(status=quote.status, as_of=book.day.isoformat(), currency=book.grant.currency,
                  tax_included=book.grant.tax_included, lines=lines, total=_amount(quote.total))


def read_quote(engine: Engine | None, user: Principal, *, solution_id: int | None = None,
               filename: str = "") -> Detail:
    if engine is None:
        raise HTTPException(503, "核价服务暂不可用")
    if solution_id is None and not re.fullmatch(r"[A-Za-z0-9_-]+[.]html", filename):
        raise HTTPException(404, "方案不存在或无法唯一确认")
    # 工具调用 ID 不是审计 ID。预览仅能通过受保护的导出文件名反查。
    condition = "id=:id" if solution_id is not None else "right(solution_json->>'html_url', length(:suffix))=:suffix"
    sql = text("""
        SELECT lower(user_email) AS owner, solution_json, tool_args->>'selection_ref' AS reference
        FROM audit_logs WHERE tool_name='render_and_export_solution'
          AND (:admin OR lower(user_email)=:email) AND solution_json IS NOT NULL AND
    """ + condition + " LIMIT 2")
    params = dict(id=solution_id, suffix="/" + filename, admin=user.admin, email=user.email)
    with engine.connect() as conn:
        rows = conn.execute(sql, params).mappings().all()
    if len(rows) != 1:
        raise HTTPException(404, "方案不存在或无法唯一确认")
    row = rows[0]
    if not row["owner"] or not isinstance(row["solution_json"], dict):
        raise HTTPException(422, "缺少可核验的方案归属或清单")
    try:
        items = _items(row["solution_json"], row["reference"])
    except ValueError:
        raise HTTPException(422, "无法确认正式组合选型清单，请重新选型生成方案") from None
    book = load_book(engine, user.email, None, {i.variant_id for i in items},
                     detail_owner=row["owner"], admin=user.admin)
    return _details(book, items)
