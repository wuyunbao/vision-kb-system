"""SVG 注释图元：说明卡片与图例（被光路图、布局图共用，纯标准库）。"""

from __future__ import annotations

from typing import Sequence

from svg_primitives import C_BLUE, C_BLUE_L, C_MUTED, C_STROKE, C_TEXT, rect, text


def callout(
    x: float,
    y: float,
    width: float,
    title: str,
    lines: Sequence[str],
    *,
    accent: str = C_BLUE,
    fill: str = C_BLUE_L,
    title_size: float = 14,
    size: float = 12.5,
    line_height: float = 20,
) -> str:
    """左上角说明卡片：标题 + 自动折行（按中英文字符宽度估算）。"""
    chars_per_line = max(8, int((width - 26) / (size * 0.95)))
    wrapped: list[str] = []
    for raw in lines:
        current = ""
        units = 0.0
        for ch in raw:
            cost = 0.55 if ch.isascii() else 1.0
            if units + cost > chars_per_line:
                wrapped.append(current)
                current, units = "", 0.0
            current += ch
            units += cost
        if current:
            wrapped.append(current)
    height = 40 + len(wrapped) * line_height
    parts = [
        rect(x, y, width, height, fill=fill, stroke=accent, sw=1.1, rx=6),
        rect(x, y, 5, height, fill=accent, stroke="none"),
        text(x + 14, y + 24, title, size=title_size, fill=C_TEXT, anchor="start", weight="bold"),
    ]
    for index, item in enumerate(wrapped):
        parts.append(text(x + 14, y + 24 + 22 + index * line_height, item, size=size, fill=C_MUTED, anchor="start"))
    return "".join(parts)


def legend(x: float, y: float, items: Sequence[tuple[str, str]], *, size: float = 12) -> str:
    """图例：items 为 (颜色, 文案) 列表，横向排布。"""
    parts: list[str] = []
    cursor = x
    for color, label in items:
        parts.append(rect(cursor, y - 9, 12, 12, fill=color, stroke=C_STROKE, sw=0.6, rx=2))
        parts.append(text(cursor + 18, y + 1, label, size=size, fill=C_MUTED, anchor="start"))
        cursor += 30 + len(label) * size * (0.58 if label.isascii() else 1.0)
    return "".join(parts)
