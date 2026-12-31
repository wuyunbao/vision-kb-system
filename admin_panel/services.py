"""管理员后台核心数据服务层：数据库初始化、鉴权、KPI 概览、方案与日志查询。"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from sqlalchemy import Connection, Engine, create_engine, text

from solution_text import solution_preview

STANDARD_CATEGORIES: tuple[str, ...] = (
    "表面缺陷检测",
    "尺寸测量",
    "定位引导",
    "读码识别",
    "3D轮廓/拆垛",
    "多工位复合方案",
    "故障排查/知识问答",
    "未分类",
)

ISSUE_CATEGORIES: tuple[str, ...] = (
    "",
    "选型型号不准确",
    "光学公式/参数边界有误",
    "光源打光方案不合适",
    "2.5D布局/光路图不合理",
    "未收录品类/缺参处理不当",
    "方案结构/话术待优化",
    "已复核无问题",
)

_ENGINE: Engine | None = None


def get_engine() -> Engine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
    return _ENGINE


def safe_str(value: Any) -> str:
    return "" if value is None else str(value)


def ensure_admin_schema(engine: Engine) -> None:
    """幂等补充 audit_logs 新列及 admin_operation_logs 表。"""
    stmts = (
        "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS solution_category TEXT NOT NULL DEFAULT '未分类'",
        "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS user_email TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS issue_category TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS review_note TEXT NOT NULL DEFAULT ''",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_solution_category ON audit_logs (solution_category)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_user_email ON audit_logs (user_email)",
        (
            "CREATE TABLE IF NOT EXISTS admin_operation_logs ("
            "id BIGSERIAL PRIMARY KEY, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
            "operator_email TEXT NOT NULL DEFAULT 'admin', "
            "action TEXT NOT NULL, "
            "target TEXT NOT NULL DEFAULT '', "
            "detail JSONB NOT NULL DEFAULT '{}'::jsonb)"
        ),
        "CREATE INDEX IF NOT EXISTS idx_admin_op_logs_created ON admin_operation_logs (created_at DESC)",
    )
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))


def write_admin_op_log(
    engine: Engine | Connection, operator_email: str, action: str, target: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    """同库操作复用业务事务。其他操作写入失败须向调用者报告。"""
    if isinstance(engine, Engine):
        with engine.begin() as conn:
            write_admin_op_log(conn, operator_email, action, target, detail)
        return
    record_action(engine, operator_email, action, target, detail or {})


def current_admin(email: str, uri: str) -> bool:
    try:
        with MongoClient(uri, timeoutMS=2500) as client:
            users = client.get_default_database()["users"]
            return bool(users.find_one({"email": email, "role": "ADMIN"}, {"_id": 1}))
    except (PyMongoError, ValueError):
        return False


def verify_librechat_jwt(token: str) -> tuple[bool, str]:
    """调用 LibreChat /api/user 校验 JWT 登录态并核验 ADMIN 角色。"""
    cleaned = (token or "").strip()
    librechat_url = (os.getenv("LIBRECHAT_INTERNAL_URL") or "").strip().rstrip("/")
    if not cleaned or not librechat_url:
        return False, ""
    try:
        with httpx.Client(timeout=8) as client:
            resp = client.get(
                f"{librechat_url}/api/user",
                headers={"Authorization": f"Bearer {cleaned}", "User-Agent": "VisionKB-AdminAPI/1.0"},
            )
        if resp.status_code != 200:
            return False, ""
        data = resp.json()
        if not isinstance(data, dict) or data.get("role") != "ADMIN":
            return False, ""
        email = data.get("email")
        if not isinstance(email, str) or "@" not in email:
            return False, ""
        email = email.strip().lower()
        uri = os.getenv("MONGO_URI")
        if uri and not current_admin(email, uri):
            return False, ""
        return True, email
    except (httpx.RequestError, ValueError, PyMongoError):
        return False, ""


def get_overview_metrics(engine: Engine, mongo_uri: str) -> dict[str, Any]:
    """汇总后台顶部 KPI 指标与方案分类分布。"""
    with engine.connect() as conn:
        counts = conn.execute(
            text(
                "SELECT "
                "COUNT(*) FILTER (WHERE tool_name = 'render_and_export_solution' AND solution_json IS NOT NULL) AS solutions_total, "
                "COUNT(*) FILTER (WHERE review_status = 'pending') AS pending_reviews, "
                "COUNT(*) FILTER (WHERE tool_name='render_and_export_solution' AND solution_json IS NOT NULL AND issue_category <> '' AND issue_category <> '已复核无问题') AS annotated_issues, "
                "COUNT(*) AS audit_total "
                "FROM audit_logs"
            )
        ).mappings().one()
        op_total = conn.execute(text("SELECT COUNT(*) FROM admin_operation_logs")).scalar() or 0
        cat_rows = conn.execute(
            text(
                "SELECT solution_category, COUNT(*) AS cnt FROM audit_logs "
                "WHERE tool_name = 'render_and_export_solution' AND solution_json IS NOT NULL "
                "GROUP BY solution_category ORDER BY cnt DESC"
            )
        ).mappings().all()

    users_total = 0
    if mongo_uri:
        try:
            with MongoClient(mongo_uri, serverSelectionTimeoutMS=2500) as client:
                users_total = client.get_default_database()["users"].count_documents({})
        except Exception:  # noqa: BLE001
            users_total = 0

    return {
        "solutions_total": int(counts["solutions_total"] or 0),
        "pending_reviews": int(counts["pending_reviews"] or 0),
        "annotated_issues": int(counts["annotated_issues"] or 0),
        "audit_total": int(counts["audit_total"] or 0),
        "users_total": int(users_total),
        "op_logs_total": int(op_total),
        "category_breakdown": [
            {"category": safe_str(r["solution_category"]) or "未分类", "count": int(r["cnt"])}
            for r in cat_rows
        ],
    }


def list_solution_categories(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT DISTINCT solution_category FROM audit_logs WHERE tool_name = 'render_and_export_solution'")
        ).scalars().all()
    merged = list(STANDARD_CATEGORIES)
    for cat in rows:
        if cat and str(cat) not in merged:
            merged.append(str(cat))
    return merged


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


def history_filter(engine: Engine) -> str:
    if engine.dialect.name == "sqlite":
        return "json_type(solution_json)='object' AND solution_json <> '{}'"
    return "jsonb_typeof(solution_json)='object' AND solution_json <> '{}'::jsonb"


def record_action(conn: Connection, operator: str, action: str, target: str, detail: dict[str, Any]) -> None:
    field = ":data" if conn.dialect.name == "sqlite" else "CAST(:data AS jsonb)"
    conn.execute(text("INSERT INTO admin_operation_logs(operator_email,action,target,detail) "
                      "VALUES(:op,:action,:target," + field + ")"),
                 dict(op=operator, action=action, target=target, data=json.dumps(detail, ensure_ascii=False, allow_nan=False, default=str)))


def solution_filters(engine: Engine, category: str = "", issue_category: str = "", user_email: str = "",
                     keyword: str = "", review_status: str = "") -> tuple[list[str], dict[str, Any]]:
    clauses = ["tool_name = 'render_and_export_solution'", history_filter(engine)]
    params: dict[str, Any] = {}
    for key, value in (("solution_category", category), ("issue_category", issue_category),
                       ("review_status", review_status)):
        if value:
            clauses.append(key + " = :" + key)
            params[key] = value
    if user_email:
        clauses.append("instr(lower(user_email), lower(:email)) > 0" if engine.dialect.name == "sqlite" else "strpos(lower(user_email), lower(:email)) > 0")
        params["email"] = user_email
    if keyword:
        clauses.append(_technical_match(engine))
        params["kw"] = f"%{keyword}%"
    return clauses, params


def query_solutions(engine: Engine, category: str = "", issue_category: str = "", user_email: str = "",
                    keyword: str = "", limit: int = 100, review_status: str = "",
                    before_id: int | None = None) -> list[dict[str, Any]]:
    clauses, params = solution_filters(engine, category, issue_category, user_email, keyword, review_status)
    params["limit"] = max(1, min(limit, 301))
    if before_id:
        clauses.append("id < :cursor")
        params["cursor"] = before_id
    sql = (
        "SELECT id, created_at, solution_category, user_email, question, solution_json, "
        "issue_category, review_note, review_status "
        "FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT :limit"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    items: list[dict[str, Any]] = []
    for row in rows:
        sol = row["solution_json"] if isinstance(row["solution_json"], dict) else {}
        items.append(
            {
                "id": int(row["id"]),
                "created_at": safe_str(row["created_at"])[:19],
                "solution_category": safe_str(row["solution_category"]) or "未分类",
                "user_email": safe_str(row["user_email"]),
                "title": safe_str(sol.get("title") or row["question"]) or "机器视觉选型方案",
                "summary": safe_str(sol.get("summary") or sol.get("requirement_summary") or row["question"]),
                "issue_category": safe_str(row["issue_category"]),
                "review_note": safe_str(row["review_note"]),
                "review_status": safe_str(row["review_status"]) or "pending",
                "html_url": safe_str(sol.get("html_url")),
                "docx_url": safe_str(sol.get("docx_url")),
                "xlsx_url": safe_str(sol.get("xlsx_url")),
                "pptx_url": safe_str(sol.get("pptx_url")),
                "export_message": safe_str(sol.get("export_message")) if sol.get("export_status") == "partial" else "",
            }
        )
    return items


def update_solution_annotation(
    engine: Engine,
    operator_email: str,
    log_id: int,
    category: str | None = None,
    issue_category: str | None = None,
    review_note: str | None = None,
) -> bool:
    with engine.begin() as conn:
        res = conn.execute(text("""
            UPDATE audit_logs SET solution_category=COALESCE(:cat,solution_category),
              issue_category=COALESCE(:issue,issue_category), review_note=COALESCE(:note,review_note)
            WHERE id=:id AND tool_name='render_and_export_solution'
              AND """ + history_filter(engine)),
            dict(id=log_id, cat=category if category != "" else "未分类", issue=issue_category, note=review_note))
        if res.rowcount != 1:
            return False
        record_action(conn, operator_email, "update_solution_annotation", str(log_id),
                      {"category_changed": category is not None, "note_changed": review_note is not None,
                       "issue": issue_category})
    return True


def query_audit_logs(
    engine: Engine,
    tool_name: str | None = None,
    review_status: str | None = None,
    solution_category: str | None = None,
    keyword: str | None = None,
    limit: int = 150,
    *, solutions_only: bool = False,
) -> list[dict[str, Any]]:
    clauses = ["1 = 1"]
    if solutions_only:
        tool_name = "render_and_export_solution"
        clauses.append(history_filter(engine))
    params: dict[str, Any] = {"limit": max(1, min(limit, 300))}
    if tool_name:
        clauses.append("tool_name = :tool_name")
        params["tool_name"] = tool_name
    if review_status:
        clauses.append("review_status = :review_status")
        params["review_status"] = review_status
    if solution_category:
        clauses.append("solution_category = :solution_category")
        params["solution_category"] = solution_category
    if keyword:
        clauses.append(_technical_match(engine))
        params["kw"] = f"%{keyword}%"

    sql = (
        "SELECT id, created_at, user_email, solution_category, tool_name, question, missing_fields, "
        "issue_category, review_note, result_summary, solution_json, review_status, error_message "
        "FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT :limit"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    items: list[dict[str, Any]] = []
    for row in rows:
        missing = row["missing_fields"] if isinstance(row["missing_fields"], list) else []
        items.append(
            {
                "id": int(row["id"]),
                "created_at": safe_str(row["created_at"])[:19],
                "user_email": safe_str(row["user_email"]),
                "solution_category": safe_str(row["solution_category"]) or "未分类",
                "tool_name": safe_str(row["tool_name"]),
                "question": safe_str(row["question"]),
                "missing_fields": [str(x) for x in missing],
                "issue_category": safe_str(row["issue_category"]),
                "review_note": safe_str(row["review_note"]),
                "result_summary": safe_str(row["result_summary"]),
                "solution_preview": solution_preview(row["solution_json"])
                if row["solution_json"] is not None
                else "",
                "review_status": safe_str(row["review_status"]) or "pending",
                "error_message": safe_str(row["error_message"]),
            }
        )
    return items


def query_op_logs(engine: Engine, limit: int = 150) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, created_at, operator_email, action, target, detail "
                "FROM admin_operation_logs ORDER BY id DESC LIMIT :limit"
            ),
            {"limit": max(1, min(limit, 300))},
        ).mappings().all()
    return [
        {
            "id": int(r["id"]),
            "created_at": safe_str(r["created_at"])[:19],
            "operator_email": safe_str(r["operator_email"]),
            "action": safe_str(r["action"]),
            "target": safe_str(r["target"]),
            "detail": r["detail"] if isinstance(r["detail"], dict) else {},
        }
        for r in rows
    ]
