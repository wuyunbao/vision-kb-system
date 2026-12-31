"""方案渲染与导出模块：离线自包含 HTML、PPT 主交付、Word 方案书与 Excel BOM。"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docxtpl import DocxTemplate
from jinja2 import Environment, FileSystemLoader, select_autoescape
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from solution_models import BomItem, FormulaSummary, OpticalLayout, SelectedHardware, SolutionPayload, StationLayout
from scene_layout import (
    infer_scene_spec_from_payload,
    render_25d_layout_svg,
    render_hardware_topology_svg,
    render_workflow_svg,
)
from templates.init_word_template import create_word_template
from svg_simple_lightpath import render_simple_lightpath

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


class PptxExportError(RuntimeError):
    """PPT 导出失败（依赖缺失或写入异常），由 render_solution 转为结构化错误结果。"""


def _export_dir() -> Path:
    path = Path(os.getenv("EXPORT_DIR", "exports"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _public_url(filename: str) -> str:
    base = (os.getenv("EXPORT_BASE_URL") or "").rstrip("/")
    return f"{base}/{filename}" if base else f"/exports/{filename}"


def _slugify(title: str) -> str:
    """导出文件名仅保留 ASCII 安全字符，避免中文 URL 在部分客户端下载失败。"""
    cleaned = re.sub(r"[^0-9A-Za-z_-]+", "_", title).strip("_")
    return (cleaned[:40] or "solution")


def render_html(payload: SolutionPayload, generated_at: str) -> str:
    """渲染单文件自包含 HTML（仅内联 CSS/SVG，无任何外网 CDN 引用）。"""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "j2"]),
    )
    template = env.get_template("solution.html.j2")
    data = payload.model_dump()
    spec = infer_scene_spec_from_payload(data)
    return template.render(
        **data,
        generated_at=generated_at,
        algorithm_sections=payload.algorithm_sections,
        layout_25d_svg=render_25d_layout_svg(spec),
        topology_svg=render_hardware_topology_svg(spec),
        workflow_svg=render_workflow_svg(spec.workflow_steps),
        simple_lightpath_svg=render_simple_lightpath(
            {"working_distance_mm": payload.layout.working_distance_mm}, inline=True,
        ),
    )


def _hardware_text(payload: SolutionPayload) -> str:
    if not payload.selected_hardware:
        return "暂无推荐硬件"
    lines = [
        f"{item.category or '硬件'}：{item.brand or '未提供'} {item.model}（价格档位：{item.price_tier or '未提供'}）"
        for item in payload.selected_hardware
    ]
    lines.extend(f"{item.model} · {item.key_params}" for item in payload.bom if item.key_params)
    return "\n".join(lines)


def _docx_context(payload: SolutionPayload, generated_at: str) -> dict[str, str]:
    spec = infer_scene_spec_from_payload(payload.model_dump())
    formula_text = "\n".join(
        f"- {f.formula_id} {f.name}: {f.formatted or (str(f.result) + ' ' + f.unit if f.result is not None else '未提供')}（{f.message or '计算完成'}）"
        for f in payload.formula_results
    ) or "暂无公式计算结果"
    topology_text = "\n".join(
        f"- {st.name}：相机 {st.camera_label} | 镜头 {st.lens_label or st.lens_type} | 光路 {st.light_label or st.lighting} | WD={st.wd_mm or '待定'}mm | FOV={st.fov_text or '待定'}"
        for st in spec.stations
    ) or (payload.layout.notes or "见方案 HTML 实时 2.5D 布局图")
    wf_steps = spec.workflow_steps or ["上料触发到位", "同步频闪采图", "图像/点云预处理", "核心定位/检测算法", "公差/良率判定", "通信输出与追溯"]
    workflow_text = " → ".join(f"{idx}. {step}" for idx, step in enumerate(wf_steps, start=1))
    return {
        "title": payload.title,
        "customer": payload.customer or "未填写",
        "generated_at": generated_at,
        "summary": payload.summary or "未填写",
        "requirements_text": "\n".join(f"- {r}" for r in payload.requirements) or "未填写",
        "topology_text": topology_text,
        "formula_text": formula_text,
        "hardware_text": _hardware_text(payload),
        "workflow_text": workflow_text,
        "algorithm_text": "\n\n".join("\n".join(group) for group in payload.algorithm_sections),
        "notes_text": "\n".join(f"- {n}" for n in payload.notes) or "请按现场标定与 POC 实测结果复核。",
    }


def _append_bom_table(document: Document, payload: SolutionPayload) -> None:
    document.add_heading("06 系统配置清单（BOM，默认隐藏单价）", level=1)
    headers = ["序号", "类别", "品牌", "型号", "数量", "关键参数", "价格档位", "尺寸图路径", "备注"]
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for index, text in enumerate(headers):
        cell = table.rows[0].cells[index]
        cell.text = text
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for index, item in enumerate(payload.bom, start=1):
        values = [
            str(index), item.category, item.brand or "未提供", item.model, str(item.quantity),
            item.key_params or "-", item.price_tier or "-", item.drawing_path or "未收录", item.note or "-",
        ]
        cells = table.add_row().cells
        for col, value in enumerate(values):
            cells[col].text = value


def _upgrade_output(document: Document, algorithms: str) -> None:
    # 只在本次导出副本上迁移旧标准标题，不改写部署目录中的定制母版。
    headings = {p.text: p for p in document.paragraphs if p.style.name == "Heading 1"}
    previous = {
        "02 系统架构与光学验证": "02 视觉系统整体布局",
        "03 硬件选型配置与兼容校核": "03 硬件选型配置",
        "04 视觉工作流程与算法逻辑": "04 视觉系统工作流程",
    }
    old = headings.get("05 风险评估、兜底方案与验收要点")
    title = "05 视觉算法推荐及基本逻辑"
    if old is not None and previous.keys() <= headings.keys():
        for key, value in previous.items():
            headings[key].text = value
        old.insert_paragraph_before(title, style="Heading 1")
        old.insert_paragraph_before(algorithms)
        old.text = "附注 · 配套依据、风险与验收要点"
        old.style = "Heading 2"
    else:
        if title not in headings:
            document.add_heading(title, level=1)
        document.add_paragraph(algorithms)


def render_docx(payload: SolutionPayload, generated_at: str, target: Path) -> Path:
    """使用 docxtpl 母版渲染 Word 方案书并追加 BOM 表。"""
    template_path = TEMPLATE_DIR / "solution_template.docx"
    if not template_path.exists():
        create_word_template(template_path)
    doc = DocxTemplate(str(template_path))
    context = _docx_context(payload, generated_at)
    has_algorithm = "algorithm_text" in doc.get_undeclared_template_variables()
    doc.render(context, autoescape=True)
    doc.save(str(target))
    document = Document(str(target))
    if not has_algorithm:
        _upgrade_output(document, context["algorithm_text"])
    _append_bom_table(document, payload)
    document.save(str(target))
    return target


def render_xlsx(payload: SolutionPayload, target: Path) -> Path:
    """生成标准 .xlsx BOM 表与方案概览。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOM清单"
    headers = ["序号", "类别", "品牌", "型号", "数量", "关键参数", "价格档位", "尺寸图路径", "备注"]
    sheet.append(headers)
    header_fill = PatternFill("solid", fgColor="DCE8FF")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
    for index, item in enumerate(payload.bom, start=1):
        sheet.append([
            index, item.category, item.brand or "未提供", item.model, item.quantity,
            item.key_params or "-", item.price_tier or "-", item.drawing_path or "未收录", item.note or "-",
        ])
    overview = workbook.create_sheet("方案概览")
    overview.append(["字段", "内容"])
    overview["A1"].font = Font(bold=True)
    overview["B1"].font = Font(bold=True)
    overview.append(["方案标题", payload.title])
    overview.append(["客户", payload.customer or "未填写"])
    overview.append(["方案摘要", payload.summary or "未填写"])
    overview.append(["检测需求", "；".join(payload.requirements) or "未填写"])
    overview.append(["备注", "；".join(payload.notes) or "无"])
    for column in ("A", "B"):
        overview.column_dimensions[column].width = 28 if column == "A" else 80
    workbook.save(str(target))
    return target


