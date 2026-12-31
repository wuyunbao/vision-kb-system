"""成套联合兼容选型引擎（kit_selector.py）单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

from feasibility import RequirementInput  # noqa: E402
from kit_selector import assemble_compatible_kits, infer_kit_categories  # noqa: E402


def _cam(model: str, w: int, h: int, mount: str, fmt: str, fps: float = 30.0) -> dict:
    return {
        "variant_id": f"v_{model}",
        "brand": "海康威视/hikvision",
        "family": "camera",
        "category_zh": "面阵相机",
        "model": model,
        "lens_mount": mount,
        "data_interface": "GigE",
        "spec": {"width_px": w, "height_px": h, "frame_rate_fps": fps, "sensor_format": fmt},
    }


def _lens(model: str, mount: str, circle_mm: float, mp: float, focal: float = 16.0) -> dict:
    return {
        "variant_id": f"v_{model}",
        "brand": "大华/dahua",
        "family": "lens",
        "category_zh": "普通镜头",
        "model": model,
        "lens_mount": mount,
        "data_interface": None,
        "spec": {"image_circle_mm": circle_mm, "resolution_mp": mp, "focal_length_mm": focal},
    }


def _light(model: str, v: float, w: float, hole: bool = False, parallel: bool = False) -> dict:
    return {
        "variant_id": f"v_{model}",
        "brand": "奥普特/OPT",
        "family": "light",
        "category_zh": "环形光",
        "model": model,
        "lens_mount": None,
        "data_interface": None,
        "spec": {"has_hole": hole, "is_parallel": parallel},
        "common_spec": {"voltage_v": v, "power_w": w},
    }


def _ctrl(model: str, v: float, w: float, ch: int = 4) -> dict:
    return {
        "variant_id": f"v_{model}",
        "brand": "奥普特/OPT",
        "family": "controller",
        "category_zh": "光源控制器",
        "model": model,
        "lens_mount": None,
        "data_interface": None,
        "spec": {"output_v": v, "channel_output_w": w, "channels": ch},
    }


def test_infer_categories_by_scene_and_material() -> None:
    req_m = RequirementInput(scene_mode="2d_area", task_type="measurement", material="金属")
    assert infer_kit_categories(req_m) == ("normalcamera", "telecentriclens", "backlight")

    req_s = RequirementInput(scene_mode="2d_area", task_type="detection", material="镜面铝合金")
    assert infer_kit_categories(req_s) == ("normalcamera", "normallens", "coaxiallight")

    req_l = RequirementInput(scene_mode="linescan", task_type="detection", material="不锈钢")
    assert infer_kit_categories(req_l) == ("linescancamera", "linescanlens", "linelight")

    req_3d = RequirementInput(scene_mode="3d_profile", task_type="positioning", material="纸箱")
    assert infer_kit_categories(req_3d) == ("threestructuredcamera", None, "ringlight")


def test_assemble_kits_avoids_block_mounts_and_bad_controllers() -> None:
    cameras = [
        _cam("CAM-M72-NO-LENS", 4096, 3000, "M72", "35mm", 20),  # 库内无 M72 镜头，应被自动跳过
        _cam("CAM-2MP-C", 1920, 1080, "C", "1/1.8", 40),
        _cam("CAM-5MP-C", 2448, 2048, "C", "2/3", 35),
        _cam("CAM-12MP-C", 4096, 3000, "C", "1.1", 60),
    ]
    lenses = [
        _lens("LENS-SMALL-CS", "CS", 6.0, 2.0),  # CS 口 + 小靶面，应拦截
        _lens("LENS-C-16MP", "C", 18.0, 16.0),   # C 口 + 18mm 像面 + 16MP，兼容全部 C 口相机
    ]
    lights = [
        _light("LIGHT-CONFLICT", 24.0, 10.0, hole=True, parallel=True),  # 中孔+平行互斥，应被跳过
        _light("LIGHT-OK-24V", 24.0, 20.0),
    ]
    controllers = [
        _ctrl("CTRL-48V-BAD", 48.0, 120.0),  # 电压不匹配
        _ctrl("CTRL-24V-LOW", 24.0, 22.0),   # 功率不足 20*1.2=24W
        _ctrl("CTRL-24V-OK", 24.0, 60.0),    # 24V 且 60W >= 24W，完全匹配
    ]

    kits = assemble_compatible_kits(
        required_pixels_x=1800,
        cameras=cameras,
        lenses=lenses,
        lights=lights,
        controllers=controllers,
    )
    assert len(kits) == 3
    assert [k["tier"] for k in kits] == ["budget", "balanced", "performance"]
    assert kits[1]["recommended"] is True
    for kit in kits:
        assert kit["compat_verdict"] == "pass"
        assert kit["camera"]["model"] != "CAM-M72-NO-LENS"
        assert kit["lens"]["model"] == "LENS-C-16MP"
        assert kit["light"]["model"] == "LIGHT-OK-24V"
        assert kit["controller"]["model"] == "CTRL-24V-OK"
