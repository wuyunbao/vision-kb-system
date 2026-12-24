"""formulas.py 单元测试（pytest），覆盖 迁移后的基础公式 规范样本与边界校验。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from formulas import calculate_formula  # noqa: E402


def test_f01_required_pixels_ok() -> None:
    result = calculate_formula(
        "F01",
        {"fov_mm": 100.0, "min_defect_mm": 0.5, "oversampling_factor": 3.0},
    )
    assert result.status == "ok"
    assert result.result == 600.0
    assert result.recommended_pixels == 600


def test_f01_missing_fields_never_defaults() -> None:
    result = calculate_formula("F01", {"fov_mm": 100.0, "min_defect_mm": 0.5})
    assert result.status == "missing_fields"
    assert result.missing_fields == ("oversampling_factor",)
    assert result.result is None


def test_f01_rejects_defect_larger_than_fov() -> None:
    result = calculate_formula(
        "F01",
        {"fov_mm": 10.0, "min_defect_mm": 20.0, "oversampling_factor": 3.0},
    )
    assert result.status == "error"
    assert result.result is None


def test_b01_fov_spec_sample() -> None:
    result = calculate_formula("B01", {"sensor_size_mm": 8.8, "working_distance_mm": 500.0, "focal_length_mm": 50.0})
    assert result.status == "ok"
    assert result.result == 88.0


def test_f04_focal_length_spec_sample() -> None:
    result = calculate_formula("F04", {"sensor_size_mm": 8.8, "working_distance_mm": 500.0, "fov_mm": 50.0})
    assert result.status == "ok"
    assert result.result == 88.0
    assert result.extra["selected_focal_mm"] == 75 and result.extra["actual_fov_mm"] == 58.67


def test_b02_telecentric_fov_spec_sample() -> None:
    result = calculate_formula("B02", {"sensor_size_mm": 8.8, "magnification": 0.2})
    assert result.status == "ok"
    assert result.result == 44.0


def test_b03_sensor_diagonal_spec_sample() -> None:
    result = calculate_formula("B03", {"sensor_inch_denominator": 1.8})
    assert result.status == "ok"
    assert result.result == 8.889


def test_f07_dof_spec_sample() -> None:
    result = calculate_formula("F07", {"f_number": 8.0, "circle_of_confusion_mm": 0.0055, "magnification": 0.176})
    assert result.status == "ok"
    assert result.result == 3.341 and result.formatted == "3.34 mm"


def test_b04_line_rate_spec_sample() -> None:
    result = calculate_formula("B04", {"line_speed_mm_s": 200.0, "pixel_equivalent_y_mm": 0.05})
    assert result.status == "ok"
    assert result.result == 4000.0


def test_b05_tof_distance_spec_sample() -> None:
    result = calculate_formula("B05", {"flight_time_ns": 66.7})
    assert result.status == "ok"
    assert result.result == 9.998


def test_zero_division_and_bounds_protection() -> None:
    assert calculate_formula("B01", {"sensor_size_mm": 8.8, "working_distance_mm": 500.0, "focal_length_mm": 0.0}).status == "error"
    assert calculate_formula("B03", {"sensor_inch_denominator": 5.0}).status == "error"
    assert calculate_formula("B05", {"flight_time_ns": 500}).status == "warning"
