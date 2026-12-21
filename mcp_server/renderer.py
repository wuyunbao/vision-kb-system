"""方案渲染与导出模块：离线自包含 HTML、Word 方案书与 Excel BOM。"""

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
from pydantic import BaseModel, ConfigDict, Field, field_validator

from selector import ALLOWED_BRANDS, ALLOWED_PRICE_TIERS
from svg_diagrams import (
    SceneSpec,
    infer_scene_spec_from_payload,
    render_25d_layout_svg,
    render_hardware_topology_svg,
    render_workflow_svg,
)
from templates.init_word_template import create_word_template

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


BRAND_HINT = "标准品牌名（必须为 14 个标准品牌之一，未知留空 ''）：" + "、".join(ALLOWED_BRANDS)
PRICE_TIER_HINT = "价格档位（仅允许：经济 / 主流 / 高端，未知留空 ''，严禁填具体金额）"


def _normalize_brand(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if cleaned in ALLOWED_BRANDS:
        return cleaned
    lowered = cleaned.lower()
    for standard in ALLOWED_BRANDS:
        zh_name, _, en_name = standard.partition("/")
        if lowered in (zh_name.lower(), en_name.lower()):
            return standard
    raise ValueError("品牌必须使用参数库内 14 个标准品牌（中文名/英文名）")


def _normalize_price_tier(value: str) -> str:
    cleaned = value.strip().removesuffix("型")
    if not cleaned:
        return ""
    if cleaned in ALLOWED_PRICE_TIERS:
        return cleaned
    raise ValueError("价格仅允许档位：经济/主流/高端")


class FormulaSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    formula_id: str = Field(description="公式编号，如 F01")
    name: str = Field(default="", description="公式名称，如 所需单边像素")
    result: float | None = Field(default=None, description="计算结果数值")
    unit: str = Field(default="", description="结果单位，如 pixel、mm")
    message: str = Field(default="", description="简要推导说明或结论")


class SelectedHardware(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str = Field(default="", description="硬件类别，如 工业相机、工业镜头、光源")
    brand: str = Field(default="", description=BRAND_HINT)
    model: str = Field(description="具体硬件型号（严禁编造，未收录则填 参数库未收录）")
    reason: str = Field(default="", description="选型依据与匹配说明")
    price_tier: str = Field(default="", description=PRICE_TIER_HINT)
    drawing_path: str | None = Field(default=None, description="尺寸图相对路径，无则 null")

    @field_validator("brand")
    @classmethod
    def check_brand(cls, value: str) -> str:
        return _normalize_brand(value)

    @field_validator("price_tier")
    @classmethod
    def check_tier(cls, value: str) -> str:
        return _normalize_price_tier(value)


class BomItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str = Field(default="未分类", description="硬件类别，如 工业相机、工业镜头、光源、视觉控制器")
    brand: str = Field(default="", description=BRAND_HINT)
    model: str = Field(description="具体型号名称")
    quantity: int = Field(default=1, ge=1, description="数量（正整数）")
    key_params: str = Field(default="", description="关键规格参数摘要")
    price_tier: str = Field(default="", description=PRICE_TIER_HINT)
    drawing_path: str | None = Field(default=None, description="尺寸图相对路径，无则 null")
    note: str = Field(default="", description="备注说明")

    @field_validator("brand")
    @classmethod
    def check_brand(cls, value: str) -> str:
        return _normalize_brand(value)

    @field_validator("price_tier")
    @classmethod
    def check_tier(cls, value: str) -> str:
        return _normalize_price_tier(value)


class OpticalLayout(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fov_mm: float | None = Field(default=None, description="视野宽度 FOV（mm）")
    working_distance_mm: float | None = Field(default=None, description="工作距离 WD（mm）")
    min_defect_mm: float | None = Field(default=None, description="最小检测缺陷或特征尺寸（mm）")
    oversampling_factor: float | None = Field(default=None, description="过采样系数（通常 2~5）")
    notes: str = Field(default="", description="光学布局与打光说明")


class SolutionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, description="方案书标题，如 2D 金属电源外壳表面划痕检测视觉方案")
    customer: str = Field(default="", description="客户或产线名称")
    summary: str = Field(default="", description="方案核心概述（2~4 句话）")
    requirements: list[str] = Field(
        default_factory=list,
        description="检测需求条目列表（字符串数组，禁止嵌套对象）",
    )
    formula_results: list[FormulaSummary] = Field(
        default_factory=list,
        description="光学/几何公式计算结果列表",
    )
    selected_hardware: list[SelectedHardware] = Field(
        default_factory=list,
        description="推荐硬件选型明细列表",
    )
    bom: list[BomItem] = Field(
        default_factory=list,
        description="硬件 BOM 清单列表",
    )
    layout: OpticalLayout = Field(
        default_factory=OpticalLayout,
        description="光学参数与工作距离布局信息",
    )
    scene_spec: SceneSpec | None = Field(
        default=None,
        description="可选：非标多工位 2.5D 布局图、硬件连接拓扑与工作流程图结构化描述（未填时自动从硬件与布局推导）",
    )
    notes: list[str] = Field(
        default_factory=list,
        description="注意事项、风险提示或参数库未收录说明列表（字符串数组）",
    )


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
        layout_25d_svg=render_25d_layout_svg(spec),
        topology_svg=render_hardware_topology_svg(spec),
        workflow_svg=render_workflow_svg(spec.workflow_steps),
    )


def _hardware_text(payload: SolutionPayload) -> str:
    if not payload.selected_hardware:
        return "暂无推荐硬件"
    lines = [
        f"{item.category or '硬件'}：{item.brand or '未提供'} {item.model}（价格档位：{item.price_tier or '未提供'}）"
        for item in payload.selected_hardware
    ]
    return "；".join(lines)


def _docx_context(payload: SolutionPayload, generated_at: str) -> dict[str, str]:
    spec = infer_scene_spec_from_payload(payload.model_dump())
    formula_text = "\n".join(
        f"- {f.formula_id} {f.name}: {f.result if f.result is not None else '未提供'} {f.unit}（{f.message or '计算完成'}）"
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


def render_docx(payload: SolutionPayload, generated_at: str, target: Path) -> Path:
    """使用 docxtpl 母版渲染 Word 方案书并追加 BOM 表。"""
    template_path = TEMPLATE_DIR / "solution_template.docx"
    if not template_path.exists():
        create_word_template(template_path)
    doc = DocxTemplate(str(template_path))
    doc.render(_docx_context(payload, generated_at))
    doc.save(str(target))
    document = Document(str(target))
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


def render_solution(payload: SolutionPayload) -> dict[str, Any]:
    """一次生成 HTML / DOCX / XLSX 三个文件并返回下载信息。"""
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    export_dir = _export_dir()
    stem = f"{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}-{_slugify(payload.title)}"
    html_path = export_dir / f"{stem}.html"
    docx_path = export_dir / f"{stem}.docx"
    xlsx_path = export_dir / f"{stem}.xlsx"

    html = render_html(payload, generated_at)
    html_path.write_text(html, encoding="utf-8")
    render_docx(payload, generated_at, docx_path)
    render_xlsx(payload, xlsx_path)
    return {
        "status": "ok",
        "message": "方案已生成并导出（支持右侧实时预览与 Word/Excel 下载）",
        "title": payload.title,
        "generated_at": generated_at,
        "html_url": _public_url(html_path.name),
        "docx_url": _public_url(docx_path.name),
        "xlsx_url": _public_url(xlsx_path.name),
        "files": {
            "html": str(html_path),
            "docx": str(docx_path),
            "xlsx": str(xlsx_path),
        },
    }
