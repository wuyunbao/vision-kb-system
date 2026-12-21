"""机器视觉智能问答与选型系统 FastMCP 工具服务 + FastAPI 导出下载服务。

职责边界：仅负责 MCP 工具注册、HTTP 路由与 audit_logs 统一审计装饰器；
公式计算在 formulas.py，硬件查询在 selector.py，渲染导出在 renderer.py。
"""

from __future__ import annotations

import hmac
import json
import os
import sys
import traceback
from contextvars import ContextVar
from dataclasses import asdict
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastmcp import FastMCP
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, create_engine, text

from api_v1 import router as vision_v1_router
from feasibility import RequirementInput, evaluate_feasibility, validate_solution_export_guard
from formulas import FormulaResult, calculate_formula, catalog
from renderer import SolutionPayload, render_solution
from selector import HardwareQuery, SelectionResult, query_hardware

ALLOWED_LIGHTRAG_MODES = {"local", "global", "hybrid", "naive", "mix"}
_ENGINE: Engine | None = None
_CURRENT_USER_EMAIL: ContextVar[str] = ContextVar("current_user_email", default="")


def _get_engine() -> Engine | None:
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return None
    _ENGINE = create_engine(database_url, pool_pre_ping=True)
    return _ENGINE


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


def _write_audit(
    tool_name: str,
    args: dict[str, Any],
    missing_fields: list[str],
    result_summary: str | None,
    solution_json: Any,
    error_message: str | None,
) -> None:
    """写入 audit_logs；审计失败不影响工具主流程。"""
    engine = _get_engine()
    if engine is None:
        print("[audit] DATABASE_URL 未配置，跳过审计日志", file=sys.stderr)
        return
    params = {
        "question": _extract_question(args),
        "tool_name": tool_name,
        "tool_args": json.dumps(args, ensure_ascii=False, default=_json_default),
        "missing_fields": json.dumps(missing_fields, ensure_ascii=False),
        "result_summary": result_summary,
        "solution_json": json.dumps(solution_json, ensure_ascii=False, default=_json_default)
        if solution_json is not None
        else None,
        "solution_category": _infer_solution_category(tool_name, solution_json),
        "user_email": _CURRENT_USER_EMAIL.get(""),
        "error_message": error_message,
    }
    sql = text(
        "INSERT INTO audit_logs "
        "(question, tool_name, tool_args, missing_fields, result_summary, solution_json, solution_category, user_email, error_message) "
        "VALUES (:question, :tool_name, CAST(:tool_args AS jsonb), CAST(:missing_fields AS jsonb), "
        ":result_summary, CAST(:solution_json AS jsonb), :solution_category, :user_email, :error_message)"
    )
    try:
        with engine.begin() as conn:
            conn.execute(sql, params)
    except Exception as exc:  # noqa: BLE001 - 审计降级必须不影响业务返回
        print(f"[audit] 写入 audit_logs 失败: {type(exc).__name__}", file=sys.stderr)


