"""公式统一入口：注册 F01~F16（补充版规范）与 B01~B05（原表基础公式），并提供元数据目录。

对外契约（与旧版保持兼容）：
- calculate_formula(formula_id, params) -> FormulaResult
- catalog() -> list[dict]  （含参数名、别名、精度，供 MCP/LLM 与前端展示）
- FormulaResult 新增 code / errors / formatted / extra 字段，旧字段全部保留。
"""

from __future__ import annotations

import math
from typing import Any

from formula_core import FormulaInputError, FormulaResult, FormulaSpec, Params, make_error
from formulas_measure import (
    f10_measurement_capability,
    f11_strobe_peak_power,
    f12_calibrated_pixel_equivalent,
    f13_3d_z_accuracy,
    f14_position_tolerance,
    f15_multi_camera_error,
    f16_compute_time,
)
from formulas_optical import (
    b01_forward_fov,
    b02_telecentric_fov,
    b03_sensor_diagonal,
    b04_linescan_rate,
    b05_tof_distance,
    f01_required_pixels,
    f02_required_fps,
    f03_interface_bandwidth,
    f04_focal_length,
    f05_pixel_equivalent,
    f06_motion_blur,
    f07_depth_of_field,
    f08_telecentric_dof,
    f09_distortion_margin,
)

__all__ = [
    "ALL_FORMULA_IDS",
    "FORMULA_REGISTRY",
    "FormulaResult",
    "FormulaSpec",
    "Params",
    "calculate_formula",
    "catalog",
    "register_formula",
]


def _spec(*args: Any, **kwargs: Any) -> FormulaSpec:
    return FormulaSpec(*args[:3], *args[4:], unit=args[3], **kwargs)


