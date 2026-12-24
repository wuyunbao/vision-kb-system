"""管理员后台用户与权限管理辅助模块（读写 MongoDB LibreChat.users）。"""

from __future__ import annotations

from typing import Any

import httpx
from pymongo import MongoClient

ALLOWED_ROLES: tuple[str, ...] = ("USER", "ADMIN")


def list_users_structured(mongo_uri: str) -> list[dict[str, str]]:
    """查询 LibreChat 用户列表（结构化英文字段，供 REST API 使用）。"""
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        db = client.get_default_database()
        cursor = db["users"].find(
            {},
            {"email": 1, "name": 1, "username": 1, "role": 1, "createdAt": 1},
        ).sort("createdAt", -1)
        return [
            {
                "email": str(doc.get("email") or ""),
                "name": str(doc.get("name") or ""),
                "username": str(doc.get("username") or ""),
                "role": str(doc.get("role") or "USER"),
                "created_at": str(doc.get("createdAt") or "")[:19],
            }
            for doc in cursor
        ]


def list_users(mongo_uri: str) -> list[dict[str, Any]]:
    """查询 LibreChat 用户列表（仅返回非敏感字段）。"""
    return [
        {
            "邮箱": u["email"],
            "姓名": u["name"],
            "用户名": u["username"],
            "角色": u["role"],
            "创建时间": u["created_at"],
        }
        for u in list_users_structured(mongo_uri)
    ]


def update_user_role(mongo_uri: str, email: str, role: str) -> tuple[bool, str]:
    """更新指定邮箱用户的角色（USER / ADMIN）。"""
    if role not in ALLOWED_ROLES:
        return False, "角色仅支持 USER 或 ADMIN"
    cleaned_email = email.strip()
    if not cleaned_email:
        return False, "请选择用户邮箱"
    with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
        db = client.get_default_database()
        res = db["users"].update_one({"email": cleaned_email}, {"$set": {"role": role}})
    if res.matched_count == 0:
        return False, f"未找到用户 {cleaned_email}"
    return True, f"已将 {cleaned_email} 角色更新为 {role}"


def create_user_via_librechat(
    librechat_url: str,
    mongo_uri: str,
    email: str,
    name: str,
    username: str,
    password: str,
    role: str = "USER",
) -> tuple[bool, str]:
    """调用 LibreChat 注册接口创建用户，并按需设置为 ADMIN。"""
    if role not in ALLOWED_ROLES:
        return False, "角色仅支持 USER 或 ADMIN"
    if not email.strip() or not name.strip() or not password:
        return False, "邮箱、姓名与密码不能为空"
    if len(password) < 8:
        return False, "密码长度至少 8 位"

    payload = {
        "email": email.strip(),
        "name": name.strip(),
        "username": (username.strip() or email.strip().split("@")[0]),
        "password": password,
        "confirm_password": password,
    }
    try:
        with httpx.Client(timeout=15) as client:
            resp = client.post(f"{librechat_url.rstrip('/')}/api/auth/register", json=payload)
        if resp.status_code not in (200, 201):
            detail = ""
            try:
                detail = str(resp.json().get("message") or "")
            except ValueError:
                detail = resp.text[:200]
            return False, f"创建失败（HTTP {resp.status_code}）：{detail or '请检查邮箱是否重复'}"
    except httpx.RequestError:
        return False, "无法连接 LibreChat 服务，请检查容器状态"

    if role == "ADMIN":
        ok, msg = update_user_role(mongo_uri, email.strip(), "ADMIN")
        if not ok:
            return True, f"用户已创建，但升级管理员失败：{msg}"
    _enable_default_skills_for_user(mongo_uri, email.strip())
    return True, f"已成功创建用户 {email.strip()}（角色：{role}）"


def _enable_default_skills_for_user(mongo_uri: str, email: str) -> None:
    """为新创建用户自动开启库内全部内置视觉技能（写入 users.skillStates）。"""
    try:
        with MongoClient(mongo_uri, serverSelectionTimeoutMS=3000) as client:
            db = client.get_default_database()
            skill_ids = [
                str(doc["_id"])
                for doc in db["skills"].find({"name": {"$not": {"$regex": "^__deleted__"}}}, {"_id": 1})
            ]
            if skill_ids:
                updates = {f"skillStates.{sid}": True for sid in skill_ids}
                db["users"].update_one({"email": email}, {"$set": updates})
    except Exception:  # noqa: BLE001
        pass
