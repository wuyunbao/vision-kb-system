"""仅后端可见的计价范围与单次批量核价。报价记录不进入硬件对象或公共契约。"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
import hmac
import json
import os
from pathlib import Path
from secrets import token_bytes
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StrictBool, field_validator
from sqlalchemy import Engine, bindparam, text
from sqlalchemy.exc import SQLAlchemyError, TimeoutError as PoolTimeout


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    limit: str | None = Field(
        None, pattern=r"^[0-9]{1,24}(?:\.[0-9]{1,12})?$", description="整套设备上限十进制字符串，取消上限时省略"
    )
    unit: Literal["元", "万元", "major"] | None = None
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")
    preference: Literal["limit", "value", "performance", "cost"] = "limit"
    metric: Literal["fps", "line_rate_hz", "width_px"] | None = None
    view: PositiveInt | None = Field(None, strict=True, description="比较第几个视角，从1开始")

    @field_validator("limit", mode="before")
    @classmethod
    def exact(cls, value: object) -> object:
        if type(value) is int or isinstance(value, Decimal):
            return str(value)
        return value

    @property
    def ceiling(self) -> Decimal | None:
        if self.limit is None:
            return None
        with localcontext() as ctx:
            ctx.prec = 48
            return Decimal(self.limit).scaleb(4 if self.unit == "万元" else 0)

    @property
    def denomination(self) -> str | None:
        return self.currency or ("CNY" if self.unit in ("元", "万元") else None)

    def question(self, modes: list[str | None]) -> str:
        if self.preference == "limit" and self.metric:
            return "请确认按指定指标优先性能还是比较性价比。"
        if self.limit is None and self.preference == "limit":
            return "是否有整套设备硬上限（请注明单位），还是只想比较性价比？"
        if self.limit is not None and (not self.unit or not self.denomination):
            return "请确认整套设备上限的计价单位和币种。"
        if self.unit in ("元", "万元") and self.denomination != "CNY":
            return "人民币单位与币种不一致，请确认。"
        if self.preference in ("performance", "value") or (self.preference == "cost" and self.metric):
            if not self.metric:
                return "请指定希望提高的指标，如面阵额定帧率、线扫行频或横向像素数。"
            if self.view is None and len(modes) > 1 or (self.view or 1) > len(modes):
                return "请指定要比较的采集视角序号。"
            mode = modes[(self.view or 1) - 1]
            if mode and self.metric != "width_px" and (self.metric == "fps") != (mode == "area"):
                return "请按成像方式选择面阵帧率或线扫行频。"
        return ""


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    customer_ref: str = Field(min_length=1)
    price_version: str = Field(min_length=1)
    currency: str = Field(pattern="^[A-Z]{3}$")
    tax_included: StrictBool
    as_of: date | Literal["today"]
    detail_access: Literal["none", "own", "admin"] = Field(default="none", exclude=True)
    units: dict[str, str]  # 经业务确认，一件实物恰好对应一个指定报价单位


@dataclass(frozen=True, repr=False)
class Rate:
    price_id: str
    variant_id: str
    unit: str
    min_qty: int
    max_qty: int | None
    valid_from: date
    valid_to: date | None
    unit_price: Decimal
    pricing_rule_id: str | None
    tax_rate: Decimal | None


@dataclass(frozen=True, repr=False)
class Quote:
    status: str
    total: Decimal | None
    counted: int
    gaps: tuple[str, ...]


@dataclass(repr=False)
class Book:
    day: date
    grant: Grant | None = None
    rates: dict[str, list[Rate]] = field(default_factory=dict)
    issue: str = ""

    def _line(self, variant: str, qty: int) -> tuple[Decimal | None, str]:
        if self.issue or not self.grant:
            return None, self.issue or "无报价授权"
        unit = self.grant.units.get(variant)
        if unit not in {"台", "个", "件", "只", "支", "套", "枚", "pcs", "pc", "piece"}:
            return None, "实物与报价单位待确认"
        rows = [
            x
            for x in self.rates.get(variant, ())
            if x.unit == unit and x.min_qty <= qty and (x.max_qty is None or qty <= x.max_qty)
        ]
        if len(rows) != 1:
            return None, "当前条件下无唯一有效报价"
        row = rows[0]
        if row.pricing_rule_id is not None:
            return None, "计价规则待业务确认"
        return row.unit_price, ""

    def quote(self, bom: list[dict[str, Any]]) -> Quote:
        # PostgreSQL numeric 可超过默认 Decimal 精度，按各行有效位和小数位留足累加空间。
        amounts, gaps = [], []
        for item in bom:
            qty = item["quantity"]
            price, reason = self._line(item["variant_id"], qty)
            if price is None:
                gaps.append(f"{item['category']}（{reason}）")
            else:
                amounts.append((price, qty))
        if gaps or not amounts:
            return Quote("partial" if amounts else "unpriced", None, len(amounts), tuple(gaps))
        with localcontext() as ctx:
            ctx.prec = max(p.adjusted() for p, _ in amounts) - min(p.as_tuple().exponent for p, _ in amounts) + 32
            total = sum((p * n for p, n in amounts), Decimal(0))
        return Quote("complete", total, len(amounts), ())

    def seal(self, email: str, variants: set[str]) -> str:
        scope = self.grant.model_dump(exclude={"units"}) if self.grant else None
        rows = [
            (k, self.grant.units.get(k) if self.grant else None, [vars(x) for x in self.rates.get(k, ())])
            for k in sorted(variants)
        ]
        return signed([email, self.day, scope, self.issue, rows])


_LOCAL_KEY = token_bytes(32)


def signed(data: object) -> str:
    key = os.getenv("VISION_MCP_IDENTITY_KEY", "").encode() or _LOCAL_KEY
    body = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hmac.digest(key, b"selection-budget-v1\0" + body, "sha256").hex()


_SQL = text("""
 SELECT price_id, variant_id, unit, min_qty, max_qty, valid_from, valid_to,
        unit_price, pricing_rule_id, tax_rate
 FROM vision.v_quote_prices
 WHERE customer_ref=:customer_ref AND price_version=:price_version
 AND currency=:currency AND tax_included=:tax_included AND variant_id IN :ids
 AND valid_from<=:day AND (valid_to IS NULL OR valid_to>=:day)
 ORDER BY variant_id, price_id
