"""机器视觉动态参数化 SVG 绘图模块（2.5D 等轴测整体布局 / 线扫机构 / 工作流程图 / 单工位光路）。

- 所有图示均为单文件自包含内联 SVG（仅内联样式，无外网 CDN / 字体 / 图片引用）；
- 提供 rasterize_svg_to_png() 供 PPT 导出时用 cairosvg 光栅化为高清 PNG；
- 光路图渲染器在 svg_lightpaths.py，本文件负责流程、布局、轴棒线扫与统一分发。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from svg_annotations import callout, legend
from svg_lightpaths import LIGHT_PATH_RENDERERS
from svg_primitives import (
    C_BLUE,
    C_BLUE_D,
    C_BLUE_L,
    C_BORDER,
    C_GREEN,
    C_GREEN_L,
    C_MUTED,
    C_ORANGE,
    C_RED,
    C_RED_L,
    C_STEEL,
    C_STEEL_D,
    C_STEEL_L,
    C_STEEL_M,
    C_STROKE,
    C_YELLOW,
    C_WHITE,
    arrow,
    circle,
    dimension,
    ellipse,
    iso_box,
    iso_cylinder,
    line,
    path,
    polygon,
    rect,
    svg_document,
    text,
)

ASSETS_2_5D_DIR = Path(__file__).resolve().parent / "assets" / "svg_2_5d"

DEFAULT_WORKFLOW_STEPS: tuple[str, ...] = (
    "上料 / 到位触发",
    "光源频闪 + 相机拍照",
    "图像预处理",
    "定位与坐标对齐",
    "检测 / 亚像素测量",
)


def load_2_5d_manifest() -> dict[str, Any]:
    """加载 2.5D 矢量元件清单（无外部网络依赖）。"""
    manifest_path = ASSETS_2_5D_DIR / "manifest.json"
    if not manifest_path.is_file():
        return {"version": "1.0", "assets": []}
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def list_available_diagrams() -> tuple[str, ...]:
    """返回支持的动态 SVG 图表类型清单。"""
    return (
        "multi_station_overview",
        "multi_station_25d",
        "shaft_rotary_linescan",
        "standard_workflow",
        "simple_lightpath",
        "brightfield_ring",
        "darkfield_low_angle",
        "coaxial",
        "backlight",
        "3d_laser_triangulation",
    )


def _wrap_label(label: str, max_units: float) -> list[str]:
    """按中英文字符视觉宽度折行（中文 1.0、ASCII 0.55），最多 3 行。"""
    lines: list[str] = []
    current = ""
    units = 0.0
    for ch in label:
        cost = 0.55 if ch.isascii() else 1.0
        if units + cost > max_units and current:
            lines.append(current)
            current, units = "", 0.0
        current += ch
        units += cost
    if current:
        lines.append(current)
    return lines[:3]


def standard_workflow(steps: Sequence[str] | None = None) -> str:
    """标准工作流程图：上料触发 → 采图 → 预处理 → 定位 → 检测/测量 → OK/NG 判定 → 分选。"""
    labels = [str(step).strip() for step in (steps or DEFAULT_WORKFLOW_STEPS) if str(step).strip()]
    labels = (labels or list(DEFAULT_WORKFLOW_STEPS))[:7]
    count = len(labels)
    width, height = 1100, 320
    gap = 22.0
    left, right = 30.0, 790.0
    box_w = (right - left - gap * (count - 1)) / count
    box_h = 78.0
    center_y = 152.0
    top = center_y - box_h / 2

    parts: list[str] = []
    for index, label in enumerate(labels):
        x = left + index * (box_w + gap)
        parts.append(rect(x, top, box_w, box_h, fill=C_WHITE, stroke=C_BLUE, sw=1.6, rx=10))
        lines = _wrap_label(label, (box_w - 16) / 12.0)
        start_y = center_y - (len(lines) - 1) * 8.5 + 4
        for row, content in enumerate(lines):
            parts.append(text(x + box_w / 2, start_y + row * 17, content, size=12))
        if index < count - 1:
            parts.append(arrow(x + box_w + 2, center_y, x + box_w + gap - 2, center_y, color=C_BLUE, w=2, head=8))

    last_end = left + count * box_w + (count - 1) * gap
    parts.append(arrow(last_end + 2, center_y, 798, center_y, color=C_BLUE, w=2, head=8))
    parts.append(
        polygon([(862, 108), (924, 152), (862, 196), (800, 152)], C_BLUE_L, stroke=C_BLUE, sw=1.6)
    )
    parts.append(text(862, 148, "判定", size=13, weight="bold"))
    parts.append(text(862, 166, "OK / NG", size=11.5, fill=C_MUTED))

    parts.append(line(924, center_y, 944, center_y, stroke=C_BLUE, w=2))
    parts.append(line(944, 72, 944, 232, stroke=C_BLUE, w=2))
    parts.append(arrow(942, 72, 978, 72, color=C_GREEN, w=2, head=8))
    parts.append(arrow(942, 232, 978, 232, color=C_RED, w=2, head=8))
    parts.append(rect(980, 46, 100, 52, fill=C_GREEN_L, stroke=C_GREEN, sw=1.6, rx=10))
    parts.append(text(1030, 68, "OK 放行", size=13, fill=C_GREEN, weight="bold"))
    parts.append(text(1030, 86, "下料/下一工位", size=11, fill=C_MUTED))
    parts.append(rect(980, 206, 100, 52, fill=C_RED_L, stroke=C_RED, sw=1.6, rx=10))
    parts.append(text(1030, 228, "NG 剔除", size=13, fill=C_RED, weight="bold"))
    parts.append(text(1030, 246, "报警/复检", size=11, fill=C_MUTED))

    parts.append(
        text(
            30,
            296,
            "标准工作流程：触发 → 采图 → 预处理 → 定位 → 检测/测量 → 判定 → 分选；单件总节拍须 ≤ 生产节拍 × 80%（见 F16）。",
            size=12.5,
            fill=C_MUTED,
            anchor="start",
        )
    )
    return svg_document(width, height, "标准工作流程图", "".join(parts))


def multi_station_overview(stations: Sequence[Mapping[str, Any]] | None = None) -> str:
    """多工位/多相机整体布局图（2.5D 等轴测）：输送带 + 相机 + 照明 + 工件 + 工位标注。"""
    cleaned: list[Mapping[str, Any]] = []
    for item in stations or []:
        if isinstance(item, Mapping) and str(item.get("name") or "").strip():
            cleaned.append(item)
    if not cleaned:
        cleaned = [{"name": "工位 1 检测", "camera_type": "area", "note": ""}]
    cleaned = cleaned[:6]
    count = len(cleaned)
    width, height = 1100, 460

    parts: list[str] = [
        legend(40, 40, [(C_YELLOW, "照明"), (C_STEEL_M, "相机"), (C_BLUE_L, "工件 / 输送带")]),
        ellipse(550, 458, 486, 12, fill="#eef3f9"),
        rect(56, 330, 988, 36, fill="#e3eaf3", stroke=C_STROKE, sw=1.4, rx=4),
    ]
    for roller_x in range(84, 1030, 62):
        parts.append(circle(roller_x, 370, 9, fill=C_WHITE, stroke=C_STEEL, sw=1.2))
    parts.append(arrow(64, 438, 236, 438, color=C_BLUE, w=2.2, head=9))
    parts.append(text(250, 442, "输送方向（上料 → 下料）", size=12.5, fill=C_MUTED, anchor="start"))

    for index, item in enumerate(cleaned):
        cx = 56 + 988 * (index + 0.5) / count
        camera_type = str(item.get("camera_type") or "area").strip().lower()
        name = str(item.get("name")).strip()
        if len(name) > 11:
            name = name[:10] + "…"
        note = str(item.get("note") or "").strip()
        if len(note) > 12:
            note = note[:11] + "…"
        parts.append(iso_box(cx, 330, 56, 36, 16, top="#dbeafe", right="#93c5fd", left="#60a5fa", stroke=C_BLUE_D, sw=1.0))
        parts.append(rect(cx - 38, 230, 76, 10, fill=C_YELLOW, stroke=C_ORANGE, sw=1.2, rx=4))
        parts.append(arrow(cx - 24, 244, cx - 16, 282, color=C_ORANGE, w=1.5, head=6))
        parts.append(arrow(cx + 24, 244, cx + 16, 282, color=C_ORANGE, w=1.5, head=6))
        if camera_type in ("linescan", "line", "线扫"):
            parts.append(iso_box(cx, 200, 64, 52, 58))
            parts.append(rect(cx - 30, 222, 60, 8, fill=C_STEEL_D, stroke=C_STROKE, sw=1.0, rx=2))
            tag = "线扫相机"
        elif camera_type in ("laser", "3d", "3d线激光", "线激光"):
            parts.append(iso_box(cx, 200, 76, 56, 52))
            parts.append(line(cx, 232, cx, 296, stroke=C_RED, w=2.4))
            parts.append(ellipse(cx, 298, 16, 4, fill=C_RED, opacity=0.85))
            tag = "3D 线激光"
        else:
            parts.append(iso_box(cx, 200, 76, 56, 48))
            tag = "面阵相机"
        parts.append(text(cx, 108, tag, size=11.5, fill=C_MUTED))
        parts.append(text(cx, 402, name, size=13, weight="bold"))
        if note:
            parts.append(text(cx, 424, note, size=11.5, fill=C_MUTED))

    return svg_document(width, height, "多工位整体布局图", "".join(parts))


def multi_station_25d(payload: Mapping[str, Any]) -> str:
    """基于 2.5D 布局引擎（素材库元件 + FOV 框 + 旋转/侧向安装）生成多工位整体布局图。"""
    from scene_layout import render_25d_layout_svg
    from scene_spec import infer_scene_spec_from_payload

    try:
        return render_25d_layout_svg(infer_scene_spec_from_payload(dict(payload)))
    except Exception as exc:  # noqa: BLE001 - 转为可读图示错误，由 PPT 导出降级为占位卡片
        raise ValueError(f"2.5D 布局图生成失败：{exc}") from exc


def shaft_rotary_linescan(params: Mapping[str, Any] | None = None) -> str:
    """轴棒圆柱旋转机构 + 线扫相机 + 条形线光源 2.5D 光路图。"""
    params = params or {}
    width, height = 900, 520
    cy, x_left, x_right = 350.0, 210.0, 690.0
    ry, rx_end = 46.0, 20.0
    diameter = params.get("diameter_mm")
    line_rate = params.get("line_rate_hz")

    parts: list[str] = [
        ellipse(450, 458, 290, 14, fill="#e6ecf3", opacity=0.8),
        circle(320, 430, 30, fill=C_STEEL_L, stroke=C_STROKE, sw=1.5),
        circle(320, 430, 9, fill=C_STEEL_M, stroke=C_STROKE, sw=1.0),
        circle(580, 430, 30, fill=C_STEEL_L, stroke=C_STROKE, sw=1.5),
        circle(580, 430, 9, fill=C_STEEL_M, stroke=C_STROKE, sw=1.0),
        ellipse(x_right, cy, rx_end, ry, fill=C_STEEL_D, stroke=C_STROKE, sw=1.4),
        rect(x_left, cy - ry, x_right - x_left, ry * 2, fill=C_STEEL_M, stroke=C_STROKE, sw=1.4),
        ellipse(x_left, cy, rx_end, ry, fill=C_STEEL_L, stroke=C_STROKE, sw=1.4),
        line(x_left + 20, cy - ry + 14, x_right - 10, cy - ry + 14, stroke=C_WHITE, w=4, opacity=0.5),
        line(170, cy, 744, cy, stroke=C_MUTED, w=1.3, dash="10 6"),
        text(750, cy + 4, "旋转轴", size=12, fill=C_MUTED, anchor="start"),
        path("M 396 286 A 56 24 0 0 1 504 286", stroke=C_BLUE, sw=2.2),
        polygon([(516, 290), (500, 281), (504, 296)], C_BLUE),
        text(388, 280, "匀速旋转", size=12.5, fill=C_BLUE, anchor="end"),
        iso_box(450, 140, 96, 70, 60),
        text(538, 92, "线扫相机", size=14, weight="bold", anchor="start"),
        text(538, 112, "行频 f_L（Lines/s）", size=12, fill=C_MUTED, anchor="start"),
        iso_cylinder(450, 250, 26, 52, body=C_STEEL_M, top=C_STEEL_D),
        polygon([(300, 236), (366, 214), (372, 230), (306, 252)], C_YELLOW, stroke=C_ORANGE, sw=1.3),
        polygon([(600, 236), (534, 214), (528, 230), (594, 252)], C_YELLOW, stroke=C_ORANGE, sw=1.3),
        arrow(340, 242, 440, 298, color=C_ORANGE, w=1.8, head=7),
        arrow(560, 242, 460, 298, color=C_ORANGE, w=1.8, head=7),
        text(616, 226, "条形线光源", size=12.5, fill=C_ORANGE, anchor="start"),
        line(434, 262, 450, 306, stroke=C_BLUE, w=1.2, dash="4 4"),
        line(466, 262, 450, 306, stroke=C_BLUE, w=1.2, dash="4 4"),
        line(450, 306, 450, 396, stroke=C_RED, w=2.4),
        text(462, 330, "扫描线（FOV 线）", size=12, fill=C_RED, anchor="start"),
        line(148, cy - ry, 196, cy - ry, stroke=C_BORDER, w=1, dash="4 4"),
        line(148, cy + ry, 196, cy + ry, stroke=C_BORDER, w=1, dash="4 4"),
    ]
    d_label = (
        f"Ø {diameter:g} mm"
        if isinstance(diameter, (int, float)) and not isinstance(diameter, bool)
        else "Ø D"
    )
    parts.append(dimension(160, cy - ry, 160, cy + ry, d_label, side="left"))
    if isinstance(line_rate, (int, float)) and not isinstance(line_rate, bool):
        parts.append(text(450, 492, f"设定行频 f_L = {line_rate:g} Hz", size=12.5, fill=C_BLUE, weight="bold"))
    parts.append(
        callout(
            24,
            36,
            318,
            "轴棒旋转线扫（360° 展开）",
            [
                "轴棒绕自身轴线匀速旋转，线扫相机逐行采集，把整周表面展开为 2D 图像，适合圆柱面外观检测。",
                "展开线速度 v = ω × r 须与轴速/编码器同步；行频按 f_L = v ÷ k_y 计算（B04），超相机最大行频按 E-211 阻断。",
            ],
            accent=C_BLUE,
            fill=C_BLUE_L,
        )
        + legend(24, 506, [(C_YELLOW, "线光源"), (C_RED, "扫描线"), (C_BLUE, "旋转/视场")])
    )
    return svg_document(width, height, "轴棒旋转线扫光路示意", "".join(parts))


def render_diagram(diagram_type: str, params: Mapping[str, Any] | None = None) -> str:
    """按图示类型分发渲染，返回完整内联 SVG 字符串。"""
    params = params or {}
    if diagram_type in LIGHT_PATH_RENDERERS:
        return LIGHT_PATH_RENDERERS[diagram_type](params)
    if diagram_type == "standard_workflow":
        raw_steps = params.get("steps")
        steps = [str(item) for item in raw_steps] if isinstance(raw_steps, (list, tuple)) else None
        return standard_workflow(steps)
    if diagram_type == "multi_station_overview":
        raw_stations = params.get("stations")
        stations = [item for item in raw_stations if isinstance(item, Mapping)] if isinstance(raw_stations, (list, tuple)) else None
        return multi_station_overview(stations)
    if diagram_type == "multi_station_25d":
        payload = params.get("payload")
        if not isinstance(payload, Mapping):
            raise ValueError("multi_station_25d 缺少 payload 参数")
        return multi_station_25d(payload)
    if diagram_type == "shaft_rotary_linescan":
        return shaft_rotary_linescan(params)
    raise ValueError(
        f"未知图示类型: {diagram_type}；可用类型: {', '.join(list_available_diagrams())}"
    )


LIGHTING_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("简单", "基础", "普通", "simple"), "simple_lightpath"),
    (("同轴", "coaxial"), "coaxial"),
    (("低角度", "暗场", "掠射", "darkfield"), "darkfield_low_angle"),
    (("背光", "透射", "轮廓光", "backlight"), "backlight"),
    (("线激光", "激光三角", "三角测量", "3d_laser", "laser", "3d"), "3d_laser_triangulation"),
    (("环形", "明场", "brightfield", "ring"), "brightfield_ring"),
)


def resolve_diagram_type(lighting_method: str, fallback: str = "simple_lightpath") -> str:
    """按照明方式中文描述推断单工位光路图类型；未描述或无法识别时回退到简单光路示意。"""
    cleaned = (lighting_method or "").strip().lower()
    if not cleaned:
        return fallback
    if cleaned in list_available_diagrams():
        return cleaned
    for keywords, diagram in LIGHTING_KEYWORDS:
        if any(keyword in cleaned for keyword in keywords):
            return diagram
    return fallback


class DiagramRasterizeError(RuntimeError):
    """SVG 光栅化为 PNG 失败（缺 cairosvg 或系统图形库/字体）。"""


def rasterize_svg_to_png(svg_text: str, width_px: int = 1600) -> bytes:
    """将内联 SVG 光栅化为 PNG 字节（供 PPT 以位图方式插入）。"""
    try:
        import cairosvg  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - 缺库或缺少系统库均转为结构化异常
        raise DiagramRasterizeError("SVG 光栅化组件不可用，请检查 CairoSVG 与 libcairo") from exc
    # Cairo 仅按 CSS font-family 首个字体查找且不做列表回退，强制切换容器内中文字体避免中文变方块
    raster_svg = re.sub(
        r'font-family="[^"]*"',
        'font-family="WenQuanYi Zen Hei"',
        svg_text,
    )
    try:
        png = cairosvg.svg2png(bytestring=raster_svg.encode("utf-8"), output_width=int(width_px))
    except Exception as exc:  # noqa: BLE001 - libcairo/libpango/字体缺失时统一提示
        raise DiagramRasterizeError(
            "SVG 光栅化失败，请检查 libcairo/libpango 与中文字体"
        ) from exc
    if not png:
        raise DiagramRasterizeError("SVG 光栅化返回空图像")
    return bytes(png)
