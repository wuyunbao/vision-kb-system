"""管理员后台复核反哺、AI 归因分析、选型权重、术语词表与 Skill 配置服务层。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from kb_service import extract_document_text
from services import record_action, history_filter, safe_str, write_admin_op_log
from solution_text import solution_preview

TERMINOLOGY_PATH = Path(os.getenv("TERMINOLOGY_PATH", "/app/config/terminology_mapping.json"))
SKILLS_DIR = Path(os.getenv("SKILLS_DIR", "/app/skills"))


def extract_uploaded_text(filename: str, raw: bytes) -> str:
    """解析人工复核定稿方案（支持 .pdf / .docx / .pptx / .html / .md / .txt）。"""
    return extract_document_text(filename, raw)


@dataclass(frozen=True)
class ReviewSource:
    question: str
    category: str
    issue: str
    note: str
    content: str


def review_source(engine: Engine, log_id: int) -> ReviewSource | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, question, solution_category, issue_category, review_note, "
                "solution_json FROM audit_logs WHERE id = :id AND tool_name='render_and_export_solution' AND "
                + history_filter(engine)
            ),
            {"id": log_id},
        ).mappings().first()
    if not row:
        return None
    content = solution_preview(row["solution_json"], 3500)
    return ReviewSource(safe_str(row["question"]), safe_str(row["solution_category"]),
                        safe_str(row["issue_category"]), safe_str(row["review_note"]), content)


def review_audit_log(engine: Engine, operator_email: str, log_id: int, decision: str) -> tuple[bool, str]:
    if decision != "rejected":
        return False, "请先编辑正确知识并预览审核"
    with engine.begin() as conn:
        updated = conn.execute(text("UPDATE audit_logs SET review_status='rejected' "
                                    "WHERE id=:id AND review_status='pending'"), {"id": log_id})
        if updated.rowcount != 1:
            return False, "记录不存在或已复核"
        record_action(conn, operator_email, "reject_feedback", str(log_id), {})
    return True, "已驳回反哺，未修改人工标注"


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