FORMULA_REGISTRY: dict[str, FormulaSpec] = {
    "F01": _spec(
        "F01", "所需像素（单边）", "N = FOV × k ÷ d_min，向上取整", "px",
        ("fov_mm", "min_defect_mm", "oversampling_factor"), f01_required_pixels,
        category="光学成像", aliases=(("k", "oversampling_factor"), ("d_min_mm", "min_defect_mm")),
        display_precision=0, result_precision=3,
    ),
    "F02": _spec(
        "F02", "所需帧率", "fps_req = v ÷ H_single 或 单件拍数 ÷ 节拍；选型 ≥ 需求 × 1.2", "fps",
        ("line_speed_mm_s", "frame_height_mm"), f02_required_fps,
        category="光学成像", alternate_params=(("shots_per_piece", "takt_s"),),
        optional_params=("camera_max_fps",),
        aliases=(("v_mm_s", "line_speed_mm_s"), ("h_single_mm", "frame_height_mm")),
        display_precision=2,
    ),
    "F03": _spec(
        "F03", "接口带宽需求", "B = W × H × fps × bit ÷ 8 × 1.15，须 ≤ 接口实测带宽 × 85%", "MB/s",
        ("width_px", "height_px", "fps", "bit_depth"), f03_interface_bandwidth,
        category="光学成像", optional_params=("interface_limit_gbps", "overhead_coefficient"),
        aliases=(("bit", "bit_depth"),), display_precision=1,
    ),
    "F04": _spec(
        "F04", "焦距", "f = WD × 靶面尺寸 ÷ FOV；按标准档向下取档并回代实际 FOV", "mm",
        ("working_distance_mm", "sensor_size_mm", "fov_mm"), f04_focal_length,
        category="光学成像", optional_params=("sensor_height_mm", "fov_h_mm"),
        aliases=(("wd_mm", "working_distance_mm"),), display_precision=2,
    ),
    "F05": _spec(
        "F05", "像素当量", "E = FOV ÷ 像素数（6 位小数）", "mm/px",
        ("fov_mm", "pixel_count"), f05_pixel_equivalent,
        category="光学成像", display_precision=6, result_precision=6,
    ),
    "F06": _spec(
        "F06", "运动拖影", "D = V × Texp；≤1 px 合格 / 1~3 px 警告 W-211 / >3 px 阻断 E-209", "mm",
        ("speed_mm_s", "exposure_us"), f06_motion_blur,
        category="景深曝光", optional_params=("pixel_equivalent_mm", "min_feature_mm"),
        aliases=(("exposure_time_us", "exposure_us"), ("texp_us", "exposure_us")),
        display_precision=4, result_precision=4,
    ),
    "F07": _spec(
        "F07", "景深 DOF（普通镜头）", "DOF ≈ 2 × N × c × (1 + m) ÷ m²；内部 3 位、展示 2 位", "mm",
        ("magnification", "f_number", "circle_of_confusion_mm"), f07_depth_of_field,
        category="景深曝光", aliases=(("m", "magnification"),), display_precision=2, result_precision=3,
    ),
    "F08": _spec(
        "F08", "远心镜头景深", "DOF_tele ≈ 2 × N × c ÷ m²；内部 3 位、展示 2 位", "mm",
        ("magnification", "f_number", "circle_of_confusion_mm"), f08_telecentric_dof,
        category="景深曝光", aliases=(("m", "magnification"),), display_precision=2, result_precision=3,
    ),
    "F09": _spec(
        "F09", "畸变校正视野余量", "FOV_need = FOV × (1 + |distortion| ÷ 100)，含 5% 安装余量", "mm",
        ("fov_mm", "distortion_percent"), f09_distortion_margin,
        category="光学成像", aliases=(("distortion", "distortion_percent"),), display_precision=2,
    ),
    "F10": _spec(
        "F10", "测量能力比与重复精度", "R = T ÷ E；R<5 阻断 E-205 / 5≤R<10 警告 W-203 / R≥10 通过", "倍",
        ("tolerance_mm", "pixel_equivalent_mm"), f10_measurement_capability,
        category="测量能力", aliases=(("tolerance", "tolerance_mm"),), display_precision=1,
    ),
    "F11": _spec(
        "F11", "频闪峰值功率", "P_peak = P_avg × 周期 ÷ 脉宽；等效曝光时间 = 脉宽", "W",
        ("average_power_w", "period_us", "pulse_width_us"), f11_strobe_peak_power,
        category="景深曝光", optional_params=("max_peak_power_w",), display_precision=0,
    ),
    "F12": _spec(
        "F12", "标定法像素当量", "E_cal = 标定板实际间距 ÷ 图像测得像素间距（6 位小数）", "mm/px",
        ("calibration_length_mm", "measured_pixels"), f12_calibrated_pixel_equivalent,
        category="测量能力", display_precision=6, result_precision=6,
    ),
    "F13": _spec(
        "F13", "3D Z 精度按距离外推", "Δz(d) = Δz(d0) × (d ÷ d0)²（近似，仅初筛）", "mm",
        ("nominal_z_mm", "nominal_distance_mm", "target_distance_mm"), f13_3d_z_accuracy,
        category="3D测量", optional_params=("working_range_mm",), display_precision=5,
    ),
    "F14": _spec(
        "F14", "位置度（直径值）", "位置度 = 2 × √(Δx² + Δy²)", "mm",
        ("delta_x_mm", "delta_y_mm"), f14_position_tolerance,
        category="测量能力", display_precision=4,
    ),
    "F15": _spec(
        "F15", "多相机拼接误差累计", "σ_total = √n × σ_single（仅独立随机误差）", "mm",
        ("single_sigma_mm", "camera_count"), f15_multi_camera_error,
        category="测量能力", display_precision=4,
    ),
    "F16": _spec(
        "F16", "算力与节拍", "传统 t = ROI × 系数 ÷ 1e6；深度学习 t = FLOPs ÷ 算力 × 1.5", "ms",
        ("roi_pixels", "algorithm_coeff_ns_per_px"), f16_compute_time,
        category="算力节拍", alternate_params=(("flops_g", "effective_tops"),),
        optional_params=("production_takt_ms",), display_precision=2,
    ),
    "B01": _spec(
        "B01", "正向视场", "FOV = S × WD ÷ f（宽高方向分别计算取较小者）", "mm",
        ("sensor_size_mm", "working_distance_mm", "focal_length_mm"), b01_forward_fov,
        category="基础公式", display_precision=3,
    ),
    "B02": _spec(
        "B02", "远心镜头视场", "FOV = S ÷ β（与工作距离无关）", "mm",
        ("sensor_size_mm", "magnification"), b02_telecentric_fov,
        category="基础公式", aliases=(("beta", "magnification"),), display_precision=3,
    ),
    "B03": _spec(
        "B03", "靶面对角线速算", "D = 16 ÷ n（仅对角线近似，宽高须查数据手册）", "mm",
        ("sensor_inch_denominator",), b03_sensor_diagonal,
        category="基础公式", aliases=(("n", "sensor_inch_denominator"),), display_precision=3,
    ),
    "B04": _spec(
        "B04", "线扫行频", "f_L = v ÷ k_y；超最大行频阻断 E-211", "Hz",
        ("line_speed_mm_s", "pixel_equivalent_y_mm"), b04_linescan_rate,
        category="基础公式", optional_params=("camera_max_line_rate_hz",),
        aliases=(("line_rate", "camera_max_line_rate_hz"),), display_precision=0, result_precision=2,
    ),
    "B05": _spec(
        "B05", "ToF 测距", "d = c × t ÷ 2（c=2.998e8 m/s，t 单位 ns）", "m",
        ("flight_time_ns",), b05_tof_distance,
        category="基础公式", display_precision=3,
    ),
}

