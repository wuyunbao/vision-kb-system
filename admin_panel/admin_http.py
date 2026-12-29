"""统一校验原生后台的管理员身份。"""
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from services import verify_librechat_jwt


def _ok(data: Any = None, message: str = "ok") -> JSONResponse:
    return JSONResponse({"code": 0, "message": message, "data": data})


def _err(message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"code": status_code, "message": message, "data": None}, status_code=status_code)


def _require_admin(request: Request) -> tuple[str | None, JSONResponse | None]:
    auth_header = request.headers.get("authorization") or ""
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    ok, email = verify_librechat_jwt(token)
    if not ok:
        return None, _err("需要管理员（ADMIN）身份登录态，请刷新 LibreChat 后重试", 401)
    return email, None
