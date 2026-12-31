"""机器视觉知识库管理员看板（Streamlit 主入口）。

功能：独立管理员登录鉴权、方案分类与人工问题标注、用户与角色管理、
人工复核定稿方案上传与归因反哺、选型权重/术语词表/Skill 审核更新、审计与操作留痕。
仅通过 PostgreSQL、MongoDB 与 HTTP API 交互，不导入 mcp_server 模块。
"""

from __future__ import annotations

import json
import os
from typing import Any

import pandas as pd
import streamlit as st
from openai import OpenAI
from sqlalchemy import Engine, create_engine, text

from auth import ensure_admin_schema, require_admin_login, write_admin_op_log
from config_tab import render_config_tab, render_operation_logs_tab
from feedback_tab import render_feedback_tab
from solutions_tab import render_solutions_tab
from users import ALLOWED_ROLES, create_user_via_librechat, list_users, update_user_role

st.set_page_config(page_title=os.getenv("ADMIN_PANEL_TITLE", "管理员看板"), layout="wide")


def get_engine() -> Engine:
    return create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)


def _load_logs(engine: Engine, tool_filter: str | None, review_filter: str | None, keyword: str | None) -> pd.DataFrame:
    clauses = ["1 = 1"]
    params: dict[str, Any] = {}
    if tool_filter:
        clauses.append("tool_name = :tool_name")
        params["tool_name"] = tool_filter
    if review_filter:
        clauses.append("review_status = :review_status")
        params["review_status"] = review_filter
    if keyword:
        clauses.append("(COALESCE(question, '') ILIKE :kw OR COALESCE(solution_json::text, '') ILIKE :kw)")
        params["kw"] = f"%{keyword}%"
    sql = (
        "SELECT id, created_at, user_email, solution_category, tool_name, question, missing_fields, "
        "issue_category, result_summary, review_status, error_message FROM audit_logs WHERE "
        + " AND ".join(clauses)
        + " ORDER BY id DESC LIMIT 200"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return pd.DataFrame([dict(row) for row in rows])


def _request_optimization_advice(engine: Engine) -> str:
    sql = text(
        "SELECT question, tool_name, missing_fields, issue_category, review_note, result_summary FROM audit_logs "
        "WHERE review_status = 'pending' AND ("
        "jsonb_array_length(missing_fields) > 0 OR issue_category <> '' "
        "OR result_summary LIKE '%参数库未收录%' OR error_message IS NOT NULL) "
        "ORDER BY created_at DESC LIMIT 100"
    )
    with engine.connect() as conn:
        records = [dict(r) for r in conn.execute(sql).mappings().all()]
    if not records:
        return "暂无未收录、缺参或已标注问题记录。"
    summary = json.dumps(records, ensure_ascii=False, default=str)[:12000]
    client = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"], timeout=60)
    resp = client.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=[
            {"role": "system", "content": "只输出中文、结构化、可执行的归因优化建议（绝不编造参数或单价）。"},
            {"role": "user", "content": f"请归纳以下高频缺参/未收录/人工问题标注记录，输出 3~5 条可执行系统优化建议：\n{summary}"},
        ],
        temperature=0.2,
    )
    return resp.choices[0].message.content or ""


def _render_users_tab(engine: Engine, operator_email: str) -> None:
    mongo_uri = os.getenv("MONGO_URI", "")
    librechat_url = os.getenv("LIBRECHAT_INTERNAL_URL", "")
    if not mongo_uri:
        st.warning("未配置 MONGO_URI，无法管理用户")
        return
    try:
        rows = list_users(mongo_uri)
    except Exception as exc:  # noqa: BLE001
        st.error(f"读取用户列表失败：{type(exc).__name__}")
        return

    st.caption(f"当前共 {len(rows)} 位注册用户")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    col_add, col_role = st.columns(2)
    with col_add:
        st.subheader("新增固定用户名账号")
        with st.form("create_user_form"):
            username = st.text_input("固定登录用户名（3~32 位字母/数字/下划线）*")
            password = st.text_input("初始密码（至少 8 位）*", type="password")
            role = st.selectbox("角色", list(ALLOWED_ROLES))
            submitted = st.form_submit_button("创建用户", type="primary")
        if submitted:
            ok, msg = create_user_via_librechat(librechat_url, mongo_uri, "", "", username, password, role)
            if ok:
                write_admin_op_log(engine, operator_email, "create_user", username.strip(), {"role": role})
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

    with col_role:
        st.subheader("调整用户角色")
        accounts = [r.get("内部标识") or r.get("用户名") for r in rows if (r.get("内部标识") or r.get("用户名"))]
        if accounts:
            target_account = st.selectbox("选择用户账号", accounts, key="role_email")
            cur_role = next(
                (r["角色"] for r in rows if (r.get("内部标识") or r.get("用户名")) == target_account),
                "USER",
            )
            new_role = st.selectbox("目标角色", list(ALLOWED_ROLES), index=list(ALLOWED_ROLES).index(cur_role) if cur_role in ALLOWED_ROLES else 0)
            if st.button("保存角色变更"):
                ok, msg = update_user_role(mongo_uri, str(target_account), new_role)
                if ok:
                    write_admin_op_log(engine, operator_email, "update_user_role", str(target_account), {"role": new_role})
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)


def main() -> None:
    st.title(os.getenv("ADMIN_PANEL_TITLE", "机器视觉知识库管理员看板"))
    operator_email = require_admin_login()
    if not operator_email:
        return

    if st.session_state.get("sso_mode"):
        st.caption(f"当前管理员：`{operator_email}`（已通过 LibreChat 统一身份验证）")
    else:
        top_l, top_r = st.columns([5, 1])
        top_l.caption(f"当前登录管理员：`{operator_email}`")
        if top_r.button("退出登录"):
            st.session_state.pop("admin_email", None)
            st.rerun()

    try:
        engine = get_engine()
        ensure_admin_schema(engine)
    except Exception as exc:  # noqa: BLE001
        st.error(f"初始化数据库连接失败：{type(exc).__name__}")
        return

    tab_sol, tab_users, tab_fb, tab_cfg, tab_logs, tab_ops = st.tabs(
        ["方案分类与标注", "用户管理", "复核方案上传与反哺", "权重/词表/Skill维护", "审计日志与归因建议", "后台操作日志"]
    )
    with tab_sol:
        render_solutions_tab(engine, operator_email)
    with tab_users:
        _render_users_tab(engine, operator_email)
    with tab_fb:
        render_feedback_tab(engine, operator_email)
    with tab_cfg:
        render_config_tab(engine, operator_email)
    with tab_logs:
        c1, c2, c3 = st.columns(3)
        tool = c1.text_input("按工具名筛选（留空全部）")
        review = c2.selectbox("审核状态", ["", "pending", "approved", "rejected"])
        kw = c3.text_input("关键词（问题/方案）")
        frame = _load_logs(engine, tool or None, review or None, kw or None)
        st.caption(f"共 {len(frame)} 条记录")
        st.dataframe(frame, use_container_width=True, hide_index=True)
        if st.button("分析高频缺参/未收录/问题标注并生成归因建议"):
            try:
                with st.spinner("正在调用大模型归纳分析..."):
                    st.markdown(_request_optimization_advice(engine))
            except Exception as exc:  # noqa: BLE001
                st.error(f"AI 分析失败：{type(exc).__name__}")
    with tab_ops:
        render_operation_logs_tab(engine)


if __name__ == "__main__":
    main()
