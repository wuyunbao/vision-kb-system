"""管理员后台用户与权限管理辅助模块（固定唯一用户名 + 密码机制，直接读写 MongoDB LibreChat.users）。"""

from __future__ import annotations

import httpx
from secrets import token_hex
import re
from datetime import datetime, timezone
from typing import Any

import bcrypt
from bson import ObjectId
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

ALLOWED_ROLES: tuple[str, ...] = ("USER", "ADMIN")
INTERNAL_EMAIL_DOMAIN = "visionkb.local"
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


def format_display_username(email: str, username: str = "") -> str:
    """提取固定唯一用户名用于前端/后台无歧义展示。"""
    u = (username or "").strip()
    if u:
        return u
    e = (email or "").strip()
    if e.lower().endswith(f"@{INTERNAL_EMAIL_DOMAIN}"):
        return e.split("@", 1)[0]
    return e


def normalize_fixed_account(raw_username: str, raw_email: str = "") -> tuple[str, str, str | None]:
    """将输入统一归一为 (fixed_username, canonical_email, error_message)。"""
    candidate = (raw_username or "").strip()
    if not candidate and raw_email.strip():
        e = raw_email.strip().lower()
        if e.endswith(f"@{INTERNAL_EMAIL_DOMAIN}"):
            candidate = e.split("@", 1)[0]
        elif "@" in e:
            uname = re.sub(r"[^a-zA-Z0-9_.-]", "_", e.split("@", 1)[0])[:32]
            return uname or "user", e, None
        else:
            candidate = e
    if "@" in candidate:
        e = candidate.lower()
        if e.endswith(f"@{INTERNAL_EMAIL_DOMAIN}"):
            candidate = e.split("@", 1)[0]
        else:
            uname = re.sub(r"[^a-zA-Z0-9_.-]", "_", e.split("@", 1)[0])[:32]
            return uname or "user", e, None

    if not USERNAME_RE.match(candidate):
        return "", "", "用户名需为 3～32 位字母、数字、下划线(_)、点(.)或连字符(-)"
    fixed = candidate.lower()
    return fixed, f"{fixed}@{INTERNAL_EMAIL_DOMAIN}", None


def list_users_structured(mongo_uri: str) -> list[dict[str, str]]:
    """查询 LibreChat 用户列表（统一返回固定唯一 username 字段）。"""
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        db = client.get_default_database()
        cursor = db["users"].find(
            {},
            {"email": 1, "name": 1, "username": 1, "role": 1, "createdAt": 1},
        ).sort("createdAt", -1)
        items: list[dict[str, str]] = []
        for doc in cursor:
            email = str(doc.get("email") or "")
            raw_u = str(doc.get("username") or "")
            disp_u = format_display_username(email, raw_u)
            items.append({
                "email": email,
                "username": disp_u,
                "name": disp_u,
                "role": str(doc.get("role") or "USER"),
                "created_at": str(doc.get("createdAt") or "")[:19],
            })
        return items


def list_users(mongo_uri: str) -> list[dict[str, Any]]:
    return [
        {"用户名": u["username"], "内部标识": u["email"], "角色": u["role"], "创建时间": u["created_at"]}
        for u in list_users_structured(mongo_uri)
    ]


def update_user_role(mongo_uri: str, account: str, role: str) -> tuple[bool, str]:
    """按固定用户名或内部邮箱更新角色（USER / ADMIN）。"""
    if role not in ALLOWED_ROLES:
        return False, "角色仅支持 USER 或 ADMIN"
    cleaned = account.strip().lower()
    if not cleaned:
        return False, "请指定目标用户名"
    target_email = cleaned if "@" in cleaned else f"{cleaned}@{INTERNAL_EMAIL_DOMAIN}"
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        db = client.get_default_database()
        res = db["users"].update_one(
            {"$or": [{"email": target_email}, {"username": cleaned}]},
            {"$set": {"role": role}},
        )
    if res.matched_count == 0:
        return False, f"未找到用户 {account}"
    disp = format_display_username(target_email)
    return True, f"已将用户「{disp}」角色更新为 {role}"


def create_user_via_librechat(
    librechat_url: str,
    mongo_uri: str,
    email: str = "",
    name: str = "",
    username: str = "",
    password: str = "",
    role: str = "USER",
) -> tuple[bool, str]:
    """管理员直接创建固定用户名账号（写入 MongoDB $2a$10$ bcrypt 哈希，不受 ALLOW_REGISTRATION=false 限制）。"""
    _ = (librechat_url, name)
    if role not in ALLOWED_ROLES:
        return False, "角色仅支持 USER 或 ADMIN"
    if len(password or "") < 8:
        return False, "初始密码长度至少 8 位"

    if not mongo_uri:
        return False, "无法核实账号归属，请检查用户库配置"
    if "@" in email and not email.lower().endswith("@" + INTERNAL_EMAIL_DOMAIN) and name.strip():
        return _register_email(librechat_url, mongo_uri, email, name, username, password, role)
    if len(password.encode("utf-8")) > 72:
        return False, "密码过长"
    try:
        return _create_fixed(mongo_uri, email, username, password, role)
    except PyMongoError:
        return False, "无法创建用户，请核对账号和数据库状态"


