"""管理员后台：方案分类管理、按人检索、人工问题标注与批量导出页签。"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy import Engine, text

from auth import write_admin_op_log

STANDARD_CATEGORIES: tuple[str, ...] = (
    "表面缺陷检测",
    "尺寸测量",
    "定位引导",
    "读码识别",
    "3D轮廓/拆垛",
    "多工位复合方案",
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


def _list_categories(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT DISTINCT solution_category FROM audit_logs WHERE tool_name = 'render_and_export_solution'")
        ).scalars().all()
    merged = list(STANDARD_CATEGORIES)
    for cat in rows:
        if cat and cat not in merged:
            merged.append(str(cat))
    return merged


def _load_solutions(
    engine: Engine,
    category: str | None,
    user_email: str | None,
    issue_cat: str | None,
    review_status: str | None,
    keyword: str | None,
) -> pd.DataFrame:
    clauses = ["tool_name = 'render_and_export_solution'", "solution_json IS NOT NULL"]
    params: dict[str, Any] = {}
    if category:
        clauses.append("solution_category = :category")
        params["category"] = category
    if user_email:
        clauses.append("COALESCE(user_email, '') ILIKE :uemail")
        params["uemail"] = f"%{user_email}%"
    if issue_cat:
        clauses.append("issue_category = :issue_cat")
        params["issue_cat"] = issue_cat
    if review_status:
        clauses.append("review_status = :review_status")
        params["review_status"] = review_status
    if keyword:
        clauses.append("(COALESCE(question, '') ILIKE :kw OR solution_json::text ILIKE :kw)")
        params["kw"] = f"%{keyword}%"

    sql = (
        "SELECT id, created_at, solution_category, user_email, question, solution_json, "
        "issue_category, review_note, review_status "
        "FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT 200"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return pd.DataFrame([dict(row) for row in rows])


def _save_category_and_annotation(
    engine: Engine,
    operator_email: str,
    log_id: int,
    category: str,
    issue_category: str,
    review_note: str,
) -> None:
    cleaned_cat = category.strip() or "未分类"
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE audit_logs SET solution_category = :cat, issue_category = :issue, "
                "review_note = :note WHERE id = :id"
            ),
            {"cat": cleaned_cat, "issue": issue_category, "note": review_note.strip(), "id": log_id},
        )
    write_admin_op_log(
        engine,
        operator_email,
        "update_solution_annotation",
        f"audit_logs#{log_id}",
        {"category": cleaned_cat, "issue_category": issue_category, "review_note": review_note.strip()[:200]},
    )


def render_solutions_tab(engine: Engine, operator_email: str) -> None:
    categories = _list_categories(engine)
    c1, c2, c3, c4 = st.columns(4)
    cat_filter = c1.selectbox("方案分类", ["", *categories], format_func=lambda x: "全部分类" if x == "" else x)
    issue_filter = c2.selectbox("问题标注", list(ISSUE_CATEGORIES), format_func=lambda x: "全部标注" if x == "" else x)
    user_filter = c3.text_input("按生成人邮箱筛选", key="sol_user")
    keyword = c4.text_input("关键词（标题/需求/型号）", key="sol_kw")

    df = _load_solutions(engine, cat_filter or None, user_filter or None, issue_filter or None, None, keyword or None)
    if df.empty:
        st.info("暂无符合条件的生成方案记录")
        return

    display_rows = []
    for _, row in df.iterrows():
        sol = row["solution_json"] if isinstance(row["solution_json"], dict) else {}
        display_rows.append(
            {
                "ID": int(row["id"]),
                "生成时间": str(row["created_at"])[:19],
                "分类": row["solution_category"],
                "生成人": row["user_email"] or "匿名/内网",
                "方案标题": sol.get("title") or row["question"] or "机器视觉选型方案",
                "问题标注": row["issue_category"] or "—",
                "审核状态": row["review_status"],
            }
        )
    export_df = pd.DataFrame(display_rows)
    h1, h2 = st.columns([3, 1])
    h1.caption(f"共 {len(display_rows)} 份已生成方案")
    h2.download_button(
        "导出记录表 (CSV)",
        data=export_df.to_csv(index=False).encode("utf-8-sig"),
        file_name="vision_solutions_export.csv",
        mime="text/csv",
        use_container_width=True,
    )
    st.dataframe(export_df, use_container_width=True, hide_index=True)

    options = {
        int(item["ID"]): f"#{item['ID']} [{item['分类']}] {str(item['方案标题'])[:48]}"
        for item in display_rows
    }
    selected_id = st.selectbox("选择方案：预览下载 / 改分类 / 人工问题标注", list(options.keys()), format_func=lambda k: options[k])
    selected = df[df["id"] == selected_id].iloc[0]
    sol_data = selected["solution_json"] if isinstance(selected["solution_json"], dict) else {}

    col_left, col_right = st.columns([3, 2])
    with col_left:
        st.markdown(f"**生成人**：{selected['user_email'] or '匿名/内网'} ｜ **状态**：`{selected['review_status']}`")
        st.markdown(f"**需求概要**：{sol_data.get('summary') or sol_data.get('requirement_summary') or selected['question'] or '—'}")
        dl1, dl2, dl3 = st.columns(3)
        for col, label, key in (
            (dl1, "打开 HTML 预览", "html_url"),
            (dl2, "下载 Word (.docx)", "docx_url"),
            (dl3, "下载 BOM (.xlsx)", "xlsx_url"),
        ):
            url = sol_data.get(key)
            if isinstance(url, str) and url:
                col.link_button(label, url, use_container_width=True)
            else:
                col.caption(f"{label}：暂无链接")
    with col_right:
        current_cat = str(selected["solution_category"] or "未分类")
        cat_choices = categories if current_cat in categories else [*categories, current_cat]
        new_cat = st.selectbox("方案分类", cat_choices, index=cat_choices.index(current_cat), key="edit_cat")
        custom_cat = st.text_input("或输入自定义分类（优先）", key="custom_cat")
        cur_issue = str(selected["issue_category"] or "")
        issue_idx = ISSUE_CATEGORIES.index(cur_issue) if cur_issue in ISSUE_CATEGORIES else 0
        new_issue = st.selectbox("人工问题分类标注", list(ISSUE_CATEGORIES), index=issue_idx, key="edit_issue")
        new_note = st.text_area("人工说明备注", value=str(selected["review_note"] or ""), height=75, key="edit_note")
        if st.button("保存分类与问题标注", type="primary"):
            _save_category_and_annotation(engine, operator_email, int(selected_id), custom_cat or new_cat, new_issue, new_note)
            st.success("分类与人工问题标注已保存并记入操作日志")
            st.rerun()
