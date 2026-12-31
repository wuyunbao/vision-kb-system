"""统一业务场景与问答分类器（显式标签优先 + 结构化参数 + 全工具关键词兜底）。"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

VISION_CATEGORIES: tuple[str, ...] = (
    "表面缺陷检测",
    "尺寸测量",
    "定位引导",
    "读码识别",
    "3D轮廓/拆垛",
    "多工位复合方案",
    "故障排查/知识问答",
    "未分类",
)

_EXPLICIT_TAG_RE = re.compile(r"【\s*(?:场景分类|业务分类|分类)\s*[:：]\s*([^】\n]{1,32})\s*】")

_CATEGORY_ALIASES: dict[str, str] = {
    "缺陷检测": "表面缺陷检测",
    "外观检测": "表面缺陷检测",
    "表面检测": "表面缺陷检测",
    "尺寸检测": "尺寸测量",
    "精密测量": "尺寸测量",
    "视觉定位": "定位引导",
    "引导定位": "定位引导",
    "条码识别": "读码识别",
    "读码": "读码识别",
    "ocr": "读码识别",
    "3d检测": "3D轮廓/拆垛",
    "3d定位": "3D轮廓/拆垛",
    "3d选型": "3D轮廓/拆垛",
    "多工位": "多工位复合方案",
    "故障排查": "故障排查/知识问答",
    "知识问答": "故障排查/知识问答",
    "故障诊断": "故障排查/知识问答",
}

_KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("多工位复合方案", ("多工位", "复合方案", "双工位", "多相机复合")),
    ("3D轮廓/拆垛", ("3D", "3d", "拆垛", "码垛", "点云", "结构光", "线激光", "轮廓仪", "深度图")),
    ("故障排查/知识问答", ("故障", "丢帧", "报错", "连接不上", "排查", "为什么", "原理", "怎么选", "区别", "教程")),
    ("读码识别", ("读码", "条码", "二维码", "QR", "DM码", "OCR", "字符识别", "codereader")),
    ("尺寸测量", ("尺寸", "测量", "公差", "亚像素", "外径", "内径", "同心度", "位置度", "能力比", "F10")),
    ("定位引导", ("定位", "引导", "抓取", "对位", "纠偏", "手眼标定")),
    ("表面缺陷检测", ("缺陷", "划痕", "瑕疵", "外观", "脏污", "崩边", "毛刺", "裂纹", "表面", "线阵", "线扫")),
)


def normalize_category(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    if cleaned in VISION_CATEGORIES and cleaned != "未分类":
        return cleaned
    return _CATEGORY_ALIASES.get(cleaned.lower())


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        return value.model_dump()
    return value if isinstance(value, dict) else {}


def _collect_text_fragments(args: dict[str, Any], solution_json: Any) -> str:
    parts: list[str] = []
    for key in ("question", "query", "raw_question", "category", "keyword"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    req = _as_dict(args.get("requirement"))
    if req.get("raw_question"):
        parts.append(str(req["raw_question"]))
    if req.get("material"):
        parts.append(str(req["material"]))
    sol = _as_dict(solution_json) or _as_dict(args.get("solution"))
    for key in ("title", "summary", "requirement_summary", "solution_overview"):
        val = sol.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    reqs = sol.get("requirements")
    if isinstance(reqs, list):
        parts.extend(str(item) for item in reqs if item)
    return " ".join(parts)


def infer_audit_category(tool_name: str, args: dict[str, Any], solution_json: Any) -> str:
    """全工具统一分类：显式标签优先 -> 结构化工况字段 -> 文本关键词 -> 工具默认兜底。"""
    text_blob = _collect_text_fragments(args, solution_json)

    # 1. 前端显式【场景分类：xxx】标签最高优先级
    for match in _EXPLICIT_TAG_RE.finditer(text_blob):
        normalized = normalize_category(match.group(1))
        if normalized:
            return normalized

    # 2. 结构化方案/需求元数据判定
    sol = _as_dict(solution_json) or _as_dict(args.get("solution"))
    layout = _as_dict(sol.get("layout"))
    stations = layout.get("stations")
    if isinstance(stations, list) and len(stations) >= 2:
        return "多工位复合方案"

    req = _as_dict(args.get("requirement"))
    scene_mode = str(req.get("scene_mode") or "").lower()
    task_type = str(req.get("task_type") or "").lower()
    if scene_mode == "3d_profile":
        return "3D轮廓/拆垛"
    if scene_mode == "code_reading" or task_type == "recognition":
        return "读码识别"
    if task_type == "measurement":
        return "尺寸测量"
    if task_type == "positioning":
        return "定位引导"

    # 3. 文本关键词规则兜底（同时覆盖问答、选型、计算与方案导出）
    for category, keywords in _KEYWORD_RULES:
        if any(kw in text_blob for kw in keywords):
            return category

    if task_type == "detection":
        return "表面缺陷检测"
    if tool_name == "search_knowledge_graph":
        return "故障排查/知识问答"
    return "未分类"
