"""PPT（.pptx）方案导出构建器：16:9 宽屏，封面 + 需求 + 公式 + 2.5D 光路/布局图 + 工作流程图 + 选型/BOM + 备注。

图示由 svg_diagrams 生成内联 SVG，经 cairosvg 光栅化为 PNG 后按等比缩放插入（位图贴图方案）；
光栅化失败时不伪造图形，改为占位卡片并把原因记入返回的 warnings。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

import pptx_primitives as ui
from svg_diagrams import (
    DiagramRasterizeError,
    rasterize_svg_to_png,
    render_diagram,
    resolve_diagram_type,
)

if TYPE_CHECKING:  # 避免与 renderer.py 循环导入
    from renderer import SolutionPayload

SLIDE_W, SLIDE_H = 13.333, 7.5
MARGIN = 0.6
CONTENT_W = SLIDE_W - 2 * MARGIN
HEADER_H = 0.95
BODY_TOP = 1.3
BODY_BOTTOM = 7.0
FOOTER_Y = 7.08
LIGHT_DIAGRAMS = ("brightfield_ring", "darkfield_low_angle", "coaxial", "backlight", "3d_laser_triangulation")


def _new_slide(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def _next_page(page: list[int]) -> int:
    page[0] += 1
    return page[0]


def _header(slide, title: str, subtitle: str = "") -> None:
    ui.add_rect(slide, 0, 0, SLIDE_W, HEADER_H, fill=ui.NAVY)
    ui.add_rect(slide, 0, HEADER_H, SLIDE_W, 0.06, fill=ui.BLUE)
    ui.add_textbox(
        slide, MARGIN, 0.16, CONTENT_W - 3.4, HEADER_H - 0.3, title,
        size=23, color=ui.WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE,
    )
    if subtitle:
        ui.add_textbox(
            slide, SLIDE_W - MARGIN - 3.6, 0.16, 3.6, HEADER_H - 0.3, subtitle,
            size=10.5, color=ui.PALE, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE,
        )


def _footer(slide, payload: "SolutionPayload", page_no: int) -> None:
    text = f"{payload.title} ｜ {payload.customer or '未填写客户'}"
    ui.add_textbox(slide, MARGIN, FOOTER_Y, CONTENT_W - 0.8, 0.3, text, size=9, color=ui.MUTED)
    ui.add_textbox(
        slide, SLIDE_W - MARGIN - 0.6, FOOTER_Y, 0.6, 0.3, f"{page_no:02d}",
        size=9, color=ui.MUTED, align=PP_ALIGN.RIGHT,
    )


def _cover(prs, payload: "SolutionPayload", generated_at: str) -> None:
    slide = _new_slide(prs)
    ui.add_rect(slide, 0, 0, SLIDE_W, SLIDE_H, fill=ui.NAVY)
    ui.add_rect(slide, 0, 0, 0.22, SLIDE_H, fill=ui.BLUE)
    ui.add_rect(slide, 0.95, 2.05, 0.12, 2.3, fill=ui.BLUE)
    ui.add_textbox(
        slide, 1.3, 1.95, 10.6, 1.7, payload.title,
        size=36, color=ui.WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.1,
    )
    if payload.summary:
        ui.add_textbox(
            slide, 1.3, 3.75, 10.4, 0.95, ui.clip_text(payload.summary, 110),
            size=15, color=ui.PALE, line_spacing=1.25,
        )
    ui.add_textbox(
        slide, 1.3, 4.95, 8.0, 0.4, f"客户：{payload.customer or '未填写'}    生成时间：{generated_at}",
        size=12.5, color=ui.PALE,
    )
    ui.add_rect(slide, 9.7, 4.95, 3.03, 1.2, fill=ui.NAVY_L, rounded=True)
    ui.add_textbox(
        slide, 9.88, 5.08, 2.7, 0.95, ["方案书（PPT 版）", "含 2.5D 光路 / 布局图与工作流程图"],
        size=11, color=ui.PALE, spacing=2,
    )
    ui.add_textbox(
        slide, SLIDE_W - MARGIN - 4.2, 6.55, 4.2, 0.4, "机器视觉智能选型 · 光学计算 · 2.5D 图示",
        size=11, color=ui.PALE, align=PP_ALIGN.RIGHT,
    )


def _pages(lines: list[str]) -> list[list[str]]:
    # 保留整段文本供 PowerPoint 自动换行；超长段落才拆分到后续页。
    pages: list[list[str]] = [[]]
    used = 0
    for line in lines:
        for paragraph in line.splitlines():
            while paragraph:
                piece, paragraph = paragraph[:480], paragraph[480:]
                # 每段间距约半行，按半行计数，避免将验证要点单独挤到下页。
                rows = 2 * ((len(piece) + 47) // 48) + 1
                if used + rows > 28:
                    pages.append([])
                    used = 0
                pages[-1].append(piece)
                used += rows
    return pages


def _text_slides(prs: Any, payload: "SolutionPayload", page: list[int],
                 title: str, lines: list[str]) -> None:
    chunks = _pages(lines)
    for i, chunk in enumerate(chunks, 1):
        slide = _new_slide(prs)
        _header(slide, title, f"{i}/{len(chunks)}" if len(chunks) > 1 else "")
        _footer(slide, payload, _next_page(page))
        ui.add_rect(slide, MARGIN, BODY_TOP, CONTENT_W, 5.45, fill=ui.BLUE_L, line=ui.BLUE_BORDER, rounded=True)
        ui.add_textbox(slide, MARGIN + 0.25, BODY_TOP + 0.22, CONTENT_W - 0.5, 5,
                       chunk, size=14, spacing=7, line_spacing=1.15)


def _formula_slides(prs, payload: "SolutionPayload", page: list[int]) -> None:
    results = list(payload.formula_results)
    if not results:
        return
    chunks = [results[i:i + 9] for i in range(0, len(results), 9)]
    for index, chunk in enumerate(chunks, start=1):
        slide = _new_slide(prs)
        subtitle = f"第 {index}/{len(chunks)} 页" if len(chunks) > 1 else "确定性公式 · 可追溯"
        _header(slide, "02 视觉系统整体布局 · 光学 / 几何计算结果", subtitle)
        _footer(slide, payload, _next_page(page))
        rows = []
        for item in chunk:
            value = item.formatted or (
                f"{item.result:g} {item.unit}".strip() if item.result is not None else "未提供"
            )
            rows.append([
                item.formula_id,
                ui.clip_text(item.name or "未命名", 16),
                value,
                ui.clip_text(item.message or "-", 78),
            ])
        ui.add_table(
            slide, ["编号", "公式名称", "结果", "说明 / 判定"], rows,
            MARGIN, BODY_TOP, CONTENT_W, (0.9, 2.3, 1.75, 7.2), row_h=0.47, size=10.5,
        )


def _stations(payload: "SolutionPayload") -> list[dict[str, str]]:
    stations: list[dict[str, str]] = []
    for item in payload.layout.stations or []:
        name = str(item.name or "").strip()
        if name:
            stations.append({"name": name, "camera_type": item.camera_type or "area", "note": item.note or ""})
    if stations:
        return stations
    count = max(1, min(int(payload.layout.camera_count or 1), 6))
    return [{"name": f"工位 {i + 1} 检测", "camera_type": "area", "note": ""} for i in range(count)]


def _layout_rows(payload: "SolutionPayload") -> list[tuple[str, str]]:
    layout = payload.layout
    rows: list[tuple[str, str]] = []
    if layout.fov_mm is not None:
        rows.append(("视场 FOV", f"{layout.fov_mm:g} mm"))
    if layout.working_distance_mm is not None:
        rows.append(("工作距离 WD", f"{layout.working_distance_mm:g} mm"))
    if layout.min_defect_mm is not None:
        rows.append(("最小缺陷", f"{layout.min_defect_mm:g} mm"))
    if layout.oversampling_factor is not None:
        rows.append(("过采样系数 k", f"{layout.oversampling_factor:g}"))
    if layout.lighting_method:
        rows.append(("照明方式", layout.lighting_method))
    if layout.camera_count:
        rows.append(("相机数量", f"{layout.camera_count} 台"))
    if layout.notes:
        rows.append(("光学说明", ui.clip_text(layout.notes, 60)))
    if not rows:
        rows.append(("提示", "未提供光学布局参数"))
    return rows


def _diagram_slide(
    prs,
    payload: "SolutionPayload",
    page: list[int],
    *,
    title: str,
    subtitle: str,
    diagram_type: str,
    params: dict[str, Any],
    warnings: list[str],
    side_rows: list[tuple[str, str]] | None = None,
) -> None:
    slide = _new_slide(prs)
    _header(slide, title, subtitle)
    _footer(slide, payload, _next_page(page))
    if side_rows:
        ui.add_kv_panel(slide, MARGIN, BODY_TOP, 2.95, 5.55, "关键参数", side_rows)
        box = (MARGIN + 3.15, BODY_TOP, CONTENT_W - 3.15, 5.55)
    else:
        box = (MARGIN, BODY_TOP, CONTENT_W, 5.55)
    try:
        svg = render_diagram(diagram_type, params)
        png = rasterize_svg_to_png(svg, width_px=1800)
        ui.add_picture_fit(slide, png, *box)
    except (DiagramRasterizeError, ValueError) as exc:
        warnings.append(f"{title}：{exc}")
        ui.add_placeholder(slide, *box, "2.5D 图示暂不可用", ui.clip_text(str(exc), 90))


def _optical_slides(prs, payload: "SolutionPayload", page: list[int], warnings: list[str]) -> None:
    """固定一页简单光路示意（相机 + 视场锥 + 工件 + W）；指定照明方式时追加照明光路详图。"""
    layout = payload.layout
    params = {"fov_mm": layout.fov_mm, "working_distance_mm": layout.working_distance_mm}
    _diagram_slide(
        prs, payload, page, title="02 视觉系统整体布局 · 光路示意图（2.5D）",
        subtitle=layout.lighting_method or "相机 · 视场锥 · 工件 · 工作距离 W",
        diagram_type="simple_lightpath", params=params, warnings=warnings,
        side_rows=_layout_rows(payload),
    )
    detail = layout.diagram if layout.diagram in LIGHT_DIAGRAMS else ""
    if not detail and layout.lighting_method.strip():
        resolved = resolve_diagram_type(layout.lighting_method, fallback="simple_lightpath")
        detail = resolved if resolved in LIGHT_DIAGRAMS else ""
    if detail:
        _diagram_slide(
            prs, payload, page, title="照明光路详图（2.5D）",
            subtitle=layout.lighting_method or detail, diagram_type=detail,
            params=params, warnings=warnings,
        )


def _needs_shaft(payload: "SolutionPayload") -> bool:
    if payload.scene_spec and payload.scene_spec.physical_station_count:
        return any(st.mount == "rotary_axis" and st.workpiece == "cylinder_shaft"
                   for st in payload.scene_spec.stations)
    if payload.layout.diagram == "shaft_rotary_linescan":
        return True
    return any(
        str(item.camera_type or "").strip().lower() in ("linescan", "line", "线扫")
        for item in payload.layout.stations or []
    )


def _workflow_slide(prs, payload: "SolutionPayload", page: list[int], warnings: list[str]) -> None:
    slide = _new_slide(prs)
    _header(slide, "04 视觉系统工作流程", "触发 · 处理 · 输出")
    _footer(slide, payload, _next_page(page))
    steps = [str(item) for item in payload.workflow_steps if str(item).strip()] or None
    box = (MARGIN, BODY_TOP, CONTENT_W, 4.55)
    try:
        svg = render_diagram("standard_workflow", {"steps": steps})
        png = rasterize_svg_to_png(svg, width_px=1800)
        ui.add_picture_fit(slide, png, *box)
    except (DiagramRasterizeError, ValueError) as exc:
        warnings.append(f"标准工作流程图：{exc}")
        if steps and len(_pages(steps)) > 1:
            ui.add_placeholder(slide, *box, "工作流程图暂不可用", "完整流程说明见后页")
        else:
            ui.add_textbox(slide, *box, steps or ["工作流程图暂不可用"], size=13)
    note_top = BODY_TOP + 4.75
    ui.add_rect(slide, MARGIN, note_top, CONTENT_W, 0.85, fill=ui.BLUE_L, line=ui.BLUE_BORDER, rounded=True)
    ui.add_textbox(
        slide, MARGIN + 0.2, note_top + 0.13, CONTENT_W - 0.4, 0.62,
        "节拍与判定口径：单件总节拍须 ≤ 生产节拍 × 80%（F16 算力与节拍）；测量能力比 R = 公差 ÷ 像素当量按三档判定（F10）；阻断项（E-xxx）须在方案评审前关闭。",
        size=11.5, color=ui.GRAY, line_spacing=1.2,
    )


def _hardware_slides(prs, payload: "SolutionPayload", page: list[int]) -> None:
    items = list(payload.selected_hardware)
    if not items:
        return
    chunks = [items[i:i + 9] for i in range(0, len(items), 9)]
    for index, chunk in enumerate(chunks, start=1):
        slide = _new_slide(prs)
        subtitle = f"第 {index}/{len(chunks)} 页" if len(chunks) > 1 else ""
        _header(slide, "03 硬件选型配置", subtitle)
        _footer(slide, payload, _next_page(page))
        rows = [
            [
                ui.clip_text(item.category or "硬件", 8),
                ui.clip_text(item.brand or "未提供", 14),
                item.model,
                item.price_tier or "-",
                ui.clip_text(item.reason or "-", 70),
            ]
            for item in chunk
        ]
        ui.add_table(
            slide, ["类别", "品牌", "型号", "价格档位", "选型依据"], rows,
            MARGIN, BODY_TOP, CONTENT_W, (1.25, 1.9, 2.3, 1.15, 5.55), row_h=0.47, size=10.5,
        )


def _bom_slides(prs, payload: "SolutionPayload", page: list[int]) -> None:
    items = list(payload.bom)
    if not items:
        return
    chunks = [items[i:i + 9] for i in range(0, len(items), 9)]
    serial = 0
    for index, chunk in enumerate(chunks, start=1):
        slide = _new_slide(prs)
        subtitle = f"第 {index}/{len(chunks)} 页" if len(chunks) > 1 else "价格仅标注档位"
        _header(slide, "06 系统配置清单（BOM）", subtitle)
        _footer(slide, payload, _next_page(page))
        rows = []
        for item in chunk:
            serial += 1
            rows.append([
                str(serial),
                ui.clip_text(item.category or "未分类", 8),
                ui.clip_text(item.brand or "未提供", 14),
                item.model,
                str(item.quantity),
                ui.clip_text(item.key_params or "-", 36),
                item.price_tier or "-",
                ui.clip_text(item.note or "-", 20),
            ])
        ui.add_table(
            slide, ["序号", "类别", "品牌", "型号", "数量", "关键参数", "价格档位", "备注"], rows,
            MARGIN, BODY_TOP, CONTENT_W, (0.5, 1.2, 1.7, 2.1, 0.55, 3.0, 1.1, 1.95), row_h=0.47, size=10,
        )


def build_pptx(payload: "SolutionPayload", generated_at: str, target: Path) -> list[str]:
    """生成 PPT 方案书并写入 target，返回渲染降级警告列表（空列表表示全部正常）。"""
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)
    page = [1]
    warnings: list[str] = []

    _cover(prs, payload, generated_at)
    _text_slides(prs, payload, page, "01 需求描述",
                 [payload.summary, *(payload.requirements or ["未填写需求条目"])])
    _formula_slides(prs, payload, page)

    _optical_slides(prs, payload, page, warnings)
    stations = _stations(payload)
    _diagram_slide(
        prs, payload, page,
        title="整体布局图（2.5D）" if payload.scene_spec and payload.scene_spec.physical_station_count else "多工位整体布局图（2.5D）",
        subtitle=f"{len(stations)} 组采集设备" if payload.scene_spec and payload.scene_spec.physical_station_count else f"{len(stations)} 个工位",
        diagram_type="multi_station_25d",
        params={"payload": payload.model_dump()},
        warnings=warnings,
    )
    if _needs_shaft(payload):
        _diagram_slide(
            prs, payload, page,
            title="轴棒旋转线扫光路（2.5D）",
            subtitle="圆柱面 360° 展开",
            diagram_type="shaft_rotary_linescan",
            params={},
            warnings=warnings,
        )
    if payload.selected_hardware:
        _hardware_slides(prs, payload, page)
    else:
        _text_slides(prs, payload, page, "03 硬件选型配置", ["暂无推荐硬件，详见配置清单。"])
    specs = [f"{row.model} · {row.key_params}" for row in payload.bom if row.key_params]
    if specs:
        _text_slides(prs, payload, page, "03 硬件选型配置 · 关键参数", specs)
    _workflow_slide(prs, payload, page, warnings)
    if any(len(step) > 32 for step in payload.workflow_steps):
        _text_slides(prs, payload, page, "04 视觉系统工作流程 · 步骤明细", payload.workflow_steps)
    for section in payload.algorithm_sections:
        _text_slides(prs, payload, page, "05 视觉算法推荐及基本逻辑", section)
    if payload.bom:
        _bom_slides(prs, payload, page)
    else:
        _text_slides(prs, payload, page, "06 系统配置清单", ["暂无 BOM 条目"])
    if payload.notes:
        _text_slides(prs, payload, page, "附注 · 配套依据、风险与验收要点", payload.notes)

    target.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(target))
    return warnings
