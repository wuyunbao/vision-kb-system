"""formulas.py 单元测试：以《计算公式验算样例.xlsx》49 组样例为回归基线，并覆盖口径与校验码分支。

纯标准库实现，可直接 pytest 运行，也可被普通 Python 测试脚本调用。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from formulas import ALL_FORMULA_IDS, calculate_formula, catalog  # noqa: E402

# (公式编号, 输入参数, 验算样例期望值) —— 49 组，与补充资料《计算公式验算样例.xlsx》一一对应
VERIFICATION_SAMPLES: list[tuple[str, dict[str, float], float]] = [
    ("F01", {"fov_mm": 100, "min_defect_mm": 0.1, "oversampling_factor": 3}, 3000),
    ("F01", {"fov_mm": 100, "min_defect_mm": 0.1, "oversampling_factor": 5}, 5000),
    ("F01", {"fov_mm": 80, "min_defect_mm": 0.05, "oversampling_factor": 3}, 4800),
    ("F02", {"line_speed_mm_s": 600, "frame_height_mm": 20}, 30),
    ("F02", {"line_speed_mm_s": 300, "frame_height_mm": 15}, 20),
    ("F02", {"line_speed_mm_s": 1200, "frame_height_mm": 25}, 48),
    ("F03", {"width_px": 2448, "height_px": 2048, "fps": 98, "bit_depth": 8}, 565.0),
    ("F03", {"width_px": 1920, "height_px": 1200, "fps": 51, "bit_depth": 8}, 135.1),
    ("F03", {"width_px": 5328, "height_px": 4608, "fps": 22, "bit_depth": 8}, 621.2),
    ("F04", {"working_distance_mm": 300, "sensor_size_mm": 4.8, "fov_mm": 100}, 14.4),
    ("F04", {"working_distance_mm": 500, "sensor_size_mm": 8.8, "fov_mm": 200}, 22.0),
    ("F04", {"working_distance_mm": 200, "sensor_size_mm": 6.6, "fov_mm": 80}, 16.5),
    ("F05", {"fov_mm": 100, "pixel_count": 2448}, 0.04085),
    ("F05", {"fov_mm": 100, "pixel_count": 3000}, 0.03333),
    ("F05", {"fov_mm": 52.208, "pixel_count": 2048}, 0.02549),
    ("F06", {"speed_mm_s": 300, "exposure_us": 100, "pixel_equivalent_mm": 100 / 2448}, 0.03),
    ("F06", {"speed_mm_s": 600, "exposure_us": 50, "pixel_equivalent_mm": 100 / 2448}, 0.03),
    ("F06", {"speed_mm_s": 1200, "exposure_us": 30, "pixel_equivalent_mm": 52.208 / 2048}, 0.036),
    ("F07", {"magnification": 0.2, "f_number": 8, "circle_of_confusion_mm": 0.003}, 1.44),
    ("F07", {"magnification": 0.1, "f_number": 5.6, "circle_of_confusion_mm": 0.003}, 3.696),
    ("F07", {"magnification": 0.5, "f_number": 11, "circle_of_confusion_mm": 0.005}, 0.66),
    ("F08", {"magnification": 0.2, "f_number": 8, "circle_of_confusion_mm": 0.003}, 1.2),
    ("F08", {"magnification": 0.5, "f_number": 8, "circle_of_confusion_mm": 0.003}, 0.192),
    ("F08", {"magnification": 0.1, "f_number": 4, "circle_of_confusion_mm": 0.003}, 2.4),
    ("F09", {"fov_mm": 100, "distortion_percent": 0.2}, 100.2),
    ("F09", {"fov_mm": 200, "distortion_percent": -0.08}, 200.16),
    ("F09", {"fov_mm": 44, "distortion_percent": 0.1}, 44.04),
    ("F10", {"tolerance_mm": 0.5, "pixel_equivalent_mm": 100 / 2448}, 12.2),
    ("F10", {"tolerance_mm": 0.1, "pixel_equivalent_mm": 100 / 3000}, 3.0),
    ("F10", {"tolerance_mm": 0.05, "pixel_equivalent_mm": 52.208 / 2048}, 2.0),
    ("F11", {"average_power_w": 10, "period_us": 10000, "pulse_width_us": 50}, 2000),
    ("F11", {"average_power_w": 20, "period_us": 20000, "pulse_width_us": 30}, 13333),
    ("F11", {"average_power_w": 5, "period_us": 5000, "pulse_width_us": 100}, 250),
    ("F12", {"calibration_length_mm": 10, "measured_pixels": 245}, 0.04082),
    ("F12", {"calibration_length_mm": 5, "measured_pixels": 122}, 0.04098),
    ("F12", {"calibration_length_mm": 20, "measured_pixels": 489}, 0.0409),
    ("F13", {"nominal_z_mm": 0.0026, "nominal_distance_mm": 300, "target_distance_mm": 600}, 0.0104),
    ("F13", {"nominal_z_mm": 0.0026, "nominal_distance_mm": 300, "target_distance_mm": 900}, 0.0234),
    ("F13", {"nominal_z_mm": 5, "nominal_distance_mm": 3000, "target_distance_mm": 1500}, 1.25),
    ("F14", {"delta_x_mm": 0.02, "delta_y_mm": 0.015}, 0.05),
    ("F14", {"delta_x_mm": 0.01, "delta_y_mm": 0.01}, 0.0283),
    ("F14", {"delta_x_mm": 0.05, "delta_y_mm": 0.03}, 0.1166),
    ("F15", {"single_sigma_mm": 0.01, "camera_count": 3}, 0.0173),
    ("F15", {"single_sigma_mm": 0.02, "camera_count": 4}, 0.04),
    ("F15", {"single_sigma_mm": 0.005, "camera_count": 6}, 0.0122),
    ("F16", {"roi_pixels": 1_000_000, "algorithm_coeff_ns_per_px": 3}, 3.0),
    ("F16", {"roi_pixels": 2_000_000, "algorithm_coeff_ns_per_px": 5}, 10.0),
    ("F16", {"flops_g": 10, "effective_tops": 5}, 3.0),
    ("F16", {"flops_g": 30, "effective_tops": 20}, 2.25),
]


def test_verification_samples() -> None:
    assert len(VERIFICATION_SAMPLES) == 49
    failures: list[str] = []
    for formula_id, params, expected in VERIFICATION_SAMPLES:
        result = calculate_formula(formula_id, params)
        tolerance = max(1e-4, abs(expected) * 1e-4)
        if result.result is None or abs(result.result - expected) > tolerance:
            failures.append(f"{formula_id} {params}: 期望 {expected}，实际 {result.result}（{result.status} {result.message}）")
    assert not failures, "\n".join(failures)


def test_f01_legacy_contract_and_aliases() -> None:
    legacy = calculate_formula("F01", {"fov_mm": 100.0, "min_defect_mm": 0.5, "oversampling_factor": 3.0})
    assert legacy.status == "ok"
    assert legacy.result == 600.0
    assert legacy.recommended_pixels == 600
    assert legacy.formatted == "600 px"
    # 别名 k / d_min_mm 与 oversampling_factor 等价
    alias = calculate_formula("F01", {"fov_mm": 100.0, "d_min_mm": 0.5, "k": 3})
    assert alias.result == legacy.result
    # k 仅允许 {3,5,10}，其余按 E-204 阻断
    invalid_k = calculate_formula("F01", {"fov_mm": 100.0, "min_defect_mm": 0.5, "oversampling_factor": 4})
    assert invalid_k.status == "error" and invalid_k.code == "E-204"


def test_missing_fields_never_defaults() -> None:
    missing = calculate_formula("F01", {"fov_mm": 100.0, "min_defect_mm": 0.5})
    assert missing.status == "missing_fields"
    assert missing.missing_fields == ("oversampling_factor",)
    assert missing.result is None
    # F02 两种模式都缺参时，至少返回一组最小缺失参数
    f02 = calculate_formula("F02", {})
    assert f02.status == "missing_fields" and f02.result is None
    assert set(f02.missing_fields) in (
        {"line_speed_mm_s", "frame_height_mm"},
        {"shots_per_piece", "takt_s"},
    )
    unknown = calculate_formula("F99", {"a": 1})
    assert unknown.status == "unknown_formula"


def test_f04_round_down_and_back_substitution() -> None:
    result = calculate_formula("F04", {"working_distance_mm": 300, "sensor_size_mm": 4.8, "fov_mm": 100})
    assert result.result == 14.4
    assert result.extra["selected_focal_mm"] == 12.0  # 向下取档，不就近取 16
    assert result.extra["actual_fov_mm"] == 120.0  # 回代 FOV 一定覆盖 100 mm
    assert "12 mm" in result.message and "120.00" in result.message
    # 宽高方向分别计算取较小焦距
    both = calculate_formula(
        "F04",
        {"working_distance_mm": 300, "sensor_size_mm": 4.8, "fov_mm": 100, "sensor_height_mm": 3.6, "fov_h_mm": 80},
    )
    assert both.result == 13.5
    assert both.extra["raw_focal_width_mm"] == 14.4 and both.extra["raw_focal_height_mm"] == 13.5
    assert both.extra["selected_focal_mm"] == 12.0
    # 低于最小标准档 8 mm 直接阻断
    too_short = calculate_formula("F04", {"working_distance_mm": 40, "sensor_size_mm": 4.8, "fov_mm": 100})
    assert too_short.status == "error" and too_short.code == "E-102"


def test_precision_rules_from_confirmation() -> None:
    # 像素当量统一 6 位小数（展示与内部）
    pixel_eq = calculate_formula("F05", {"fov_mm": 100, "pixel_count": 2448})
    assert pixel_eq.formatted == "0.040850 mm/px"
    # 景深内部 3 位、展示 2 位
    dof = calculate_formula("F07", {"magnification": 0.1, "f_number": 5.6, "circle_of_confusion_mm": 0.003})
    assert dof.result == 3.696
    assert dof.formatted == "3.70 mm"


def test_f06_blur_three_tiers() -> None:
    pixel_eq = 100 / 2448
    ok = calculate_formula("F06", {"speed_mm_s": 300, "exposure_us": 100, "pixel_equivalent_mm": pixel_eq})
    assert ok.status == "ok" and ok.extra["blur_px"] == 0.73
    warn = calculate_formula("F06", {"speed_mm_s": 500, "exposure_us": 100, "pixel_equivalent_mm": pixel_eq})
    assert warn.status == "warning" and warn.code == "W-211"
    blocked = calculate_formula("F06", {"speed_mm_s": 1500, "exposure_us": 100, "pixel_equivalent_mm": pixel_eq})
    assert blocked.status == "error" and blocked.code == "E-209"
    no_px = calculate_formula("F06", {"speed_mm_s": 300, "exposure_us": 100})
    assert no_px.result == 0.03 and "未判定" in no_px.extra["judgement"]


def test_f10_capability_three_tiers() -> None:
    passed = calculate_formula("F10", {"tolerance_mm": 0.5, "pixel_equivalent_mm": 100 / 2448})
    assert passed.status == "ok" and passed.result == 12.2 and passed.extra["sigma_mm"] == 0.0082
    warned = calculate_formula("F10", {"tolerance_mm": 0.12, "pixel_equivalent_mm": 0.015})
    assert warned.status == "warning" and warned.code == "W-203"
    blocked = calculate_formula("F10", {"tolerance_mm": 0.06, "pixel_equivalent_mm": 0.015})
    assert blocked.status == "error" and blocked.code == "E-205" and blocked.extra["presence_only"] is True


def test_base_formulas_b01_b05() -> None:
    forward = calculate_formula("B01", {"sensor_size_mm": 8.8, "working_distance_mm": 500, "focal_length_mm": 50})
    assert forward.result == 88.0 and forward.formatted == "88.000 mm"
    tele = calculate_formula("B02", {"sensor_size_mm": 8.8, "magnification": 0.2})
    assert tele.result == 44.0
    diagonal = calculate_formula("B03", {"sensor_inch_denominator": 1.8})
    assert diagonal.result == 8.889
    out_of_range = calculate_formula("B03", {"sensor_inch_denominator": 6})
    assert out_of_range.status == "error" and out_of_range.code == "E-102"
    rate = calculate_formula("B04", {"line_speed_mm_s": 200, "pixel_equivalent_y_mm": 0.05})
    assert rate.result == 4000.0 and rate.formatted == "4000 Hz"
    exceeded = calculate_formula(
        "B04", {"line_speed_mm_s": 200, "pixel_equivalent_y_mm": 0.05, "camera_max_line_rate_hz": 3000}
    )
    assert exceeded.status == "error" and exceeded.code == "E-211"
    tof = calculate_formula("B05", {"flight_time_ns": 66.7})
    assert abs(tof.result - 9.998) < 1e-3  # 严格使用 c=2.998e8 m/s
    far = calculate_formula("B05", {"flight_time_ns": 100})
    assert far.status == "warning" and far.code == "W-222"


def test_f02_takt_mode_and_f16_takt_guard() -> None:
    takt = calculate_formula("F02", {"shots_per_piece": 4, "takt_s": 0.5})
    assert takt.result == 8.0 and takt.extra["selection_fps"] == 10
    warning = calculate_formula(
        "F16", {"roi_pixels": 1_000_000, "algorithm_coeff_ns_per_px": 3, "production_takt_ms": 3.5}
    )
    assert warning.status == "warning" and warning.code == "W-226"
    blocked = calculate_formula(
        "F16", {"roi_pixels": 2_000_000, "algorithm_coeff_ns_per_px": 3, "production_takt_ms": 4}
    )
    assert blocked.status == "error" and blocked.code == "E-219"


def test_catalog_lists_all_formulas_with_metadata() -> None:
    entries = catalog()
    assert [entry["formula_id"] for entry in entries] == list(ALL_FORMULA_IDS)
    assert len(entries) == 21
    f04 = next(entry for entry in entries if entry["formula_id"] == "F04")
    assert f04["required_params"] == ["working_distance_mm", "sensor_size_mm", "fov_mm"]
    assert f04["optional_params"] == ["sensor_height_mm", "fov_h_mm"]
    f16 = next(entry for entry in entries if entry["formula_id"] == "F16")
    assert ["flops_g", "effective_tops"] in f16["alternate_params"]
