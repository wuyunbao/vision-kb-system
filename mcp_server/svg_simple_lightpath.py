"""基础 2.5D 光路示意图（内联 SVG）：相机 + 视场锥 + 工件 + 工作距离 W + XYZ 坐标轴。

风格对齐客户参考图：等轴测视角、无光源细节、无旋转机构，用于方案 PPT 的“光路示意图”页。
画布 900×580，全部内联样式，不引用任何外网资源。
"""

from __future__ import annotations

from typing import Any, Mapping

from svg_primitives import (
    C_BLUE,
    C_GREEN,
    C_MUTED,
    C_ORANGE,
    C_RED,
    arrow,
    ellipse,
    iso_box,
    iso_point,
    line,
    polygon,
    rect,
    svg_document,
    text,
)

SIMPLE_LIGHTPATH_TITLE = "光路示意图（2.5D）"
CANVAS_W, CANVAS_H = 900, 580
GROUND_CENTER = (450.0, 392.0)
HALF_W, HALF_D = 190.0, 138.0
CONE_INSET = 0.92
APEX = (450.0, 124.0)
BOX_W, BOX_D, BOX_H = 150.0, 100.0, 62.0

# 配色对齐参考图：深蓝地面、浅蓝视场锥、青绿工件、橙色 W 标注
C_GROUND = "#5872a0"
C_GROUND_EDGE = "#3f567e"
C_CONE_FRONT_L = "#a9bfdd"
C_CONE_FRONT_R = "#8fa9cc"
C_CONE_BACK = "#bccde5"
C_CONE_EDGE = "#6f8db8"
C_BOX_TOP = "#2e9e8e"
C_BOX_LEFT = "#1f7a6c"
C_BOX_RIGHT = "#17655a"
C_BOX_STROKE = "#0f4d45"
C_CAMERA = "#1f252c"
C_CAMERA_HI = "#343b44"
C_CAMERA_TAG = "#e0b13a"


def _p(x: float, y: float, z: float = 0.0) -> tuple[float, float]:
    """工件/地面等轴测坐标 → 屏幕坐标（底面中心与地面中心重合）。"""
    return iso_point(GROUND_CENTER[0], GROUND_CENTER[1], x, y, z)


def _ground() -> str:
    corners = [_p(-HALF_W, -HALF_D), _p(HALF_W, -HALF_D), _p(HALF_W, HALF_D), _p(-HALF_W, HALF_D)]
    return polygon(corners, C_GROUND, stroke=C_GROUND_EDGE, sw=1.4, opacity=0.96)


def _frustum() -> str:
    """半透明四棱锥视场：后侧两面更淡，前侧两面更实，保证等轴测层次。"""
    a, b = HALF_W * CONE_INSET, HALF_D * CONE_INSET
    b1, b2, b3, b4 = _p(-a, -b), _p(a, -b), _p(a, b), _p(-a, b)
    base = polygon([b1, b2, b3, b4], "#7f9cc4", opacity=0.16, stroke=C_CONE_EDGE, sw=1.0)
    back_l = polygon([APEX, b4, b1], C_CONE_BACK, opacity=0.20)
    back_r = polygon([APEX, b1, b2], C_CONE_BACK, opacity=0.20)
    front_l = polygon([APEX, b4, b3], C_CONE_FRONT_L, opacity=0.42)
    front_r = polygon([APEX, b3, b2], C_CONE_FRONT_R, opacity=0.36)
    edges = "".join(line(APEX[0], APEX[1], bx, by, stroke=C_CONE_EDGE, w=1.1, opacity=0.55) for bx, by in (b1, b2, b3, b4))
    return base + back_l + back_r + front_l + front_r + edges


def _camera() -> str:
    cx = APEX[0]
    body = rect(cx - 54, 58, 108, 40, fill=C_CAMERA, rx=6)
    top_hi = polygon([(cx - 46, 58), (cx + 46, 58), (cx + 54, 65), (cx - 54, 65)], C_CAMERA_HI)
    tag = rect(cx + 35, 86, 13, 7, fill=C_CAMERA_TAG, rx=1.5)
    lens = rect(cx - 20, 98, 40, 22, fill="#2a3038", rx=2)
    ring = line(cx - 20, 105, cx + 20, 105, stroke="#4a5562", w=1.4)
    glass = ellipse(cx, 120, 14, 3.6, fill="#11161c", stroke="#4a5562", sw=1.0)
    glow = ellipse(cx, 120, 6, 1.6, fill="#5b7fa6", opacity=0.8)
    return body + top_hi + tag + lens + ring + glass + glow


