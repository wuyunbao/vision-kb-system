"""机器视觉智能问答与选型系统 FastMCP 工具服务 + FastAPI 导出下载服务。"""

from __future__ import annotations

import inspect
import json
import os
import sys
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Literal

import native_review
import image_tool
import retrieval_client
from fastmcp.tools import ToolResult
from image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastmcp import FastMCP
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, create_engine, text

from audit_fields import _json_default, _extract_question, _infer_solution_category
from access import is_mcp_authorized, Principal, can_download, current_user, resolve_mcp_role, trusted_email
from chat_flow import Tools, receipt
from generation_trace import TRACE, request_trace, snapshot, write_event
from image_api import image_router
from image_index import match_images
from api_v1 import router as vision_v1_router
from feasibility import RequirementInput
from selection_delivery import export_selected, prepare
from selection_plan import Plan
from selection_guard import check_requirement, selection_gate
from compat_guard import apply_compatibility_notes, block_message, evaluate_payload_compatibility, run_compatibility_tool
from compatibility import CompatibilitySourceError
from category_classifier import infer_audit_category
from extra_tools import register_extra_tools_and_routes
from formulas import FormulaResult, calculate_formula, catalog
from renderer import SolutionPayload, render_solution
from selector import HardwareQuery, SelectionResult, query_hardware

ALLOWED_LIGHTRAG_MODES = retrieval_client.MODES
RETRIEVAL_POLICY: retrieval_client.IdentityPolicy | None = None
_ENGINE: Engine | None = None
_CURRENT_USER_EMAIL: ContextVar[str] = ContextVar("current_user_email", default="")
_CURRENT_USER_ROLE: ContextVar[str] = ContextVar("current_user_role", default="USER")


def _get_engine() -> Engine | None:
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return None
    _ENGINE = create_engine(database_url, pool_pre_ping=True, hide_parameters=True)
    return _ENGINE


def _write_audit(tool_name: str, args: dict[str, Any], missing_fields: list[str],
                 result_summary: str | None, solution_json: Any, error_message: str | None,
                 result: dict[str, Any] | None = None) -> bool:
    """事务提交后才可确认导出文件归属。"""
    engine = _get_engine()
    if engine is None:
        print("[audit] DATABASE_URL 未配置，跳过审计日志", file=sys.stderr)
        return False
    params = {
        "question": _extract_question(args),
        "tool_name": tool_name,
        "tool_args": snapshot({**args, "_trace": TRACE.get()} if TRACE.get() else args),
        "missing_fields": json.dumps(missing_fields, ensure_ascii=False),
        "result_summary": result_summary,
        "solution_json": json.dumps(solution_json, ensure_ascii=False, default=_json_default)
        if solution_json is not None
        else None,
        "solution_category": infer_audit_category(tool_name, args, solution_json),
        "user_email": _CURRENT_USER_EMAIL.get(""),
        "error_message": error_message,
    }
    try:
        ok, key = write_event(engine, params, result or {}, receipt.get() is not None)
        if key is not None:
            receipt.set(key)
        return ok
    except Exception as exc:  # noqa: BLE001 - 审计降级必须不影响业务返回
        print(f"[audit] 写入 audit_logs 失败: {type(exc).__name__}", file=sys.stderr)
        return False


