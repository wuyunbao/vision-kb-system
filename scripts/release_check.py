"""只读核对已解析的 Compose、Nginx 和小程序副本，不联网、不输出凭证。"""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit


def https(value: str, *, origin: bool = False) -> bool:
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
    except ValueError:
        return False
    if origin and (url.path or port is not None):
        return False
    if (url.scheme != "https" or url.username or url.password or url.query or url.fragment
            or "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)
            or host.endswith((".local", ".localhost", ".invalid", ".example"))):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


def validate(services: dict[str, Any], nginx: str, app: str) -> list[str]:
    problems = []
    for name in ("postgres", "lightrag", "librechat-mongodb", "embedding"):
        if services[name].get("ports"):
            problems.append(name + " 不应发布端口")
    for name in ("mcp_server", "librechat", "admin_panel", "sandpack-bundler", "sandpack-static"):
        ports = services[name].get("ports", [])
        if not ports or any(p.get("host_ip") not in ("127.0.0.1", "::1") for p in ports):
            problems.append(name + " 需限制为本机监听")
    chat = services["librechat"]["environment"]
    mcp = services["mcp_server"]["environment"]
    admin = services["admin_panel"]["environment"]
    base = chat.get("DOMAIN_CLIENT", "")
    if not https(base, origin=True) or chat.get("DOMAIN_SERVER") != base:
        problems.append("Web 对外域名")
    elif not re.search(r"server_name\s+" + re.escape(urlsplit(base).hostname) + r"\s*;", nginx):
        problems.append("Nginx 站点域名")
    if mcp.get("EXPORT_BASE_URL") != base + "/exports":
        problems.append("导出地址")
    if not re.search(r"""\bapiBase\s*:\s*['"]""" + re.escape(base) + """['"]""", app):
        problems.append("小程序 apiBase")
    if "authBase" in app and not re.search(r'''\bauthBase\s*:\s*['"]''' + re.escape(base) + '''['"]''', app):
        problems.append("小程序 authBase")
    if re.search(r"\buseMock\s*:\s*true", app):
        problems.append("小程序默认模拟模式")
    for key in ("SANDPACK_BUNDLER_URL", "SANDPACK_STATIC_BUNDLER_URL"):
        if not https(chat.get(key, "")):
            problems.append(key)
    if admin.get("ADMIN_AUTH_REQUIRED") != "true":
        problems.append("管理员认证")
    if any(k in chat for k in ("POSTGRES_PASSWORD", "VISION_MCP_DATABASE_URL", "DATABASE_URL")):
        problems.append("Web 容器不应载入数据库管理凭证")
    if "YOUR_DOMAIN" in nginx or "ssl_certificate_key" not in nginx:
        problems.append("证书配置")
    for service in ("librechat", "mcp_server", "admin_panel"):
        for port in services[service].get("ports", []):
            upstream = "http://127.0.0.1:" + str(port.get("published"))
            if not re.search(r"proxy_pass\s+" + re.escape(upstream) + r"[/;]", nginx):
                problems.append(service + " 反代端口")
    for path in ("/api/v1/", "/exports/", "/api/admin/", "/mcp"):
        if not re.search(r"location\s+" + re.escape(path) + r"\s*\{", nginx):
            problems.append("反代 " + path)
    return problems + credentials(services)


def credentials(services: dict[str, Any]) -> list[str]:
    mcp = services["mcp_server"]["environment"]
    chat = services["librechat"]["environment"]
    pg = services["postgres"]["environment"]
    problems = []
    for key in ("MCP_API_KEY", "VISION_MCP_IDENTITY_KEY"):
        if not mcp.get(key) or mcp[key] != chat.get(key):
            problems.append(key + " 缺失或不一致")
    if mcp.get("MCP_API_KEY") == mcp.get("VISION_MCP_IDENTITY_KEY"):
        problems.append("工具密钥和身份密钥必须独立")
    if not https(mcp.get("LLM_BASE_URL", "")) or not mcp.get("LLM_MODEL"):
        problems.append("模型服务配置")
    if not mcp.get("LLM_API_KEY") or "replace-with" in mcp["LLM_API_KEY"]:
        problems.append("模型凭证")
    if not pg.get("POSTGRES_PASSWORD") or "change_me" in pg["POSTGRES_PASSWORD"]:
        problems.append("数据库口令")
    dsn = urlsplit(mcp.get("DATABASE_URL", ""))
    if not dsn.username or not dsn.password or dsn.username == pg.get("POSTGRES_USER"):
        problems.append("MCP 数据库专用账号")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nginx", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    args = parser.parse_args()
    try:
        services = json.load(sys.stdin)["services"]
        issues = validate(services, args.nginx.read_text(), args.app.read_text())
    except (KeyError, TypeError, AttributeError, OSError, ValueError):
        print("配置缺失或格式不正确，未完成核验")
        return 2
    for item in issues:
        print("待处理", item)
    print("静态配置检查完成，待处理项", len(issues))
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
