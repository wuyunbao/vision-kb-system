"""svg_diagrams.py 实时参数化 2.5D SVG 生成单元测试。"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from scene_layout import (  # noqa: E402
    SceneSpec,
    StationSpec,
    infer_scene_spec_from_payload,
    render_25d_layout_svg,
    render_hardware_topology_svg,
    render_workflow_svg,
)


def test_multi_station_25d_layout_and_topology_valid_xml() -> None:
    spec = SceneSpec(
        title="刹车盘端面+圆周双工位复合检测方案",
        stations=[
            StationSpec(
                name="工位1：端面定位与孔位测量",
                camera_type="area_2d",
                camera_label="巴斯勒/Basler a2A2440-98g5m",
                lens_type="telecentric",
                lens_label="长步道/CHIOPT MV65031A",
                lighting="backlight",
                light_label="平行背光",
                workpiece="disc_ring",
                wd_mm=65,
                fov_text="29.3×22.0 mm",
                interface="5GigE",
            ),
            StationSpec(
                name="工位2：圆周划痕旋转线扫",
                camera_type="linescan",
                camera_label="海康威视/hikvision MV-CL041",
                lens_type="linescan",
                lens_label="线扫镜头",
                lighting="line_light",
                light_label="高亮度线光源",
                mount="rotary_axis",
                workpiece="cylinder_shaft",
                wd_mm=180,
                fov_text="圆周展开 200 mm",
                interface="10GigE",
            ),
        ],
        workflow_steps=["上料到位", "双工位同步采图", "畸变与ROI预处理", "亚像素测量+划痕检测", "公差良率判定", "PLC剔除与存档"],
    )
    svg_25d = render_25d_layout_svg(spec)
    svg_topo = render_hardware_topology_svg(spec)
    svg_wf = render_workflow_svg(spec.workflow_steps)

    ET.fromstring(svg_25d)
    ET.fromstring(svg_topo)
    ET.fromstring(svg_wf)
    assert "共 2 工位" in svg_25d
    assert "WD=65mm" in svg_25d
    assert "5GigE" in svg_topo and "10GigE" in svg_topo
    assert "Step 6" in svg_wf


def test_infer_scene_spec_auto_detects_3d_pallet_and_multi_station() -> None:
    spec_3d = infer_scene_spec_from_payload(
        {
            "title": "纸箱托盘拆垛3D结构光定位方案",
            "layout": {"fov_mm": 2000, "working_distance_mm": 2050},
            "selected_hardware": [{"category": "3D结构光相机", "brand": "大华/dahua", "model": "DS5131MG30G"}],
        }
    )
    assert spec_3d.stations[0].camera_type == "structured_3d"
    assert spec_3d.stations[0].workpiece == "box_pallet"
    assert spec_3d.stations[0].mount == "eye_to_hand_robot"
    ET.fromstring(render_25d_layout_svg(spec_3d))

    spec_multi = infer_scene_spec_from_payload({"title": "刹车盘多工位复合视觉检测方案"})
    assert len(spec_multi.stations) == 2


def test_infer_scene_spec_covers_box_film_shaft_and_multi_camera() -> None:
    box = infer_scene_spec_from_payload({"title": "箱体多面外观三工位视觉检测方案"})
    assert len(box.stations) == 3
    assert box.stations[0].workpiece == "flat_plate" or box.stations[0].workpiece == "box_pallet"
    assert box.stations[0].mount == "overhead_gantry"
    assert box.stations[1].mount == "side_angle" and box.stations[2].mount == "side_angle"

    film = infer_scene_spec_from_payload({"title": "薄膜卷材连续检测方案", "layout": {"fov_mm": 600}})
    assert film.stations[0].camera_type == "linescan"
    assert film.stations[0].workpiece == "film_web" and film.stations[0].lighting == "line_light"

    shaft = infer_scene_spec_from_payload({"title": "轴棒旋转线扫检测方案", "layout": {"fov_mm": 80}})
    assert shaft.stations[0].camera_type == "linescan" and shaft.stations[0].lens_type == "linescan"
    assert shaft.stations[0].workpiece == "cylinder_shaft" and shaft.stations[0].mount == "rotary_axis"

    four = infer_scene_spec_from_payload({"title": "四相机多工位外观检测方案"})
    assert len(four.stations) == 4
    two = infer_scene_spec_from_payload({"title": "多相机检测方案", "layout": {"camera_count": 2}})
    assert len(two.stations) == 2
