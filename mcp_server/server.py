"""机器视觉智能问答与选型系统 FastMCP 工具服务 + FastAPI 导出下载服务。

职责边界：仅负责 MCP 工具注册、HTTP 路由与 audit_logs 统一审计装饰器；
公式计算在 formulas.py，硬件查询在 selector.py，渲染导出在 renderer.py。
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from dataclasses import asdict
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastmcp import FastMCP
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, create_engine, text

from formulas import FormulaResult, calculate_formula, catalog
from renderer import SolutionPayload, render_solution
from selector import HardwareQuery, SelectionResult, query_hardware

ALLOWED_LIGHTRAG_MODES = {"local", "global", "hybrid", "naive", "mix"}
_ENGINE: Engine | None = None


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
    for key in ("question", "query"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:2000]
    solution = args.get("solution")
    if isinstance(solution, BaseModel):
        title = getattr(solution, "title", None)
        if isinstance(title, str):
            return title[:2000]
    if isinstance(solution, dict):
        title = solution.get("title")
        if isinstance(title, str):
            return title[:2000]
    return None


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
        "error_message": error_message,
    }
    sql = text(
        "INSERT INTO audit_logs "
        "(question, tool_name, tool_args, missing_fields, result_summary, solution_json, error_message) "
        "VALUES (:question, :tool_name, CAST(:tool_args AS jsonb), CAST(:missing_fields AS jsonb), "
        ":result_summary, CAST(:solution_json AS jsonb), :error_message)"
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
                            solution_json = raw_solution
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
@audited("calc_vision_formula")
def calc_vision_formula(
    formula_id: str = "F01",
    fov_mm: float | None = None,
    min_defect_mm: float | None = None,
    oversampling_factor: float | None = None,
    params: dict[str, float] | None = None,
) -> dict[str, Any]:
    """【仅限工业机器视觉光学/测量计算】确定性公式计算，内置 F01~F16 与 B01~B05 共 21 条（见返回中的 available_formulas）。

    F01 兼容旧参数 fov_mm / min_defect_mm / oversampling_factor；其余公式统一通过 params 字典传参，键名与 available_formulas 中 required_params 一致，例如 F04 焦距 {"working_distance_mm":300,"sensor_size_mm":4.8,"fov_mm":100}。缺参时返回 missing_fields 按提示补全后再调。非工业视觉计算场景（如通用绘图、游戏/3D 建模、闲聊）严禁调用。"""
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


mcp_http_app = mcp.http_app(path="/mcp", transport="streamable-http")
api = FastAPI(title="Vision KB MCP Server", lifespan=mcp_http_app.lifespan)
api.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)
api.add_api_route("/health", _health, methods=["GET"])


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
