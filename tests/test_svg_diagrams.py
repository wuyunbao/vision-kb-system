"""svg_diagrams.py 单元测试：8 类图示的 XML 合法性、无外网引用、参数化与分发契约（纯标准库）。"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
import svg_diagrams as sd  # noqa: E402
from svg_diagrams import DiagramRasterizeError, rasterize_svg_to_png  # noqa: E402

SAMPLE_STATIONS = [
    {"name": "工位1 正面外观检测", "camera_type": "area", "note": "划痕/脏污"},
    {"name": "工位2 尺寸测量", "camera_type": "area", "note": "亚像素边缘"},
    {"name": "工位3 3D高度", "camera_type": "laser", "note": "段差/平面度"},
]
EXTERNAL_URL = re.compile(r"https?://[^\"'\s<>]+")


def test_all_diagrams_valid_xml_without_external_refs() -> None:
    params = {"fov_mm": 100, "working_distance_mm": 300}
    for diagram_type in sd.list_available_diagrams():
        extra: dict[str, object] = {}
        if diagram_type == "multi_station_overview":
            extra = {"stations": SAMPLE_STATIONS}
        elif diagram_type == "multi_station_25d":
            extra = {"payload": {"title": "双工位检测", "layout": {"stations": [
                {"name": "工位1 端面", "camera_type": "area"},
                {"name": "工位2 圆周线扫", "camera_type": "linescan"},
            ]}}}
        elif diagram_type == "shaft_rotary_linescan":
            extra = {"diameter_mm": 60, "line_rate_hz": 4000}
        svg = sd.render_diagram(diagram_type, {**params, **extra})
        root = ET.fromstring(svg)
        assert root.tag.endswith("svg"), diagram_type
        assert root.get("viewBox"), diagram_type
        assert len(svg) > 3000, diagram_type
        urls = [url for url in EXTERNAL_URL.findall(svg) if url != "http://www.w3.org/2000/svg"]
        assert urls == [], f"{diagram_type} 存在外部资源引用: {urls}"
        assert "<script" not in svg and "http" not in svg.replace("http://www.w3.org/2000/svg", "")


def test_ppt_layout_uses_25d_engine_and_html_inlines_lightpath() -> None:
    import renderer
    from solution_models import SolutionPayload

    payload = SolutionPayload(
        title="单工位划痕检测", formula_results=[{"formula_id": "F01"}],
        layout={"working_distance_mm": 300, "fov_mm": 100},
    )
    svg = sd.render_diagram("multi_station_25d", {"payload": payload.model_dump()})
    assert "FOV" in svg and 'font-family="' in svg and 'xmlns="http://www.w3.org/2000/svg"' not in svg
    ET.fromstring(svg)
    html = renderer.render_html(payload, "test")
    assert "光路示意图（2.5D）" in html and "W 300 mm" in html
    assert "http://" not in html and "https://" not in html


def test_workflow_custom_steps_and_default() -> None:
    default_svg = sd.render_diagram("standard_workflow", {})
    assert "OK 放行" in default_svg and "NG 剔除" in default_svg
    assert "上料 / 到位触发" in default_svg
    custom = sd.render_diagram("standard_workflow", {"steps": ["来料", "拍照", "AI 判定"]})
    ET.fromstring(custom)
    assert "来料" in custom and "AI 判定" in custom
    # 超过 7 步自动截断，避免版面溢出
    many = sd.render_diagram("standard_workflow", {"steps": [f"步骤{i}" for i in range(1, 12)]})
    ET.fromstring(many)
    assert "步骤7" in many and "步骤8" not in many


def test_overview_caps_stations_and_renders_all_camera_types() -> None:
    stations = [{"name": f"工位{i}", "camera_type": ["area", "linescan", "laser"][i % 3]} for i in range(1, 10)]
    svg = sd.render_diagram("multi_station_overview", {"stations": stations})
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    texts = [node.text or "" for node in root.iter() if node.tag.endswith("text")]
    assert "工位6" in texts and "工位7" not in texts  # 最多 6 个工位
    assert any("线扫相机" in item for item in texts) and any("3D 线激光" in item for item in texts)
    single = sd.render_diagram("multi_station_overview", {})
    assert "工位 1 检测" in single


def test_shaft_diagram_shows_optional_labels() -> None:
    svg = sd.render_diagram("shaft_rotary_linescan", {"diameter_mm": 60, "line_rate_hz": 4000})
    assert "Ø 60 mm" in svg and "4000 Hz" in svg
    plain = sd.render_diagram("shaft_rotary_linescan", {})
    assert "Ø D" in plain


def test_resolve_diagram_type_by_lighting_method() -> None:
    assert sd.resolve_diagram_type("环形明场") == "brightfield_ring"
    assert sd.resolve_diagram_type("低角度暗场 10°") == "darkfield_low_angle"
    assert sd.resolve_diagram_type("同轴光") == "coaxial"
    assert sd.resolve_diagram_type("背光透射") == "backlight"
    assert sd.resolve_diagram_type("3D线激光三角") == "3d_laser_triangulation"
    assert sd.resolve_diagram_type("brightfield_ring") == "brightfield_ring"
    assert sd.resolve_diagram_type("") == "simple_lightpath"
    assert sd.resolve_diagram_type("未知照明方式") == "simple_lightpath"
    assert sd.resolve_diagram_type("简单光路") == "simple_lightpath"


def test_simple_lightpath_has_wd_label_and_no_rotation() -> None:
    svg = sd.render_diagram("simple_lightpath", {"working_distance_mm": 300, "fov_mm": 100})
    assert "光路示意图" in svg and "W 300 mm" in svg
    assert "旋转" not in svg and "匀速" not in svg
    for axis in ("X", "Y", "Z"):
        assert f">{axis}</text>" in svg
    plain = sd.render_diagram("simple_lightpath", {})
    assert ">W</text>" in plain and "mm" not in plain


def test_unknown_diagram_type_raises() -> None:
    try:
        sd.render_diagram("not_exists")
    except ValueError as exc:
        assert "未知图示类型" in str(exc)
    else:
        raise AssertionError("未知图示类型应抛出 ValueError")


def test_light_path_optional_dimension_labels() -> None:
    svg = sd.render_diagram("brightfield_ring", {"fov_mm": 100, "working_distance_mm": 300})
    assert "WD 300 mm" in svg and "FOV 100 mm" in svg
    plain = sd.render_diagram("brightfield_ring", {})
    assert "FOV" in plain and "WD" in plain and "mm" not in plain.split("FOV")[1][:6]


def test_rasterize_contract() -> None:
    """cairosvg 可用且系统库齐全时返回合法 PNG；环境缺失时抛出结构化异常而非崩溃。"""
    svg = sd.render_diagram("coaxial", {})
    try:
        png = rasterize_svg_to_png(svg, width_px=640)
    except DiagramRasterizeError as exc:
        assert "cairosvg" in str(exc) or "光栅化" in str(exc)
        return
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
