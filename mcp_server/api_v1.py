"""Web 端与微信小程序统一 REST/JSON 接口骨架（/api/v1/vision/*）。

遵循 AGENTS.md：
- 全量 Pydantic 强类型契约校验；
- 禁止编造默认数值，缺参返回 missing_fields；
- 仅暴露价格档位（经济/主流/高端），单价明细按角色隔离。
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, create_engine, text

from chat_gateway import get_unified_conversation_detail, list_unified_conversations, run_unified_chat
from feasibility import RequirementInput, evaluate_feasibility
from formulas import calculate_formula, catalog as formula_catalog
from selector import ALLOWED_BRANDS, ALLOWED_PRICE_TIERS

router = APIRouter(prefix="/api/v1/vision", tags=["vision-v1"])

TERMINOLOGY_PATH = Path(os.getenv("TERMINOLOGY_PATH", str(Path(__file__).resolve().parent.parent / "config" / "terminology_mapping.json")))

SOLUTION_CATEGORIES: tuple[str, ...] = (
    "表面缺陷检测",
    "尺寸测量",
    "定位引导",
    "读码识别",
    "3D轮廓/拆垛",
    "多工位复合方案",
    "未分类",
)


class ApiResponse(BaseModel):
    """统一 REST 响应信封。"""

    code: int = 0
    message: str = "ok"
    data: Any = None
    request_id: str = Field(default_factory=lambda: f"req_{uuid.uuid4().hex[:8]}")


class FormulaCalcRequest(BaseModel):
    """公式校验与核算入参。"""

    model_config = ConfigDict(extra="ignore")

    formula_id: str = Field(default="F01", description="公式编号 F01~F08")
    params: dict[str, float | None] = Field(default_factory=dict, description="公式参数键值对")


class StructuredRequirement(BaseModel):
    """Web 表单与小程序共用的结构化视觉需求契约。"""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["2d_area", "linescan", "3d_profile", "multi_station"] = "2d_area"
    categories: list[str] = Field(default_factory=list, description="检测任务类型多选")
    geometry: str = "flat"
    material: str = "diffuse_metal"
    is_mirror: bool = False
    color: str = ""
    dimensions_mm: str = ""
    accuracy_mm: str = ""
    motion_speed_ms: float | None = None
    takt_rate: str = ""
    min_clearance_mm: float | None = None
    max_wd_mm: float | None = None
    brand: str = ""
    price_tier: str = ""
    use_subpixel: bool = False
    extra_notes: str = ""


class VisionChatRequest(BaseModel):
    """Web / 小程序统一问答与选型入口入参。"""

    model_config = ConfigDict(extra="ignore")

    conversation_id: str | None = None
    client_type: Literal["web", "miniprogram"] = "web"
    message: str = Field(min_length=1, description="用户自然语言提问")
    structured_params: StructuredRequirement | None = None
    stream: bool = False


def _get_engine() -> Engine | None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return None
    return create_engine(database_url, pool_pre_ping=True)


def _load_brands() -> list[str]:
    if TERMINOLOGY_PATH.is_file():
        try:
            payload = json.loads(TERMINOLOGY_PATH.read_text(encoding="utf-8"))
            brands = [b["standard_name"] for b in payload.get("brands", []) if isinstance(b, dict) and b.get("standard_name")]
            if brands:
                return brands
        except (ValueError, KeyError):
            pass
    return list(ALLOWED_BRANDS)


def _redact_prices_if_needed(solution_json: dict[str, Any], user_role: str) -> dict[str, Any]:
    """普通用户默认隐藏任何单价/总价明细，仅保留价格档位。"""
    if user_role.upper() == "ADMIN":
        return solution_json
    cleaned = dict(solution_json)
    for key in ("unit_price", "total_price", "price_detail"):
        cleaned.pop(key, None)
    return cleaned


@router.get("/schema", response_model=ApiResponse)
def get_vision_schema() -> ApiResponse:
    """获取双端共用的需求表单字典、14 品牌与公式目录。"""
    data = {
        "scene_modes": [
            {"value": "2d_area", "label": "2D 面阵检测/测量"},
            {"value": "linescan", "label": "线阵/旋转线扫"},
            {"value": "3d_profile", "label": "3D 轮廓与定位"},
            {"value": "multi_station", "label": "多工位复合方案"},
        ],
        "task_categories": ["表面缺陷检测", "尺寸测量", "定位引导", "有无判断", "读码识别"],
        "geometries": [
            {"value": "flat", "label": "平面/板材/PCB"},
            {"value": "cylinder_shaft", "label": "轴棒/圆柱类（旋转线扫）"},
            {"value": "disc_ring_hybrid", "label": "盘环/刹车盘类（端面面阵+圆周线阵）"},
            {"value": "multi_face_box", "label": "多面箱体/壳体（多相机正交）"},
            {"value": "continuous_web", "label": "大幅面连续卷材/薄膜"},
            {"value": "deep_bin_3d", "label": "深筐散乱/3D 高度工件"},
        ],
        "materials": [
            {"value": "diffuse_metal", "label": "漫反射金属/铸件"},
            {"value": "specular_metal", "label": "高反光/镜面金属"},
            {"value": "glass_transparent", "label": "玻璃/透明件"},
            {"value": "plastic_rubber", "label": "塑料/橡胶件"},
            {"value": "carton_film", "label": "纸箱/麻袋/薄膜织物"},
        ],
        "brands": _load_brands(),
        "price_tiers": list(ALLOWED_PRICE_TIERS),
        "solution_categories": list(SOLUTION_CATEGORIES),
        "formulas": formula_catalog(),
    }
    return ApiResponse(data=data)


@router.post("/validate-and-calc", response_model=ApiResponse)
def validate_and_calc(req: FormulaCalcRequest) -> ApiResponse:
    """统一参数校验与确定性公式核算（F01~F08）。"""
    result = calculate_formula(req.formula_id, req.params)
    payload = asdict(result)
    payload["missing_fields"] = list(result.missing_fields)
    payload["warnings"] = list(result.warnings)
    if result.status in ("missing_fields", "error", "unknown_formula"):
        return ApiResponse(code=4001, message=result.message, data=payload)
    return ApiResponse(code=0, message=result.message, data=payload)


@router.post("/evaluate-feasibility", response_model=ApiResponse)
def evaluate_feasibility_api(req: RequirementInput) -> ApiResponse:
    """Web/小程序统一需求门禁：无关问题拒答、缺参主动追问、物理与工程可行性判定。"""
    verdict = evaluate_feasibility(req)
    code = 0 if verdict.allow_selection else (4002 if verdict.verdict == "missing_params" else 4003)
    return ApiResponse(code=code, message=verdict.title, data=verdict.model_dump())


@router.post("/chat", response_model=ApiResponse)
def unified_chat(
    req: VisionChatRequest,
    x_client_type: str = Header(default="web", alias="X-Client-Type"),
    x_user_id: str = Header(default="", alias="X-User-Id"),
) -> ApiResponse:
    """Web/小程序统一对话接口：接入商业模型路由与 MongoDB 双端历史留痕。"""
    client_type = req.client_type or x_client_type or "web"
    structured = req.structured_params.model_dump() if req.structured_params else None
    result = run_unified_chat(
        message=req.message,
        user_id=x_user_id.strip(),
        client_type=client_type,
        conversation_id=req.conversation_id,
        structured_params=structured,
    )
    code = 5001 if result.get("degraded") else 0
    return ApiResponse(code=code, message="ok" if code == 0 else result["reply_markdown"], data=result)


@router.get("/conversations", response_model=ApiResponse)
def list_conversations(
    user_id: str | None = None,
    client_type: str | None = None,
    limit: int = 20,
    x_user_id: str = Header(default="", alias="X-User-Id"),
) -> ApiResponse:
    """双端历史会话列表：合并查询小程序与 LibreChat Web 会话。"""
    uid = (user_id or x_user_id or "").strip() or None
    capped = max(1, min(limit, 100))
    items = list_unified_conversations(uid, client_type or None, capped)
    return ApiResponse(data={"user_id": uid, "client_type": client_type, "total": len(items), "items": items})


@router.get("/conversations/{conversation_id}", response_model=ApiResponse)
def get_conversation_detail(conversation_id: str) -> ApiResponse:
    """读取单条会话历史消息（兼容小程序与 Web 会话）。"""
    detail = get_unified_conversation_detail(conversation_id)
    if detail is None:
        return ApiResponse(code=4041, message="会话不存在", data=None)
    return ApiResponse(data=detail)


@router.get("/solutions", response_model=ApiResponse)
def list_solutions(
    category: str | None = None,
    keyword: str | None = None,
    review_status: str | None = None,
    limit: int = 20,
    x_user_id: str = Header(default="", alias="X-User-Id"),
    x_user_role: str = Header(default="USER", alias="X-User-Role"),
) -> ApiResponse:
    """查询已生成的视觉方案列表（普通用户仅看本人或公开记录，管理员看全员）。"""
    engine = _get_engine()
    if engine is None:
        return ApiResponse(code=5001, message="数据库连接未配置", data={"items": []})

    clauses = ["tool_name = 'render_and_export_solution'", "solution_json IS NOT NULL"]
    params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
    if x_user_role.upper() != "ADMIN" and x_user_id.strip():
        clauses.append("(user_email = :uid OR user_email = '')")
        params["uid"] = x_user_id.strip()
    if category:
        clauses.append("solution_category = :category")
        params["category"] = category
    if review_status:
        clauses.append("review_status = :review_status")
        params["review_status"] = review_status
    if keyword:
        clauses.append("(COALESCE(question, '') ILIKE :kw OR solution_json::text ILIKE :kw)")
        params["kw"] = f"%{keyword}%"

    sql = (
        "SELECT id, created_at, solution_category, user_email, question, solution_json, review_status "
        "FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT :limit"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    items = []
    for row in rows:
        sol = row["solution_json"] if isinstance(row["solution_json"], dict) else {}
        items.append(
            {
                "id": int(row["id"]),
                "created_at": str(row["created_at"]),
                "category": row["solution_category"],
                "user_email": row["user_email"] or "",
                "title": sol.get("title") or row["question"] or "机器视觉选型方案",
                "review_status": row["review_status"],
                "html_url": sol.get("html_url"),
                "docx_url": sol.get("docx_url"),
                "xlsx_url": sol.get("xlsx_url"),
            }
        )
    return ApiResponse(data={"total": len(items), "items": items})


@router.get("/solutions/{solution_id}", response_model=ApiResponse)
def get_solution_detail(
    solution_id: int,
    x_user_role: str = Header(default="USER", alias="X-User-Role"),
) -> ApiResponse:
    """获取单份 01~06 结构化方案详情，按角色自动隔离单价字段。"""
    engine = _get_engine()
    if engine is None:
        raise HTTPException(status_code=503, detail="数据库连接未配置")
    sql = text(
        "SELECT id, created_at, solution_category, question, solution_json, review_status "
        "FROM audit_logs WHERE id = :id AND tool_name = 'render_and_export_solution'"
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"id": solution_id}).mappings().first()
    if row is None or not isinstance(row["solution_json"], dict):
        return ApiResponse(code=4041, message="方案不存在", data=None)

    detail = _redact_prices_if_needed(row["solution_json"], x_user_role)
    return ApiResponse(
        data={
            "id": int(row["id"]),
            "created_at": str(row["created_at"]),
            "category": row["solution_category"],
            "review_status": row["review_status"],
            "solution": detail,
        }
    )