""").bindparams(bindparam("ids", expanding=True))


def _can_view(raw: dict[str, Any], viewer: Grant, email: str, owner: str, admin: bool,
              variants: set[str], day: date) -> bool:
    if viewer.detail_access == "own":
        return owner == email
    if viewer.detail_access != "admin" or not admin or not owner:
        return False
    binding = Grant.model_validate(raw.get(owner))
    # 对方仅提供当前客户绑定，不借用其查看权限或扩大查看者单位范围。
    excluded = {"units", "as_of"}
    return (binding.as_of in ("today", day)
            and binding.model_dump(exclude=excluded) == viewer.model_dump(exclude=excluded)
            and all(binding.units.get(v) == viewer.units.get(v) for v in variants))


def load_book(engine: Engine, email: str, budget: Budget | None, variants: set[str], *,
              detail_owner: str = "", admin: bool = False) -> Book:
    day = date.today()
    path = os.getenv("VISION_QUOTE_GRANTS")
    denied = "未获授权核价，请业务管理员确认"
    if not email or not path:
        return Book(day, issue=denied)
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        record = raw.get(email.lower()) if isinstance(raw, dict) else None
        if record is None:
            return Book(day, issue=denied)
        grant = Grant.model_validate(record)
        if not grant.customer_ref.strip() or not grant.price_version.strip():
            return Book(day, issue=denied)
        if budget is None and not _can_view(raw, grant, email.lower(), detail_owner.lower(), admin, variants, day):
            return Book(day, issue=denied)
    except (OSError, ValueError):
        return Book(day, issue="计价范围配置不可用")
    if grant.as_of not in ("today", day):
        return Book(day, issue="计价日期授权已失效")
    if budget and budget.denomination and grant.currency != budget.denomination:
        return Book(day, issue="币种与已授权报价范围不一致，需业务确认")
    book = Book(day, grant)
    args = grant.model_dump(exclude={"units", "as_of"}) | {"ids": sorted(variants), "day": day}
    try:
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            for row in conn.execute(_SQL, args).mappings():
                rate = Rate(**row)
                book.rates.setdefault(rate.variant_id, []).append(rate)
    except (SQLAlchemyError, TimeoutError) as exc:
        code = getattr(getattr(exc, "orig", None), "pgcode", None)
        if code == "42501":
            return Book(day, issue=denied)
        if code == "57014" or isinstance(exc, (PoolTimeout, TimeoutError)):
            return Book(day, issue="核价查询超时，请稍后重试")
        return Book(day, issue="报价服务暂不可用，请稍后重试")
    return book