def audited(tool_name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """统一审计装饰器：记录成功/异常调用、缺失字段与方案 JSON。"""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            missing: list[str] = []
            solution_json: Any = None
            summary: str | None = None
            error_message: str | None = None
            try:
                result = fn(*args, **kwargs)
                if isinstance(result, dict):
                    raw_missing = result.get("missing_fields")
                    if isinstance(raw_missing, list):
                        missing = [str(item) for item in raw_missing]
                    summary = str(result.get("message") or result.get("status") or "ok")[:500]
                    solution_json = result.get("solution")
                    if solution_json is None and tool_name == "render_and_export_solution" and result.get("status") == "ok":
                        raw_solution = kwargs.get("solution")
                        if isinstance(raw_solution, BaseModel):
                            solution_json = raw_solution.model_dump()
                        elif isinstance(raw_solution, dict):
                            solution_json = dict(raw_solution)
                    if tool_name == "render_and_export_solution" and result.get("status") == "ok" and isinstance(solution_json, dict):
                        solution_json = {
                            **solution_json,
                            "html_url": result.get("html_url"),
                            "docx_url": result.get("docx_url"),
                            "xlsx_url": result.get("xlsx_url"),
                        }
                    if result.get("status") == "error":
                        error_message = str(result.get("message") or "tool error")[:1000]
                return result
            except Exception as exc:  # noqa: BLE001 - 对外统一返回结构化错误，不裸露堆栈
                error_message = f"{type(exc).__name__}: {exc}"[:1000]
                print(f"[tool:{tool_name}] 执行异常:\n{traceback.format_exc()}", file=sys.stderr)
                return {
                    "status": "error",
                    "message": "工具执行发生内部异常，请检查必填参数或稍后重试",
                    "missing_fields": missing,
                }
            finally:
                _write_audit(tool_name, kwargs, missing, summary, solution_json, error_message)

        return wrapper

    return decorator


mcp = FastMCP("vision-kb-mcp")


@mcp.tool()
@audited("evaluate_requirement_feasibility")
def evaluate_requirement_feasibility(requirement: RequirementInput) -> dict[str, Any]:
    """【选型前必调门禁工具】核验用户需求是否属于工业视觉范围、核心参数是否齐备（缺参返回主动追问清单）、以及选型物理与工程可行性（违背单芯片分辨率上限、衍射极限、测量能力比 R<5、接口带宽、运动拖影或3D成像规律时返回 infeasible 阻断选型并给出定量理由与替代方向）。"""
    req_obj = requirement if isinstance(requirement, RequirementInput) else RequirementInput.model_validate(requirement)
    verdict = evaluate_feasibility(req_obj)
    data = verdict.model_dump()
    data["status"] = "ok" if verdict.allow_selection else verdict.verdict
    data["message"] = verdict.title
    return data


@mcp.tool()
@audited("calc_vision_formula")
def calc_vision_formula(
    formula_id: str = "F01",
    fov_mm: float | None = None,
    min_defect_mm: float | None = None,
    oversampling_factor: float | None = None,
    params: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    """【仅限工业机器视觉光学计算】确定性公式计算（支持 F01~F08：F01 所需单边像素、F02 视场、F03 焦距反算、F04 远心视场、F05 靶面对角线、F06 景深、F07 线扫行频、F08 ToF 测距；F02~F08 请通过 params 传入对应参数）。非工业视觉计算场景严禁调用。"""
    merged_params: dict[str, float | None] = {
        "fov_mm": fov_mm,
        "min_defect_mm": min_defect_mm,
        "oversampling_factor": oversampling_factor,
    }
    if params:
        merged_params.update(params)
    result: FormulaResult = calculate_formula(formula_id, merged_params)
    payload = asdict(result)
    payload["missing_fields"] = list(result.missing_fields)
    payload["available_formulas"] = catalog()
    return payload


@mcp.tool()
@audited("query_hardware_sql")
def query_hardware_sql(
    category: str | None = None,
    brand: str | None = None,
    min_resolution_w: int | None = None,
    interface: str | None = None,
    price_tier: str | None = None,
    keyword: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """【仅限工业机器视觉硬件选型】查询 PostgreSQL 硬件参数表并返回推荐型号、价格档位与尺寸图路径；未命中统一返回“参数库未收录”。非工业视觉硬件选型场景严禁调用。"""
    engine = _get_engine()
    if engine is None:
        return {"status": "error", "message": "数据库连接未配置，无法查询硬件参数库"}
    query = HardwareQuery(
        category=category or None,
        brand=brand or None,
        min_resolution_w=min_resolution_w,
        interface=interface or None,
        price_tier=price_tier or None,
        keyword=keyword or None,
        limit=limit,
    )
    selection: SelectionResult = query_hardware(engine, query)
    payload = selection.to_dict()
    if selection.status == "not_found":
        payload["missing_fields"] = ["category"] if category else []
    return payload


@mcp.tool()
@audited("search_knowledge_graph")
def search_knowledge_graph(question: str, mode: str = "hybrid", top_k: int = 8) -> dict[str, Any]:
    """【仅限工业机器视觉知识检索】通过 HTTP 调用 LightRAG 混合检索接口，返回机器视觉行业经验、打光与故障知识。非机器视觉专业问答严禁调用。"""
    if not question or not question.strip():
        return {"status": "missing_fields", "message": "缺失参数: question", "missing_fields": ["question"]}
    if mode not in ALLOWED_LIGHTRAG_MODES:
        return {"status": "invalid_mode", "message": "检索模式仅支持 local/global/hybrid/naive/mix"}
    base_url = (os.getenv("LIGHTRAG_BASE_URL") or "").rstrip("/")
    if not base_url:
        return {"status": "error", "message": "知识图谱服务地址未配置（LIGHTRAG_BASE_URL）"}
    timeout = float(os.getenv("LIGHTRAG_TIMEOUT_SECONDS") or "60")
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LIGHTRAG_API_KEY")
    if api_key:
        headers["X-API-Key"] = api_key
    body = {"query": question.strip(), "mode": mode, "top_k": max(1, min(top_k, 50))}
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(f"{base_url}/query", json=body, headers=headers)
        response.raise_for_status()
        data = response.json()
    except httpx.TimeoutException:
        return {"status": "error", "message": "知识图谱检索超时，请稍后重试或缩小问题范围"}
    except httpx.HTTPStatusError as exc:
        return {"status": "error", "message": f"知识图谱服务返回异常状态码 {exc.response.status_code}"}
    except (httpx.RequestError, ValueError):
        return {"status": "error", "message": "知识图谱检索服务暂不可用，请检查 LightRAG 容器状态"}
    references = data.get("references") if isinstance(data, dict) else None
    return {
        "status": "ok",
        "message": "知识图谱检索完成",
        "mode": mode,
        "answer": data.get("response", "") if isinstance(data, dict) else "",
        "references": references[:10] if isinstance(references, list) else [],
    }


@mcp.tool()
@audited("render_and_export_solution")
def render_and_export_solution(solution: SolutionPayload) -> dict[str, Any]:
    """【仅限工业机器视觉方案书导出】仅当用户明确要求生成工业机器视觉检测/定位/识别方案书（包含硬件选型、BOM 或光学计算）时调用，且每轮对话最多调用 1 次。严禁在游戏/Three.js 3D 建模、通用 SVG/HTML 绘图、日常编程或闲聊中调用！"""
    if isinstance(solution, SolutionPayload):
        payload = solution
    elif isinstance(solution, dict):
        try:
            payload = SolutionPayload.model_validate(solution)
        except ValidationError as exc:
            fields = [".".join(str(part) for part in err["loc"]) for err in exc.errors()]
            return {
                "status": "invalid_solution",
                "message": "方案 JSON 校验失败: " + "; ".join(fields),
                "missing_fields": fields,
            }
    else:
        return {"status": "invalid_solution", "message": "方案参数必须为结构化 SolutionPayload 对象"}
    if not payload.selected_hardware and not payload.bom and not payload.formula_results:
        return {
            "status": "rejected",
            "message": "本工具仅用于导出包含硬件选型、BOM 或光学计算结果的工业机器视觉方案书；非视觉方案任务请直接回复，切勿调用此工具。",
        }
    multi_or_line = bool(
        (payload.scene_spec and len(payload.scene_spec.stations) > 1)
        or any(k in payload.title for k in ("多工位", "多相机", "拼接", "线阵", "线扫"))
    )
    block_reason = validate_solution_export_guard(
        payload.title, payload.summary, payload.layout.fov_mm,
        payload.layout.min_defect_mm, payload.layout.oversampling_factor, multi_or_line,
    )
    if block_reason:
        return {"status": "rejected", "message": block_reason}
    return render_solution(payload)


async def _health() -> dict[str, Any]:
    engine = _get_engine()
    database_ok = False
    if engine is not None:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            database_ok = True
        except Exception:  # noqa: BLE001 - 健康检查返回可读状态
            database_ok = False
    return {"status": "ok", "service": "vision-kb-mcp", "database_ok": database_ok}


def _is_mcp_authorized(request: Request, expected_key: str) -> bool:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token and hmac.compare_digest(token, expected_key):
            return True
    api_key = request.headers.get("x-api-key", "").strip()
    return bool(api_key) and hmac.compare_digest(api_key, expected_key)


mcp_http_app = mcp.http_app(path="/mcp", transport="streamable-http")
api = FastAPI(title="Vision KB MCP Server", lifespan=mcp_http_app.lifespan)


@api.middleware("http")
async def _mcp_api_key_guard(request: Request, call_next: Callable[..., Any]) -> Any:
    """可选 MCP_API_KEY 鉴权 + 透传 X-User-Email 写入审计留痕。"""
    expected_key = (os.getenv("MCP_API_KEY") or "").strip()
    is_mcp_path = request.url.path == "/mcp" or request.url.path.startswith("/mcp/")
    if expected_key and is_mcp_path and request.method != "OPTIONS":
        if not _is_mcp_authorized(request, expected_key):
            return JSONResponse(status_code=401, content={"detail": "MCP API Key 缺失或无效"})
    user_email = (request.headers.get("x-user-email") or request.headers.get("x-user-id") or "").strip()
    token = _CURRENT_USER_EMAIL.set(user_email)
    try:
        return await call_next(request)
    finally:
        _CURRENT_USER_EMAIL.reset(token)


api.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)
api.add_api_route("/health", _health, methods=["GET"])
api.include_router(vision_v1_router)


@api.get("/exports/{filename}")
def download_export(filename: str) -> FileResponse:
    """静态导出文件访问（HTML 内联渲染供右侧 iframe 预览，DOCX/XLSX 附件下载，带目录穿越防护）。"""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法文件名")
    export_dir = Path(os.getenv("EXPORT_DIR", "exports")).resolve()
    target = (export_dir / filename).resolve()
    if export_dir not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="导出文件不存在")
    if target.suffix.lower() == ".html":
        return FileResponse(str(target), media_type="text/html; charset=utf-8")
    return FileResponse(str(target), filename=filename)


api.mount("/", mcp_http_app)


if __name__ == "__main__":
    host = os.environ["MCP_HOST"]
    port = int(os.environ["MCP_PORT"])
    uvicorn.run(api, host=host, port=port)
