"""管理员后台复核反哺、AI 归因分析、选型权重、术语词表与 Skill 配置服务层。"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openai import OpenAI
from pymongo import MongoClient
from sqlalchemy import Engine, text

from kb_service import extract_document_text, push_document_to_lightrag
from services import safe_str, write_admin_op_log

TERMINOLOGY_PATH = Path(os.getenv("TERMINOLOGY_PATH", "/app/config/terminology_mapping.json"))
SKILLS_DIR = Path(os.getenv("SKILLS_DIR", "/app/skills"))


def extract_uploaded_text(filename: str, raw: bytes) -> str:
    """解析人工复核定稿方案（支持 .pdf / .docx / .pptx / .html / .md / .txt）。"""
    return extract_document_text(filename, raw)


def push_text_to_lightrag(text_content: str, file_source: str) -> tuple[bool, str]:
    return push_document_to_lightrag(text_content, file_source)


def review_audit_log(engine: Engine, operator_email: str, log_id: int, decision: str) -> tuple[bool, str]:
    if decision not in ("approved", "rejected"):
        return False, "仅支持 approved 或 rejected"
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, question, solution_category, issue_category, review_note, "
                "result_summary, solution_json FROM audit_logs WHERE id = :id"
            ),
            {"id": log_id},
        ).mappings().first()
    if not row:
        return False, f"未找到审计记录 #{log_id}"

    if decision == "approved":
        content = (
            f"问题：{safe_str(row['question']) or '未记录'}\n"
            f"分类：{safe_str(row['solution_category']) or '未分类'}\n"
            f"人工标注：{safe_str(row['issue_category']) or '无'} / {safe_str(row['review_note'])}\n"
            f"方案/结果：{row['solution_json'] or safe_str(row['result_summary'])}"
        )
        ok, msg = push_text_to_lightrag(content, f"audit-log-{log_id}.txt")
        if not ok:
            return False, msg
        action, result_msg = "approve_feedback", msg
    else:
        action, result_msg = "reject_feedback", f"已将记录 #{log_id} 标记为驳回"

    with engine.begin() as conn:
        conn.execute(text("UPDATE audit_logs SET review_status = :st WHERE id = :id"), {"st": decision, "id": log_id})
        write_admin_op_log(conn, operator_email, action, f"audit_logs#{log_id}", {"decision": decision})
    return True, result_msg


def generate_diff_attribution_advice(original_text: str, revised_text: str, issue_note: str) -> str:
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


def generate_audit_optimization_advice(engine: Engine) -> str:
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


def list_weights(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT weight_key, weight_value, description, updated_at FROM selection_weights ORDER BY weight_key")
        ).mappings().all()
    return [
        {
            "weight_key": safe_str(r["weight_key"]),
            "weight_value": float(r["weight_value"]),
            "description": safe_str(r["description"]),
            "updated_at": safe_str(r["updated_at"])[:19],
        }
        for r in rows
    ]


def save_weights(engine: Engine, operator_email: str, values: dict[str, float]) -> None:
    if not values or any(not 0 <= v <= 1 for v in values.values()):
        raise ValueError("权重须在 0 到 1 之间")
    with engine.begin() as conn:
        previous = dict(conn.execute(text(
            "SELECT weight_key,weight_value FROM selection_weights ORDER BY weight_key FOR UPDATE"
        )).all())
        if not values.keys() <= previous.keys():
            raise ValueError("权重名称不存在")
        changes = {}
        for key, val in values.items():
            saved = conn.scalar(text(
                "UPDATE selection_weights SET weight_value=:v,updated_at=NOW() WHERE weight_key=:k "
                "RETURNING weight_value"), {"v": val, "k": key})
            changes[key] = {"before": float(previous[key]), "after": float(saved)}
        write_admin_op_log(conn, operator_email, "update_selection_weights", "selection_weights", changes)


def get_terminology() -> dict[str, Any]:
    if not TERMINOLOGY_PATH.is_file():
        return {"brands": [], "terms": [], "brands_count": 0, "terms_count": 0}
    return json.loads(TERMINOLOGY_PATH.read_text(encoding="utf-8"))


def add_terminology_term(
    engine: Engine,
    operator_email: str,
    standard_term: str,
    aliases: list[str],
) -> tuple[bool, str]:
    cleaned_term = standard_term.strip()
    cleaned_aliases = [a.strip() for a in aliases if a.strip()]
    if not cleaned_term or not cleaned_aliases:
        return False, "标准术语与别名均不能为空"
    if not TERMINOLOGY_PATH.is_file():
        return False, f"未找到词表文件：{TERMINOLOGY_PATH}"
    data = json.loads(TERMINOLOGY_PATH.read_text(encoding="utf-8"))
    terms = data.setdefault("terms", [])
    terms.append({"standard_term": cleaned_term, "aliases": cleaned_aliases})
    idx = data.setdefault("term_alias_index", {})
    idx[cleaned_term.lower()] = cleaned_term
    for alias in cleaned_aliases:
        idx[alias.lower()] = cleaned_term
    data["terms_count"] = len(terms)
    TERMINOLOGY_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_admin_op_log(engine, operator_email, "add_terminology", cleaned_term, {"aliases": cleaned_aliases})
    return True, f"已新增术语映射「{cleaned_term}」并记入操作日志"


def _resolve_skill_path(rel_path: str) -> Path | None:
    if not SKILLS_DIR.is_dir():
        return None
    base = SKILLS_DIR.resolve()
    candidate = (base / rel_path).resolve()
    if not str(candidate).startswith(str(base) + os.sep) or candidate.suffix.lower() != ".md":
        return None
    return candidate


def list_skills() -> list[dict[str, Any]]:
    if not SKILLS_DIR.is_dir():
        return []
    return [
        {"path": str(p.relative_to(SKILLS_DIR)), "size": p.stat().st_size}
        for p in sorted(SKILLS_DIR.rglob("*.md"))
    ]


def read_skill(rel_path: str) -> tuple[bool, str]:
    target = _resolve_skill_path(rel_path)
    if target is None or not target.is_file():
        return False, "Skill 文件不存在或路径非法"
    return True, target.read_text(encoding="utf-8")


def save_skill(engine: Engine, operator_email: str, rel_path: str, content: str) -> tuple[bool, str]:
    target = _resolve_skill_path(rel_path)
    if target is None or not target.is_file():
        return False, "Skill 文件不存在或路径非法"
    old = hashlib.sha256(target.read_bytes()).hexdigest()
    target.write_text(content, encoding="utf-8")
    write_admin_op_log(engine, operator_email, "update_skill_doc", rel_path,
                       {"chars": len(content), "before": old, "after": hashlib.sha256(content.encode()).hexdigest()})
    return True, f"{rel_path} 已保存发布并记入操作日志"


def publish_all_skills_to_all_users(
    engine: Engine,
    operator_email: str,
    mongo_uri: str,
) -> tuple[bool, dict[str, Any], str]:
    """一键将 LibreChat 内所有已创建技能设为全员只读公开（PUBLIC skill_viewer）并为全员开启 skillStates。"""
    if not mongo_uri:
        return False, {}, "未配置 MONGO_URI，无法同步技能权限"
    now = datetime.now(timezone.utc)
    try:
        with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
            db = client.get_default_database()
            role_doc = db["accessroles"].find_one({"accessRoleId": "skill_viewer"})
            if not role_doc:
                return False, {}, "未找到 LibreChat 的 skill_viewer 权限角色定义"
            op_doc = db["users"].find_one({"email": operator_email}, {"_id": 1}) or db["users"].find_one({"role": "ADMIN"}, {"_id": 1})
            granted_by = op_doc["_id"] if op_doc else None

            skills = list(db["skills"].find({"name": {"$not": {"$regex": "^__deleted__"}}}, {"_id": 1, "name": 1}))
            if not skills:
                return True, {"skills_count": 0, "acl_added": 0, "users_count": 0}, "当前技能库暂无可同步技能"

            acl_added = 0
            state_updates: dict[str, bool] = {}
            for sdoc in skills:
                sid = sdoc["_id"]
                state_updates[f"skillStates.{sid}"] = True
                res = db["aclentries"].update_one(
                    {"resourceId": sid, "resourceType": "skill", "principalType": "public"},
                    {
                        "$setOnInsert": {
                            "resourceId": sid,
                            "resourceType": "skill",
                            "principalType": "public",
                            "createdAt": now,
                            "__v": 0,
                        },
                        "$set": {
                            "roleId": role_doc["_id"],
                            "permBits": int(role_doc.get("permBits", 1)),
                            "grantedAt": now,
                            "updatedAt": now,
                            **({"grantedBy": granted_by} if granted_by is not None else {}),
                        },
                    },
                    upsert=True,
                )
                if res.upserted_id is not None:
                    acl_added += 1

            u_res = db["users"].update_many({}, {"$set": state_updates})
            users_count = int(u_res.matched_count)
    except Exception as exc:  # noqa: BLE001
        return False, {}, f"同步技能全员权限失败：{type(exc).__name__}"

    summary = {"skills_count": len(skills), "acl_added": acl_added, "users_count": users_count}
    write_admin_op_log(engine, operator_email, "publish_skills_all_users", "LibreChat.skills", summary)
    return True, summary, f"已一键同步全部 {len(skills)} 套技能（新增公开 {acl_added} 条）并自动开启给全员 {users_count} 位用户"
