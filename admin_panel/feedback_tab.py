"""管理员后台：人工复核定稿方案上传、差异归因建议与 LightRAG 案例反哺页签。"""

from __future__ import annotations

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import httpx
import pandas as pd
import streamlit as st
from openai import OpenAI
from sqlalchemy import Engine, text

from auth import write_admin_op_log


def extract_uploaded_text(filename: str, raw: bytes) -> str:
    """解析上传的人工复核定稿方案（支持 .docx / .html / .md / .txt）。"""
    lower = filename.lower()
    if lower.endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            xml_name = "word/document.xml" if "word/document.xml" in zf.namelist() else "word\\document.xml"
            tree = ET.fromstring(zf.read(xml_name))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines = ["".join(t.text or "" for t in p.findall(".//w:t", ns)).strip() for p in tree.findall(".//w:p", ns)]
        return "\n".join(line for line in lines if line)
    decoded = raw.decode("utf-8", errors="ignore")
    if lower.endswith((".html", ".htm")):
        decoded = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", decoded, flags=re.DOTALL | re.IGNORECASE)
        decoded = re.sub(r"<[^>]+>", "\n", decoded)
    return re.sub(r"\n{3,}", "\n\n", decoded).strip()


def push_text_to_lightrag(text_content: str, file_source: str) -> tuple[bool, str]:
    base_url = (os.environ["LIGHTRAG_BASE_URL"]).rstrip("/")
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LIGHTRAG_API_KEY")
    if api_key:
        headers["X-API-Key"] = api_key
    timeout = float(os.getenv("LIGHTRAG_TIMEOUT_SECONDS") or "60")
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                f"{base_url}/documents/text",
                json={"text": text_content, "file_source": file_source},
                headers=headers,
            )
        if response.status_code == 409:
            return True, "该文档已存在于 LightRAG 知识库队列中"
        response.raise_for_status()
        return True, "已成功写入 LightRAG 案例知识图谱入库队列"
    except httpx.TimeoutException:
        return False, "LightRAG 推送超时，请稍后重试"
    except httpx.HTTPStatusError as exc:
        return False, f"LightRAG 返回异常状态码 {exc.response.status_code}"
    except httpx.RequestError:
        return False, "LightRAG 服务暂不可用，请检查容器状态"


def generate_diff_attribution_advice(original_text: str, revised_text: str, issue_note: str) -> str:
    """对比原生成方案与人工复核定稿方案，输出可审核执行的优化建议草稿。"""
    client = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"], timeout=60)
    prompt = (
        "你是机器视觉系统调优专家。请对比【系统原生成方案】与【甲方工程师复核定稿方案】的差异，"
        "结合人工备注，输出 3~5 条可直接供管理员审核确认的优化建议（分别指出应调整：知识库案例 / 选型权重 / 术语词表 / Skill 提示词，绝不编造参数或单价）：\n\n"
        f"【人工问题备注】\n{issue_note or '无'}\n\n"
        f"【系统原生成方案（节选）】\n{original_text[:3500]}\n\n"
        f"【人工复核定稿方案（节选）】\n{revised_text[:4500]}"
    )
    resp = client.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=[
            {"role": "system", "content": "只输出中文、结构化、可落地的差异归因与调优建议。"},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
    )
    return resp.choices[0].message.content or ""