def _workpiece() -> str:
    hw, hd = BOX_W / 2, BOX_D / 2
    shadow = polygon(
        [_p(-hw - 14, -hd - 12), _p(hw + 14, -hd - 12), _p(hw + 14, hd + 12), _p(-hw - 14, hd + 12)],
        "#2c4567",
        opacity=0.32,
    )
    box = iso_box(
        GROUND_CENTER[0], GROUND_CENTER[1], BOX_W, BOX_D, BOX_H,
        top=C_BOX_TOP, right=C_BOX_RIGHT, left=C_BOX_LEFT, stroke=C_BOX_STROKE, sw=1.3,
    )
    return shadow + box


def _axes() -> str:
    """在工件最靠近观察者的底角标出 X/Y/Z 三轴。"""
    hw, hd, h = BOX_W / 2, BOX_D / 2, BOX_H
    ox, oy = _p(hw, hd, 0)
    zx, zy = _p(hw, hd, h)[0], _p(hw, hd, h)[1] - 22
    xx, xy = _p(hw + 46, hd, 0)
    yx, yy = _p(hw, hd + 46, 0)
    return "".join(
        [
            arrow(ox, oy, zx, zy, color=C_BLUE, w=1.8, head=7),
            text(ox - 8, oy - h * 0.45, "Z", size=13, fill="#e8f1f8", weight="bold", anchor="end"),
            arrow(ox, oy, xx, xy, color=C_RED, w=1.8, head=7),
            text(xx + 8, xy + 8, "X", size=13, fill=C_RED, weight="bold", anchor="start"),
            arrow(ox, oy, yx, yy, color=C_GREEN, w=1.8, head=7),
            text(yx - 8, yy + 8, "Y", size=13, fill=C_GREEN, weight="bold", anchor="end"),
        ]
    )


def _wd_dimension(params: Mapping[str, Any]) -> str:
    value = params.get("working_distance_mm")
    label = f"W {value:g} mm" if isinstance(value, (int, float)) and not isinstance(value, bool) else "W"
    wx = 226.0
    top_y = APEX[1]
    left_top = _p(-BOX_W / 2, BOX_D / 2, BOX_H)
    bot_y = left_top[1]
    return "".join(
        [
            line(APEX[0] - 8, top_y, wx + 6, top_y, stroke=C_ORANGE, w=1.0, dash="5 4", opacity=0.55),
            line(left_top[0] - 4, bot_y, wx + 6, bot_y, stroke=C_ORANGE, w=1.0, dash="5 4", opacity=0.55),
            line(wx, top_y, wx, bot_y, stroke=C_ORANGE, w=1.8),
            rect(wx - 4.5, top_y - 4.5, 9, 9, fill=C_ORANGE, stroke="#ffffff", sw=1.4),
            rect(wx - 4.5, bot_y - 4.5, 9, 9, fill=C_ORANGE, stroke="#ffffff", sw=1.4),
            text(wx - 12, (top_y + bot_y) / 2 + 5, label, size=15, fill=C_ORANGE, weight="bold", anchor="end"),
        ]
    )


def render_simple_lightpath(params: Mapping[str, Any] | None = None, *, inline: bool = False) -> str:
    """简单光路示意：相机垂直俯视 + 视场锥 + 工件 + W（可选带数值）。

    inline=True 时剥离 xmlns，供单文件 HTML 内联嵌入（离线自包含体检禁止出现 http:// 字样）；
    PPT 光栅化仍使用默认带命名空间的完整 SVG。
    """
    params = params or {}
    parts = [
        _ground(),
        _frustum(),
        _workpiece(),
        _axes(),
        _camera(),
        _wd_dimension(params),
        text(516, 80, "工业相机", size=12.5, fill=C_MUTED, anchor="start"),
    ]
    svg = svg_document(CANVAS_W, CANVAS_H, SIMPLE_LIGHTPATH_TITLE, "".join(parts))
    return svg.replace(' xmlns="http://www.w3.org/2000/svg"', "") if inline else svg
