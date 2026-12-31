"""管理员后台原生 REST API 服务（Starlette + Uvicorn + Pydantic）。

供 LibreChat 内部原生 /admin React 控制台调用，复用 LibreChat JWT 实现 ADMIN 统一鉴权。
保留 /_stcore/health 与 / 端点以兼容健康检查与自动化体检。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from typing import Any, AsyncIterator

from pydantic import BaseModel, ValidationError
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from material import UnsafeMaterial, clean
from advice import generate_audit_optimization_advice, generate_diff_attribution_advice
from publication import Conflict, scope
from review import Decision, decide
from feedback_config_service import (
    review_source,
    add_terminology_term,
    extract_uploaded_text,
    get_terminology,
    list_skills,
    list_weights,
    read_skill,
    review_audit_log,
)
from kb_service import extract_document_text, get_lightrag_status
from schemas import (
    AddTermBody,
    CreateUserBody,
    ReviewDecisionBody,
    SolutionAnnotationBody,
    UpdateRoleBody,
)
from services import (
    ISSUE_CATEGORIES,
    ensure_admin_schema,
    get_engine,
    get_overview_metrics,
    list_solution_categories,
    query_audit_logs,
    query_op_logs,
    query_solutions,
    update_solution_annotation,
    verify_librechat_jwt,
    write_admin_op_log,
)
from users import ALLOWED_ROLES, create_user_via_librechat, list_users_structured, update_user_role


def _ok(data: Any = None, message: str = "ok") -> JSONResponse:
    return JSONResponse({"code": 0, "message": message, "data": data})


def _err(message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"code": status_code, "message": message, "data": None}, status_code=status_code)


def _require_admin(request: Request) -> tuple[str | None, JSONResponse | None]:
    auth_header = request.headers.get("authorization") or ""
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    ok, email = verify_librechat_jwt(token)
    if not ok:
        return None, _err("需要管理员（ADMIN）身份登录态，请刷新 LibreChat 后重试", 401)
    return email, None


async def _parse_body(request: Request, model_cls: type[BaseModel]) -> tuple[Any | None, JSONResponse | None]:
    try:
        return model_cls.model_validate(await request.json()), None
    except (ValueError, ValidationError):
        return None, _err("请求参数无效，请检查目标、字段、内容和长度", 422)


async def health_check(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok", status_code=200)


async def root_status(_: Request) -> JSONResponse:
    return _ok({"service": "vision-kb-admin-api", "ui": "native-librechat-/admin"})


async def get_overview(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    engine = get_engine()
    metrics = get_overview_metrics(engine, os.getenv("MONGO_URI", ""))
    metrics["categories"] = list_solution_categories(engine)
    metrics["issue_categories"] = list(ISSUE_CATEGORIES)
    return _ok(metrics)


async def get_solutions(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    engine, q = get_engine(), request.query_params
    items = query_solutions(
        engine,
        category=(q.get("category") or "").strip() or None,
        issue_category=(q.get("issue_category") or "").strip() or None,
        user_email=(q.get("user_email") or "").strip() or None,
        keyword=(q.get("keyword") or "").strip() or None,
        limit=int(q.get("limit") or "150"),
    )
    return _ok({"items": items, "categories": list_solution_categories(engine), "issue_categories": list(ISSUE_CATEGORIES)})


async def patch_solution(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, SolutionAnnotationBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    log_id = int(request.path_params["log_id"])
    if not body.model_fields_set:
        return _err("请选择需要更新的标注字段", 422)
    fields = body.model_dump(exclude_unset=True)
    ok = update_solution_annotation(get_engine(), operator, log_id, fields.get("solution_category"),
                                    fields.get("issue_category"), fields.get("review_note"))
    return _ok({"id": log_id}, "分类与人工标注已保存") if ok else _err("未找到对应方案记录", 404)


async def get_users(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    mongo_uri = os.getenv("MONGO_URI", "")
    if not mongo_uri:
        return _err("未配置 MONGO_URI", 500)
    try:
        return _ok({"items": list_users_structured(mongo_uri), "allowed_roles": list(ALLOWED_ROLES)})
    except Exception as exc:  # noqa: BLE001
        return _err(f"读取用户列表失败：{type(exc).__name__}", 500)


async def post_user(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, CreateUserBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    ok, msg = create_user_via_librechat(
        os.getenv("LIBRECHAT_INTERNAL_URL", ""), os.getenv("MONGO_URI", ""),
        body.email, body.name, body.username, body.password, body.role,
    )
    if not ok:
        return _err(msg, 400)
    write_admin_op_log(get_engine(), operator, "create_user", body.email.strip(), {"role": body.role})
    return _ok({"email": body.email.strip(), "role": body.role}, msg)


async def patch_user_role(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, UpdateRoleBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    ok, msg = update_user_role(os.getenv("MONGO_URI", ""), body.email, body.role)
    if not ok:
        return _err(msg, 400)
    write_admin_op_log(get_engine(), operator, "update_user_role", body.email.strip(), {"role": body.role})
    return _ok({"email": body.email.strip(), "role": body.role}, msg)


async def get_pending_feedback(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    engine = get_engine()
    pending = query_audit_logs(engine, review_status="pending", limit=100, solutions_only=True)
    return _ok({"pending": pending, "recent_solutions": query_solutions(engine, limit=50)})


async def post_feedback_review(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, ReviewDecisionBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    log_id = int(request.path_params["log_id"])
    ok, msg = review_audit_log(get_engine(), operator, log_id, body.decision)
    return _ok({"id": log_id, "decision": body.decision}, msg) if ok else _err(msg, 400)


async def post_feedback_upload(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    form = await request.form()
    upload, action = form.get("file"), str(form.get("action") or "parse").strip()
    ref_raw = str(form.get("ref_id") or "0").strip()
    ref_id = int(ref_raw) if ref_raw.isdecimal() and len(ref_raw) <= 18 else -1
    if upload is None or not hasattr(upload, "read"):
        return _err("请上传复核定稿文件（支持 .docx / .html / .md / .txt）", 400)
    filename = str(getattr(upload, "filename", "") or "reviewed.txt")
    try:
        parsed_text = extract_uploaded_text(filename, await upload.read())
    except UnsafeMaterial:
        return _err("无法安全分离技术正文，请人工整理后重新上传", 422)
    except Exception as exc:  # noqa: BLE001
        return _err(f"文件解析失败：{type(exc).__name__}", 400)

    if action == "parse":
        return _ok({"filename": filename, "chars": len(parsed_text), "preview": clean(parsed_text)})
    engine = get_engine()
    if action == "ingest":
        return _err("请先编辑知识正文并预览审核", 409)
    if action == "diff_advice":
        matched = review_source(engine, ref_id) if ref_id > 0 else None
        if not matched:
            return _err("请指定有效的原方案编号", 404)
        try:
            advice = generate_diff_attribution_advice(clean(matched.content), clean(parsed_text),
                                                       clean(f"{matched.issue} {matched.note}"))
            write_admin_op_log(engine, operator, "generate_diff_advice", "solution", {"ref_id": ref_id})
            return _ok({"advice": advice}, "已完成对照请求，请查看分析状态")
        except Exception as exc:  # noqa: BLE001
            return _err(f"差异归因分析失败：{type(exc).__name__}", 502)
    return _err("不支持的操作类型", 400)


async def get_weights(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok({"items": list_weights(get_engine())})


async def get_terminology_api(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok(get_terminology())


async def post_terminology_api(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, AddTermBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    ok, msg = add_terminology_term(get_engine(), operator, body.standard_term, body.aliases)
    return _ok(get_terminology(), msg) if ok else _err(msg, 400)


async def get_skills_list(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok({"items": list_skills()})


async def get_skill_content(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    rel_path = (request.query_params.get("path") or "").strip()
    ok, result = read_skill(rel_path)
    return _ok({"path": rel_path, "content": result}) if ok else _err(result, 404)


async def require_review(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err or _err("禁止直接发布，请重新预览并审核确认", 409)


async def managed_review(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    try:
        if request.method == "GET":
            settings = scope()
            return _ok(dict(documents=list(settings.documents), pairs=list(settings.pairs),
                            skills=list(settings.skills)))
        body, invalid = await _parse_body(request, Decision)
        if invalid or not body:
            return _err("请检查目标、长度和正文，人工移除报价、敏感标识及文件路径后重新预览", 422)
        result = decide(get_engine(), body, operator, request.headers.get("authorization", ""))
        messages = {"preview": "请核对完整变更", "approve": "已更新，请从实际业务入口复查",
                    "reject": "已驳回，当前内容未改变", "cancel": "已取消"}
        return _ok(result, messages[body.action])
    except Conflict:
        return _err("内容未变、目标未配置或版本已变化，请刷新后重新预览", 409)
    except Exception:
        return _err("操作未能确认，请检查授权、日志及目标当前版本后再试", 503)


async def get_audit_logs_api(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    q = request.query_params
    items = query_audit_logs(
        get_engine(),
        tool_name=(q.get("tool_name") or "").strip() or None,
        review_status=(q.get("review_status") or "").strip() or None,
        keyword=(q.get("keyword") or "").strip() or None,
        limit=int(q.get("limit") or "150"),
    )
    return _ok({"items": items})


async def post_audit_advice(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    try:
        advice = generate_audit_optimization_advice(get_engine())
        write_admin_op_log(get_engine(), operator, "generate_audit_advice", "audit_logs")
        return _ok({"advice": advice}, "已核对人工标注，请查看统计及分析状态")
    except Exception as exc:  # noqa: BLE001
        return _err(f"AI 分析失败：{type(exc).__name__}", 502)


async def get_op_logs_api(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok({"items": query_op_logs(get_engine(), limit=150)})


async def get_kb_status_api(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok(get_lightrag_status(get_engine()))


async def post_kb_parse_api(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return _err("请选择需要解析预览的文档", 400)
    filename = str(getattr(upload, "filename", "") or "doc.txt")
    try:
        parsed = extract_document_text(filename, await upload.read())
    except UnsafeMaterial:
        return _err("无法安全分离技术正文，请人工整理后重新上传", 422)
    except Exception as exc:  # noqa: BLE001
        return _err(f"文档解析失败：{type(exc).__name__}", 400)
    return _ok({"filename": filename, "chars": len(parsed), "preview": clean(parsed)})


routes = [
    Route("/api/admin/review", managed_review, methods=["GET", "POST"]),
    Route("/_stcore/health", health_check, methods=["GET"]),
    Route("/health", health_check, methods=["GET"]),
    Route("/", root_status, methods=["GET"]),
    Route("/api/admin/overview", get_overview, methods=["GET"]),
    Route("/api/admin/kb/status", get_kb_status_api, methods=["GET"]),
    Route("/api/admin/kb/parse", post_kb_parse_api, methods=["POST"]),
    Route("/api/admin/kb/upload", require_review, methods=["POST"]),
    Route("/api/admin/solutions", get_solutions, methods=["GET"]),
    Route("/api/admin/solutions/{log_id:int}", patch_solution, methods=["PATCH"]),
    Route("/api/admin/users", get_users, methods=["GET"]),
    Route("/api/admin/users", post_user, methods=["POST"]),
    Route("/api/admin/users/role", patch_user_role, methods=["PATCH"]),
    Route("/api/admin/feedback/pending", get_pending_feedback, methods=["GET"]),
    Route("/api/admin/feedback/upload", post_feedback_upload, methods=["POST"]),
    Route("/api/admin/feedback/{log_id:int}/review", post_feedback_review, methods=["POST"]),
    Route("/api/admin/config/weights", get_weights, methods=["GET"]),
    Route("/api/admin/config/weights", require_review, methods=["PUT"]),
    Route("/api/admin/config/terminology", get_terminology_api, methods=["GET"]),
    Route("/api/admin/config/terminology", post_terminology_api, methods=["POST"]),
    Route("/api/admin/config/skills", get_skills_list, methods=["GET"]),
    Route("/api/admin/config/skills/content", get_skill_content, methods=["GET"]),
    Route("/api/admin/config/skills/content", require_review, methods=["PUT"]),
    Route("/api/admin/config/skills/publish-all", require_review, methods=["POST"]),
    Route("/api/admin/audit-logs", get_audit_logs_api, methods=["GET"]),
    Route("/api/admin/audit-logs/advice", post_audit_advice, methods=["POST"]),
    Route("/api/admin/operation-logs", get_op_logs_api, methods=["GET"]),
]


@asynccontextmanager
async def _lifespan(_: Starlette) -> AsyncIterator[None]:
    try:
        ensure_admin_schema(get_engine())
    except Exception:  # noqa: BLE001
        pass
    yield


app = Starlette(routes=routes, lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
