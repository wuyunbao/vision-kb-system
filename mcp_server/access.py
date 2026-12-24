"""服务端身份验证和导出文件授权。"""
import hmac
import os
from dataclasses import dataclass

import httpx
from fastapi import HTTPException, Request
from sqlalchemy import Engine, text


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
    if not isinstance(email, str) or "@" not in email:
        raise HTTPException(401, "账号缺少邮箱")
    return Principal(email.strip().lower(), data.get("role") == "ADMIN")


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
