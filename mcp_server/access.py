"""服务端身份验证和导出文件授权。"""
import hmac
import re
import os
import time
from dataclasses import dataclass

import httpx
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from fastapi import HTTPException, Request
from sqlalchemy import Engine, text

_ROLE_CACHE: dict[str, tuple[float, str]] = {}
_ROLE_TTL_SECONDS = 30.0


@dataclass(frozen=True)
class Principal:
    email: str
    admin: bool = False


def trusted_email(request: Request) -> str:
    key = os.getenv("VISION_MCP_IDENTITY_KEY", "").strip()
    supplied = request.headers.get("x-vision-identity-key", "")
    if not key or key == os.getenv("MCP_API_KEY") or not hmac.compare_digest(key.encode(), supplied.encode()):
        return ""
    email = request.headers.get("x-user-email", "").strip().lower()
    return email if "@" in email else ""


def _lookup_role_from_mongo(email: str) -> str:
    """从 LibreChat MongoDB users 集合核实真实角色（30 秒缓存，故障时 fail-closed 返回 USER）。"""
    mongo_uri = (os.getenv("MONGO_URI") or "").strip()
    if not mongo_uri or not email:
        return "USER"
    now = time.monotonic()
    cached = _ROLE_CACHE.get(email)
    if cached and cached[0] > now:
        return cached[1]
    role = "USER"
    try:
        from pymongo import MongoClient

        with MongoClient(mongo_uri, serverSelectionTimeoutMS=1500) as client:
            doc = client.get_default_database()["users"].find_one({"email": email}, {"role": 1})
            if doc and str(doc.get("role") or "").upper() == "ADMIN":
                role = "ADMIN"
    except Exception:  # noqa: BLE001 - 鉴权降级严禁提权
        role = "USER"
    _ROLE_CACHE[email] = (now + _ROLE_TTL_SECONDS, role)
    return role


def resolve_mcp_role(request: Request, verified_email: str) -> str:
    """解析受信任 MCP 调用方角色：禁止借请求头提权至 ADMIN，允许受信任请求主动降级至 USER。"""
    if not verified_email:
        return "USER"
    requested = request.headers.get("x-vision-user-role", "").strip().upper()
    if requested == "USER":
        return "USER"
    return _lookup_role_from_mongo(verified_email)


def current_user(request: Request) -> Principal:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer ") or not auth[7:].strip():
        raise HTTPException(401, "请先登录")
    base = os.getenv("LIBRECHAT_INTERNAL_URL", "").rstrip("/")
    if not base:
        raise HTTPException(503, "登录服务未配置")
    try:
        response = httpx.get(f"{base}/api/user", headers={"Authorization": auth},
                             follow_redirects=False, timeout=8)
        if response.status_code != 200:
            raise HTTPException(401, "登录凭证无效")
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "登录验证服务暂不可用") from exc
    email = data.get("email") if isinstance(data, dict) else None
    role = data.get("role") if isinstance(data, dict) else None
    if (not isinstance(email, str) or not re.fullmatch(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+", email.strip())
            or not isinstance(role, str) or role not in ("USER", "ADMIN")):
        raise HTTPException(401, "登录身份不完整")
    email = email.strip().lower()
    admin = role == "ADMIN"
    # LibreChat 可启用用户缓存，管理员能力不能沿用缓存中的旧角色。
    if admin and (uri := os.getenv("MONGO_URI")):
        try:
            with MongoClient(uri, timeoutMS=2500) as client:
                users = client.get_default_database()["users"]
                admin = bool(users.find_one({"email": email, "role": "ADMIN"}, {"_id": 1}))
        except (PyMongoError, ValueError):
            raise HTTPException(503, "角色验证暂不可用") from None
    return Principal(email, admin)


def can_download(engine: Engine | None, user: Principal, filename: str) -> bool:
    if engine is None:
        raise HTTPException(503, "无法验证文件归属")
    sql = text("""
        SELECT 1 FROM audit_logs a
        WHERE tool_name = 'render_and_export_solution'
          AND (:admin OR lower(user_email) = :email)
          AND EXISTS (
            SELECT 1 FROM jsonb_each_text(a.solution_json) AS f
            WHERE f.key IN ('html_url', 'docx_url', 'xlsx_url', 'pptx_url')
              AND right(f.value, length(:suffix)) = :suffix
          ) LIMIT 1
    """)
    with engine.connect() as conn:
        return bool(conn.scalar(sql, dict(admin=user.admin, email=user.email, suffix="/" + filename)))


def is_mcp_authorized(request: Request, expected_key: str) -> bool:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token and hmac.compare_digest(token, expected_key):
            return True
    api_key = request.headers.get("x-api-key", "").strip()
    return bool(api_key) and hmac.compare_digest(api_key, expected_key)
