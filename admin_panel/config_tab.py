"""管理员后台：选型权重、简称术语词表、持久化 Skill 审核更新与操作日志页签。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy import Engine, text

from auth import write_admin_op_log

TERMINOLOGY_PATH = Path(os.getenv("TERMINOLOGY_PATH", "/app/config/terminology_mapping.json"))
SKILLS_DIR = Path(os.getenv("SKILLS_DIR", "/app/skills"))


def _render_weights_section(engine: Engine, operator_email: str) -> None:
    st.subheader("1. 硬件选型打分权重配置（PostgreSQL selection_weights）")
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT weight_key, weight_value, description, updated_at FROM selection_weights ORDER BY weight_key")
        ).mappings().all()
    if not rows:
        st.info("selection_weights 表暂无配置")
        return
    with st.form("weights_form"):
        new_vals: dict[str, float] = {}
        cols = st.columns(len(rows))
        for col, row in zip(cols, rows):
            key = str(row["weight_key"])
            new_vals[key] = col.number_input(
                f"{key} ({row['description'] or ''})",
                min_value=0.0,
                max_value=1.0,
                value=float(row["weight_value"]),
                step=0.05,
                format="%.3f",
            )
        total = round(sum(new_vals.values()), 3)
        st.caption(f"当前权重之和：{total}（建议保持合计 = 1.000）")
        if st.form_submit_button("审核确认并更新权重", type="primary"):
            with engine.begin() as conn:
                for k, v in new_vals.items():
                    conn.execute(
                        text("UPDATE selection_weights SET weight_value = :v, updated_at = NOW() WHERE weight_key = :k"),
                        {"v": v, "k": k},
                    )
            write_admin_op_log(engine, operator_email, "update_selection_weights", "selection_weights", new_vals)
            st.success("选型权重已更新并记入操作日志")
            st.rerun()


def _render_terminology_section(engine: Engine, operator_email: str) -> None:
    st.subheader("2. 行业简称与术语映射词表维护")
    if not TERMINOLOGY_PATH.is_file():
        st.warning(f"未找到词表文件：{TERMINOLOGY_PATH}")
        return
    data = json.loads(TERMINOLOGY_PATH.read_text(encoding="utf-8"))
    st.caption(f"当前已收录 {data.get('brands_count', 0)} 个标准品牌、{data.get('terms_count', 0)} 个行业术语")
    c_left, c_right = st.columns(2)
    with c_left:
        st.dataframe(pd.DataFrame(data.get("brands", [])), use_container_width=True, hide_index=True, height=220)
    with c_right:
        with st.form("add_term_form"):
            std_term = st.text_input("标准术语名称（如：远心镜头）")
            aliases_raw = st.text_input("别名列表（用中文顿号、或逗号分隔）")
            if st.form_submit_button("审核并新增术语映射"):
                aliases = [a.strip() for a in aliases_raw.replace(",", "、").split("、") if a.strip()]
                if not std_term.strip() or not aliases:
                    st.error("标准术语与别名均不能为空")
                else:
                    terms = data.setdefault("terms", [])
                    terms.append({"standard_term": std_term.strip(), "aliases": aliases})
                    idx = data.setdefault("term_alias_index", {})
                    idx[std_term.strip().lower()] = std_term.strip()
                    for a in aliases:
                        idx[a.lower()] = std_term.strip()
                    data["terms_count"] = len(terms)
                    TERMINOLOGY_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    write_admin_op_log(engine, operator_email, "add_terminology", std_term.strip(), {"aliases": aliases})
                    st.success("已写入词表并记入操作日志")
                    st.rerun()


def _render_skill_editor_section(engine: Engine, operator_email: str) -> None:
    st.subheader("3. 持久化 Skill 与提示词审核更新")
    if not SKILLS_DIR.is_dir():
        st.warning(f"未找到 Skill 目录：{SKILLS_DIR}")
        return
    skill_files = sorted(SKILLS_DIR.rglob("*.md"))
    if not skill_files:
        st.info("暂无可维护的 Skill 文件")
        return
    rel_map = {str(p.relative_to(SKILLS_DIR)): p for p in skill_files}
    chosen_rel = st.selectbox("选择要维护的 Skill / 参考手册", list(rel_map.keys()))
    target = rel_map[chosen_rel]
    content = target.read_text(encoding="utf-8")
    edited = st.text_area(f"编辑 {chosen_rel}", value=content, height=280, key=f"skill_{chosen_rel}")
    if st.button("审核确认并发布保存 Skill", type="primary"):
        target.write_text(edited, encoding="utf-8")
        write_admin_op_log(engine, operator_email, "update_skill_doc", chosen_rel, {"chars": len(edited)})
        st.success(f"{chosen_rel} 已保存发布并记入操作日志")


def render_config_tab(engine: Engine, operator_email: str) -> None:
    _render_weights_section(engine, operator_email)
    st.divider()
    _render_terminology_section(engine, operator_email)
    st.divider()
    _render_skill_editor_section(engine, operator_email)


def render_operation_logs_tab(engine: Engine) -> None:
    st.subheader("后台维护操作留痕日志")
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, created_at, operator_email, action, target, detail "
                "FROM admin_operation_logs ORDER BY id DESC LIMIT 200"
            )
        ).mappings().all()
    if not rows:
        st.info("暂无后台维护操作记录")
        return
    df = pd.DataFrame([dict(r) for r in rows])
    st.caption(f"共 {len(df)} 条维护记录")
    st.dataframe(df, use_container_width=True, hide_index=True)
