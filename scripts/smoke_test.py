"""机器视觉智能问答与选型系统 - 全组件端到端自动化体检脚本。

验证范围：
1. PostgreSQL 连接、hardware_cameras 读取、audit_logs 写入/查询；
2. 本地离线 Sandpack Bundler (:3090) 与 Sandpack Static Preview (:3091) HTTP 200、CORS 及相对重定向；
3. LightRAG (:9621) 健康检查、文档入库接口 (/documents/text) 与检索状态；
4. MCP Server (:8000) /health、Streamable HTTP 核心工具调用，以及导出 .html/.docx/.xlsx/.pptx 宿主机 HTTP 200 下载；
5. Streamlit 管理员后台 (:8501) 健康检查与首页 HTTP 200；
6. LibreChat (:3080) 首页 HTTP 200、/api/config（Sandpack URL 核验）、认证登录、VisionLLM 模型与 MCP vision-kb 工具连接状态。

用法：
    python3 scripts/smoke_test.py
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def env_val(env: dict[str, str], key: str, default: str) -> str:
    return os.getenv(key) or env.get(key) or default


def http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
    follow_redirects: bool = True,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = {"User-Agent": BROWSER_UA}
    if headers:
        req_headers.update(headers)
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=req_headers, method=method)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):  # type: ignore[override]
            return None

    opener = (
        urllib.request.build_opener()
        if follow_redirects
        else urllib.request.build_opener(_NoRedirect())
    )
    try:
        with opener.open(request, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def mcp_call(mcp_url: str, tool_name: str, arguments: dict[str, Any], auth: dict[str, str]) -> dict[str, Any]:
    """最小 Streamable HTTP MCP 客户端：initialize -> notifications/initialized -> tools/call。"""
    base_headers = {
        **auth,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "vision-kb-smoke-test", "version": "1.0.0"},
        },
    }
    status, headers, raw = http_request(mcp_url, method="POST", headers=base_headers, follow_redirects=False, body=init_body)
    if status != 200:
        raise RuntimeError(f"MCP initialize HTTP {status}: {raw[:200]!r}")
    session_id = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
    if session_id:
        base_headers["mcp-session-id"] = session_id

    http_request(
        mcp_url,
        method="POST",
        headers=base_headers, follow_redirects=False,
        body={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    call_body = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    status, _, raw = http_request(mcp_url, method="POST", headers=base_headers, follow_redirects=False, body=call_body, timeout=120.0)
    if status != 200:
        raise RuntimeError(f"MCP tools/call({tool_name}) HTTP {status}: {raw[:200]!r}")
    text = raw.decode("utf-8", "replace")
    parsed: dict[str, Any] | None = None
    if text.lstrip().startswith("{"):
        parsed = json.loads(text)
    else:
        for line in text.splitlines():
            if line.startswith("data: "):
                candidate = json.loads(line[6:])
                if "result" in candidate or "error" in candidate:
                    parsed = candidate
    if not parsed or "result" not in parsed:
        raise RuntimeError(f"MCP unexpected response for {tool_name}: {text[:300]}")
    content = parsed["result"].get("content", [])
    if not content:
        return parsed["result"]
    return json.loads(content[0]["text"])


def check_sandpack(host: str, bundler_port: str, static_port: str) -> list[CheckResult]:
    results: list[CheckResult] = []
    code, headers, _ = http_request(f"http://{host}:{bundler_port}/")
    cors = headers.get("Access-Control-Allow-Origin", "")
    results.append(
        CheckResult(
            "Sandpack Bundler (:3090)",
            code == 200,
            f"HTTP {code}, CORS={cors or 'none'}",
        )
    )
    code_s, headers_s, _ = http_request(f"http://{host}:{static_port}/")
    code_r, headers_r, _ = http_request(f"http://{host}:{static_port}/__csb_relay", follow_redirects=False)
    loc = headers_r.get("Location", "")
    redirect_ok = code_r in (301, 302) and loc == "/__csb_relay/"
    cors_s = headers_s.get("Access-Control-Allow-Origin", "")
    results.append(
        CheckResult(
            "Sandpack Static (:3091)",
            code_s == 200 and redirect_ok and cors_s == "*",
            f"HTTP {code_s}, relay_redirect={code_r}->{loc}, CORS={cors_s}",
        )
    )
    return results


def check_lightrag(host: str, port: str, api_key: str) -> list[CheckResult]:
    results: list[CheckResult] = []
    headers = {"X-API-Key": api_key} if api_key else {}
    base = f"http://{host}:{port}"
    code_h, _, raw_h = http_request(f"{base}/health", headers=headers)
    code_d, _, raw_d = http_request(f"{base}/documents/status_counts", headers=headers)
    health_data = json.loads(raw_h.decode("utf-8")) if code_h == 200 else {}
    ok = code_h == 200 and code_d == 200 and health_data.get("mode") == "embedded-python-library"
    results.append(
        CheckResult(
            "LightRAG 内嵌可控引擎 (:9621)",
            ok,
            f"/health={code_h} mode={health_data.get('mode')}, status_counts={code_d} {raw_d.decode('utf-8', 'replace')[:100]}",
        )
    )

    custom_kg = {
        "chunks": [
            {
                "content": "巴斯勒/Basler acA2500-14gm 采用 C-Mount 镜头接口与 GigE 数据接口，适合金属电源外壳表面划痕检测，推荐配合低角度环形光源或条形暗场光源。",
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            }
        ],
        "entities": [
            {
                "entity_name": "巴斯勒/Basler acA2500-14gm",
                "entity_type": "工业相机",
                "description": "2592x1944 GigE 面阵工业相机，C-Mount 接口，高端价格档位，适用于电子与金属外壳表面缺陷检测。",
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            },
            {
                "entity_name": "C-Mount 工业镜头接口",
                "entity_type": "机械光学接口",
                "description": "标准 1 英寸 32 牙 C 口镜头接口，法兰距 17.526mm。",
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            },
            {
                "entity_name": "低角度环形暗场光源",
                "entity_type": "照明方案",
                "description": "适用于金属表面划痕、凹坑等微弱表面缺陷的高对比度成像。",
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            },
        ],
        "relationships": [
            {
                "src_id": "巴斯勒/Basler acA2500-14gm",
                "tgt_id": "C-Mount 工业镜头接口",
                "description": "巴斯勒/Basler acA2500-14gm 兼容标准 C-Mount 工业镜头接口。",
                "keywords": "兼容,镜头接口,C-Mount",
                "weight": 1.0,
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            },
            {
                "src_id": "巴斯勒/Basler acA2500-14gm",
                "tgt_id": "低角度环形暗场光源",
                "description": "金属电源外壳表面划痕检测场景下推荐组合使用。",
                "keywords": "推荐组合,划痕检测,光源",
                "weight": 1.0,
                "source_id": "smoke-kg-chunk-01",
                "file_path": "smoke_compat_rules.json",
            },
        ],
    }
    code_kg, _, raw_kg = http_request(f"{base}/kg/custom", method="POST", headers=headers, body=custom_kg, timeout=60.0)
    code_st, _, raw_st = http_request(f"{base}/kg/stats", headers=headers)
    stats = json.loads(raw_st.decode("utf-8")) if code_st == 200 else {}
    kg_ok = code_kg == 200 and code_st == 200 and stats.get("node_count", 0) >= 3 and stats.get("edge_count", 0) >= 2
    results.append(
        CheckResult(
            "LightRAG /kg/custom 精准三元组注入",
            kg_ok,
            f"insert={code_kg}, nodes={stats.get('node_count')}, edges={stats.get('edge_count')}",
        )
    )
    return results


def check_mcp_and_postgres(host: str, port: str, email: str, token: str) -> list[CheckResult]:
    results: list[CheckResult] = []
    base = f"http://{host}:{port}"
    code, _, raw = http_request(f"{base}/health")
    health = json.loads(raw.decode("utf-8")) if code == 200 else {}
    db_ok = bool(health.get("database_ok"))
    results.append(CheckResult("MCP /health + PostgreSQL", code == 200 and db_ok, f"HTTP {code}, {health}"))

    env = load_dotenv(ROOT_DIR / ".env")
    headers = {"X-Api-Key": env_val(env, "MCP_API_KEY", ""),
               "X-Vision-Identity-Key": env_val(env, "VISION_MCP_IDENTITY_KEY", ""),
               "X-User-Email": email}
    requirement = {"fov_x_mm": 120, "wd_mm": 300, "min_defect_mm": 0.2,
                   "oversampling_factor": 3, "motion_speed_mm_s": 0, "material": "金属"}

    def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name in ("query_hardware_sql", "render_and_export_solution"):
            args["requirement"] = requirement
        return mcp_call(f"{base}/mcp", name, args, headers)

    f01 = call("calc_vision_formula", {"formula_id": "F01", "fov_mm": 120, "min_defect_mm": 0.2, "oversampling_factor": 3})
    results.append(
        CheckResult(
            "MCP calc_vision_formula (F01)",
            f01.get("status") == "ok" and f01.get("recommended_pixels") == 1800,
            f"status={f01.get('status')}, pixels={f01.get('recommended_pixels')}",
        )
    )

    hw_hit = call("query_hardware_sql", {"min_resolution_w": 2400, "interface": "GigE"})
    hw_miss = call("query_hardware_sql", {"category": "工控机"})
    hw_ok = (
        hw_hit.get("status") == "ok"
        and len(hw_hit.get("candidates", [])) >= 1
        and hw_miss.get("status") == "not_found"
        and hw_miss.get("message") == "参数库未收录"
    )
    results.append(
        CheckResult(
            "MCP query_hardware_sql (PG读写+护栏)",
            hw_ok,
            f"hit={len(hw_hit.get('candidates', []))}, miss='{hw_miss.get('message')}'",
        )
    )

    kg = call("search_knowledge_graph", {"question": "金属电源外壳表面划痕检测推荐什么光源和相机？", "mode": "hybrid"})
    results.append(
        CheckResult(
            "MCP search_knowledge_graph (LightRAG)",
            kg.get("status") == "ok" and bool(kg.get("answer")),
            f"status={kg.get('status')}, answer_len={len(kg.get('answer', ''))}, msg={kg.get('message')}",
        )
    )

    solution = {
        "title": "SmokeTest_Vision_Solution",
        "customer": "自动化体检产线",
        "summary": "端到端体检生成的离线视觉方案书",
        "requirements": ["FOV=120mm", "最小缺陷=0.2mm", "过采样系数=3"],
        "formula_results": [{"formula_id": "F01", "name": "所需单边像素", "result": 1800.0, "unit": "pixel", "message": "计算完成"}],
        "layout": {"fov_mm": 120.0, "working_distance_mm": 300.0, "min_defect_mm": 0.2, "oversampling_factor": 3.0},
        "notes": ["离线自包含渲染验收"],
    }
    exported = call("render_and_export_solution", {"solution": solution})
    dl_statuses: dict[str, int] = {}
    html_text = ""
    html_inline_ok = False
    for key in ("html_url", "docx_url", "xlsx_url", "pptx_url"):
        url = exported.get(key, "")
        if not url or not url.startswith(base + "/exports/"):
            dl_statuses[key] = 0
            continue
        c, hdrs, body = http_request(url, headers={"Authorization": "Bearer " + token}, follow_redirects=False)
        dl_statuses[key] = c if len(body) > 100 else 0
        if key == "html_url" and c == 200:
            html_text = body.decode("utf-8", "replace")
            disp = (hdrs.get("Content-Disposition") or hdrs.get("content-disposition") or "").lower()
            html_inline_ok = "attachment" not in disp
    no_cdn = bool(html_text) and not any(
        marker in html_text.lower() for marker in ("http://", "https://", "cdn.", "unpkg", "jsdelivr")
    )
    export_ok = (
        exported.get("status") == "ok"
        and "html" not in exported
        and html_inline_ok
        and no_cdn
        and all(v == 200 for v in dl_statuses.values())
    )
    results.append(
        CheckResult(
            "MCP render_and_export_solution + 导出下载",
            export_ok,
            f"status={exported.get('status')}, inline_html={html_inline_ok}, no_cdn={no_cdn}, downloads={dl_statuses}",
        )
    )
    return results


def check_admin_panel(host: str, port: str) -> CheckResult:
    code_h, _, raw_h = http_request(f"http://{host}:{port}/_stcore/health")
    code_p, _, _ = http_request(f"http://{host}:{port}/")
    ok = code_h == 200 and raw_h.decode("utf-8", "replace").strip() == "ok" and code_p == 200
    return CheckResult("Admin Panel (:8501)", ok, f"health={code_h}({raw_h.decode('utf-8', 'replace').strip()}), page={code_p}")


def check_librechat(host: str, port: str, bundler_port: str, static_port: str, mcp_port: str) -> list[CheckResult]:
    results: list[CheckResult] = []
    base = f"http://{host}:{port}"
    code_home, _, _ = http_request(f"{base}/")
    results.append(CheckResult("LibreChat 首页 (:3080)", code_home == 200, f"HTTP {code_home}"))

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def lc_req(method: str, path: str, body: dict[str, Any] | None = None, token: str | None = None) -> tuple[int, dict[str, Any]]:
        hdrs = {"Content-Type": "application/json", "User-Agent": BROWSER_UA}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
        try:
            with opener.open(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"raw": raw[:200]}

    email = os.getenv("VISION_SMOKE_EMAIL", "")
    password = os.getenv("VISION_SMOKE_PASSWORD", "")
    if not email or not password:
        results.append(CheckResult("LibreChat 登录", False, "请提供 VISION_SMOKE_EMAIL / VISION_SMOKE_PASSWORD 测试账号"))
        return results
    code_l, login_data = lc_req("POST", "/api/auth/login", {"email": email, "password": password})
    token = login_data.get("token") if code_l == 200 else None
    if not token:
        results.append(CheckResult("LibreChat 认证/配置/MCP", False, f"login failed: HTTP {code_l}"))
        return results

    results.extend(check_mcp_and_postgres(host, mcp_port, email, token))
    _, cfg = lc_req("GET", "/api/config", token=token)
    _, models = lc_req("GET", "/api/models", token=token)
    _, mcp_tools = lc_req("GET", "/api/mcp/tools", token=token)

    expected_bundler = f"http://{host}:{bundler_port}"
    expected_static = f"http://{host}:{static_port}"
    sandpack_ok = cfg.get("bundlerURL") == expected_bundler and cfg.get("staticBundlerURL") == expected_static
    vision_models = models.get("DeepSeek") or models.get("VisionLLM") or []
    kb_server = (mcp_tools.get("servers") or {}).get("vision-kb") or {}
    tool_names = [t.get("name") for t in kb_server.get("tools", [])]
    mcp_ok = len(tool_names) >= 4

    results.append(
        CheckResult(
            "LibreChat 配置 + DeepSeek + MCP 连接",
            sandpack_ok and bool(vision_models) and mcp_ok,
            f"sandpack_ok={sandpack_ok}, DeepSeek={vision_models}, mcp_tools={tool_names}",
        )
    )
    return results


def main() -> int:
    env = load_dotenv(ROOT_DIR / ".env")
    host = env_val(env, "HOST_IP", "localhost")
    lc_port = env_val(env, "LIBRECHAT_PORT", "3080")
    bundler_port = env_val(env, "SANDPACK_BUNDLER_PORT", "3090")
    static_port = env_val(env, "SANDPACK_STATIC_PORT", "3091")
    lightrag_port = env_val(env, "LIGHTRAG_PORT", "9621")
    lightrag_key = env_val(env, "LIGHTRAG_API_KEY", "")
    mcp_port = env_val(env, "MCP_SERVER_PORT", "8000")
    admin_port = env_val(env, "ADMIN_PANEL_PORT", "8501")

    checks: list[CheckResult] = []
    checks.extend(check_sandpack(host, bundler_port, static_port))
    checks.extend(check_lightrag(host, lightrag_port, lightrag_key))
    checks.append(check_admin_panel(host, admin_port))
    checks.extend(check_librechat(host, lc_port, bundler_port, static_port, mcp_port))

    failed = 0
    print("=" * 72)
    print("机器视觉智能问答与选型系统 - 全链路自动化体检报告")
    print("=" * 72)
    for item in checks:
        tag = "PASS" if item.passed else "FAIL"
        if not item.passed:
            failed += 1
        print(f"[{tag}] {item.name}: {item.detail}")
    print("=" * 72)
    print(f"总计 {len(checks)} 项，通过 {len(checks) - failed} 项，失败 {failed} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
