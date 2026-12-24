"""测量能力、频闪、标定、3D 精度与算力节拍公式处理器：F10~F16（补充版）。"""

from __future__ import annotations

import math

from formula_core import (
    capability,
    FormulaInputError,
    FormulaResult,
    FormulaSpec,
    make_result,
    positive,
)


def f10_measurement_capability(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F10 测量能力比：R = T ÷ E；R<5 阻断 E-205，5≤R<10 警告 W-203，R≥10 通过。"""
    tolerance = positive(v, "tolerance_mm", "公差 T", " mm")
    pixel_eq = positive(v, "pixel_equivalent_mm", "像素当量 E", " mm/px")
    ratio = capability(tolerance, pixel_eq)
    sigma = pixel_eq / 5.0
    extra: dict[str, object] = {
        "sigma_mm": round(sigma, 4),
        "sigma_note": "亚像素经验精度 σ≈E÷5，必须现场标定实测",
    }
    if ratio < 5.0:
        msg = (
            f"E-205【方案不可行】公差/像素当量 = {ratio.normalize()} < 5，量化误差已占公差 20% 以上；"
            "仅可做存在性检测，不能用于合格判定。"
        )
        extra["judgement"] = "阻断（R < 5）"
        extra["presence_only"] = True
        return make_result(spec, ratio, extra=extra, errors=(msg,), code="E-205", status="error", message=msg)
    if ratio < 10.0:
        msg = f"W-203【能力不足】测量能力比 R={ratio.normalize()} 低于经验阈值 10，建议提高分辨率、缩小视场或放宽公差。"
        extra["judgement"] = "警告（5 ≤ R < 10）"
        return make_result(spec, ratio, extra=extra, warnings=(msg,), code="W-203", message=msg)
    extra["judgement"] = "通过（R ≥ 10）"
    return make_result(
        spec,
        ratio,
        extra=extra,
        message=f"测量能力比 R={ratio.normalize()} ≥ 10 通过；亚像素经验精度 σ≈{sigma:.4f} mm（需实测标定）。",
    )


def f11_strobe_peak_power(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F11 频闪峰值功率：P_peak = P_avg × 周期 ÷ 脉宽，等效曝光时间 = 脉宽。"""
    avg = positive(v, "average_power_w", "平均功率 P_avg", " W")
    period = positive(v, "period_us", "周期", " μs")
    pulse = positive(v, "pulse_width_us", "脉宽", " μs")
    if pulse > period:
        raise FormulaInputError(
            "E-102", f"E-102【参数越界】脉宽={pulse:g} μs 大于周期={period:g} μs，占空比不能超过 100%，请修正。"
        )
    peak = avg * period / pulse
    extra: dict[str, object] = {"equivalent_exposure_us": pulse, "duty_cycle": round(pulse / period, 4)}
    max_peak = v.get("max_peak_power_w")
    if max_peak is not None:
        if max_peak <= 0:
            raise FormulaInputError("E-102", f"E-102【参数越界】光源可承受瞬时功率={max_peak:g} W 必须大于 0，请修正。")
        extra["max_peak_power_w"] = max_peak
        if peak > max_peak:
            msg = (
                f"E-102【参数越界】所需峰值功率 {peak:.0f} W 超出光源可承受瞬时功率 {max_peak:g} W；"
                "请延长脉宽或提高平均功率档位。"
            )
            return make_result(spec, peak, extra=extra, errors=(msg,), code="E-102", status="error", message=msg)
    return make_result(
        spec,
        peak,
        extra=extra,
        message=f"峰值功率 {peak:.0f} W（等效曝光=脉宽 {pulse:g} μs）；须核对控制器最小脉宽与响应延迟 luminousdelay。",
    )


def f12_calibrated_pixel_equivalent(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F12 标定法像素当量：E_cal = 标定板实际间距 ÷ 图像测得像素间距，6 位小数。"""
    length = positive(v, "calibration_length_mm", "标定板实际间距", " mm")
    pixels = positive(v, "measured_pixels", "图像测得像素间距", " px")
    value = length / pixels
    return make_result(
        spec,
        value,
        extra={"pixel_equivalent_mm": round(value, 6)},
        message=f"标定像素当量 {value:.6f} mm/px；至少 3 个位置取平均并剔除畸变严重区域。",
    )


def f13_3d_z_accuracy(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F13 3D Z 精度按距离外推：Δz(d) = Δz(d0) × (d ÷ d0)²，仅作初筛。"""
    z0 = positive(v, "nominal_z_mm", "标称 Z 精度 Δz(d0)", " mm")
    d0 = positive(v, "nominal_distance_mm", "标称距离 d0", " mm")
    distance = positive(v, "target_distance_mm", "目标距离 d", " mm")
    value = z0 * (distance / d0) ** 2
    precision = 5 if z0 < 0.01 else 3
    extra: dict[str, object] = {
        "model": "Δz(d) = Δz(d0) × (d ÷ d0)²",
        "extrapolation_ratio": round(distance / d0, 2),
        "precision": precision,
    }
    working_range = v.get("working_range_mm")
    if working_range is not None and distance > working_range:
        msg = (
            f"E-102【参数越界】目标距离 {distance:g} mm 超出厂商标称工作范围 {working_range:g} mm；"
            "请用参数库 mr 字段核对。"
        )
        return make_result(
            spec, value, extra=extra, errors=(msg,), code="E-102", status="error",
            result_precision=precision, display_precision=precision, message=msg,
        )
    return make_result(
        spec,
        value,
        extra=extra,
        result_precision=precision,
        display_precision=precision,
        message=(
            f"外推 Z 精度约 {value:.{precision}f} mm；近似模型 Δz∝d² 仅作初筛，"
            "必须按厂商实测曲线或现场标定确认，不可用于验收判定。"
        ),
    )


def f14_position_tolerance(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F14 位置度（直径值）：位置度 = 2 × √(Δx² + Δy²)。"""
    dx = v["delta_x_mm"]
    dy = v["delta_y_mm"]
    position = 2.0 * math.hypot(dx, dy)
    return make_result(
        spec,
        position,
        extra={"delta_x_mm": dx, "delta_y_mm": dy},
        message=f"位置度 {position:.4f} mm（直径值）；须为同一坐标系下同一特征的偏差，合格判据 ≤ 图纸公差带直径。",
    )


def f15_multi_camera_error(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F15 多相机拼接误差累计：σ_total = √n × σ_single（仅独立随机误差）。"""
    sigma = positive(v, "single_sigma_mm", "单机误差 σ", " mm")
    count = positive(v, "camera_count", "相机数 n")
    if count != int(count):
        raise FormulaInputError("E-204", f"E-204【类型错误】相机数 n 取值 {count:g} 不在允许集合（正整数）内。")
    total = math.sqrt(int(count)) * sigma
    return make_result(
        spec,
        total,
        extra={"camera_count": int(count), "single_sigma_mm": sigma},
        message=f"拼接累计误差 {total:.4f} mm（√n × σ，仅适用于独立随机误差；系统误差须线性叠加）。",
    )


def f16_compute_time(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F16 算力与节拍：传统算法 ROI × 系数 ÷ 1e6；深度学习 FLOPs ÷ 算力 × 1.5。"""
    if "roi_pixels" in v and "algorithm_coeff_ns_per_px" in v:
        roi = positive(v, "roi_pixels", "ROI 像素数", " px")
        coeff = positive(v, "algorithm_coeff_ns_per_px", "算法系数", " ns/px")
        ms = roi * coeff / 1e6
        mode = "传统算法 t = ROI 像素数 × 系数 ÷ 1e6"
        inputs: dict[str, float] = {"roi_pixels": roi, "algorithm_coeff_ns_per_px": coeff}
    else:
        flops = positive(v, "flops_g", "模型 FLOPs", " GFLOPs")
        tops = positive(v, "effective_tops", "有效算力", " TOPS")
        ms = flops / tops * 1.5
        mode = "深度学习 t = FLOPs ÷ 有效算力 × 1.5（含预处理开销）"
        inputs = {"flops_g": flops, "effective_tops": tops}
    extra: dict[str, object] = {**inputs, "mode": mode}
    warnings: list[str] = []
    code: str | None = None
    message = f"单帧处理时间 {ms:.2f} ms（{mode}）。"
    takt = v.get("production_takt_ms")
    if takt is not None:
        if takt <= 0:
            raise FormulaInputError("E-102", f"E-102【参数越界】生产节拍={takt:g} ms 必须大于 0，请修正。")
        usable = takt * 0.8
        utilization = ms / takt * 100.0
        stations = int(math.ceil(ms / takt - 1e-9))
        extra.update(
            {
                "production_takt_ms": takt,
                "usable_takt_ms": round(usable, 2),
                "utilization_percent": round(utilization, 1),
                "stations_needed": stations,
                "meets_80pct_rule": ms <= usable + 1e-9,
            }
        )
        if ms > takt + 1e-9:
            msg = (
                f"E-219【节拍不满足】总节拍 {ms:.2f} ms 超过生产节拍 {takt:g} ms，方案无法上线；"
                "请并行工位、算法优化或 ROI 裁剪。"
            )
            extra["judgement"] = "阻断（超过生产节拍）"
            return make_result(spec, ms, extra=extra, errors=(msg,), code="E-219", status="error", message=msg)
        if ms > usable + 1e-9:
            msg = f"W-226【余量不足】节拍利用率 {utilization:.1f}% 超过 80%，现场波动易停线；建议优化算法或增工位。"
            warnings.append(msg)
            code = "W-226"
            extra["judgement"] = "警告（利用率 > 80%）"
            message = msg
        else:
            extra["judgement"] = "满足（利用率 ≤ 80%）"
            message = f"单帧 {ms:.2f} ms，节拍利用率 {utilization:.1f}% ≤ 80%，满足节拍余量要求。"
    return make_result(spec, ms, extra=extra, warnings=tuple(warnings), code=code, message=message)
