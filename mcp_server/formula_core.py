"""公式公共契约：结果结构、注册描述与校验/格式化辅助（纯标准库，无数据库依赖）。

口径说明（与业务确认后的截图意见一致）：
- 结果数值按「内部精度」保存、按「展示精度」输出 formatted；景深内部 3 位、展示 2 位，像素当量统一 6 位；
- 阻断性错误写入 errors（E-xxx），可继续的业务警告写入 warnings（W-2xx），绝不编造默认值；
- 缺失参数一律返回 missing_fields，不进入计算。
"""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

Params = Mapping[str, float | None]


@dataclass(frozen=True)
class FormulaResult:
    """确定性公式计算结果契约（字段向后兼容旧版 F01 返回值）。"""

    formula_id: str
    name: str
    status: str
    result: float | None = None
    unit: str | None = None
    recommended_pixels: int | None = None
    warnings: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    message: str = ""
    code: str | None = None
    errors: tuple[str, ...] = ()
    formatted: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FormulaSpec:
    """公式注册描述；required_params 为主参数组，alternate_params 为可选替代参数组。"""

    formula_id: str
    name: str
    description: str
    required_params: tuple[str, ...]
    handler: Callable[..., FormulaResult]
    unit: str = ""
    category: str = ""
    alternate_params: tuple[tuple[str, ...], ...] = ()
    optional_params: tuple[str, ...] = ()
    aliases: tuple[tuple[str, str], ...] = ()
    display_precision: int = 2
    result_precision: int | None = None


class FormulaInputError(Exception):
    """参数校验不通过时由公式处理器抛出，由 calculate_formula 统一转为结构化错误结果。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def make_result(
    spec: FormulaSpec,
    value: float,
    *,
    extra: dict[str, Any] | None = None,
    warnings: tuple[str, ...] = (),
    errors: tuple[str, ...] = (),
    message: str = "",
    code: str | None = None,
    status: str | None = None,
    result_precision: int | None = None,
    display_precision: int | None = None,
    unit: str | None = None,
    recommended_pixels: int | None = None,
) -> FormulaResult:
    """按公式登记的精度口径组装结果：内部精度写 result，展示精度写 formatted。"""
    rp = result_precision if result_precision is not None else (
        spec.result_precision if spec.result_precision is not None else spec.display_precision
    )
    dp = display_precision if display_precision is not None else spec.display_precision
    resolved_unit = unit if unit is not None else spec.unit
    resolved_status = status or ("warning" if warnings else "ok")
    if resolved_status == "error" and not errors and message:
        errors = (message,)
    return FormulaResult(
        formula_id=spec.formula_id,
        name=spec.name,
        status=resolved_status,
        result=round(float(value), rp),
        unit=resolved_unit,
        recommended_pixels=recommended_pixels,
        warnings=warnings,
        message=message or ("计算完成" if not warnings else "计算完成，但存在业务警告"),
        code=code,
        errors=errors,
        formatted=_display(spec, value, dp, resolved_unit, recommended_pixels),
        extra=dict(extra or {}),
    )


def make_error(spec: FormulaSpec, code: str, message: str) -> FormulaResult:
    """阻断性错误结果：result 为空，保留错误码与文案便于审计与界面高亮。"""
    return FormulaResult(
        formula_id=spec.formula_id,
        name=spec.name,
        status="error",
        code=code,
        errors=(message,),
        message=message,
    )


def positive(values: dict[str, float], name: str, label: str, unit: str = "") -> float:
    """物理下限校验：参数必须 > 0，否则按 E-102 阻断。"""
    value = values[name]
    if value <= 0:
        raise FormulaInputError("E-102", f"E-102【参数越界】{label}={value}{unit} 必须大于 0，请修正。")
    return value


def in_range(values: dict[str, float], name: str, label: str, low: float, high: float, unit: str = "") -> float:
    """工程有效区间校验（闭区间），超界按 E-102 阻断。"""
    value = values[name]
    if value < low or value > high:
        raise FormulaInputError(
            "E-102", f"E-102【参数越界】{label}={value}{unit} 超出有效范围 {low}~{high}，请修正。"
        )
    return value


def in_set(values: dict[str, float], name: str, label: str, allowed: tuple[float, ...]) -> float:
    """枚举校验：取值必须落在允许集合内，否则按 E-204 阻断。"""
    value = values[name]
    if not any(math.isclose(value, item, rel_tol=0.0, abs_tol=1e-9) for item in allowed):
        choices = "、".join(f"{item:g}" for item in allowed)
        raise FormulaInputError(
            "E-204", f"E-204【类型错误】{label} 取值 {value:g} 不在允许集合 {{{choices}}} 内。"
        )
    return value


def _display(spec: FormulaSpec, value: float, dp: int, unit: str, pixels: int | None) -> str:
    number = str(pixels) if pixels is not None else f"{value:.{dp}f}"
    if spec.formula_id == "F10" and any(value < t <= float(number) for t in (5, 10)):
        number = str(value)
    return f"{number} {unit}".strip()


def required_pixels(fov: float, k: float, feature: float) -> tuple[float, int]:
    raw = Decimal(str(fov)) * Decimal(str(k)) / Decimal(str(feature))
    return float(raw), int(raw.to_integral_value(rounding=ROUND_CEILING))


def capability(tolerance: float, scale: float, pixels: int = 1) -> Decimal:
    return Decimal(str(tolerance)) * pixels / Decimal(str(scale))


def motion_pixels(speed: float, exposure: float, scale: float, pixels: int = 1) -> Decimal:
    return Decimal(str(speed)) * Decimal(str(exposure)) * pixels / (1000000 * Decimal(str(scale)))
