"""兼容互斥规则引擎测试（Mock 规则源）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from compatibility import (  # noqa: E402
    CompatibilitySourceError,
    check_compatibility,
    load_rules,
    load_rules_from_db,
    normalize_category,
)


def _base_items() -> list[dict]:
    return [
        {
            "category": "工业相机", "brand": "海康威视/hikvision", "model": "MV-CA050-12GM",
            "attrs": {
                "camera_type": "area_2d", "lens_mount": "C", "sensor_diagonal_mm": 11.1,
                "resolution_mp": 5.0, "width_px": 2448, "height_px": 2048, "fps": 15,
                "bit_depth": 8, "interface_bandwidth_mbps": 1000,
            },
        },
        {
            "category": "工业镜头", "brand": "长步道/CHIOPT", "model": "FA 25mm",
            "attrs": {
                "lens_mount": "C", "lens_type": "fa", "image_circle_mm": 17.6,
                "resolution_mp": 5.0, "min_wd_mm": 100, "max_wd_mm": 1000,
            },
        },
        {"category": "光源", "brand": "奥普特/OPT", "model": "环形明场", "attrs": {"lighting": "brightfield_ring", "power_w": 12}},
        {"category": "光源控制器", "brand": "奥普特/OPT", "model": "4 通道控制器", "attrs": {"channel_power_w": 30}},
    ]


def _requirement(**overrides) -> dict:
    data = {"task_type": "detection", "material": "diffuse_metal", "wd_mm": 300}
    data.update(overrides)
    return data


def test_mock_rules_load_and_are_unique() -> None:
    rules = load_rules(source="mock")
    assert len(rules) >= 15
    ids = [r.rule_id for r in rules]
    assert len(ids) == len(set(ids))
    kinds = {r.kind for r in rules}
    assert {"attr_eq", "attr_min", "camera_type_requires", "requirement_forbidden", "wd_min", "wd_max", "bandwidth"} <= kinds


def test_clean_selection_passes() -> None:
    result = check_compatibility(_base_items(), _requirement())
    assert result.verdict == "pass"
    assert result.allow_selection is True
    assert result.conflicts == ()
    assert result.missing_attrs == ()
    assert result.source == "mock"
    payload = result.to_dict()
    assert payload["summary"].startswith("阻断 0 项 / 告警 0 项")


def test_mismatched_mount_and_small_image_circle_block() -> None:
    items = _base_items()
    items[1]["attrs"].update({"lens_mount": "CS", "image_circle_mm": 8.0})
    result = check_compatibility(items, _requirement())
    codes = {c.code for c in result.conflicts}
    assert "E-301" in codes and "E-302" in codes
    assert result.verdict == "block"
    assert result.allow_selection is False
    msg = next(c.message for c in result.conflicts if c.code == "E-301")
    assert "CS" in msg and "C" in msg
    assert result.conflicts[0].severity == "error"


def test_linescan_camera_requires_linescan_lens_and_line_light() -> None:
    items = _base_items()
    items[0]["attrs"]["camera_type"] = "linescan"
    items[2]["attrs"]["lighting"] = "brightfield_ring"
    result = check_compatibility(items, _requirement())
    codes = {c.code for c in result.conflicts}
    assert "E-303" in codes
    assert "W-303" in codes
    assert result.verdict == "block"


def test_3d_camera_with_regular_lens_warns() -> None:
    items = _base_items()
    items[0]["attrs"]["camera_type"] = "structured_3d"
    items[2]["attrs"]["lighting"] = "structured_3d"
    result = check_compatibility(items, _requirement())
    assert any(c.code == "W-302" for c in result.conflicts)
    assert result.verdict == "warning"
    assert result.allow_selection is True


def test_light_power_over_controller_blocks() -> None:
    items = _base_items()
    items[2]["attrs"]["power_w"] = 60
    result = check_compatibility(items, _requirement())
    conflict = next(c for c in result.conflicts if c.code == "E-305")
    assert "60" in conflict.message and "30" in conflict.message
    assert result.verdict == "block"


def test_bandwidth_rule_blocks_high_data_rate() -> None:
    items = _base_items()
    items[0]["attrs"].update({"width_px": 5000, "height_px": 4000, "fps": 20, "bit_depth": 8, "interface_bandwidth_mbps": 1000})
    result = check_compatibility(items, _requirement())
    conflict = next(c for c in result.conflicts if c.code == "E-304")
    assert "460.0" in conflict.message
    assert result.verdict == "block"


def test_working_distance_min_and_max() -> None:
    too_close = check_compatibility(_base_items(), _requirement(wd_mm=50))
    assert any(c.code == "E-306" for c in too_close.conflicts)
    too_far = check_compatibility(_base_items(), _requirement(wd_mm=1500))
    assert any(c.code == "W-309" for c in too_far.conflicts)
    assert too_far.verdict == "warning"


def test_requirement_lighting_warnings() -> None:
    items = _base_items()
    items[2]["attrs"]["lighting"] = "backlight"
    result = check_compatibility(items, _requirement(task_type="detection", material="specular_metal"))
    codes = {c.code for c in result.conflicts}
    assert "W-304" in codes
    assert result.verdict == "warning"
    assert result.allow_selection is True

    items[1]["attrs"]["lens_type"] = "telecentric"
    items[2]["attrs"]["lighting"] = "brightfield_ring"
    result2 = check_compatibility(items, _requirement(material="specular_metal"))
    assert any(c.code == "W-306" for c in result2.conflicts)
    assert any(c.code == "W-305" for c in result2.conflicts)


def test_missing_attrs_are_reported_not_guessed() -> None:
    items = [
        {"category": "工业相机", "model": "未提供参数相机"},
        {"category": "工业镜头", "model": "未提供参数镜头"},
    ]
    result = check_compatibility(items, {"task_type": "detection"})
    assert result.conflicts == ()
    assert result.verdict == "pass"
    assert "camera.lens_mount" in result.missing_attrs
    assert "lens.lens_mount" in result.missing_attrs
    assert "C-101" in result.skipped_rules
    assert "requirement.material" in result.missing_attrs
    # 未提供 wd_mm 时 M-301/M-302 也显式跳过
    assert "M-301" in result.skipped_rules


def test_requirement_optional_skips_silently() -> None:
    result = check_compatibility(_base_items(), None)
    assert result.verdict == "pass"
    assert not any(attr.startswith("requirement.") for attr in result.missing_attrs)


def test_category_aliases_and_unknown_items_ignored() -> None:
    assert normalize_category("工业相机") == "camera"
    assert normalize_category("3D相机") == "camera"
    assert normalize_category("工业镜头") == "lens"
    assert normalize_category("光源控制器") == "controller"
    assert normalize_category("光源") == "light"
    assert normalize_category("工控机") is None
    items = _base_items() + [{"category": "工控机", "model": "参数库未收录"}]
    assert check_compatibility(items, _requirement()).verdict == "pass"


def test_db_rule_source_reserved_interface() -> None:
    with pytest.raises(CompatibilitySourceError):
        load_rules(source="db", engine=None)
    with pytest.raises(CompatibilitySourceError):
        load_rules(source="unknown")
    with pytest.raises(CompatibilitySourceError):
        load_rules_from_db(object())
