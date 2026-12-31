"""硬件成套兼容/互斥校验引擎单元测试（全兼容/卡口冲突/靶面不足/功率不足/中孔平行互斥/缺失核实）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))

from catalog_compatibility import evaluate_pair_rules, parse_sensor_diagonal_mm


def test_parse_sensor_diagonal_mm() -> None:
    assert parse_sensor_diagonal_mm("2/3″") == 11.0
    assert parse_sensor_diagonal_mm("1.1\"") == 17.6
    assert parse_sensor_diagonal_mm("1/1.8'") == 8.93
    assert parse_sensor_diagonal_mm("Φ28.6mm") == 28.6


def test_full_compatible_pass() -> None:
    cam = {"lens_mount": "C", "spec": {"sensor_format": "2/3″", "width_px": 2448, "height_px": 2048}}
    lens = {"lens_mount": "C-Mount", "spec": {"sensor_format": "1.1″", "resolution_mp": 10}}
    light = {"spec": {"has_hole": False, "is_parallel": False, "channels": 1}, "common_spec": {"voltage_v": 24, "power_w": 8}}
    ctrl = {"spec": {"output_v": 24, "channel_output_w": 30, "channels": 4}}
    report = evaluate_pair_rules(cam, lens, light, ctrl)
    assert report.verdict == "pass"


def test_small_lens_sensor_blocked() -> None:
    cam = {"lens_mount": "C", "spec": {"sensor_format": "1.1″", "width_px": 4096, "height_px": 3000}}
    lens = {"lens_mount": "C", "spec": {"sensor_format": "2/3″", "resolution_mp": 12}}
    report = evaluate_pair_rules(camera=cam, lens=lens)
    assert report.verdict == "block"
    assert any(c.rule_id == "R-SENSOR" and c.status == "block" for c in report.checks)


def test_mount_mismatch_and_cs_direction() -> None:
    cam_c = {"lens_mount": "C", "spec": {"sensor_format": "2/3″"}}
    lens_cs = {"lens_mount": "CS", "spec": {"sensor_format": "2/3″"}}
    assert evaluate_pair_rules(camera=cam_c, lens=lens_cs).verdict == "block"

    cam_cs = {"lens_mount": "CS", "spec": {"sensor_format": "2/3″"}}
    lens_c = {"lens_mount": "C", "spec": {"sensor_format": "2/3″"}}
    assert evaluate_pair_rules(camera=cam_cs, lens=lens_c).verdict == "warn"


def test_power_margin_and_hole_parallel_exclusive() -> None:
    light = {"spec": {"has_hole": True, "is_parallel": True, "channels": 2}, "common_spec": {"voltage_v": 24, "power_w": 20}}
    ctrl = {"spec": {"output_v": 24, "channel_output_w": 22, "channels": 1}}
    report = evaluate_pair_rules(light=light, controller=ctrl)
    assert report.verdict == "block"
    blocked_ids = {c.rule_id for c in report.checks if c.status == "block"}
    assert {"R-HOLE-PARALLEL", "R-POWER", "R-CHANNELS"}.issubset(blocked_ids)


def test_missing_fields_honest_warning() -> None:
    cam = {"lens_mount": None, "spec": {}}
    lens = {"lens_mount": "C", "spec": {}}
    report = evaluate_pair_rules(camera=cam, lens=lens)
    assert report.verdict == "warn"
    assert any("参数库未收录" in msg for msg in report.missing_notices)
