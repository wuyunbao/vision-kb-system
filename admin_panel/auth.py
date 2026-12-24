"""管理员后台独立登录鉴权、表结构幂等迁移与操作日志记录模块。"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import streamlit as st
from pymongo import MongoClient
from sqlalchemy import Engine, text


def ensure_admin_schema(engine: Engine) -> None:
    """幂等补充 audit_logs 新列及 admin_operation_logs 操作日志表。"""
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
    engine: Engine,
    operator_email: str,
    action: str,
    target: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    """将管理员对权限、权重、词表、分类或知识库的维护动作留痕至数据库。"""
    sql = text(
        "INSERT INTO admin_operation_logs (operator_email, action, target, detail) "
        "VALUES (:op, :action, :target, CAST(:detail AS jsonb))"
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                sql,
                {
                    "op": operator_email or "admin",
                    "action": action,
                    "target": target[:200],
                    "detail": json.dumps(detail or {}, ensure_ascii=False, default=str),
                },
            )
    except Exception:  # noqa: BLE001
        pass


def verify_admin_credentials(email: str, password: str) -> tuple[bool, str]:
    """复用 LibreChat 登录接口校验密码，并核验 MongoDB users.role == 'ADMIN'。"""
    cleaned = email.strip()
    if not cleaned or not password:
        return False, "请输入管理员邮箱与密码"
    mongo_uri = (os.getenv("MONGO_URI") or "").strip()
    librechat_url = (os.getenv("LIBRECHAT_INTERNAL_URL") or "").strip().rstrip("/")
    if not mongo_uri or not librechat_url:
        return False, "服务端未配置 MONGO_URI 或 LIBRECHAT_INTERNAL_URL"

    try:
        with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
            user = client.get_default_database()["users"].find_one({"email": cleaned}, {"role": 1})
        if not user or str(user.get("role") or "").upper() != "ADMIN":
            return False, "该账号不是管理员（ADMIN），无权进入后台"
    except Exception:  # noqa: BLE001
        return False, "无法连接用户数据库校验角色"

    try:
        with httpx.Client(timeout=12) as client:
            resp = client.post(
                f"{librechat_url}/api/auth/login",
                json={"email": cleaned, "password": password},
                headers={"User-Agent": "VisionKB-AdminPanel/1.0"},
            )
        if resp.status_code != 200:
            return False, "邮箱或密码错误，请重新输入"
    except httpx.RequestError:
        return False, "无法连接 LibreChat 认证服务"
    return True, "登录成功"


def verify_librechat_jwt(token: str) -> tuple[bool, str]:
    """调用 LibreChat /api/user 校验前端透传的 JWT 登录态，并核验角色为 ADMIN。"""
    cleaned = (token or "").strip()
    if not cleaned:
        return False, ""
    librechat_url = (os.getenv("LIBRECHAT_INTERNAL_URL") or "").strip().rstrip("/")
    if not librechat_url:
        return False, ""
    try:
        with httpx.Client(timeout=8) as client:
            resp = client.get(
                f"{librechat_url}/api/user",
                headers={"Authorization": f"Bearer {cleaned}", "User-Agent": "VisionKB-AdminPanel/1.0"},
            )
        if resp.status_code != 200:
            return False, ""
        data = resp.json()
        if str(data.get("role") or "").upper() != "ADMIN":
            return False, ""
        email = str(data.get("email") or data.get("username") or "").strip()
        return bool(email), email
    except (httpx.RequestError, ValueError):
        return False, ""


def require_admin_login() -> str | None:
    """统一鉴权门禁：优先复用 LibreChat JWT 免密单点登录，未携带有效 ADMIN Token 时拦截。"""
    if (os.getenv("ADMIN_AUTH_REQUIRED", "true") or "").lower() == "false":
        return "admin(bypass)"

    lc_token = st.query_params.get("lc_token")
    if isinstance(lc_token, str) and lc_token.strip():
        ok, email = verify_librechat_jwt(lc_token)
        if ok:
            st.session_state["admin_email"] = email
            st.session_state["sso_mode"] = True
            return email

    logged = st.session_state.get("admin_email")
    if isinstance(logged, str) and logged:
        return logged

    st.subheader("管理员身份认证")
    st.caption("请从 LibreChat 左侧栏「管理后台」入口免密进入，或使用 ADMIN 账号登录。")
    with st.form("admin_login_form"):
        email = st.text_input("管理员邮箱")
        password = st.text_input("密码", type="password")
        ok_btn = st.form_submit_button("登录管理后台", type="primary")
    if ok_btn:
        ok, msg = verify_admin_credentials(email, password)
        if ok:
            st.session_state["admin_email"] = email.strip()
            st.session_state["sso_mode"] = False
            st.rerun()
        else:
            st.error(msg)
    return None
