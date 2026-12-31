"""Web 端与微信小程序统一 REST/JSON 接口骨架（/api/v1/vision/*）。

遵循 AGENTS.md：
- 全量 Pydantic 强类型契约校验；
- 禁止编造默认数值，缺参返回 missing_fields；
- 仅暴露价格档位（经济/主流/高端），单价明细按角色隔离。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from collections.abc import Awaitable, Callable
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool
from sqlalchemy import Engine, create_engine, text

from access import Principal, current_user
from solution_quote import read_quote
from chat_gateway import get_unified_conversation_detail, list_unified_conversations
from chat_flow import chat
from selection_plan import Plan
from feasibility import RequirementInput
from selection_guard import selection_gate
from compat_guard import run_compatibility_tool
from formulas import calculate_formula, catalog as formula_catalog
from selector import ALLOWED_BRANDS, ALLOWED_PRICE_TIERS

router = APIRouter(prefix="/api/v1/vision", tags=["vision-v1"])



SOLUTION_CATEGORIES: tuple[str, ...] = (
    "表面缺陷检测",
    "尺寸测量",
    "定位引导",
    "读码识别",
    "3D轮廓/拆垛",
    "多工位复合方案",
    "故障排查/知识问答",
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

    formula_id: str = Field(default="F01", description="公式编号 F01~F16、B01~B05")
    params: dict[str, float | None] = Field(default_factory=dict, description="公式参数键值对")


class StructuredRequirement(BaseModel):
    """Web 表单与小程序共用的结构化视觉需求契约。"""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["2d_area", "linescan", "3d_profile", "multi_station"] = "2d_area"
    categories: list[str] = Field(default_factory=list, description="检测任务类型多选")
    geometry: str = "flat"
    material: str = ""
    is_mirror: bool = False
    color: str = ""
    dimensions_mm: str = ""
    accuracy_mm: str = ""
    motion_speed_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    oversampling_factor: Literal[3, 5, 10] | None = None
    takt_rate: str = ""
    min_clearance_mm: float | None = None
    max_wd_mm: float | None = None
    brand: str = ""
    price_tier: str = ""
    use_subpixel: bool = False
    extra_notes: str = ""


class CompatibilityCheckRequest(BaseModel):
    """兼容互斥校验入参（Web / 小程序共用）。"""

    model_config = ConfigDict(extra="ignore")

    items: list[dict[str, Any]] = Field(default_factory=list, description="待校验硬件项（category/brand/model/attrs）")
    requirement: RequirementInput | None = None
    source: Literal["mock", "db"] | None = Field(default=None, description="规则源，默认读 VISION_COMPAT_RULE_SOURCE")


class VisionChatRequest(BaseModel):
    """Web / 小程序统一问答与选型入口入参。"""

    model_config = ConfigDict(extra="ignore")

    conversation_id: str | None = None
    client_type: Literal["web", "miniprogram"] | None = None
    message: str = Field(min_length=1, description="用户自然语言提问")
    structured_params: StructuredRequirement | None = None
    requirement: RequirementInput | None = None
    stream: bool = False
    plan: Plan | None = None
    action: Literal["restart", "select", "confirm", "consult"] | None = None
    revision: int | None = Field(default=None, ge=0)


def _get_engine() -> Engine | None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return None
    return create_engine(database_url, poolclass=NullPool, hide_parameters=True)


def _redact_prices_if_needed(solution_json: dict[str, Any], user_role: str) -> dict[str, Any]:
    """通用方案不承载商业明细，管理员也必须单独请求。"""
    return _without_prices(solution_json)


def _commercial(key: str) -> bool:
    name = re.sub(r"[^a-z0-9一-龥]", "", key.lower())
    if name in {"pricetier", "价格档位", "报价档位", "quotestatus", "budgetstatus", "pricestatus"}:
        return False
    return name in {"total", "sum", "tax", "linetotal", "grandtotal", "nettotal"} or bool(re.search(
        r"price|amount|subtotal|cost|discount|quotation|quote|money|total$|单价|总价|金额|小计|合计|报价|折扣|价格|含税价|未税价", name
    ))


def _without_prices(value: Any) -> Any:
    if isinstance(value, list):
        return [_without_prices(item) for item in value]
    if isinstance(value, dict):
        return {k: _without_prices(v) for k, v in value.items() if k != "selection_ref" and not _commercial(k)}
    return value


class _PrivateRoute(APIRoute):
    """鉴权、查询失败同样不得缓存，也不向客户端透传异常。"""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handle = super().get_route_handler()

        async def private(request: Request) -> Response:
            try:
                result = await handle(request)
            except HTTPException as exc:
                result = JSONResponse(ApiResponse(code=exc.status_code, message=str(exc.detail)).model_dump(),
                                      status_code=exc.status_code)
            except (SQLAlchemyError, TimeoutError):
                result = JSONResponse(ApiResponse(code=503, message="核价服务暂不可用").model_dump(), status_code=503)
            result.headers["Cache-Control"] = "private, no-store"
            return result

        return private


_prices = APIRouter(route_class=_PrivateRoute)


@_prices.get("/solutions/{solution_id}/quote")
def solution_quote(solution_id: int, user: Principal = Depends(current_user)) -> ApiResponse:
    return ApiResponse(data=read_quote(_get_engine(), user, solution_id=solution_id))


@_prices.get("/solution-files/{filename}/quote")
def preview_quote(filename: str, user: Principal = Depends(current_user)) -> ApiResponse:
    return ApiResponse(data=read_quote(_get_engine(), user, filename=filename))


router.include_router(_prices)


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
        "brands": list(ALLOWED_BRANDS),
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
    verdict = selection_gate(req)
    code = 0 if verdict.allow_selection else (4002 if verdict.verdict == "missing_params" else 4003)
    return ApiResponse(code=code, message=verdict.title, data=verdict.model_dump())


@router.post("/compatibility/check", response_model=ApiResponse)
def check_compatibility_api(req: CompatibilityCheckRequest) -> ApiResponse:
    """相机/镜头/光源/控制器兼容互斥校验：verdict=block 时禁止继续选型与导出。"""
    result = run_compatibility_tool(req.items, req.requirement, engine=_get_engine(), source=req.source)
    if result["status"] == "error":
        return ApiResponse(code=4004, message=result["message"], data=result)
    code = 0 if result.get("allow_selection") else 4003
    return ApiResponse(code=code, message=result["message"], data=result)


@router.post("/chat", response_model=ApiResponse)
def unified_chat(
    req: VisionChatRequest, request: Request,
    x_client_type: str = Header(default="web", alias="X-Client-Type"),
    user: Principal = Depends(current_user),
) -> ApiResponse:
    """Web/小程序统一对话接口：接入商业模型路由与 MongoDB 双端历史留痕。"""
    client_type = req.client_type if "client_type" in req.model_fields_set else x_client_type
    if client_type not in ("web", "miniprogram"):
        raise HTTPException(400, "客户端类型不支持")
    result = chat(req, user.email, client_type, getattr(request.app.state, "selection", None))
    code = 5001 if result.get("degraded") else 0
    return ApiResponse(code=code, message="ok" if code == 0 else result["reply_markdown"], data=result)


@router.get("/conversations", response_model=ApiResponse)
def list_conversations(
    client_type: Literal["web", "miniprogram", ""] | None = None,
    limit: int = 20,
    user: Principal = Depends(current_user),
) -> ApiResponse:
    """双端历史会话列表：合并查询小程序与 LibreChat Web 会话。"""
    uid = user.email
    capped = max(1, min(limit, 100))
    items = list_unified_conversations(uid, client_type or None, capped)
    return ApiResponse(data={"user_id": uid, "client_type": client_type, "total": len(items), "items": items})


@router.get("/conversations/{conversation_id}", response_model=ApiResponse)
def get_conversation_detail(conversation_id: str, user: Principal = Depends(current_user)) -> ApiResponse:
    """读取单条会话历史消息（兼容小程序与 Web 会话）。"""
    detail = get_unified_conversation_detail(conversation_id, user.email)
    if detail is None:
        return ApiResponse(code=4041, message="会话不存在", data=None)
    return ApiResponse(data=detail)


def _technical_match(engine: Engine) -> str:
    """两服务独立部署。仅展开技术白名单的标量，关键词始终绑定到 :kw。"""
    sqlite = engine.dialect.name == "sqlite"
    like = "LIKE" if sqlite else "ILIKE"
    fields = {
        "selected_hardware": ("brand", "model", "category", "reason", "key_params"),
        "bom": ("brand", "model", "category", "key_params", "note"),
        "algorithm_recommendations": ("task", "region", "method", "decision", "basis"),
    }
    terms = [f"question {like} :kw"]
    for name in ("title", "summary", "requirement_summary", "requirements"):
        if sqlite:
            terms.append(f"json_type(solution_json, '$.{name}')='text' AND solution_json->>'{name}' LIKE :kw")
        else:
            terms.append(f"jsonb_typeof(solution_json->'{name}')='string' AND solution_json->>'{name}' ILIKE :kw")
    for name, keys in {"requirements": (), **fields}.items():
        if sqlite:
            source = f"json_each(CASE WHEN json_type(solution_json,'$.{name}')='array' THEN solution_json END, '$.{name}') AS e"
            match = "e.type='text' AND e.value LIKE :kw"
            if keys:
                checks = [f"json_type(e.value,'$.{k}')='text' AND e.value->>'{k}' LIKE :kw" for k in keys]
                match = "CASE WHEN e.type='object' THEN (" + " OR ".join(checks) + ") END"
        else:
            field = f"solution_json->'{name}'"
            source = f"jsonb_array_elements(CASE WHEN jsonb_typeof({field})='array' THEN {field} END) AS e(v)"
            match = "jsonb_typeof(v)='string' AND v #>> '{}' ILIKE :kw"
            if keys:
                match = " OR ".join(f"jsonb_typeof(v->'{k}')='string' AND v->>'{k}' ILIKE :kw" for k in keys)
        terms.append(f"EXISTS (SELECT 1 FROM {source} WHERE {match})")
    return "(" + " OR ".join(terms) + ")"


def _history_item(row: Any) -> dict[str, Any]:
    sol = row["solution_json"] if isinstance(row["solution_json"], dict) else {}
    return {
        "id": row["id"], "created_at": str(row["created_at"]),
        "category": row["solution_category"], "user_email": row["user_email"] or "",
        "title": sol.get("title") or row["question"] or "机器视觉选型方案",
        "review_status": row["review_status"],
        "summary": sol.get("summary") or "",
        **{k: sol.get(k) for k in ("html_url", "docx_url", "xlsx_url", "pptx_url", "export_status", "export_message")},
    }


@router.get("/solutions", response_model=ApiResponse)
def list_solutions(
    category: str | None = None,
    keyword: str | None = None,
    review_status: str | None = None,
    limit: int = 20,
    before_id: Annotated[int | None, Query(gt=0, le=9223372036854775807)] = None,
    after_id: Annotated[int | None, Query(ge=0, le=9223372036854775807)] = None,
    mine: bool = False,
    user: Principal = Depends(current_user),
) -> ApiResponse:
    """历史按 ID 降序翻页。增量按 ID 升序返回，避免两次刷新间有多页新增时丢记录。"""
    if before_id is not None and after_id is not None:
        raise HTTPException(422, "翻页和增量同步不能同时使用")
    engine = _get_engine()
    if engine is None:
        return ApiResponse(code=5001, message="数据库连接未配置", data={"items": []})
    clauses = ["tool_name = 'render_and_export_solution'", "solution_json IS NOT NULL"]
    size = max(1, min(limit, 100))
    params: dict[str, Any] = {"limit": size + 1}
    if mine or not user.admin:
        clauses.append("lower(user_email) = :uid")
        params["uid"] = user.email
    if category:
        clauses.append("solution_category = :category")
        params["category"] = category
    if review_status:
        clauses.append("review_status = :review_status")
        params["review_status"] = review_status
    if keyword:
        clauses.append(_technical_match(engine))
        params["kw"] = f"%{keyword}%"

    if after_id is not None or before_id is not None:
        clauses.append("id > :cursor" if after_id is not None else "id < :cursor")
        params["cursor"] = after_id if after_id is not None else before_id
    order = " ASC" if after_id is not None else " DESC"
    sql = ("SELECT id,created_at,solution_category,user_email,question,solution_json,review_status "
           "FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id" + order + " LIMIT :limit")
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
    except SQLAlchemyError:
        raise HTTPException(503, "方案列表暂不可用") from None

    items = [_history_item(row) for row in rows[:size]]
    return ApiResponse(data={"total": len(items), "items": items, "has_more": len(rows) > size,
                             "next_cursor": items[-1]["id"] if items else None})


@router.get("/solutions/{solution_id}", response_model=ApiResponse)
def get_solution_detail(
    solution_id: int,
    user: Principal = Depends(current_user),
) -> ApiResponse:
    """按归属获取单份 01~06 方案，商业明细仅走专用入口。"""
    engine = _get_engine()
    if engine is None:
        raise HTTPException(status_code=503, detail="数据库连接未配置")
    sql = text(
        "SELECT id, created_at, solution_category, question, solution_json, review_status "
        "FROM audit_logs WHERE id = :id AND (:admin OR lower(user_email) = :email) AND tool_name = 'render_and_export_solution'"
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"id": solution_id, "admin": user.admin, "email": user.email}).mappings().first()
    if row is None or not isinstance(row["solution_json"], dict):
        return ApiResponse(code=4041, message="方案不存在", data=None)

    detail = _redact_prices_if_needed(row["solution_json"], "ADMIN" if user.admin else "USER")
    return ApiResponse(
        data={
            "id": int(row["id"]),
            "created_at": str(row["created_at"]),
            "category": row["solution_category"],
            "review_status": row["review_status"],
            "solution": detail,
        }
    )


class SolutionFeedbackRequest(BaseModel):
    solution_id: int | None = None
    solution_title: str = Field(default="", max_length=200)
    rating: Literal["up", "down"]
    issue_tags: list[str] = Field(default_factory=list, max_length=6)
    comment: str = Field(default="", max_length=500)
    conversation_id: str | None = Field(default=None, max_length=120)


@router.post("/feedback", response_model=ApiResponse)
def submit_solution_feedback(
    req: SolutionFeedbackRequest,
    user: Principal = Depends(current_user),
) -> ApiResponse:
    """一线工程师对方案/问答提交点赞或问题反馈，直通 /admin 人工标注与归因分析队列。"""
    engine = _get_engine()
    if engine is None:
        return ApiResponse(code=5001, message="数据库连接未配置", data=None)
    clean_tags = [str(t).strip()[:32] for t in req.issue_tags if str(t).strip()]
    tag_str = "、".join(clean_tags) if clean_tags else ("用户认可" if req.rating == "up" else "待归因优化")
    prefix = "[用户好评👍]" if req.rating == "up" else "[用户反馈👎]"
    note = f"{prefix} {tag_str}" + (f"：{req.comment.strip()}" if req.comment.strip() else "")

    with engine.begin() as conn:
        target_id: int | None = None
        if req.solution_id is not None:
            row = conn.execute(
                text("SELECT id FROM audit_logs WHERE id = :id AND (:admin OR lower(user_email) = :email)"),
                {"id": req.solution_id, "admin": user.admin, "email": user.email},
            ).first()
            target_id = int(row[0]) if row else None
        elif req.solution_title.strip():
            row = conn.execute(
                text(
                    "SELECT id FROM audit_logs WHERE tool_name = 'render_and_export_solution' "
                    "AND lower(user_email) = :email AND COALESCE(solution_json->>'title', question, '') ILIKE :kw "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"email": user.email, "kw": f"%{req.solution_title.strip()}%"},
            ).first()
            target_id = int(row[0]) if row else None

        if target_id is not None:
            conn.execute(
                text(
                    "UPDATE audit_logs SET issue_category = :ic, "
                    "review_note = CASE WHEN COALESCE(review_note, '') = '' THEN :note ELSE review_note || E'\\n' || :note END "
                    "WHERE id = :id"
                ),
                {"ic": "" if req.rating == "up" else tag_str, "note": note, "id": target_id},
            )
            return ApiResponse(message="反馈已同步至管理员复核队列", data={"audit_id": target_id, "rating": req.rating})

        inserted = conn.execute(
            text(
                "INSERT INTO audit_logs (question, tool_name, tool_args, result_summary, solution_category, user_email, issue_category, review_note, review_status) "
                "VALUES (:q, 'user_feedback', CAST(:args AS jsonb), :summary, '用户反馈', :email, :ic, :note, 'pending') RETURNING id"
            ),
            {
                "q": req.solution_title or "对话方案反馈",
                "args": json.dumps({"rating": req.rating, "tags": clean_tags, "conversation_id": req.conversation_id}, ensure_ascii=False),
                "summary": note[:200],
                "email": user.email,
                "ic": "" if req.rating == "up" else tag_str,
                "note": note,
            },
        ).first()
        return ApiResponse(message="反馈已同步至管理员复核队列", data={"audit_id": int(inserted[0]) if inserted else 0, "rating": req.rating})