def render_pptx(payload: SolutionPayload, generated_at: str, target: Path) -> list[str]:
    """生成 PPT 方案书（主交付物），返回图示光栅化等降级警告列表。"""
    try:
        from pptx_builder import build_pptx
    except Exception as exc:  # noqa: BLE001
        raise PptxExportError("PPT 导出组件不可用，请检查 python-pptx") from exc
    try:
        return build_pptx(payload, generated_at, target)
    except Exception as exc:  # noqa: BLE001
        raise PptxExportError("PPT 生成失败，请检查组件和模板") from exc


EXPORT_FORMATS: tuple[str, ...] = ("html", "docx", "xlsx", "pptx")
FORMAT_LABELS: dict[str, str] = {"html": "HTML 预览", "docx": "Word", "xlsx": "Excel BOM", "pptx": "PPT"}


def normalize_export_formats(formats: list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """校验并去重待导出的格式列表；未显式传参时默认保留全套格式兼容旧调用。"""
    if formats is None:
        return EXPORT_FORMATS
    cleaned: list[str] = []
    for raw in formats:
        key = str(raw).strip().lower()
        if key not in EXPORT_FORMATS:
            raise ValueError(f"不支持的导出格式: {raw}（仅支持 html / docx / xlsx / pptx）")
        if key not in cleaned:
            cleaned.append(key)
    if not cleaned:
        raise ValueError("至少需要指定一种导出格式（html / docx / xlsx / pptx）")
    return tuple(cleaned)


def render_solution(
    payload: SolutionPayload,
    formats: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """按需生成指定的方案文件（html / docx / xlsx / pptx）并返回下载信息。"""
    selected = normalize_export_formats(formats)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    export_dir = _export_dir()
    stem = f"{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}-{_slugify(payload.title)}"

    files: dict[str, str] = {}
    urls: dict[str, str | None] = {"html_url": None, "docx_url": None, "xlsx_url": None, "pptx_url": None}

    if "html" in selected:
        html_path = export_dir / f"{stem}.html"
        html_path.write_text(render_html(payload, generated_at), encoding="utf-8")
        files["html"] = str(html_path)
        urls["html_url"] = _public_url(html_path.name)
    if "docx" in selected:
        docx_path = export_dir / f"{stem}.docx"
        render_docx(payload, generated_at, docx_path)
        files["docx"] = str(docx_path)
        urls["docx_url"] = _public_url(docx_path.name)
    if "xlsx" in selected:
        xlsx_path = export_dir / f"{stem}.xlsx"
        render_xlsx(payload, xlsx_path)
        files["xlsx"] = str(xlsx_path)
        urls["xlsx_url"] = _public_url(xlsx_path.name)

    base_result: dict[str, Any] = {
        "title": payload.title,
        "generated_at": generated_at,
        "requested_formats": list(selected),
        **urls,
        "files": files,
    }
    pptx_warnings: list[str] = []
    if "pptx" in selected:
        pptx_path = export_dir / f"{stem}.pptx"
        try:
            pptx_warnings = render_pptx(payload, generated_at, pptx_path)
        except PptxExportError as exc:
            status = "partial" if files else "error"
            prefix = "已生成其余请求格式，但 PPT 导出失败" if files else "PPT 导出失败"
            return {**base_result, "status": status, "message": f"{prefix}：{exc}", "pptx_url": None}
        files["pptx"] = str(pptx_path)
        base_result["pptx_url"] = _public_url(pptx_path.name)

    labels = " / ".join(FORMAT_LABELS[k] for k in selected)
    return {
        **base_result,
        "status": "ok",
        "message": f"方案已按需生成（{labels}）",
        "pptx_warnings": pptx_warnings,
        "files": files,
    }
