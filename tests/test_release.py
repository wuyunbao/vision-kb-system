"""上线前的只读配置检查。用合成数据验证通过与阻断路径。"""
from pathlib import Path
import sys
from secrets import token_hex

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_check import https, validate


def test_deployment_checks() -> None:
    assert not https("http://localhost", origin=True)
    assert not https("https://user:secret@site.example.org", origin=True)
    assert not https("https://site.example.org/path", origin=True)
    assert not https("https://127.0.0.1", origin=True)
    domain = "trial.example.org"
    base = "https://" + domain
    nginx = (ROOT / "deploy/nginx-vision-kb.conf").read_text().replace("YOUR_DOMAIN", domain)
    ports = {"librechat": "3080", "mcp_server": "8000", "admin_panel": "8501",
             "sandpack-static": "3091", "sandpack-bundler": "3090"}
    services = {k: {"ports": [{"host_ip": "127.0.0.1", "published": port}]} for k, port in ports.items()}
    services.update({k: {} for k in ("postgres", "lightrag", "embedding", "librechat-mongodb")})
    auth = {"MCP_API_KEY": token_hex(), "VISION_MCP_IDENTITY_KEY": token_hex()}
    services["postgres"]["environment"] = {"POSTGRES_PASSWORD": token_hex(), "POSTGRES_USER": "owner"}
    services["admin_panel"]["environment"] = {"ADMIN_AUTH_REQUIRED": "true"}
    services["librechat"]["environment"] = dict(auth, DOMAIN_CLIENT=base, DOMAIN_SERVER=base,
        SANDPACK_BUNDLER_URL="https://bundler.example.org", SANDPACK_STATIC_BUNDLER_URL="https://static.example.org")
    services["mcp_server"]["environment"] = dict(auth, EXPORT_BASE_URL=base + "/exports",
        DATABASE_URL="postgresql://app:" + token_hex() + "@postgres/demo", LLM_MODEL="test",
        LLM_API_KEY=token_hex(), LLM_BASE_URL="https://llm.example.org/v1")
    app = "apiBase: '" + base + "'"
    assert validate(services, nginx, app) == []
    services["mcp_server"]["environment"]["VISION_MCP_IDENTITY_KEY"] = auth["MCP_API_KEY"]
    services["librechat"]["environment"]["POSTGRES_PASSWORD"] = token_hex()
    services["postgres"]["ports"] = [{"host_ip": "0.0.0.0"}]
    services["admin_panel"]["ports"][0]["published"] = "9999"
    problems = validate(services, nginx, "")
    assert len(problems) >= 5 and not any(auth["MCP_API_KEY"] in message for message in problems)
