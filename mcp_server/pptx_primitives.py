"""python-pptx 排版基础图元：配色、字体（含中文 East Asian typeface）、文本框、表格与图片自适应。"""

from __future__ import annotations

import struct
from io import BytesIO
from typing import Sequence

from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

FONT_NAME = "Microsoft YaHei"

NAVY = RGBColor(0x10, 0x2A, 0x43)
NAVY_L = RGBColor(0x1B, 0x3A, 0x5C)
BLUE = RGBColor(0x2F, 0x80, 0xED)
BLUE_L = RGBColor(0xF0, 0xF6, 0xFF)
BLUE_BORDER = RGBColor(0xCF, 0xE0, 0xFF)
GRAY = RGBColor(0x52, 0x60, 0x6D)
MUTED = RGBColor(0x7B, 0x87, 0x94)
BORDER = RGBColor(0xCB, 0xD5, 0xE1)
DARK = RGBColor(0x1F, 0x29, 0x33)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ZEBRA = RGBColor(0xFA, 0xFC, 0xFF)
GREEN = RGBColor(0x1E, 0x6B, 0x3A)
GREEN_L = RGBColor(0xE6, 0xF4, 0xEA)
YELLOW_L = RGBColor(0xFE, 0xF3, 0xC7)
ORANGE = RGBColor(0xD9, 0x77, 0x06)
PALE = RGBColor(0xC9, 0xD7, 0xEA)


def apply_font(run, size: float, *, bold: bool = False, color: RGBColor = DARK, font: str = FONT_NAME) -> None:
    """设置字号/加粗/颜色/字体，并补充 a:ea 中文字体，避免 WPS/PowerPoint 中文回退成宋体。"""
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = font
    run.font.color.rgb = color
    try:
        rpr = run._r.get_or_add_rPr()
        node = rpr.find(qn("a:ea"))
        if node is None:
            from lxml import etree

            node = etree.SubElement(rpr, qn("a:ea"))
        node.set("typeface", font)
    except Exception:  # noqa: BLE001 - 字体扩展仅增强显示，失败不影响导出
        pass