def _create_fixed(mongo_uri: str, email: str, username: str, password: str, role: str) -> tuple[bool, str]:
    fixed_username, canonical_email, err = normalize_fixed_account(username, email)
    if err:
        return False, err

    pw_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=10, prefix=b"2a")).decode("utf-8")
    now = datetime.now(timezone.utc)

    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        db = client.get_default_database()
        existing = db["users"].find_one(
            {"$or": [{"email": canonical_email}, {"username": fixed_username}]},
            {"_id": 1},
        )
        if existing:
            return False, f"用户名「{fixed_username}」已存在，用户名全局唯一不可重复"

        skill_ids = [
            str(doc["_id"])
            for doc in db["skills"].find({"name": {"$not": {"$regex": "^__deleted__"}}}, {"_id": 1})
        ]
        skill_states = {sid: True for sid in skill_ids}
        email_parts = [p for p in re.split(r"[@.]", canonical_email) if p]

        db["users"].insert_one({
            "name": fixed_username,
            "username": fixed_username,
            "email": canonical_email,
            "emailVerified": True,
            "password": pw_hash,
            "avatar": None,
            "provider": "local",
            "role": role,
            "plugins": [],
            "twoFactorEnabled": False,
            "termsAccepted": True,
            "termsAcceptedAt": now,
            "personalization": {"memories": True, "statefulCodeEnvironment": "user", "_id": ObjectId()},
            "pinnedOrder": [],
            "backupCodes": [],
            "refreshToken": [],
            "favorites": [],
            "skillStates": skill_states,
            "createdAt": now,
            "updatedAt": now,
            "nameTokens": [fixed_username],
            "emailTokens": [canonical_email, *email_parts],
            "usernameTokens": [fixed_username],
            "__v": 0,
        })
    return True, f"已创建固定用户名账号「{fixed_username}」（角色：{role}）"


def _register_email(librechat_url: str, mongo_uri: str, email: str, name: str, username: str,
                    password: str, role: str) -> tuple[bool, str]:
    address = email.strip().lower()
    display = name.strip()
    if not 3 <= len(display) <= 80:
        return False, "姓名长度应为 3 至 80 个字符"
    if not mongo_uri:
        return False, "无法核实账号归属，请检查用户库配置"
    # 原生注册对重复邮箱同样返回成功。用一次性显示名关联本次写入，不按邮箱认领账号。
    marker = "Pending-" + token_hex(16)
    payload = {
        "email": address, "name": marker,
        "username": username.strip() or address.split("@")[0],
        "password": password, "confirm_password": password,
    }
    try:
        with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
            db = client.get_default_database()
            if db.users.find_one({"email": address}, {"_id": 1}):
                return False, "邮箱已存在，请在用户列表中管理现有账号"
            with httpx.Client(timeout=15) as http:
                resp = http.post(f"{librechat_url.rstrip('/')}/api/auth/register", json=payload)
            if resp.status_code not in (200, 201):
                return False, f"注册未通过（HTTP {resp.status_code}），请核对注册设置及输入"
            if not _finalize_user(db, address, marker, display, role):
                return False, "未能确认本次创建及角色，请刷新用户列表核对后再操作"
    except httpx.RequestError:
        return False, "注册结果未知，请检查 LibreChat 并刷新用户列表"
    except PyMongoError:
        return False, "账号或权限写入未确认，请刷新用户列表核对"
    return True, f"已成功创建用户 {address}（角色：{role}）"


def _finalize_user(db: Database, email: str, marker: str, display: str, role: str) -> bool:
    """仅初始化本次注册的本地普通账号。并发角色变更或记录替换时拒绝覆盖。"""
    match = {"email": email, "provider": "local", "name": marker, "role": "USER"}
    user = db.users.find_one(match, {"_id": 1})
    if not user:
        return False
    updates: dict[str, Any] = {"name": display, "role": role}
    for skill in db.skills.find({"name": {"$not": {"$regex": "^__deleted__"}}}, {"_id": 1}):
        updates[f"skillStates.{skill['_id']}"] = True
    result = db.users.update_one({**match, "_id": user["_id"]}, {"$set": updates})
    return result.acknowledged and result.modified_count == 1
