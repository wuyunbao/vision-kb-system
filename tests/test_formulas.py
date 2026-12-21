"""formulas.py 单元测试（pytest），覆盖 F01~F08 规范样本与边界校验。"""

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
        {"fov_mm": 10.0, "min_defect_mm": 20.0, "oversampling_factor": 2.0},
    )
    assert result.status == "error"
    assert result.result is None


def test_f02_fov_spec_sample() -> None:
    result = calculate_formula("F02", {"sensor_mm": 8.8, "wd_mm": 500.0, "focal_length_mm": 50.0})
    assert result.status == "ok"
    assert result.result == 88.0


def test_f03_focal_length_spec_sample() -> None:
    result = calculate_formula("F03", {"sensor_mm": 8.8, "wd_mm": 500.0, "fov_mm": 50.0})
    assert result.status == "ok"
    assert result.result == 88.0
    assert "75mm" in result.message and "105mm" in result.message


def test_f04_telecentric_fov_spec_sample() -> None:
    result = calculate_formula("F04", {"sensor_mm": 8.8, "magnification": 0.2})
    assert result.status == "ok"
    assert result.result == 44.0


def test_f05_sensor_diagonal_spec_sample() -> None:
    result = calculate_formula("F05", {"inch_denominator": 1.8})
    assert result.status == "ok"
    assert result.result == 8.889


def test_f06_dof_spec_sample() -> None:
    result = calculate_formula("F06", {"f_number": 8.0, "coc_mm": 0.0055, "magnification": 0.176})
    assert result.status == "ok"
    assert result.result == 3.34


def test_f07_line_rate_spec_sample() -> None:
    result = calculate_formula("F07", {"line_speed_mm_s": 200.0, "pixel_size_mm_px": 0.05})
    assert result.status == "ok"
    assert result.result == 4000.0


def test_f08_tof_distance_spec_sample() -> None:
    result = calculate_formula("F08", {"tof_seconds": 66.7e-9})
    assert result.status == "ok"
    assert result.result == 9.998


def test_zero_division_and_bounds_protection() -> None:
    assert calculate_formula("F02", {"sensor_mm": 8.8, "wd_mm": 500.0, "focal_length_mm": 0.0}).status == "error"
    assert calculate_formula("F05", {"inch_denominator": 5.0}).status == "error"
    assert calculate_formula("F08", {"tof_seconds": 500e-9}).status == "warning"