def add_rect(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: RGBColor | None = None,
    line: RGBColor | None = None,
    rounded: bool = False,
    line_w: float = 0.75,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(shape_type, Inches(left), Inches(top), Inches(width), Inches(height))
    if rounded:
        try:
            shape.adjustments[0] = 0.06
        except Exception:  # noqa: BLE001
            pass
    if fill is None:
        shape.fill.background()
    else:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = Pt(line_w)
    try:
        shape.shadow.inherit = False
    except Exception:  # noqa: BLE001
        pass
    return shape


def add_textbox(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    paragraphs: str | Sequence[str],
    *,
    size: float = 14,
    color: RGBColor = DARK,
    bold: bool = False,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    spacing: float = 4,
    line_spacing: float = 1.15,
):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = anchor
    frame.margin_left = Inches(0.04)
    frame.margin_right = Inches(0.04)
    frame.margin_top = Inches(0.02)
    frame.margin_bottom = Inches(0.02)
    items = [paragraphs] if isinstance(paragraphs, str) else list(paragraphs)
    for index, content in enumerate(items or [""]):
        para = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        para.alignment = align
        para.space_after = Pt(spacing)
        para.line_spacing = line_spacing
        run = para.add_run()
        run.text = str(content)
        apply_font(run, size, bold=bold, color=color)
    return box


def add_bullets(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    items: Sequence[str],
    *,
    size: float = 13,
    color: RGBColor = DARK,
    bullet: str = "• ",
    spacing: float = 6,
    line_spacing: float = 1.2,
):
    return add_textbox(
        slide,
        left,
        top,
        width,
        height,
        [f"{bullet}{item}" for item in items],
        size=size,
        color=color,
        spacing=spacing,
        line_spacing=line_spacing,
    )


def add_kv_panel(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    title: str,
    rows: Sequence[tuple[str, str]],
) -> None:
    """左侧关键参数卡片：标题 + 若干「标签：值」条目。"""
    add_rect(slide, left, top, width, height, fill=WHITE, line=BORDER, rounded=True, line_w=1.0)
    box = slide.shapes.add_textbox(Inches(left + 0.14), Inches(top + 0.16), Inches(width - 0.28), Inches(height - 0.3))
    frame = box.text_frame
    frame.word_wrap = True
    head = frame.paragraphs[0]
    head.space_after = Pt(10)
    run = head.add_run()
    run.text = title
    apply_font(run, 13.5, bold=True, color=BLUE)
    for label, value in rows:
        para = frame.add_paragraph()
        para.space_after = Pt(5)
        para.line_spacing = 1.1
        label_run = para.add_run()
        label_run.text = f"{label}："
        apply_font(label_run, 11.5, bold=True, color=GRAY)
        value_run = para.add_run()
        value_run.text = str(value)
        apply_font(value_run, 11.5, bold=False, color=DARK)


def _style_cell(cell, value: str, *, size: float, bold: bool = False, color: RGBColor = DARK, fill: RGBColor | None = None) -> None:
    cell.text = str(value)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(0.06)
    cell.margin_right = Inches(0.06)
    cell.margin_top = Inches(0.03)
    cell.margin_bottom = Inches(0.03)
    if fill is not None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = fill
    for para in cell.text_frame.paragraphs:
        para.line_spacing = 1.05
        for run in para.runs:
            apply_font(run, size, bold=bold, color=color)


def add_table(
    slide,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    left: float,
    top: float,
    width: float,
    col_ratios: Sequence[float],
    *,
    row_h: float = 0.36,
    size: float = 10.5,
    header_size: float = 11.0,
):
    """带表头底色的斑马纹表格；列宽按 col_ratios 比例分配。"""
    n_rows = len(rows) + 1
    n_cols = len(headers)
    shape = slide.shapes.add_table(
        n_rows, n_cols, Inches(left), Inches(top), Inches(width), Inches(row_h * n_rows)
    )
    table = shape.table
    total = float(sum(col_ratios))
    for index, ratio in enumerate(col_ratios):
        table.columns[index].width = Inches(width * ratio / total)
    for index in range(n_rows):
        table.rows[index].height = Inches(row_h)
    for attr in ("horz_banding", "first_row"):
        try:
            setattr(table, attr, False)
        except Exception:  # noqa: BLE001
            pass
    for col, head in enumerate(headers):
        _style_cell(table.cell(0, col), head, size=header_size, bold=True, color=WHITE, fill=BLUE)
    for row_index, row in enumerate(rows, start=1):
        fill = ZEBRA if row_index % 2 == 0 else WHITE
        for col in range(n_cols):
            value = row[col] if col < len(row) else ""
            _style_cell(table.cell(row_index, col), value, size=size, fill=fill)
    return table


def clip_text(value: object, limit: int) -> str:
    text = str(value or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def png_size(data: bytes) -> tuple[int, int]:
    """从 PNG 头部读取像素宽高，用于等比缩放。"""
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    raise ValueError("不是有效的 PNG 数据")


def add_picture_fit(slide, png_bytes: bytes, left: float, top: float, width: float, height: float) -> None:
    """把 PNG 按等比缩放居中放入 (left, top, width, height) 盒子。"""
    w_px, h_px = png_size(png_bytes)
    box_ratio = width / height
    img_ratio = w_px / h_px
    if img_ratio >= box_ratio:
        pic_w, pic_h = width, width / img_ratio
    else:
        pic_w, pic_h = height * img_ratio, height
    x = left + (width - pic_w) / 2.0
    y = top + (height - pic_h) / 2.0
    slide.shapes.add_picture(BytesIO(png_bytes), Inches(x), Inches(y), Inches(pic_w), Inches(pic_h))


def add_placeholder(slide, left: float, top: float, width: float, height: float, title: str, note: str) -> None:
    """图示无法光栅化时的占位卡片：明确提示原因，不伪造图形。"""
    add_rect(slide, left, top, width, height, fill=BLUE_L, line=BLUE_BORDER, rounded=True)
    add_textbox(
        slide,
        left + 0.3,
        top + height / 2.0 - 0.55,
        width - 0.6,
        1.1,
        [title, note],
        size=12,
        color=GRAY,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )
