"""沿用团队审计摘要和方案分类。"""
from typing import Any

from pydantic import BaseModel


def _json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump()
    return str(value)


def _extract_question(args: dict[str, Any]) -> str | None:
    for key in ("question", "query", "raw_question"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:2000]
    req_obj = args.get("requirement")
    if isinstance(req_obj, BaseModel) and getattr(req_obj, "raw_question", ""):
        return str(getattr(req_obj, "raw_question"))[:2000]
    if isinstance(req_obj, dict) and req_obj.get("raw_question"):
        return str(req_obj["raw_question"])[:2000]
    sol = args.get("solution")
    title = getattr(sol, "title", None) if isinstance(sol, BaseModel) else (sol.get("title") if isinstance(sol, dict) else None)
    return str(title)[:2000] if isinstance(title, str) and title else None


def _infer_solution_category(tool_name: str, solution_json: Any) -> str:
    """根据方案标题与需求概要自动归类，便于管理员后台按类别检索管理。"""
    if tool_name != "render_and_export_solution" or not isinstance(solution_json, dict):
        return "未分类"
    text_blob = " ".join(str(solution_json.get(k) or "") for k in ("title", "requirement_summary", "solution_overview"))
    rules = (
        ("多工位复合方案", ("多工位", "复合", "双工位")),
        ("3D轮廓/拆垛", ("3D", "3d", "拆垛", "点云", "结构光", "线激光", "深度")),
        ("尺寸测量", ("尺寸", "测量", "公差", "亚像素", "外径", "内径")),
        ("定位引导", ("定位", "引导", "抓取", "对位", "拆码垛")),
        ("读码识别", ("读码", "条码", "二维码", "OCR", "字符识别")),
        ("表面缺陷检测", ("缺陷", "划痕", "瑕疵", "外观", "脏污", "表面")),
    )
    for category, keywords in rules:
        if any(kw in text_blob for kw in keywords):
            return category
    return "未分类"