def _audited_search(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    token = retrieval_client.TRACE.set(None)
    try:
        if not args and "question" not in kwargs:
            kwargs["question"] = ""
        try:
            result = fn(*args, **kwargs)
        except Exception:
            result = retrieval_client.failure("internal")
        mode = args[1] if len(args) > 1 else kwargs.get("mode", "hybrid")
        limit = args[2] if len(args) > 2 else kwargs.get("top_k", 8)
        try:
            fields = retrieval_client.audit_fields(mode, limit, result)
            _write_audit("search_knowledge_graph", fields, result.get("missing_fields", []),
                         result.get("retrieval_status", result["status"]), None, result.get("error_code"))
        except Exception:
            print("[audit] 检索审计不可用", file=sys.stderr)
        return result
    finally:
        retrieval_client.TRACE.reset(token)


def audited(tool_name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """统一审计装饰器：记录成功/异常调用、缺失字段与方案 JSON。"""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(fn)

        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if tool_name == "search_knowledge_graph":
                return _audited_search(fn, *args, **kwargs)
            inputs: dict[str, Any] = {}
            missing: list[str] = []
            solution_json: Any = None
            summary: str | None = None
            error_message: str | None = None
            try:
                inputs = deepcopy(dict(signature.bind_partial(*args, **kwargs).arguments))
                issue = native_review.guard(tool_name, kwargs, _CURRENT_USER_EMAIL.get(""), _get_engine)
                result = dict(status="clarify", message=issue, missing_fields=[issue]) if issue else fn(*args, **kwargs)
                if isinstance(result, dict):
                    raw_missing = result.get("missing_fields")
                    if isinstance(raw_missing, list):
                        missing = [str(item) for item in raw_missing]
                    summary = str(result.get("selection_ref") or result.get("message") or result.get("status") or "ok")[:500]
                    solution_json = result.get("solution")
                    if solution_json is None and tool_name == "render_and_export_solution" and result.get("status") in ("ok", "partial"):
                        raw_solution = kwargs.get("solution", args[0] if args else None)
                        if isinstance(raw_solution, BaseModel):
                            solution_json = raw_solution.model_dump()
                        elif isinstance(raw_solution, dict):
                            solution_json = SolutionPayload.model_validate(raw_solution).model_dump()
                    if tool_name == "render_and_export_solution" and result.get("status") in ("ok", "partial") and isinstance(solution_json, dict):
                        solution_json = {**solution_json,
                            **{k: result.get(k) for k in ("html_url", "docx_url", "xlsx_url", "pptx_url")},
                            "pptx_warnings": result.get("pptx_warnings", []),
                            "compatibility": result.get("compatibility"),
                            "export_status": result["status"],
                            "export_message": result.get("message"),
                        }
                    if result.get("status") in ("error", "partial"):
                        error_message = str(result.get("message") or "tool error")[:1000]
            except Exception as exc:
                error_message = type(exc).__name__
                result = {"status": "error", "message": "工具执行发生内部异常，请检查必填参数或稍后重试",
                          "missing_fields": missing}
            try:
                saved = _write_audit(tool_name, native_review.audited_args(inputs), missing, summary, solution_json, error_message, result)
            except Exception:
                print("[audit] 审计不可用", file=sys.stderr)
                saved = False
            if tool_name == "render_and_export_solution" and result.get("status") in ("ok", "partial"):
                if not saved or not solution_json or not any(result.get(k + "_url") for k in ("html","docx","xlsx","pptx")) or not _CURRENT_USER_EMAIL.get():
                    return {"status": "error", "message": "方案交付未完成，暂时无法授权预览或下载，请稍后重试。"}
            return result

        return wrapper

    return decorator


@audited("evaluate_requirement_feasibility")
def evaluate_requirement_feasibility(requirement: RequirementInput | None = None, plan: Plan | None = None) -> dict[str, Any]:
    """【选型前门禁】仅用已确认条件。clarify 或 missing_params 表示门禁未通过，逐项追问全部必填条件（含期望输出），不得改写同一事实重试；通过后直接进入下一步。节拍不能推定拍数，本工具不核价。整套限额或比选使用 plan.budget，不询问厂商单价。按任务选型时仅填 plan，同一视角共用采集条件，分视角独立校核。旧单任务填 requirement。核验用户需求是否属于工业视觉范围、核心参数是否齐备（缺参返回主动追问清单）、以及选型物理与工程可行性（违背单芯片分辨率上限、衍射极限、测量能力比 R<5、接口带宽、运动拖影或3D成像规律时返回 infeasible 阻断选型并给出定量理由与替代方向）。"""
    if (plan is None) == (requirement is None):
        return {"status": "clarify", "message": "请只提交 plan 或 requirement 之一"}
    if plan is not None:
        return prepare(plan, None, evaluate=True)[0]
    req_obj = RequirementInput.model_validate(requirement)
    verdict = selection_gate(req_obj)
    data = dict(verdict.model_dump(), status="ok" if verdict.allow_selection else verdict.verdict)
    if "shots_per_part" in verdict.missing_fields:
        data["pending_capture"] = "单件拍摄次数未确认，不可据节拍推算帧率或正式选型。"
    return dict(data, message=verdict.title, pricing_status="尚未核价")


@audited("calc_vision_formula")
def calc_vision_formula(
    formula_id: str = "F01",
    fov_mm: float | None = None,
    min_defect_mm: float | None = None,
    oversampling_factor: float | None = None,
    params: dict[str, float] | None = None,
) -> dict[str, Any]:
    """【仅限工业机器视觉光学/测量计算】确定性公式计算，内置 F01~F16 与 B01~B05 共 21 条（见返回中的 available_formulas）。

    同名时顶层非空参数优先。F01 兼容旧参数 fov_mm / min_defect_mm / oversampling_factor；其余公式统一通过 params 字典传参，键名与 available_formulas 中 required_params 一致，例如 F04 焦距 {"working_distance_mm":300,"sensor_size_mm":4.8,"fov_mm":100}。缺参时返回 missing_fields 按提示补全后再调。非工业视觉计算场景（如通用绘图、游戏/3D 建模、闲聊）严禁调用。"""
    merged: dict[str, float] = {}
    if isinstance(params, dict):
        merged.update({str(k): v for k, v in params.items() if v is not None})
    legacy = {"fov_mm": fov_mm, "min_defect_mm": min_defect_mm, "oversampling_factor": oversampling_factor}
    merged.update({k: v for k, v in legacy.items() if v is not None})
    result: FormulaResult = calculate_formula(formula_id, merged)
    payload = asdict(result)
    payload["missing_fields"] = list(result.missing_fields)
    payload["available_formulas"] = catalog()
    return payload


@audited("check_compatibility")
def check_compatibility(items: list[dict[str, Any]], requirement: RequirementInput | None = None, source: str | None = None) -> dict[str, Any]:
    """【选型后必调兼容校验】对相机/镜头/光源/控制器组合做接口、像面、分辨率、带宽、功率、工作距离与照明互斥校验，返回 verdict(pass/warning/block)、conflicts、missing_attrs；字段缺失不猜值，仅 block 时禁止选型导出。"""
    return run_compatibility_tool(items, requirement, engine=_get_engine(), source=source)


@audited("query_hardware_sql")
def query_hardware_sql(
    category: str | None = None, brand: str | None = None,
    min_resolution_w: int | None = None,
    interface: str | None = None,
    price_tier: str | None = None, keyword: str | None = None,
    limit: int = 5,
    requirement: RequirementInput | None = None,
    plan: Plan | None = None,
) -> dict[str, Any]:
    """【工业机器视觉硬件选型】规格 fps 是额定值，不代表现场实测。预算比选保持 plan.budget，核价仅返回定性结论。组合方案只传门禁确认的 plan，返回真实选型及 selection_ref，缺项不导出。已知型号查参数用 search_knowledge_graph。查询 PostgreSQL 硬件参数表并返回推荐型号、价格档位与尺寸图路径；未命中统一返回“参数库未收录”。非工业视觉硬件选型场景严禁调用。"""
    if plan is not None:
        if limit != 5:
            return {"status": "clarify", "message": "plan 不能混用查表条数 limit，整套预算请填 plan.budget.limit 并注明单位。"}
        if any(x is not None for x in (category, brand, min_resolution_w, interface, price_tier, keyword, requirement)):
            return {"status":"clarify", "message":"组合限制请写入 plan，不能混用单项参数"}
        return prepare(plan, _get_engine(), email=_CURRENT_USER_EMAIL.get())[0]
    checked = check_requirement(requirement, formal=True)
    if checked["status"] != "ok":
        return checked
    engine = _get_engine()
    if engine is None:
        return {"status": "error", "message": "数据库连接未配置，无法查询硬件参数库"}
    metrics = checked["computed_metrics"]
    cat_norm = (category or "").strip().lower()
    kw_norm = (keyword or "").strip().lower()
    is_3d = "3d" in cat_norm or cat_norm in ("threelinescancamera", "threestructuredcamera", "线激光", "3d轮廓仪", "激光轮廓仪", "结构光相机")
    is_linescan = requirement.scene_mode == "linescan" or any(k in cat_norm or k in kw_norm for k in ("linescan", "线扫", "线阵"))
    camera = (not category or "相机" in category or cat_norm.endswith("camera")) and not is_3d
    if camera and requirement.locked_interface and interface and interface.lower() != requirement.locked_interface.lower():
        return {"status": "rejected", "message": "接口与锁定需求不符"}
    query = HardwareQuery(
        category=category or None,
        brand=brand,
        min_resolution_w=max(min_resolution_w or 0, metrics["required_pixels_x"]) if camera else min_resolution_w,
        min_resolution_h=metrics.get("required_pixels_y") if (camera and not is_linescan) else None,
        locked_w=requirement.locked_resolution_w if camera else None,
        locked_h=requirement.locked_resolution_h if camera else None,
        interface=interface or (requirement.locked_interface if camera else None) or None,
        price_tier=price_tier or None,
        keyword=keyword or None,
        limit=limit,
    )
    selection: SelectionResult = query_hardware(engine, query)
    payload = selection.to_dict()
    payload["feasibility"] = checked
    return payload


@audited("search_image_assets")
def search_image_assets(query: str, limit: int = 6) -> dict[str, Any]:
    """按工业视觉型号、资料关键词、规格/切片/案例 ID 或原图 SHA-256 查已审核产品图、尺寸图、示意图及来源。仅用于查证，不能替代选型校验。"""
    return match_images(_get_engine(), query, limit)


@audited("search_knowledge_graph")
def search_knowledge_graph(question: str, mode: str = "hybrid", top_k: int = 8) -> dict[str, Any]:
    """【仅限工业机器视觉知识检索】已知型号查参数、接口、规格，以及手册原文、案例和故障问答均用此工具。
    已知型号查参数不属于硬件选型，不调用 query_hardware_sql。question 原样传用户问题，不添加示例、猜测值或搜索词。
    独立的手册问题不附加上文型号。文字查询仅保留型号和参数问题。
    clarify 时列出可区分的选项并等待用户选择，不猜测。用户自然补答后按候选特征唯一匹配，
    在原问题末尾附加【规格ID=所选候选ID】重新调用，不能直接用澄清内容作答。
    跨调用按 document_id 和 revision 识别同一文档同一版本，evidence_id 仅区分出处。保留每处原文、位置和缺项提示，不猜版本。
    """
    policy = _ACTIVE.get(RETRIEVAL_POLICY)
    result = retrieval_client.search(question, mode, top_k, policy=policy)
    if policy is None and result.get("status") == "ok" and "retrieval_status" not in result:
        if result.get("references") or os.getenv("DATABASE_URL"):
            try:
                images = match_images(_get_engine(), question, top_k, result.get("references") or [])
                result.update(images=images["images"], image_status=images["status"])
            except Exception:
                # 旧版图文索引独立降级，保留已经验证的文本答复。
                result.update(images=[], image_status="error")
    return result


def search_vision_images(request: ImageQuery | ImagePlan) -> ToolResult:
    """机器视觉查图。用户要尺寸图、手册插图、安装图、接线图或行业案例配图时使用。
    request 填 question 或 model，可选品牌、类别、已知规格和 top_k；多项用 queries（最多4项）。
    纯知识和排障请用 search_knowledge_graph。遇 clarify 按缺失字段追问，不猜型号或参数。
    已知型号查尺寸图优先传单个 request，保留上文明确型号。不为纯文字手册问题查图。
    命中时界面可凭引用展示图片；共享或示意不妨碍展示，须提示适用限制，不据此推断参数。
    不输出内部标识、路径或清单。未命中不替换型号。仅返回图片元数据，不能读取、绘制或反查上传图片。
    """
    result = image_tool.execute(request, _ACTIVE.get(RETRIEVAL_POLICY), _write_audit)
    return ToolResult(content=image_tool.summary(result), structured_content=result.model_dump(mode="json"))


@audited("render_and_export_solution")
def render_and_export_solution(solution: SolutionPayload | None = None, requirement: RequirementInput | None = None,
                               selection_ref: str | None = None,
                               formats: list[Literal["html","docx","xlsx","pptx"]] | None = None) -> dict[str, Any]:
    """【仅限工业机器视觉方案书导出】组合方案传 query_hardware_sql 返回的 selection_ref 和所需 formats，不填 solution 和 requirement。仅当用户明确要求生成工业机器视觉检测/定位/识别方案书（包含硬件选型、BOM 或光学计算）时调用，且每轮对话最多调用 1 次。严禁在游戏/Three.js 3D 建模、通用 SVG/HTML 绘图、日常编程或闲聊中调用！"""
    if selection_ref is not None:
        if solution is not None or requirement is not None:
            return {"status":"rejected", "message":"组合方案由服务端复核生成，不接受手填清单"}
        try:
            return export_selected(_get_engine(), _CURRENT_USER_EMAIL.get(), selection_ref, formats)
        except ValueError:
            return {"status": "invalid_formats", "message": "请确认所选导出格式和方案内容"}
    try:
        payload = SolutionPayload.model_validate(solution)
    except ValidationError as exc:
        fields = [".".join(str(part) for part in err["loc"]) for err in exc.errors()]
        return {"status": "invalid_solution", "message": "方案 JSON 校验失败", "missing_fields": fields}
    if not payload.selected_hardware and not payload.bom and not payload.formula_results:
        return {"status": "rejected", "message": "仅允许导出包含硬件选型、BOM 或光学计算结果的视觉方案"}
    checked = check_requirement(requirement, payload, formal=bool(payload.selected_hardware or payload.bom))
    if checked["status"] != "ok":
        return checked
    try:
        compat = evaluate_payload_compatibility(payload, requirement, engine=_get_engine())
    except CompatibilitySourceError as exc:
        return {"status": "error", "message": f"兼容校验规则源不可用：{exc}"}
    if not compat.allow_selection:
        return {"status": "rejected", "message": block_message(compat), "compatibility": compat.to_dict()}
    apply_compatibility_notes(payload, compat)
    if not _CURRENT_USER_EMAIL.get():
        return {"status": "rejected", "message": "请通过已验证的登录身份导出"}
    if _get_engine() is None:
        return {"status": "error", "message": "未配置审计数据库，无法授权下载"}
    try:
        return {**render_solution(payload, formats=formats), "compatibility": compat.to_dict()}
    except ValueError as exc:
        return {"status": "invalid_formats", "message": str(exc)}


async def _health() -> dict[str, Any]:
    try:
        with _get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        database_ok = True
    except Exception:  # noqa: BLE001 - 健康检查返回可读状态
        database_ok = False
    return {"status": "ok", "service": "vision-kb-mcp", "database_ok": database_ok}


_ACTIVE: ContextVar[retrieval_client.IdentityPolicy | None] = ContextVar("retrieval_policy")


async def _mcp_api_key_guard(request: Request, call_next: Callable[..., Any]) -> Any:
    """可选 MCP_API_KEY 鉴权 + 透传 X-User-Email 写入审计留痕。"""
    expected_key = (os.getenv("MCP_API_KEY") or "").strip()
    is_mcp_path = request.url.path == "/mcp" or request.url.path.startswith("/mcp/")
    if expected_key and is_mcp_path and request.method != "OPTIONS":
        if not is_mcp_authorized(request, expected_key):
            return JSONResponse(status_code=401, content={"detail": "MCP API Key 缺失或无效"})
    user_email = trusted_email(request) if is_mcp_path else ""
    user_role = resolve_mcp_role(request, user_email) if is_mcp_path else "USER"
    token_role = _CURRENT_USER_ROLE.set(user_role)
    token = _CURRENT_USER_EMAIL.set(user_email)
    trace = TRACE.set(request_trace(request) if user_email else None)
    branch = native_review.REQUEST.set(request if is_mcp_path else None)
    active = _ACTIVE.set(request.app.state.retrieval_policy)
    try:
        return await call_next(request)
    finally:
        _CURRENT_USER_ROLE.reset(token_role)
        native_review.REQUEST.reset(branch)
        _ACTIVE.reset(active)
        TRACE.reset(trace)
        _CURRENT_USER_EMAIL.reset(token)


def download_export(filename: str, user: Principal = Depends(current_user)) -> FileResponse:
    """静态导出文件访问（HTML 内联渲染供右侧 iframe 预览，DOCX/XLSX 附件下载，带目录穿越防护）。"""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法文件名")
    export_dir = Path(os.getenv("EXPORT_DIR", "exports")).resolve()
    target = (export_dir / filename).resolve()
    if target.name != filename or not can_download(_get_engine(), user, filename) or not target.is_file() or target.parent != export_dir:
        raise HTTPException(status_code=404, detail="导出文件不存在")
    if target.suffix.lower() == ".html":
        return FileResponse(str(target), media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"})
    return FileResponse(str(target), filename=filename)


def _application(mcp: FastMCP, policy: retrieval_client.IdentityPolicy | None) -> FastAPI:
    # 注册表与授权策略同属一个应用，发布工厂不得改变默认入口的能力。
    for tool in (evaluate_requirement_feasibility, calc_vision_formula, check_compatibility, query_hardware_sql,
                 search_knowledge_graph, search_image_assets, render_and_export_solution):
        if policy is not None and tool is search_knowledge_graph:
            description = f"{tool.__doc__}\n同时要图时另调 search_vision_images。"
            mcp.tool(description=description)(tool)
        else:
            mcp.tool()(tool)
    if policy is not None:
        mcp.tool(output_schema=ImageResult.model_json_schema())(search_vision_images)
    api_routes = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    register_extra_tools_and_routes(mcp, api_routes, audited, _get_engine, _CURRENT_USER_ROLE)
    transport = mcp.http_app(path="/mcp", transport="streamable-http", stateless_http=True)
    api = FastAPI(title="Vision KB MCP Server", lifespan=transport.lifespan)
    api.state.retrieval_policy = policy
    api.state.selection = Tools(_CURRENT_USER_EMAIL, evaluate_requirement_feasibility,
                                query_hardware_sql, render_and_export_solution)
    api.middleware("http")(_mcp_api_key_guard)
    api.add_middleware(CORSMiddleware, allow_origins=["*"],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"], expose_headers=["Mcp-Session-Id"])
    api.add_api_route("/health", _health, methods=["GET"])
    api.include_router(vision_v1_router)
    api.include_router(image_router(_get_engine))
    api.include_router(api_routes.router)
    api.add_api_route("/exports/{filename}", download_export, methods=["GET"])
    api.mount("/", transport)
    return api


mcp = FastMCP("vision-kb-mcp")
api = _application(mcp, None)


def published_app() -> FastAPI:
    """仅由独立 Uvicorn 工厂启动，使用原工具、审计和生命周期。"""
    from brand_catalog import ALLOWED_BRANDS as team_brands
    from brand_config import ALLOWED_BRANDS as published_brands
    from retrieval_identity import published_policy

    if set(team_brands) != set(published_brands):
        raise RuntimeError("发布与选型标准品牌不一致")
    keys = ("MCP_API_KEY", "VISION_MCP_IDENTITY_KEY", "VISION_MCP_TOKEN", "VISION_RAG_TOKEN", "LIGHTRAG_API_KEY")
    values = [os.getenv(name, "").strip() for name in keys]
    if not all(values) or len(set(values)) != len(keys):
        raise RuntimeError("发布模式需要独立的 MCP、身份、委托及 RAG 服务凭据")
    return _application(FastMCP("vision-kb-mcp"), published_policy())


if __name__ == "__main__":
    host = os.environ["MCP_HOST"]
    port = int(os.environ["MCP_PORT"])
    uvicorn.run(api, host=host, port=port)
