"""内联 SVG 图元与 2.5D 等轴测基础绘制函数（纯标准库，无任何外网资源引用）。

约定：所有坐标单位为 SVG 用户坐标；箭头用显式多边形绘制（不依赖 marker），
保证浏览器预览与 cairosvg 光栅化结果一致。
"""

from __future__ import annotations

import math
from typing import Sequence

# 字体顺序：容器内 cairosvg 仅识别首个已安装字族，故把随镜像安装的 WenQuanYi 放首位；
# 浏览器端缺失该字族时会依次回退到微软雅黑/苹方，保证两端中文都能正常渲染。
FONT_FAMILY = "WenQuanYi Zen Hei, Noto Sans CJK SC, Microsoft YaHei, PingFang SC, sans-serif"

# 与 HTML 方案模板一致的主题色（全部内联十六进制）
C_BG = "#fbfdff"
C_TEXT = "#102a43"
C_MUTED = "#52606d"
C_STROKE = "#52606d"
C_BORDER = "#9fb3c8"
C_BLUE = "#2f80ed"
C_BLUE_D = "#1d4ed8"
C_BLUE_L = "#dce8ff"
C_STEEL = "#829ab1"
C_STEEL_L = "#e6ecf3"
C_STEEL_M = "#b6c4d6"
C_STEEL_D = "#94a6bd"
C_YELLOW = "#fde68a"
C_ORANGE = "#d97706"
C_GREEN = "#1e6b3a"
C_GREEN_L = "#e6f4ea"
C_RED = "#b42318"
C_RED_L = "#fee4e2"
C_PURPLE = "#7c3aed"
C_PURPLE_L = "#ede9fe"
C_WHITE = "#ffffff"

ISO_COS = 0.866
ISO_SIN = 0.5


def num(value: float) -> str:
    """坐标/线宽格式化：最多保留 1 位小数并去掉多余的 .0。"""
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


def esc(content: str) -> str:
    return (
        str(content)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def text(
    x: float,
    y: float,
    content: str,
    *,
    size: float = 13,
    fill: str = C_TEXT,
    anchor: str = "middle",
    weight: str = "normal",
    opacity: float | None = None,
    italic: bool = False,
) -> str:
    extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    style = ' font-style="italic"' if italic else ""
    return (
        f'<text x="{num(x)}" y="{num(y)}" font-size="{num(size)}" fill="{fill}" '
        f'text-anchor="{anchor}" font-weight="{weight}" font-family="{FONT_FAMILY}"{style}{extra}>'
        f"{esc(content)}</text>"
    )


def rect(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    fill: str = "none",
    stroke: str = "none",
    sw: float = 1.2,
    rx: float = 0,
    opacity: float | None = None,
    dash: str | None = None,
) -> str:
    extra = f' rx="{num(rx)}"' if rx else ""
    if opacity is not None:
        extra += f' opacity="{opacity:.2f}"'
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return (
        f'<rect x="{num(x)}" y="{num(y)}" width="{num(width)}" height="{num(height)}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{num(sw)}"{extra}/>'
    )


def line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke: str = C_STROKE,
    w: float = 1.5,
    dash: str | None = None,
    opacity: float | None = None,
) -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    if opacity is not None:
        extra += f' opacity="{opacity:.2f}"'
    return (
        f'<line x1="{num(x1)}" y1="{num(y1)}" x2="{num(x2)}" y2="{num(y2)}" '
        f'stroke="{stroke}" stroke-width="{num(w)}"{extra}/>'
    )


def _points(pts: Sequence[tuple[float, float]]) -> str:
    return " ".join(f"{num(x)},{num(y)}" for x, y in pts)


def polygon(
    pts: Sequence[tuple[float, float]],
    fill: str,
    *,
    stroke: str = "none",
    sw: float = 1.2,
    opacity: float | None = None,
) -> str:
    extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    return (
        f'<polygon points="{_points(pts)}" fill="{fill}" stroke="{stroke}" '
        f'stroke-width="{num(sw)}" stroke-linejoin="round"{extra}/>'
    )


def polyline(
    pts: Sequence[tuple[float, float]],
    *,
    stroke: str = C_STROKE,
    w: float = 2,
    dash: str | None = None,
    opacity: float | None = None,
) -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    if opacity is not None:
        extra += f' opacity="{opacity:.2f}"'
    return (
        f'<polyline points="{_points(pts)}" fill="none" stroke="{stroke}" '
        f'stroke-width="{num(w)}" stroke-linejoin="round" stroke-linecap="round"{extra}/>'
    )


def circle(
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str = "none",
    stroke: str = "none",
    sw: float = 1.2,
    opacity: float | None = None,
) -> str:
    extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    return (
        f'<circle cx="{num(cx)}" cy="{num(cy)}" r="{num(r)}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{num(sw)}"{extra}/>'
    )


def ellipse(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    *,
    fill: str = "none",
    stroke: str = "none",
    sw: float = 1.2,
    opacity: float | None = None,
    dash: str | None = None,
) -> str:
    extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return (
        f'<ellipse cx="{num(cx)}" cy="{num(cy)}" rx="{num(rx)}" ry="{num(ry)}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{num(sw)}"{extra}/>'
    )


