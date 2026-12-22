"""单工位 2.5D 光路示意图（内联 SVG）：环形明场 / 低角度暗场 / 同轴 / 背光 / 3D 线激光三角。

所有图示共用同一套工位框架（相机 → 镜头 → 被测面），仅照明与接收光路不同；
坐标为固定画布 900×520，输出为单文件自包含 SVG，不引用任何外网资源。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from svg_annotations import callout, legend
from svg_simple_lightpath import SIMPLE_LIGHTPATH_TITLE, render_simple_lightpath
from svg_primitives import (
    C_BLUE,
    C_BLUE_D,
    C_BLUE_L,
    C_BORDER,
    C_MUTED,
    C_ORANGE,
    C_PURPLE,
    C_RED,
    C_STEEL_D,
    C_STEEL_M,
    C_STROKE,
    C_YELLOW,
    arrow,
    dimension,
    ellipse,
    iso_box,
    iso_cylinder,
    line,
    polygon,
    svg_document,
    text,
)

LIGHT_PATH_TITLES: dict[str, str] = {
    "simple_lightpath": SIMPLE_LIGHTPATH_TITLE,
    "brightfield_ring": "环形明场光路示意",
    "darkfield_low_angle": "低角度暗场光路示意",
    "coaxial": "同轴光光路示意",
    "backlight": "背光（透射）光路示意",
    "3d_laser_triangulation": "3D 线激光三角测量光路示意",
}

CANVAS_W = 900
CANVAS_H = 520
AXIS_X = 450
LENS_BOTTOM_Y = 250


def _label(prefix: str, params: Mapping[str, Any], key: str, unit: str) -> str:
    value = params.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{prefix} {value:g} {unit}"
    return prefix


def _camera_block() -> str:
    body = iso_box(AXIS_X, 140, 100, 76, 64)
    return "".join(
        [
            body,
            text(AXIS_X + 86, 96, "工业相机", size=14, weight="bold", anchor="start"),
            text(AXIS_X + 86, 116, "面阵 / 线扫", size=12, fill=C_MUTED, anchor="start"),
        ]
    )


def _lens_block() -> str:
    body = iso_cylinder(AXIS_X, LENS_BOTTOM_Y, 32, LENS_BOTTOM_Y - 184, body=C_STEEL_M, top=C_STEEL_D)
    return body + text(AXIS_X + 46, 224, "工业镜头", size=13, anchor="start")


def _plate_block() -> str:
    return iso_box(AXIS_X, 425, 240, 120, 10, top="#eef3f9", right="#c3cfde", left="#a5b5c9", stroke=C_STROKE)


def _cone_block() -> str:
    """成像视场锥：镜头出射到被测面的有效视野范围。"""
    pts = [(AXIS_X - 30, 250), (AXIS_X + 30, 250), (AXIS_X + 48, 388), (AXIS_X - 48, 388)]
    return "".join(
        [
            polygon(pts, C_BLUE, opacity=0.10),
            line(AXIS_X - 30, 250, AXIS_X - 48, 388, stroke=C_BLUE, w=1.2, dash="5 4"),
            line(AXIS_X + 30, 250, AXIS_X + 48, 388, stroke=C_BLUE, w=1.2, dash="5 4"),
        ]
    )


def _wd_fov_dims(params: Mapping[str, Any]) -> str:
    wd_label = _label("WD", params, "working_distance_mm", "mm")
    fov_label = _label("FOV", params, "fov_mm", "mm")
    return "".join(
        [
            line(484, 250, 640, 250, stroke=C_BORDER, w=1, dash="4 4"),
            dimension(628, 250, 628, 415, wd_label, side="right"),
            line(620, 415, 636, 415, stroke=C_MUTED, w=1.2),
            dimension(286, 366, 494, 486, fov_label, side="top"),
            text(AXIS_X, 509, "被测工件（2.5D 示意）", size=12, fill=C_MUTED),
        ]
    )


def _info(
    title: str,
    lines: Sequence[str],
    accent: str,
    legend_items: Sequence[tuple[str, str]],
) -> str:
    return callout(24, 36, 318, title, lines, accent=accent, fill=C_BLUE_L) + legend(24, 506, legend_items)


def render_brightfield_ring(params: Mapping[str, Any] | None = None) -> str:
    params = params or {}
    ring = ellipse(AXIS_X, 252, 88, 26, fill=C_YELLOW, stroke=C_ORANGE, sw=1.6)
    parts = [
        _cone_block(),
        _camera_block(),
        _plate_block(),
        ring,
        _lens_block(),
        text(330, 300, "环形光源（明场）", size=12.5, fill=C_ORANGE, anchor="end"),
        arrow(384, 270, 405, 378, color=C_ORANGE, w=2.0, head=8),
        arrow(516, 270, 495, 378, color=C_ORANGE, w=2.0, head=8),
        arrow(412, 370, 430, 266, color=C_ORANGE, w=1.5, head=7, dash="4 4", opacity=0.9),
        arrow(488, 370, 470, 266, color=C_ORANGE, w=1.5, head=7, dash="4 4", opacity=0.9),
        text(324, 356, "镜面反射入镜头", size=12, fill=C_ORANGE, anchor="end"),
        _wd_fov_dims(params),
        _info(
            "环形明场（Bright Field）",
            [
                "光源与镜头同侧、接近垂直照射；镜面反射光进入镜头，平坦区域亮、划痕与凹坑偏暗。",
                "适用：金属/塑胶平面外观、字符、脏污、浅划痕；环径与入射角按 FOV 和 WD 匹配。",
            ],
            C_BLUE,
            [(C_YELLOW, "照明光"), (C_BLUE, "成像视场"), (C_ORANGE, "镜面反射")],
        ),
    ]
    return svg_document(CANVAS_W, CANVAS_H, LIGHT_PATH_TITLES["brightfield_ring"], "".join(parts))


def render_darkfield_low_angle(params: Mapping[str, Any] | None = None) -> str:
    params = params or {}
    left_bar = polygon([(176, 326), (262, 304), (268, 322), (182, 344)], C_YELLOW, stroke=C_ORANGE, sw=1.4)
    right_bar = polygon([(724, 326), (638, 304), (632, 322), (718, 344)], C_YELLOW, stroke=C_ORANGE, sw=1.4)
    parts = [
        _cone_block(),
        _camera_block(),
        _plate_block(),
        _lens_block(),
        left_bar,
        right_bar,
        text(206, 292, "低角度光源 10°~30°", size=12.5, fill=C_ORANGE, anchor="start"),
        text(694, 292, "低角度光源", size=12.5, fill=C_ORANGE, anchor="end"),
        arrow(270, 320, 398, 382, color=C_ORANGE, w=2.0, head=8),
        arrow(630, 320, 502, 382, color=C_ORANGE, w=2.0, head=8),
        arrow(424, 386, 590, 342, color=C_MUTED, w=1.6, head=7, dash="5 4"),
        text(546, 322, "镜面反射", size=12, fill=C_MUTED, anchor="start"),
        arrow(440, 380, 438, 266, color=C_BLUE_D, w=1.8, head=7),
        arrow(460, 380, 462, 266, color=C_BLUE_D, w=1.8, head=7),
        text(474, 302, "缺陷散射光", size=12, fill=C_BLUE_D, anchor="start"),
        _wd_fov_dims(params),
        _info(
            "低角度暗场（Dark Field）",
            [
                "光源贴近被测面以 10°~30° 掠射，镜面反射光偏离镜头；只有缺陷与边缘的散射光进入镜头，背景暗、划痕凸起亮。",
                "适用：划痕、压伤、毛刺、边缘轮廓、凹凸纹理与异物；环光/条形光按被测面平整度选型。",
            ],
            C_PURPLE,
            [(C_YELLOW, "低角度照明"), (C_BLUE, "成像视场"), (C_MUTED, "镜面反射")],
        ),
    ]
    return svg_document(CANVAS_W, CANVAS_H, LIGHT_PATH_TITLES["darkfield_low_angle"], "".join(parts))


def render_coaxial(params: Mapping[str, Any] | None = None) -> str:
    params = params or {}
    splitter = "".join(
        [
            polygon([(AXIS_X, 266), (AXIS_X + 40, 294), (AXIS_X, 322), (AXIS_X - 40, 294)], "#dbeafe", stroke=C_BLUE, sw=1.4),
            line(AXIS_X - 14, 276, AXIS_X + 14, 312, stroke=C_BLUE, w=2),
        ]
    )
    source = iso_box(712, 312, 92, 68, 54, top="#fef3c7", right=C_YELLOW, left="#f6cf65", stroke=C_ORANGE, sw=1.3)
    parts = [
        _cone_block(),
        line(AXIS_X, 40, AXIS_X, 390, stroke=C_BORDER, w=1, dash="8 5"),
        _camera_block(),
        _plate_block(),
        _lens_block(),
        splitter,
        source,
        text(712, 378, "同轴光源", size=13, fill=C_ORANGE, weight="bold"),
        text(506, 276, "分光镜（45°）", size=12.5, fill=C_BLUE, anchor="start"),
        arrow(640, 294, 494, 294, color=C_ORANGE, w=2.4, head=9),
        arrow(444, 300, 444, 382, color=C_ORANGE, w=2.2, head=8),
        arrow(456, 380, 456, 264, color=C_BLUE, w=1.8, head=8, dash="5 4"),
        text(506, 344, "同轴入射 / 返回", size=12, fill=C_BLUE, anchor="start"),
        _wd_fov_dims(params),
        _info(
            "同轴光（Coaxial）",
            [
                "分光镜把光源折转 90°，使照明光与镜头光轴同轴：垂直入射、垂直接收。",
                "镜面高反光表面成像均匀；适用金属/玻璃/晶圆表面、蚀刻字符、平整划痕与细微色差。",
            ],
            C_BLUE_D,
            [(C_YELLOW, "照明光"), (C_BLUE, "成像与返回光")],
        ),
    ]
    return svg_document(CANVAS_W, CANVAS_H, LIGHT_PATH_TITLES["coaxial"], "".join(parts))


def render_backlight(params: Mapping[str, Any] | None = None) -> str:
    params = params or {}
    panel = iso_box(AXIS_X, 432, 240, 110, 8, top=C_YELLOW, right="#f2c94c", left="#e0b83c", stroke=C_ORANGE, sw=1.3)
    silhouette = iso_box(AXIS_X, 402, 110, 60, 20, top="#475569", right="#334155", left="#1f2933", stroke="#0f172a")
    wd_label = _label("WD", params, "working_distance_mm", "mm")
    parts = [
        _camera_block(),
        _lens_block(),
        panel,
        silhouette,
        _cone_block(),
        arrow(366, 404, 420, 258, color=C_ORANGE, w=1.7, head=7, dash="5 4", opacity=0.9),
        arrow(534, 404, 480, 258, color=C_ORANGE, w=1.7, head=7, dash="5 4", opacity=0.9),
        arrow(430, 418, 438, 398, color=C_ORANGE, w=1.8, head=6),
        arrow(470, 418, 462, 398, color=C_ORANGE, w=1.8, head=6),
        text(616, 466, "背光光源（面板）", size=12.5, fill=C_ORANGE, anchor="start"),
        text(284, 356, "工件剪影", size=12.5, anchor="end"),
        dimension(640, 250, 640, 392, wd_label, side="right"),
        line(484, 250, 648, 250, stroke=C_BORDER, w=1, dash="4 4"),
        _info(
            "背光（Backlight，透射）",
            [
                "光源置于工件后方向上透射，镜头只接收轮廓剪影，边缘对比度极高。",
                "适用：外轮廓/尺寸测量、孔径与间隙、有无与缺件检测；不用于观察表面缺陷。",
            ],
            C_ORANGE,
            [(C_YELLOW, "透射照明"), (C_BLUE, "成像视场")],
        ),
    ]
    return svg_document(CANVAS_W, CANVAS_H, LIGHT_PATH_TITLES["backlight"], "".join(parts))


def render_3d_laser_triangulation(params: Mapping[str, Any] | None = None) -> str:
    params = params or {}
    projector = iso_box(
        210, 190, 90, 70, 56, top="#fecaca", right="#f87171", left="#ef4444", stroke="#b42318", sw=1.3
    )
    camera_group = (
        '<g transform="rotate(18 690 190)">'
        + iso_box(690, 190, 96, 72, 60, top="#e6ecf3", right="#b6c4d6", left="#94a6bd", stroke="#46556b")
        + iso_cylinder(690, 250, 26, 48, body=C_STEEL_M, top=C_STEEL_D)
        + "</g>"
    )
    parts = [
        _plate_block(),
        projector,
        camera_group,
        text(210, 80, "线激光投射器", size=13, fill=C_RED, weight="bold"),
        text(778, 108, "工业相机（倾斜）", size=13, anchor="start", weight="bold"),
        arrow(258, 206, 444, 386, color=C_RED, w=2.4, head=9),
        arrow(462, 382, 656, 254, color=C_BLUE, w=1.8, head=8, dash="5 4"),
        ellipse(452, 390, 20, 6, fill=C_RED, opacity=0.85),
        text(486, 372, "激光光条", size=12, fill=C_RED, anchor="start"),
        dimension(210, 512, 690, 512, "基线 B（投射器 ↔ 相机）", side="top"),
        _info(
            "3D 线激光三角测量",
            [
                "线激光按固定夹角投射到工件表面，高度变化使光条在像面产生位移，按标定关系解算高度。",
                "适用：高度/段差/平面度/体积与轮廓；精度随距离平方衰减（见公式 F13），必须现场标定。",
            ],
            C_RED,
            [(C_RED, "激光光路"), (C_BLUE, "相机接收")],
        ),
    ]
    return svg_document(CANVAS_W, CANVAS_H, LIGHT_PATH_TITLES["3d_laser_triangulation"], "".join(parts))


LIGHT_PATH_RENDERERS = {
    "simple_lightpath": render_simple_lightpath,
    "brightfield_ring": render_brightfield_ring,
    "darkfield_low_angle": render_darkfield_low_angle,
    "coaxial": render_coaxial,
    "backlight": render_backlight,
    "3d_laser_triangulation": render_3d_laser_triangulation,
}
