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

from feedback_config_service import (
    add_terminology_term,
    extract_uploaded_text,
    generate_audit_optimization_advice,
    generate_diff_attribution_advice,
    get_terminology,
    list_skills,
    list_weights,
    publish_all_skills_to_all_users,
    push_text_to_lightrag,
    read_skill,
    review_audit_log,
    save_skill,
    save_weights,
)
from kb_service import extract_document_text, get_lightrag_status, ingest_kb_document
from schemas import (
    AddTermBody,
    CreateUserBody,
    ReviewDecisionBody,
    SaveSkillBody,
    SolutionAnnotationBody,
    UpdateRoleBody,
    WeightsUpdateBody,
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
    if (os.getenv("ADMIN_AUTH_REQUIRED", "true") or "").lower() == "false":
        return "admin(bypass)", None
    auth_header = request.headers.get("authorization") or ""
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    ok, email = verify_librechat_jwt(token)
    if not ok:
        return None, _err("需要管理员（ADMIN）身份登录态，请刷新 LibreChat 后重试", 401)
    return email, None


async def _parse_body(request: Request, model_cls: type[BaseModel]) -> tuple[Any | None, JSONResponse | None]:
    try:
        return model_cls.model_validate(await request.json()), None
    except (ValueError, ValidationError) as exc:
        return None, _err(f"请求参数校验失败：{str(exc)[:240]}", 422)


async def health_check(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok", status_code=200)


async def root_status(_: Request) -> JSONResponse:
    return _ok({"service": "vision-kb-admin-api", "ui": "native-librechat-/admin"})


async def get_overview(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    engine = get_engine()
    ensure_admin_schema(engine)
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
    ok = update_solution_annotation(get_engine(), operator, log_id, body.solution_category, body.issue_category, body.review_note)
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
    return _ok({"pending": query_audit_logs(engine, review_status="pending", limit=100), "recent_solutions": query_solutions(engine, limit=50)})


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
    category = str(form.get("category") or "表面缺陷检测").strip()
    ref_raw = str(form.get("ref_id") or "0").strip()
    ref_id = int(ref_raw) if ref_raw.isdigit() else 0
    if upload is None or not hasattr(upload, "read"):
        return _err("请上传复核定稿文件（支持 .docx / .html / .md / .txt）", 400)
    filename = str(getattr(upload, "filename", "") or "reviewed.txt")
    try:
        parsed_text = extract_uploaded_text(filename, await upload.read())
    except Exception as exc:  # noqa: BLE001
        return _err(f"文件解析失败：{type(exc).__name__}", 400)

    if action == "parse":
        return _ok({"filename": filename, "chars": len(parsed_text), "preview": parsed_text[:3000]})
    engine = get_engine()
    if action == "ingest":
        wrapped = f"【甲方人工复核定稿方案】分类：{category}\n来源文件：{filename}\n\n{parsed_text}"
        ok, msg = push_text_to_lightrag(wrapped, f"reviewed-{filename}")
        if not ok:
            return _err(msg, 502)
        write_admin_op_log(engine, operator, "upload_reviewed_solution", filename, {"ref_id": ref_id, "category": category})
        return _ok({"filename": filename}, msg)
    if action == "diff_advice":
        orig_text, note = "无原方案记录", ""
        if ref_id > 0:
            matched = next((r for r in query_audit_logs(engine, limit=200) if r["id"] == ref_id), None)
            if matched:
                orig_text = matched["solution_preview"] or matched["result_summary"] or "无原方案记录"
                note = f"{matched['issue_category']} {matched['review_note']}".strip()
        try:
            advice = generate_diff_attribution_advice(orig_text, parsed_text, note)
            write_admin_op_log(engine, operator, "generate_diff_advice", filename, {"ref_id": ref_id})
            return _ok({"advice": advice}, "差异归因建议已生成")
        except Exception as exc:  # noqa: BLE001
            return _err(f"差异归因分析失败：{type(exc).__name__}", 502)
    return _err("不支持的操作类型", 400)


async def get_weights(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    return err if err else _ok({"items": list_weights(get_engine())})


async def put_weights(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, WeightsUpdateBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    save_weights(get_engine(), operator, body.weights)
    return _ok({"items": list_weights(get_engine())}, "选型权重已更新并记入操作日志")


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


async def put_skill_content(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    body, parse_err = await _parse_body(request, SaveSkillBody)
    if parse_err or body is None:
        return parse_err or _err("参数无效", 422)
    ok, msg = save_skill(get_engine(), operator, body.path, body.content)
    return _ok({"path": body.path}, msg) if ok else _err(msg, 400)


async def post_publish_all_skills(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    ok, data, msg = publish_all_skills_to_all_users(get_engine(), operator, os.getenv("MONGO_URI", ""))
    return _ok(data, msg) if ok else _err(msg, 500)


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
        return _ok({"advice": advice}, "AI 归因优化建议已生成")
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
    except Exception as exc:  # noqa: BLE001
        return _err(f"文档解析失败：{type(exc).__name__}", 400)
    return _ok({"filename": filename, "chars": len(parsed), "preview": parsed[:4000]})


async def post_kb_upload_api(request: Request) -> JSONResponse:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    form = await request.form()
    doc_type = str(form.get("doc_type") or "厂商手册/规格书").strip()
    category = str(form.get("category") or "未分类").strip()
    uploads = [item for item in form.getlist("files") if hasattr(item, "read")]
    if not uploads:
        single = form.get("file")
        if single is not None and hasattr(single, "read"):
            uploads = [single]
    if not uploads:
        return _err("请至少上传 1 份文档（支持 .pdf / .docx / .pptx / .html / .md / .txt）", 400)
    engine = get_engine()
    results = []
    for item in uploads:
        fname = str(getattr(item, "filename", "") or "doc.txt")
        results.append(ingest_kb_document(engine, operator, fname, await item.read(), doc_type, category))
    ok_count = sum(1 for r in results if r["ok"])
    msg = f"批量入库完成：成功 {ok_count}/{len(results)} 份"
    return _ok({"results": results, "succeeded": ok_count, "total": len(results)}, msg)


routes = [
    Route("/_stcore/health", health_check, methods=["GET"]),
    Route("/health", health_check, methods=["GET"]),
    Route("/", root_status, methods=["GET"]),
    Route("/api/admin/overview", get_overview, methods=["GET"]),
    Route("/api/admin/kb/status", get_kb_status_api, methods=["GET"]),
    Route("/api/admin/kb/parse", post_kb_parse_api, methods=["POST"]),
    Route("/api/admin/kb/upload", post_kb_upload_api, methods=["POST"]),
    Route("/api/admin/solutions", get_solutions, methods=["GET"]),
    Route("/api/admin/solutions/{log_id:int}", patch_solution, methods=["PATCH"]),
    Route("/api/admin/users", get_users, methods=["GET"]),
    Route("/api/admin/users", post_user, methods=["POST"]),
    Route("/api/admin/users/role", patch_user_role, methods=["PATCH"]),
    Route("/api/admin/feedback/pending", get_pending_feedback, methods=["GET"]),
    Route("/api/admin/feedback/upload", post_feedback_upload, methods=["POST"]),
    Route("/api/admin/feedback/{log_id:int}/review", post_feedback_review, methods=["POST"]),
    Route("/api/admin/config/weights", get_weights, methods=["GET"]),
    Route("/api/admin/config/weights", put_weights, methods=["PUT"]),
    Route("/api/admin/config/terminology", get_terminology_api, methods=["GET"]),
    Route("/api/admin/config/terminology", post_terminology_api, methods=["POST"]),
    Route("/api/admin/config/skills", get_skills_list, methods=["GET"]),
    Route("/api/admin/config/skills/content", get_skill_content, methods=["GET"]),
    Route("/api/admin/config/skills/content", put_skill_content, methods=["PUT"]),
    Route("/api/admin/config/skills/publish-all", post_publish_all_skills, methods=["POST"]),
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