def path(
    d: str,
    *,
    fill: str = "none",
    stroke: str = "none",
    sw: float = 1.2,
    opacity: float | None = None,
    dash: str | None = None,
) -> str:
    extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{num(sw)}"{extra}/>'


def _head(hx: float, hy: float, ux: float, uy: float, head: float, color: str) -> str:
    px, py = -uy, ux
    return polygon(
        [
            (hx, hy),
            (hx + ux * head + px * head * 0.45, hy + uy * head + py * head * 0.45),
            (hx + ux * head - px * head * 0.45, hy + uy * head - py * head * 0.45),
        ],
        color,
    )


def arrow(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    color: str = C_BLUE,
    w: float = 2.2,
    head: float = 9,
    dash: str | None = None,
    opacity: float | None = None,
) -> str:
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return ""
    ux, uy = dx / length, dy / length
    body = line(x1, y1, x2 - ux * head * 0.9, y2 - uy * head * 0.9, stroke=color, w=w, dash=dash, opacity=opacity)
    return body + _head(x2, y2, ux, uy, head, color)


def double_arrow(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    color: str = C_MUTED,
    w: float = 1.4,
    head: float = 7,
) -> str:
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return ""
    ux, uy = dx / length, dy / length
    body = line(x1 + ux * head, y1 + uy * head, x2 - ux * head, y2 - uy * head, stroke=color, w=w)
    return body + _head(x1, y1, -ux, -uy, head, color) + _head(x2, y2, ux, uy, head, color)


def dimension(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    label: str,
    *,
    color: str = C_MUTED,
    side: str = "auto",
    size: float = 12.5,
    weight: str = "normal",
) -> str:
    """标注尺寸线：双向箭头 + 居中标签；side 控制文字放在线的哪一侧。"""
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    vertical = abs(y2 - y1) >= abs(x2 - x1)
    parts = [double_arrow(x1, y1, x2, y2, color=color)]
    if vertical:
        anchor = "start" if side in ("right", "auto") else "end"
        tx = mx + 8 if anchor == "start" else mx - 8
        parts.append(text(tx, my + 4, label, size=size, fill=color, anchor=anchor, weight=weight))
    else:
        anchor = "middle"
        ty = my - 8 if side in ("top", "auto") else my + 16
        parts.append(text(mx, ty, label, size=size, fill=color, anchor=anchor, weight=weight))
    return "".join(parts)


def iso_point(cx: float, cy: float, x: float, y: float, z: float) -> tuple[float, float]:
    """等轴测投影：(X, Y, Z) → 屏幕坐标；cx/cy 为底面中心。"""
    return (cx + (x - y) * ISO_COS, cy + (x + y) * ISO_SIN - z)


def iso_box(
    cx: float,
    cy: float,
    w: float,
    d: float,
    h: float,
    *,
    top: str = C_STEEL_L,
    right: str = C_STEEL_M,
    left: str = C_STEEL_D,
    stroke: str = "#46556b",
    sw: float = 1.2,
    opacity: float | None = None,
) -> str:
    """2.5D 等轴测长方体：底面中心位于 (cx, cy)。"""
    hw, hd = w / 2.0, d / 2.0
    t1, t2, t3, t4 = (
        iso_point(cx, cy, -hw, -hd, h),
        iso_point(cx, cy, hw, -hd, h),
        iso_point(cx, cy, hw, hd, h),
        iso_point(cx, cy, -hw, hd, h),
    )
    r0, r1 = iso_point(cx, cy, hw, -hd, 0), iso_point(cx, cy, hw, hd, 0)
    l0 = iso_point(cx, cy, -hw, hd, 0)
    return "".join(
        [
            polygon([t1, t2, t3, t4], top, stroke=stroke, sw=sw, opacity=opacity),
            polygon([t2, t3, r1, r0], right, stroke=stroke, sw=sw, opacity=opacity),
            polygon([t4, t3, r1, l0], left, stroke=stroke, sw=sw, opacity=opacity),
        ]
    )


def iso_cylinder(
    cx: float,
    cy_bottom: float,
    rx: float,
    height: float,
    *,
    body: str = C_STEEL_M,
    top: str = C_STEEL_L,
    stroke: str = "#46556b",
    sw: float = 1.2,
) -> str:
    """2.5D 直立圆柱（镜头筒/轴棒/滚轮）：底面中心 (cx, cy_bottom)。"""
    ry = rx * 0.42
    top_y = cy_bottom - height
    d = (
        f"M {num(cx - rx)} {num(top_y)} L {num(cx - rx)} {num(cy_bottom)} "
        f"A {num(rx)} {num(ry)} 0 0 0 {num(cx + rx)} {num(cy_bottom)} "
        f"L {num(cx + rx)} {num(top_y)} Z"
    )
    return "".join(
        [
            path(d, fill=body, stroke=stroke, sw=sw),
            ellipse(cx, top_y, rx, ry, fill=top, stroke=stroke, sw=sw),
        ]
    )


def svg_document(width: float, height: float, title: str, body: str) -> str:
    """包装为完整内联 SVG 文档（仅内联样式，无外网引用）。"""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(width)} {num(height)}" '
        f'width="{num(width)}" height="{num(height)}" role="img" aria-label="{esc(title)}">'
        f"<title>{esc(title)}</title>"
        f'<rect x="0" y="0" width="{num(width)}" height="{num(height)}" fill="{C_BG}"/>'
        f"{body}</svg>"
    )