ALL_FORMULA_IDS: tuple[str, ...] = tuple(FORMULA_REGISTRY)


def register_formula(spec: FormulaSpec) -> None:
    """扩展注册入口；重复注册同一编号会被拒绝。"""
    if spec.formula_id in FORMULA_REGISTRY:
        raise ValueError(f"公式编号 {spec.formula_id} 已注册")
    FORMULA_REGISTRY[spec.formula_id] = spec


def _known_param_names(spec: FormulaSpec) -> set[str]:
    names: set[str] = set(spec.required_params) | set(spec.optional_params)
    for group in spec.alternate_params:
        names.update(group)
    return names


def _normalize_params(spec: FormulaSpec, params: Params) -> dict[str, float | None]:
    """应用别名映射并只保留该公式登记的已知参数，避免无关键干扰。"""
    raw = {key: value for key, value in params.items() if value is not None}
    for alias, target in spec.aliases:
        if target not in raw and alias in raw:
            raw[target] = raw[alias]
    known = _known_param_names(spec)
    return {key: value for key, value in raw.items() if key in known}


def _missing_fields(spec: FormulaSpec, typed: dict[str, float]) -> tuple[str, ...]:
    groups = (spec.required_params,) + spec.alternate_params
    if any(all(name in typed for name in group) for group in groups):
        return ()
    best = min(groups, key=lambda group: sum(name not in typed for name in group))
    return tuple(name for name in best if name not in typed)


def calculate_formula(formula_id: str, params: Params) -> FormulaResult:
    """按公式编号执行确定性计算，统一处理未知编号、缺失参数、类型错误与业务校验异常。"""
    spec = FORMULA_REGISTRY.get(formula_id)
    if spec is None:
        return FormulaResult(
            formula_id=formula_id,
            name="未知公式",
            status="unknown_formula",
            message="公式编号未定义；可用编号见 available_formulas（F01~F16 补充版公式，B01~B05 原表基础公式）",
        )
    normalized = _normalize_params(spec, params)
    typed: dict[str, float] = {}
    for key, value in normalized.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            return make_error(spec, "E-204", f"E-204【类型错误】{key} 取值 {value!r} 不是有限数值，无法计算。")
        typed[key] = float(value)
    missing = _missing_fields(spec, typed)
    if missing:
        return FormulaResult(
            formula_id=spec.formula_id,
            name=spec.name,
            status="missing_fields",
            missing_fields=missing,
            message="缺失参数: " + ", ".join(missing),
        )
    try:
        if not spec.unit:
            return spec.handler(**typed)
        return spec.handler(spec, typed)
    except FormulaInputError as exc:
        return make_error(spec, exc.code, exc.message)


def catalog() -> list[dict[str, Any]]:
    """返回公式目录（参数名、可选参数、别名与精度），供 MCP/LLM 与前端使用。"""
    return [
        {
            "formula_id": spec.formula_id,
            "name": spec.name,
            "description": spec.description,
            "category": spec.category,
            "unit": spec.unit,
            "required_params": list(spec.required_params),
            "alternate_params": [list(group) for group in spec.alternate_params],
            "optional_params": list(spec.optional_params),
            "aliases": {alias: target for alias, target in spec.aliases},
            "display_precision": spec.display_precision,
            "result_precision": spec.result_precision if spec.result_precision is not None else spec.display_precision,
        }
        for spec in FORMULA_REGISTRY.values()
    ]
