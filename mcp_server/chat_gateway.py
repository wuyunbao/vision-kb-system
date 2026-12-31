"""Web 与微信小程序统一对话网关及双端历史会话同步模块。

职责：
- 组装持久化 Skill 系统提示词并调用商业大模型（OpenAI 兼容接口）；
- 将小程序/Web 端通过 /api/v1/vision/chat 发起的对话持久化到 MongoDB（vision_unified_conversations），
  并与 LibreChat 的 conversations 集合合并查询，实现同一账号体系下的双端历史归集。
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from feasibility import RequirementInput, detect_out_of_scope_text, evaluate_feasibility

SKILLS_DIR = Path(os.getenv("SKILLS_DIR", str(Path(__file__).resolve().parent.parent / "skills")))


def _load_master_prompt() -> str:
    skill_file = SKILLS_DIR / "vision-solution-generator" / "SKILL.md"
    if not skill_file.is_file():
        return (
            "你是专注于工业机器视觉选型与方案设计的智能助手。仅回答工业机器视觉问题；"
            "非视觉/库外品牌/具体单价必须拒答；核心参数不足时必须先追问，禁止编造默认值。"
        )
    text = skill_file.read_text(encoding="utf-8")
    return re.sub(r"^---\n.*?\n---\n+", "", text, flags=re.DOTALL).strip()


def _format_user_message(message: str, structured_params: dict[str, Any] | None) -> str:
    if not structured_params:
        return message.strip()
    lines = [message.strip(), "", "【结构化需求参数】"]
    for key, val in structured_params.items():
        if val is not False and val not in (None, "", []):
            lines.append(f"- {key}: {val}")
    return "\n".join(lines)


def run_unified_chat(
    message: str,
    user_id: str,
    client_type: str,
    conversation_id: str | None = None,
    structured_params: dict[str, Any] | None = None,
    requirement: RequirementInput | None = None,
) -> dict[str, Any]:
    """执行统一对话并落库至 MongoDB，实现 Web/小程序双端会话归集。"""
    conv_id = (conversation_id or "").strip() or f"conv_{uuid.uuid4().hex[:12]}"
    if conversation_id and not _load_recent_messages(conv_id, user_id, limit=1):
        from fastapi import HTTPException
        raise HTTPException(404, "会话不存在或无法续聊")
    params = dict(structured_params or {})
    blocked = detect_out_of_scope_text(message)
    if requirement is not None and blocked is None:
        params["requirement"] = requirement.model_dump(exclude_unset=True)
        verdict = evaluate_feasibility(requirement)
        if not verdict.allow_selection:
            blocked = verdict
        else:
            params["feasibility"] = verdict.model_dump()
    user_content = _format_user_message(message, params)
    if blocked is not None:
        refusal = f"**{blocked.title}**\n\n- " + "\n- ".join(blocked.reasons + blocked.follow_up_questions)
        if blocked.alternatives:
            refusal += "\n\n**可行替代建议**：" + "；".join(blocked.alternatives)
        _save_turn(conv_id, user_id, client_type, message[:40], user_content, refusal)
        return {
            "conversation_id": conv_id,
            "client_type": client_type,
            "reply_markdown": refusal,
            "model": "deterministic-guardrail",
            "verdict": blocked.verdict,
            "degraded": False,
        }

    history = _load_recent_messages(conv_id, user_id)

    try:
        reply = consult(user_content, history)
    except RuntimeError:
        _save_turn(conv_id, user_id, client_type, message[:40], user_content, "模型暂不可用，请稍后再试。")
        return dict(conversation_id=conv_id, client_type=client_type, reply_markdown="模型暂不可用，请稍后再试。",
                    model=os.getenv("LLM_MODEL") or "deepseek-flash", degraded=True)
    _save_turn(conv_id, user_id, client_type, message[:40], user_content, reply)
    return dict(conversation_id=conv_id, client_type=client_type, reply_markdown=reply,
                model=os.getenv("LLM_MODEL") or "deepseek-flash", degraded=False)


def consult(user_content: str, history: list[dict[str, str]]) -> str:
    policy = "本接口仅处理咨询和需求澄清，不能查库、出具正式型号、BOM 或生成下载链接。正式选型和导出需经 MCP 复核。"
    messages = [{"role": "system", "content": _load_master_prompt() + "\n" + policy},
                *history, {"role": "user", "content": user_content}]
    return complete(messages)


class ExtractionError(RuntimeError):
    """仅携带可公开的抽取失败原因。"""


def complete(messages: list[dict[str, str]], *, extract: bool = False) -> str:
    base_url = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
    api_key = (os.getenv("LLM_API_KEY") or "").strip()
    model = os.getenv("LLM_MODEL") or "deepseek-flash"
    if not base_url or not api_key or "replace-with" in api_key:
        raise RuntimeError("模型暂不可用")
    try:
        options: dict[str, Any] = {}
        if extract and model.startswith("deepseek-"):
            options = dict(response_format={"type": "json_object"}, thinking={"type": "disabled"})
        with httpx.Client(timeout=90.0) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model, "temperature": 0.1, "messages": messages, **options},
            )
        resp.raise_for_status()
        choice = resp.json()["choices"][0]
        if extract and choice.get("finish_reason") == "length":
            raise ExtractionError("需求解析结果被截断，请按工位分段补充。")
        reply = choice["message"]["content"]
        if extract and (not isinstance(reply, str) or not reply.strip()):
            raise ExtractionError("模型未返回需求内容，请重试。")
        if not reply.strip():
            raise ValueError
        return reply.strip()
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, AttributeError):
        raise RuntimeError("模型未返回有效答复") from None


def _mongo_db() -> Any | None:
    uri = (os.getenv("MONGO_URI") or "").strip()
    if not uri:
        return None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=2500)
        return client, client.get_default_database()
    except (ValueError, PyMongoError):
        raise HTTPException(503, "会话服务暂不可用") from None


def _load_recent_messages(conv_id: str, user_id: str, limit: int = 8) -> list[dict[str, str]]:
    conn = _mongo_db()
    if conn is None:
        return []
    client, db = conn
    try:
        doc = db["vision_unified_conversations"].find_one({"conversation_id": conv_id, "user_id": user_id}, {"messages": 1})
        if not doc or not isinstance(doc.get("messages"), list):
            return []
        recent = doc["messages"][-limit:]
        return [{"role": str(m["role"]), "content": str(m["content"])} for m in recent if "role" in m and "content" in m]
    except Exception:  # noqa: BLE001
        return []
    finally:
        client.close()


def _save_turn(conv_id: str, user_id: str, client_type: str, title: str, user_text: str, assistant_text: str) -> None:
    conn = _mongo_db()
    if conn is None:
        return
    client, db = conn
    now = datetime.now(timezone.utc).isoformat()
    try:
        db["vision_unified_conversations"].update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$setOnInsert": {"conversation_id": conv_id, "user_id": user_id, "title": title, "created_at": now},
                "$set": {"client_type": client_type, "updated_at": now},
                "$addToSet": {"clients": client_type},
                "$push": {
                    "messages": {
                        "$each": [
                            {"role": "user", "content": user_text, "created_at": now},
                            {"role": "assistant", "content": assistant_text, "created_at": now},
                        ]
                    }
                },
            },
            upsert=True,
        )
    except Exception:  # noqa: BLE001
        pass
    finally:
        client.close()


def _history_order(row: dict[str, Any]) -> tuple[datetime, str]:
    try:
        dt = datetime.fromisoformat(row["updated_at"])
    except ValueError:
        dt = datetime.min
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc), row["conversation_id"])


def list_unified_conversations(user_id: str, client_type: str | None, limit: int = 20) -> list[dict[str, Any]]:
    """合并查询小程序统一会话集合与 LibreChat Web 会话集合，实现同账号双端归集。"""
    conn = _mongo_db()
    if conn is None:
        raise HTTPException(503, "会话服务暂不可用") from None
    client, db = conn
    items: list[dict[str, Any]] = []
    try:
        # 1) 小程序/API 统一会话
        q1: dict[str, Any] = {"user_id": user_id}
        if client_type:
            q1["$or"] = [{"client_type": client_type}, {"clients": client_type}]
        for doc in db["vision_unified_conversations"].find(q1, {"messages": 0}).sort("updated_at", -1).limit(limit):
            items.append(
                {
                    "conversation_id": doc.get("conversation_id"), "can_continue": True,
                    "solution_id": doc.get("solution_id"),
                    "title": doc.get("title") or "未命名会话",
                    "user_id": doc.get("user_id") or "",
                    "client_type": doc.get("client_type") or "miniprogram",
                    "updated_at": str(doc.get("updated_at") or ""),
                    "clients": doc.get("clients") or [doc.get("client_type") or "miniprogram"],
                }
            )
        # 2) LibreChat Web 原生会话（按 email 映射到 LibreChat user _id）
        if client_type in (None, "", "web"):
            lc_user_ids: list[str] = []
            if user_id:
                user_doc = db["users"].find_one({"email": user_id}, {"_id": 1})
                if user_doc:
                    lc_user_ids.append(str(user_doc["_id"]))
            q2: dict[str, Any] = {"user": {"$in": lc_user_ids}}
            for doc in db["conversations"].find(q2, {"conversationId": 1, "title": 1, "updatedAt": 1}).sort("updatedAt", -1).limit(limit):
                items.append(
                    {
                        "conversation_id": doc.get("conversationId"), "can_continue": False,
                        "title": doc.get("title") or "Web 对话",
                        "user_id": user_id or "",
                        "client_type": "web",
                        "updated_at": str(doc.get("updatedAt") or ""),
                        "clients": ["web"],
                    }
                )
        unique = {row["conversation_id"]: row for row in reversed(items) if row["conversation_id"]}
        return sorted(unique.values(), key=_history_order, reverse=True)[:limit]
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "会话服务暂不可用") from None
    finally:
        client.close()


def get_unified_conversation_detail(conv_id: str, user_id: str) -> dict[str, Any] | None:
    """按 conversation_id 读取单条会话完整消息（自动兼容小程序会话与 LibreChat Web 会话）。"""
    conn = _mongo_db()
    if conn is None:
        raise HTTPException(503, "会话服务暂不可用")
    client, db = conn
    try:
        doc = db["vision_unified_conversations"].find_one({"conversation_id": conv_id, "user_id": user_id}, {"_id": 0})
        if doc:
            fields = ("conversation_id", "title", "user_id", "client_type", "created_at",
                      "updated_at", "messages", "revision", "solution_id", "status")
            pending = bool((doc.get("selection") or {}).get("pending"))
            return {k: doc[k] for k in fields if k in doc} | {
                "can_continue": True, "pending_confirmation": pending,
            }
        owner = db["users"].find_one({"email": user_id}, {"_id": 1})
        if not owner:
            return None
        lc_convo = db["conversations"].find_one({"conversationId": conv_id, "user": str(owner["_id"])}, {"_id": 0, "conversationId": 1, "title": 1, "updatedAt": 1})
        if not lc_convo:
            return None
        msgs = list(
            db["messages"]
            .find({"conversationId": conv_id, "user": str(owner["_id"])}, {"_id": 0, "isCreatedByUser": 1, "text": 1, "createdAt": 1})
            .sort("createdAt", 1)
        )
        return {
            "conversation_id": conv_id, "can_continue": False,
            "title": lc_convo.get("title") or "Web 对话",
            "client_type": "web",
            "updated_at": str(lc_convo.get("updatedAt") or ""),
            "messages": [
                {
                    "role": "user" if m.get("isCreatedByUser") else "assistant",
                    "content": m.get("text") or "",
                    "created_at": str(m.get("createdAt") or ""),
                }
                for m in msgs
            ],
        }
    except Exception:
        raise HTTPException(503, "会话读取失败") from None
    finally:
        client.close()
