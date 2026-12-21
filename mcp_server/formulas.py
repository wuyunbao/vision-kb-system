"""机器视觉确定性几何与光学公式模块（无数据库依赖，可供独立单测）。

内置 F01（所需单边像素）与《机器视觉计算公式规范》F02~F08（视场、焦距反算、
远心视场、靶面对角线、景深、线扫行频、ToF 测距），预留 F09~F16 注册扩展接口。
所有公式均执行单位/正数校验、除零保护与物理上下限判断；
输入缺失时返回 missing_fields，绝不编造默认数值。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Mapping

Params = Mapping[str, float | None]
STANDARD_FOCAL_LENGTHS: tuple[int, ...] = (8, 12, 16, 25, 35, 50, 75, 105)
SPEED_OF_LIGHT_M_S = 2.998e8


@dataclass(frozen=True)
class FormulaResult:
    """确定性公式计算结果契约。"""

    formula_id: str
    name: str
    status: str
    result: float | None = None
    unit: str | None = None
    recommended_pixels: int | None = None
    warnings: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class FormulaSpec:
    """公式注册描述，供 F01~F16 扩展。"""

    formula_id: str
    name: str
    description: str
    required_params: tuple[str, ...]
    handler: Callable[..., FormulaResult]


RESERVED_FORMULA_IDS: tuple[str, ...] = tuple(f"F{i:02d}" for i in range(9, 17))


def _positive_number(params: Params, name: str) -> tuple[float | None, str | None]:
    value = params.get(name)
    if value is None:
        return None, None
    if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None, f"参数 {name} 必须为有限数值"
    return float(value), None


def _check_range(val: float, low: float, high: float, label: str, unit: str, warnings: list[str]) -> None:
    if val < low or val > high:
        warnings.append(f"E-102【参数越界】{label}={val}{unit} 超出常见工程范围 {low}~{high}{unit}")


def calc_f01_required_pixels(fov_mm: float, min_defect_mm: float, oversampling_factor: float) -> FormulaResult:
    """F01：所需单边像素 = FOV / (最小缺陷 / 过采样系数)。"""
    if fov_mm <= 0 or min_defect_mm <= 0 or oversampling_factor <= 0:
        return FormulaResult("F01", "所需单边像素", "error", message="FOV、最小缺陷与过采样系数必须大于 0")
    if oversampling_factor < 1:
        return FormulaResult("F01", "所需单边像素", "error", message="过采样系数必须 >= 1（否则无法保证缺陷覆盖像素）")
    if min_defect_mm > fov_mm:
        return FormulaResult("F01", "所需单边像素", "error", message="最小缺陷尺寸不得大于视场 FOV，请检查检测需求")

    warnings: list[str] = []
    if oversampling_factor > 8:
        warnings.append("过采样系数超过常见工程范围（1~8），请确认是否必要")

    raw_pixels = fov_mm / (min_defect_mm / oversampling_factor)
    recommended = int(math.ceil(raw_pixels))
    if recommended > 65535:
        warnings.append("所需单边像素超过常见单芯片物理上限 65535，请增大 FOV、降低过采样或采用多相机拼接")
    if recommended < 64:
        warnings.append("所需单边像素低于 64，视场与缺陷比例异常，请复核输入")

    status = "warning" if warnings else "ok"
    message = "计算完成" if not warnings else "计算完成，但存在业务警告"
    return FormulaResult(
        formula_id="F01",
        name="所需单边像素",
        status=status,
        result=round(raw_pixels, 3),
        unit="pixel",
        recommended_pixels=recommended,
        warnings=tuple(warnings),
        message=message,
    )


def calc_f02_fov(sensor_mm: float, wd_mm: float, focal_length_mm: float) -> FormulaResult:
    """F02：视场计算 FOV = S * WD / f。"""
    if focal_length_mm <= 0:
        return FormulaResult("F02", "视场计算", "error", message="E-101【除零保护】焦距 focal_length_mm 必须 > 0")
    if sensor_mm <= 0 or wd_mm <= 0:
        return FormulaResult("F02", "视场计算", "error", message="E-102【参数越界】靶面尺寸 S 与工作距离 WD 均须 > 0")

    fov = sensor_mm * wd_mm / focal_length_mm
    warnings: list[str] = []
    _check_range(sensor_mm, 1, 60, "靶面尺寸 S", "mm", warnings)
    _check_range(wd_mm, 20, 3000, "工作距离 WD", "mm", warnings)
    _check_range(focal_length_mm, 5, 200, "焦距 f", "mm", warnings)
    if fov < sensor_mm:
        warnings.append("W-202【放大倍率>1】FOV 小于靶面尺寸，为放大成像，需配显微/微距镜头，景深会显著变浅")
    return FormulaResult(
        formula_id="F02",
        name="视场计算",
        status="warning" if warnings else "ok",
        result=round(fov, 3),
        unit="mm",
        warnings=tuple(warnings),
        message="计算完成" if not warnings else "计算完成，存在工程警告",
    )


def calc_f03_focal_length(sensor_mm: float, wd_mm: float, fov_mm: float) -> FormulaResult:
    """F03：焦距反算（选型）f = S * WD / FOV，并附标准焦距档位就近回代。"""
    if fov_mm <= 0:
        return FormulaResult("F03", "焦距反算", "error", message="E-101【除零保护】目标视场 FOV 必须 > 0")
    if sensor_mm <= 0 or wd_mm <= 0:
        return FormulaResult("F03", "焦距反算", "error", message="E-102【参数越界】靶面尺寸 S 与工作距离 WD 均须 > 0")

    focal = sensor_mm * wd_mm / fov_mm
    warnings: list[str] = []
    if fov_mm < sensor_mm:
        warnings.append("W-202【放大倍率>1】目标视场小于靶面尺寸，普通镜头无法实现，需显微/微距镜头")

    nearby = sorted(STANDARD_FOCAL_LENGTHS, key=lambda std: abs(std - focal))[:2]
    recheck = "；".join(f"{f_std}mm→FOV={round(sensor_mm * wd_mm / f_std, 3)}mm" for f_std in nearby)
    return FormulaResult(
        formula_id="F03",
        name="焦距反算",
        status="warning" if warnings else "ok",
        result=round(focal, 3),
        unit="mm",
        warnings=tuple(warnings),
        message=f"计算完成，就近标准焦距回代：{recheck}",
    )


def calc_f04_telecentric_fov(sensor_mm: float, magnification: float) -> FormulaResult:
    """F04：远心镜头视场 FOV = S / β。"""
    if magnification <= 0:
        return FormulaResult("F04", "远心镜头视场", "error", message="E-101【除零保护】放大倍率 β 不能为 0")
    if sensor_mm <= 0:
        return FormulaResult("F04", "远心镜头视场", "error", message="E-102【参数越界】靶面尺寸 S 必须 > 0")

    fov = sensor_mm / magnification
    warnings: list[str] = []
    _check_range(sensor_mm, 1, 60, "靶面尺寸 S", "mm", warnings)
    _check_range(magnification, 0.05, 5, "放大倍率 β", "", warnings)
    if magnification > 1:
        warnings.append("W-202【放大倍率>1】β>1 需确认镜头为放大型远心镜头")
    return FormulaResult(
        formula_id="F04",
        name="远心镜头视场",
        status="warning" if warnings else "ok",
        result=round(fov, 3),
        unit="mm",
        warnings=tuple(warnings),
        message="计算完成" if not warnings else "计算完成，存在工程警告",
    )


def calc_f05_sensor_diagonal(inch_denominator: float) -> FormulaResult:
    """F05：靶面对角线速算 D = 16 / n。"""
    if inch_denominator <= 0:
        return FormulaResult("F05", "靶面对角线速算", "error", message="E-101【除零保护】靶面标称分母 n 必须 > 0")
    if inch_denominator < 0.5 or inch_denominator > 4:
        return FormulaResult(
            "F05",
            "靶面对角线速算",
            "error",
            message=f"E-102【参数越界】n={inch_denominator} 超出 0.5~4 的适用范围，该公式仅适用于传统英寸标称靶面",
        )
    return FormulaResult(
        formula_id="F05",
        name="靶面对角线速算",
        status="ok",
        result=round(16.0 / inch_denominator, 3),
        unit="mm",
        message="计算完成（近似值，选型须结合实际宽高比）",
    )


def calc_f06_dof(f_number: float, coc_mm: float, magnification: float) -> FormulaResult:
    """F06：景深 DOF = 2 * N * c * (β + 1) / β²。"""
    if magnification <= 0:
        return FormulaResult("F06", "景深 DOF", "error", message="E-101【除零保护】放大倍率 β 不能为 0")
    if f_number <= 0 or coc_mm <= 0:
        return FormulaResult("F06", "景深 DOF", "error", message="E-102【参数越界】光圈 F 数与弥散圆 c 必须 > 0")

    dof = 2.0 * f_number * coc_mm * (magnification + 1.0) / (magnification**2)
    warnings: list[str] = []
    _check_range(f_number, 1.4, 32, "光圈 F 数", "", warnings)
    _check_range(coc_mm, 0.002, 0.05, "弥散圆 c", "mm", warnings)
    _check_range(magnification, 0.01, 10, "放大倍率 β", "", warnings)
    return FormulaResult(
        formula_id="F06",
        name="景深 DOF",
        status="warning" if warnings else "ok",
        result=round(dof, 2),
        unit="mm",
        warnings=tuple(warnings),
        message="计算完成" if not warnings else "计算完成，存在工程警告",
    )


def calc_f07_line_rate(line_speed_mm_s: float, pixel_size_mm_px: float) -> FormulaResult:
    """F07：线扫行频 f_L = v / k_y（按规范向上取整）。"""
    if pixel_size_mm_px <= 0:
        return FormulaResult("F07", "线扫行频", "error", message="E-101【除零保护】纵向像素当量 k_y 不能为 0")
    if line_speed_mm_s <= 0:
        return FormulaResult("F07", "线扫行频", "error", message="E-102【参数越界】产线速度 v 必须 > 0")

    rate = math.ceil(line_speed_mm_s / pixel_size_mm_px)
    warnings: list[str] = []
    _check_range(line_speed_mm_s, 1, 5000, "产线速度 v", "mm/s", warnings)
    _check_range(pixel_size_mm_px, 0.005, 1, "纵向像素当量 k_y", "mm/px", warnings)
    return FormulaResult(
        formula_id="F07",
        name="线扫行频",
        status="warning" if warnings else "ok",
        result=float(rate),
        unit="Hz",
        warnings=tuple(warnings),
        message="计算完成（已按规范向上取整）" if not warnings else "计算完成，存在工程警告",
    )


def calc_f08_tof_distance(tof_seconds: float) -> FormulaResult:
    """F08：ToF 测距 d = c * t / 2。"""
    if tof_seconds <= 0:
        return FormulaResult("F08", "ToF 测距", "error", message="E-102【参数越界】飞行时间 t 必须 > 0")

    distance = SPEED_OF_LIGHT_M_S * tof_seconds / 2.0
    warnings: list[str] = []
    if distance > 50.0:
        warnings.append(f"W-222【超量程】计算距离 {round(distance, 3)} m 超出 ToF 典型量程 0.1~10 m，结果不可靠")
    return FormulaResult(
        formula_id="F08",
        name="ToF 测距",
        status="warning" if warnings else "ok",
        result=round(distance, 3),
        unit="m",
        warnings=tuple(warnings),
        message="计算完成" if not warnings else "计算完成，存在工程警告",
    )


FORMULA_REGISTRY: dict[str, FormulaSpec] = {
    "F01": FormulaSpec("F01", "所需单边像素", "FOV / (min_defect / oversampling)", ("fov_mm", "min_defect_mm", "oversampling_factor"), calc_f01_required_pixels),
    "F02": FormulaSpec("F02", "视场计算", "FOV = S * WD / f", ("sensor_mm", "wd_mm", "focal_length_mm"), calc_f02_fov),
    "F03": FormulaSpec("F03", "焦距反算", "f = S * WD / FOV", ("sensor_mm", "wd_mm", "fov_mm"), calc_f03_focal_length),
    "F04": FormulaSpec("F04", "远心镜头视场", "FOV = S / β", ("sensor_mm", "magnification"), calc_f04_telecentric_fov),
    "F05": FormulaSpec("F05", "靶面对角线速算", "D = 16 / n", ("inch_denominator",), calc_f05_sensor_diagonal),
    "F06": FormulaSpec("F06", "景深 DOF", "DOF = 2*N*c*(β+1)/β²", ("f_number", "coc_mm", "magnification"), calc_f06_dof),
    "F07": FormulaSpec("F07", "线扫行频", "f_L = v / k_y", ("line_speed_mm_s", "pixel_size_mm_px"), calc_f07_line_rate),
    "F08": FormulaSpec("F08", "ToF 测距", "d = c * t / 2", ("tof_seconds",), calc_f08_tof_distance),
}


def register_formula(spec: FormulaSpec) -> None:
    """预留 F09~F16 扩展注册入口；重复注册同一编号会被拒绝。"""
    if spec.formula_id in FORMULA_REGISTRY:
        raise ValueError(f"公式编号 {spec.formula_id} 已注册")
    FORMULA_REGISTRY[spec.formula_id] = spec


def calculate_formula(formula_id: str, params: Params) -> FormulaResult:
    """按公式编号执行计算，统一处理缺失参数与未知编号。"""
    spec = FORMULA_REGISTRY.get(formula_id)
    if spec is None:
        return FormulaResult(
            formula_id=formula_id,
            name="未知公式",
            status="unknown_formula",
            message="公式编号未定义（当前内置 F01~F08，F09~F16 预留扩展）",
        )

    missing = [name for name in spec.required_params if params.get(name) is None]
    if missing:
        return FormulaResult(
            formula_id=spec.formula_id,
            name=spec.name,
            status="missing_fields",
            missing_fields=tuple(missing),
            message="缺失参数: " + ", ".join(missing),
        )

    typed: dict[str, float] = {}
    for name in spec.required_params:
        value, err = _positive_number(params, name)
        if err is not None:
            return FormulaResult(spec.formula_id, spec.name, "error", message=err)
        assert value is not None
        typed[name] = value
    return spec.handler(**typed)


def catalog() -> list[dict[str, object]]:
    """返回公式目录，方便前端或文档展示。"""
    return [
        {
            "formula_id": spec.formula_id,
            "name": spec.name,
            "description": spec.description,
            "required_params": list(spec.required_params),
        }
        for spec in FORMULA_REGISTRY.values()
    ]