def _render_reviewed_upload_section(engine: Engine, operator_email: str) -> None:
    st.subheader("1. 人工复核定稿方案上传与差异归因")
    st.caption("上传甲方工程师修改定稿的方案（.docx / .html / .md / .txt），自动解析入库 LightRAG 案例库，并可与原方案对比生成规则/提示词优化建议（需管理员审阅后在「权重/词表/Skill 维护」中确认生效）。")

    with engine.connect() as conn:
        sol_rows = conn.execute(
            text(
                "SELECT id, solution_category, question, issue_category, review_note, solution_json "
                "FROM audit_logs WHERE tool_name = 'render_and_export_solution' ORDER BY id DESC LIMIT 50"
            )
        ).mappings().all()

    ref_options = {0: "不关联原记录（直接作为新增优质案例入库）"}
    ref_map: dict[int, dict[str, Any]] = {}
    for r in sol_rows:
        rid = int(r["id"])
        ref_map[rid] = dict(r)
        ref_options[rid] = f"关联原方案 #{rid} [{r['solution_category']}] {(r['question'] or '')[:40]}"

    ref_id = st.selectbox("关联原生成方案（可选，用于差异归因）", list(ref_options.keys()), format_func=lambda k: ref_options[k])
    category_tag = st.text_input("案例分类标签", value=(ref_map[ref_id]["solution_category"] if ref_id in ref_map else "表面缺陷检测"))
    uploaded = st.file_uploader("上传人工复核定稿方案文件", type=["docx", "html", "htm", "md", "txt"])

    if uploaded is not None:
        try:
            parsed_text = extract_uploaded_text(uploaded.name, uploaded.getvalue())
        except Exception as exc:  # noqa: BLE001
            st.error(f"文件解析失败：{type(exc).__name__}")
            return
        st.text_area("解析预览（前 2000 字）", value=parsed_text[:2000], height=160)
        b1, b2 = st.columns(2)
        if b1.button("写入 LightRAG 优质案例库", type="primary"):
            wrapped = f"【甲方人工复核定稿方案】分类：{category_tag}\n来源文件：{uploaded.name}\n\n{parsed_text}"
            ok, msg = push_text_to_lightrag(wrapped, f"reviewed-{uploaded.name}")
            if ok:
                write_admin_op_log(engine, operator_email, "upload_reviewed_solution", uploaded.name, {"ref_id": ref_id, "category": category_tag})
                st.success(msg)
            else:
                st.error(msg)
        if b2.button("对比原方案生成差异归因优化建议"):
            orig = str(ref_map[ref_id]["solution_json"]) if ref_id in ref_map else "无原方案记录"
            note = f"{ref_map[ref_id].get('issue_category', '')} {ref_map[ref_id].get('review_note', '')}".strip() if ref_id in ref_map else ""
            try:
                with st.spinner("正在调用大模型分析差异并生成优化建议..."):
                    advice = generate_diff_attribution_advice(orig, parsed_text, note)
                st.markdown(advice)
                write_admin_op_log(engine, operator_email, "generate_diff_advice", uploaded.name, {"ref_id": ref_id})
            except Exception as exc:  # noqa: BLE001
                st.error(f"差异归因分析失败：{type(exc).__name__}")


def render_feedback_tab(engine: Engine, operator_email: str) -> None:
    _render_reviewed_upload_section(engine, operator_email)
    st.divider()
    st.subheader("2. 待审核历史记录逐条反哺 LightRAG")
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, created_at, solution_category, tool_name, question, issue_category, review_note, "
                "result_summary, solution_json FROM audit_logs WHERE review_status = 'pending' ORDER BY id DESC LIMIT 100"
            )
        ).mappings().all()
    pending = pd.DataFrame([dict(r) for r in rows])
    if pending.empty:
        st.info("暂无待审核记录")
        return
    options = {
        int(row["id"]): f"#{row['id']} [{row['tool_name']}] {('' if pd.isna(row['question']) else str(row['question']))[:55]}"
        for _, row in pending.iterrows()
    }
    selected_id = st.selectbox("选择待审核记录", list(options.keys()), format_func=lambda k: options[k])
    selected_row = pending[pending["id"] == selected_id].iloc[0].to_dict()
    st.json({k: str(v)[:500] for k, v in selected_row.items()})
    c1, c2 = st.columns(2)
    if c1.button("审核通过并反哺 LightRAG"):
        content = (
            f"问题：{selected_row.get('question') or '未记录'}\n"
            f"分类：{selected_row.get('solution_category') or '未分类'}\n"
            f"人工标注：{selected_row.get('issue_category') or '无'} / {selected_row.get('review_note') or ''}\n"
            f"方案/结果：{selected_row.get('solution_json') or selected_row.get('result_summary') or ''}"
        )
        ok, msg = push_text_to_lightrag(content, f"audit-log-{selected_id}.txt")
        if ok:
            with engine.begin() as conn:
                conn.execute(text("UPDATE audit_logs SET review_status = 'approved' WHERE id = :id"), {"id": int(selected_id)})
            write_admin_op_log(engine, operator_email, "approve_feedback", f"audit_logs#{selected_id}")
            st.success(msg)
        else:
            st.error(msg)
    if c2.button("标记为驳回"):
        with engine.begin() as conn:
            conn.execute(text("UPDATE audit_logs SET review_status = 'rejected' WHERE id = :id"), {"id": int(selected_id)})
        write_admin_op_log(engine, operator_email, "reject_feedback", f"audit_logs#{selected_id}")
        st.warning("已标记为 rejected")
