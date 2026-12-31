"""管理员后台用户与权限管理辅助模块（读写 MongoDB LibreChat.users）。"""

from __future__ import annotations

from secrets import token_hex
from typing import Any

import httpx
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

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
