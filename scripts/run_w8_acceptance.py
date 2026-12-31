#!/usr/bin/env python3
"""W8 终验专项核对与 6 类代表性案例全链路回归脚本。

覆盖《周工作计划表》W8 两项 P0 验收要求：
1. 代表性案例六项方案内容全项核对（6 个差异化工业场景：01~06 章节、公式、真实型号、兼容校验、RBAC 单价隔离、4 格式导出）；
2. 三项专项改进核对测试：
   - 专项 1：方案生成全链路耗时实测；
   - 专项 2：不同非标需求下 2.5D 图示、工位数与光路动态调整核对；
   - 专项 3：已知厂商尺寸图/样图 RAG 匹配与 JWT 受控出图核对（10 款跨品牌型号）。

用法：
    VISION_SMOKE_EMAIL=smoketest@visionkb.local VISION_SMOKE_PASSWORD='SmokeTestPass123!' \
      python3 scripts/run_w8_acceptance.py --out /tmp/w8_acceptance_report.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))
from smoke_test import env_val, load_dotenv, mcp_call  # noqa: E402

CDN_MARKERS = ("cdn.jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com", "fonts.googleapis.com", "cdn.tailwindcss.com", "http://", "https://")
SAMPLE_ASSET_MODELS: list[tuple[str, str]] = [
    ("海康威视/hikvision", "MV-CS050-10GM"),
    ("大华/dahua", "AB3138MG000"),
    ("奥普特/OPT", "OPT-RI9000"),
    ("巴斯勒/Basler", "a2A2840-14gmUV"),
    ("大恒/Daheng", "MARS-5000-24GTW"),
    ("长步道/CHIOPT", "FA0413A"),
    ("视清/coolens", "MFA118-S06"),
    ("灿锐/canrill", "XF-10MDT0209X178-1C"),
    ("奥陶纪/ordovision", "C0828-12M"),
    ("嘉励/jiali", "JL-AR10010"),
    ("梅卡曼德/MechMind", "DEEP"),
    ("深视/SSZN", "SR5220"),
]


@dataclass
class CaseSpec:
    case_id: str
    title: str
    customer: str
    requirement: dict[str, Any]
    formula_id: str
    formula_params: dict[str, float]
    camera_category: str
    lens_category: str
    light_category: str
    lighting_method: str
    diagram: str
    stations: list[dict[str, str]]
    workflow_steps: list[str]


REPRESENTATIVE_CASES: list[CaseSpec] = [
    CaseSpec(
        case_id="C01",
        title="2D 精密金属垫片内外径尺寸测量视觉方案",
        customer="精密五金机加工产线",
        requirement={"raw_question": "精密金属垫片80mm外径尺寸测量公差0.15mm", "scene_mode": "2d_area", "task_type": "measurement", "fov_x_mm": 80.0, "min_defect_mm": 0.05, "tolerance_mm": 0.15, "wd_mm": 180.0, "motion_speed_mm_s": 0.0, "oversampling_factor": 5, "material": "精加工金属"},
        formula_id="F01",
        formula_params={"fov_mm": 80.0, "min_defect_mm": 0.05, "oversampling_factor": 5.0},
        camera_category="面阵相机",
        lens_category="远心镜头",
        light_category="背光源",
        lighting_method="背光",
        diagram="backlight",
        stations=[{"name": "工位1：高精度透射尺寸测量", "camera_type": "area", "note": "远心镜头+平行背光，测内外径与同心度"}],
        workflow_steps=["上料定位", "光电触发", "远心背光取图", "亚像素边缘拟合", "公差判定", "NG剔除"],
    ),
    CaseSpec(
        case_id="C02",
        title="3D 物流纸箱托盘拆垛机器人引导视觉方案",
        customer="智能仓储拆垛工站",
        requirement={"raw_question": "3D物流纸箱托盘拆垛1200x1000mm精度2mm工作距离1800mm", "scene_mode": "3d_profile", "task_type": "positioning", "fov_x_mm": 1200.0, "min_defect_mm": 2.0, "wd_mm": 1800.0, "motion_speed_mm_s": 0.0, "oversampling_factor": 3, "material": "瓦楞纸箱"},
        formula_id="F01",
        formula_params={"fov_mm": 1200.0, "min_defect_mm": 2.0, "oversampling_factor": 3.0},
        camera_category="3D结构光",
        lens_category="普通镜头",
        light_category="环形光源",
        lighting_method="3D结构光",
        diagram="3d_laser_triangulation",
        stations=[{"name": "工位1：3D托盘点云扫描定位", "camera_type": "laser", "note": "眼在手外龙门架安装，输出6D抓取位姿"}],
        workflow_steps=["托盘到位", "3D点云采集", "单箱分割与位姿估计", "防碰撞抓取规划", "下发机器人坐标"],
    ),
    CaseSpec(
        case_id="C03",
        title="汽车刹车盘端面与外圆双工位复合视觉检测方案",
        customer="汽车制动盘自动化检测线",
        requirement={"raw_question": "汽车刹车盘300mm端面划伤及外圆周缺陷双工位复合检测精度0.15mm", "scene_mode": "2d_area", "task_type": "detection", "fov_x_mm": 300.0, "min_defect_mm": 0.15, "wd_mm": 400.0, "motion_speed_mm_s": 0.0, "oversampling_factor": 3, "single_camera_only": False, "material": "铸铁金属"},
        formula_id="F01",
        formula_params={"fov_mm": 300.0, "min_defect_mm": 0.15, "oversampling_factor": 3.0},
        camera_category="面阵相机",
        lens_category="普通镜头",
        light_category="环形光源",
        lighting_method="低角度暗场",
        diagram="darkfield_low_angle",
        stations=[
            {"name": "工位1：端面划伤与孔位面阵检测", "camera_type": "area", "note": "低角度暗场环光凸显端面划伤与崩边"},
            {"name": "工位2：外圆周360°旋转线扫检测", "camera_type": "linescan", "note": "伺服旋转台+编码器触发线阵全景展开"},
        ],
        workflow_steps=["伺服定位上料", "工位1端面拍照", "旋转台编码器线扫", "双工位缺陷融合", "结果写入MES", "自动分拣"],
    ),
    CaseSpec(
        case_id="C04",
        title="手机金属外壳高反光表面划痕缺陷检测方案",
        customer="3C 金属外观 AOI 产线",
        requirement={"raw_question": "金属外壳160mm高反光表面划痕检测最小缺陷0.08mm", "scene_mode": "2d_area", "task_type": "detection", "fov_x_mm": 160.0, "min_defect_mm": 0.08, "wd_mm": 250.0, "motion_speed_mm_s": 0.0, "oversampling_factor": 5, "material": "镜面铝合金"},
        formula_id="F01",
        formula_params={"fov_mm": 160.0, "min_defect_mm": 0.08, "oversampling_factor": 5.0},
        camera_category="面阵相机",
        lens_category="普通镜头",
        light_category="同轴光源",
        lighting_method="同轴",
        diagram="coaxial",
        stations=[{"name": "工位1：同轴光镜面划痕检测", "camera_type": "area", "note": "同轴垂直照明消除镜面眩光，突出微米划痕"}],
        workflow_steps=["皮带停顿到位", "同轴频闪取图", "光度增强预处理", "深度学习缺陷分割", "良/不良分类输出"],
    ),
    CaseSpec(
        case_id="C05",
        title="产线高速锂电池二维码与字符读码识别方案",
        customer="新能源电芯追溯工段",
        requirement={"raw_question": "高速锂电池120mm视野DPM二维码及批次OCR读码识别精度0.12mm", "scene_mode": "code_reading", "task_type": "recognition", "fov_x_mm": 120.0, "min_defect_mm": 0.12, "wd_mm": 220.0, "motion_speed_mm_s": 100.0, "oversampling_factor": 3, "material": "铝壳DPM码"},
        formula_id="F01",
        formula_params={"fov_mm": 120.0, "min_defect_mm": 0.12, "oversampling_factor": 3.0},
        camera_category="面阵相机",
        lens_category="普通镜头",
        light_category="环形光源",
        lighting_method="环形明场",
        diagram="brightfield_ring",
        stations=[{"name": "工位1：DPM二维码与OCR高速识别", "camera_type": "area", "note": "全局快门+短曝光频闪无拖影解码"}],
        workflow_steps=["光电传感器触发", "短曝光频闪抓拍", "DPM二维码解码", "批次字符OCR校验", "绑定上传MES"],
    ),
    CaseSpec(
        case_id="C06",
        title="精密轴棒外圆表面360°旋转线扫视觉检测方案",
        customer="精密轴承与传动轴产线",
        requirement={"raw_question": "精密轴棒200mm外圆周360度旋转线扫表面缺陷检测精度0.05mm", "scene_mode": "linescan", "task_type": "detection", "fov_x_mm": 200.0, "min_defect_mm": 0.05, "wd_mm": 200.0, "motion_speed_mm_s": 300.0, "oversampling_factor": 3, "material": "精磨不锈钢"},
        formula_id="F01",
        formula_params={"fov_mm": 200.0, "min_defect_mm": 0.05, "oversampling_factor": 3.0},
        camera_category="线阵相机",
        lens_category="线扫镜头",
        light_category="线光源",
        lighting_method="高亮度线光源",
        diagram="shaft_rotary_linescan",
        stations=[{"name": "工位1：轴棒360°旋转线扫检测", "camera_type": "linescan", "note": "顶针旋转+编码器等角距触发线扫展开"}],
        workflow_steps=["顶针夹持旋转", "编码器等角距触发", "线阵展开全景成像", "划伤/压痕特征提取", "NG自动下料"],
    ),
]


def http_req(url: str, method: str = "GET", data: dict[str, Any] | None = None, headers: dict[str, str] | None = None, expect_json: bool = True) -> tuple[int, Any]:
    hdrs = dict(headers or {})
    body = json.dumps(data).encode("utf-8") if data is not None else None
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw.decode("utf-8")) if expect_json else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (raw.decode("utf-8", errors="ignore") if expect_json else raw)


def login_jwt(librechat_url: str) -> str:
    preset = os.getenv("VISION_SMOKE_TOKEN", "").strip()
    if preset:
        return preset
    email = os.getenv("VISION_SMOKE_EMAIL", "smoketest@visionkb.local")
    password = os.getenv("VISION_SMOKE_PASSWORD", "")
    status, payload = http_req(f"{librechat_url}/api/auth/login", "POST", {"email": email, "password": password})
    if status != 200 or not isinstance(payload, dict) or not payload.get("token"):
        raise RuntimeError(f"登录 LibreChat 失败（status={status}）")
    return str(payload["token"])


def run_single_case(spec: CaseSpec, mcp_url: str, mcp_headers: dict[str, str], auth_headers: dict[str, str]) -> dict[str, Any]:
    t0 = time.perf_counter()
    feas = mcp_call(mcp_url, "evaluate_requirement_feasibility", {"requirement": spec.requirement}, auth=mcp_headers)
    calc = mcp_call(mcp_url, "calc_vision_formula", {"formula_id": spec.formula_id, "params": spec.formula_params}, auth=mcp_headers)
    kit_res = mcp_call(mcp_url, "select_compatible_kit", {
        "requirement": spec.requirement,
        "camera_category": spec.camera_category,
        "lens_category": None if spec.camera_category == "3D结构光" else spec.lens_category,
        "light_category": spec.light_category,
    }, auth=mcp_headers)
    kits = kit_res.get("kits") or []
    chosen_kit = next((k for k in kits if k.get("recommended")), kits[0] if kits else {})
    cam = chosen_kit.get("camera")
    lens = chosen_kit.get("lens")
    light = chosen_kit.get("light")
    ctrl = chosen_kit.get("controller")

    qty = len(spec.stations)
    bom_items = [x for x in (
        {"category": spec.camera_category, "model_code": cam["model"], "quantity": qty} if cam else None,
        {"category": spec.lens_category, "model_code": lens["model"], "quantity": qty} if lens else None,
        {"category": spec.light_category, "model_code": light["model"], "quantity": qty} if light else None,
        {"category": "光源控制器", "model_code": ctrl["model"], "quantity": qty} if ctrl else None,
    ) if x]
    pricing = mcp_call(mcp_url, "evaluate_bom_pricing", {"bom_items": bom_items, "strategy": "balanced"}, auth=mcp_headers)

    selected_hw = [x for x in (
        {"category": "工业相机", "brand": cam["brand"], "model": cam["model"], "price_tier": cam.get("price_tier", "主流"), "reason": "联合选型满足视野与像素当量核算"} if cam else None,
        {"category": "工业镜头", "brand": lens["brand"], "model": lens["model"], "price_tier": lens.get("price_tier", "主流"), "reason": "卡口与像面覆盖兼容校验通过"} if lens else None,
        {"category": "光源", "brand": light["brand"], "model": light["model"], "price_tier": light.get("price_tier", "主流"), "reason": "适配工件材质与特征增强"} if light else None,
        {"category": "光源控制器", "brand": ctrl["brand"], "model": ctrl["model"], "price_tier": ctrl.get("price_tier", "主流"), "reason": "供电电压与 1.2x 功率余量校验通过"} if ctrl else None,
    ) if x]
    solution = {
        "title": spec.title,
        "customer": spec.customer,
        "summary": f"针对 {spec.customer} 采用 {qty} 工位布局与 {spec.lighting_method} 光学方案，配套标准视觉算法链路。",
        "requirements": [
            f"视野 FOV={spec.requirement['fov_x_mm']}mm，最小特征={spec.requirement['min_defect_mm']}mm",
            f"工作距离 WD={spec.requirement['wd_mm']}mm，过采样系数={spec.requirement['oversampling_factor']}",
            f"工件材质：{spec.requirement['material']}，运动速度={spec.requirement['motion_speed_mm_s']}mm/s",
        ],
        "formula_results": [{"formula_id": calc.get("formula_id", "F01"), "name": calc.get("name", "所需单边像素"), "result": float(calc.get("recommended_pixels") or calc.get("result") or 0), "unit": str(calc.get("unit", "pixel")), "message": str(calc.get("message", "计算完成"))}],
        "selected_hardware": selected_hw,
        "bom": [{"category": h["category"], "brand": h["brand"], "model": h["model"], "quantity": qty, "price_tier": h["price_tier"], "note": h["reason"]} for h in selected_hw],
        "layout": {
            "fov_mm": spec.requirement["fov_x_mm"],
            "working_distance_mm": spec.requirement["wd_mm"],
            "min_defect_mm": spec.requirement["min_defect_mm"],
            "oversampling_factor": spec.requirement["oversampling_factor"],
            "lighting_method": spec.lighting_method,
            "diagram": spec.diagram,
            "camera_count": qty,
            "stations": spec.stations,
            "notes": f"推荐照明方式：{spec.lighting_method}",
        },
        "workflow_steps": spec.workflow_steps,
        "notes": ["普通用户视角已按 RBAC 规则自动隐藏具体单价，仅展示价格档位。"],
    }
    render = mcp_call(mcp_url, "render_and_export_solution", {"solution": solution, "requirement": spec.requirement, "formats": ["html", "docx", "xlsx", "pptx"]}, auth=mcp_headers)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    dl_status: dict[str, int] = {}
    dl_sizes: dict[str, int] = {}
    html_text = ""
    for key in ("html_url", "docx_url", "xlsx_url", "pptx_url"):
        url = render.get(key)
        if url:
            st, raw = http_req(str(url), "GET", headers=auth_headers, expect_json=False)
            dl_status[key] = st if len(raw) > 200 else 0
            dl_sizes[key] = len(raw) if isinstance(raw, (bytes, bytearray)) else 0
            if key == "html_url" and st == 200:
                html_text = raw.decode("utf-8", errors="replace")

    has_cdn = any(pat in html_text.lower() for pat in CDN_MARKERS)
    svg_count = html_text.lower().count("<svg")
    sections_ok = all(marker in html_text for marker in ("01", "02", "03", "04", "05", "06"))
    pricing_str = json.dumps(pricing, ensure_ascii=False)
    rbac_clean = pricing.get("price_visibility") == "tier_only" and "unit_price_cny" not in pricing_str and "total_price_cny" not in pricing_str

    compat_verdict = str(chosen_kit.get("compat_verdict", "unknown"))
    passed = (
        feas.get("status") == "ok"
        and calc.get("status") in ("ok", "warning")
        and len(selected_hw) >= 2
        and compat_verdict != "block"
        and render.get("status") == "ok"
        and not has_cdn
        and sections_ok
        and svg_count >= 2
        and rbac_clean
        and len(dl_status) == 4 and all(v == 200 for v in dl_status.values())
    )
    return {
        "case_id": spec.case_id,
        "title": spec.title,
        "stations": qty,
        "diagram": spec.diagram,
        "lighting": spec.lighting_method,
        "passed": passed,
        "elapsed_ms": elapsed_ms,
        "camera_model": cam["model"] if cam else "参数库未收录",
        "lens_model": lens["model"] if lens else "无需外配",
        "light_model": light["model"] if light else "参数库未收录",
        "controller_model": ctrl["model"] if ctrl else "参数库未收录",
        "compat_verdict": compat_verdict,
        "similar_cases_count": len(kit_res.get("similar_cases") or []),
        "rbac_price_isolated": rbac_clean,
        "inline_no_cdn": not has_cdn,
        "sections_01_06_ok": sections_ok,
        "svg_count": svg_count,
        "downloads": dl_status,
        "download_sizes_bytes": dl_sizes,
    }


def run_asset_rag_audit(mcp_url: str, base_http: str, mcp_headers: dict[str, str], auth_headers: dict[str, str]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for brand, model in SAMPLE_ASSET_MODELS:
        t0 = time.perf_counter()
        res = mcp_call(mcp_url, "search_visual_assets", {"model": model, "limit": 3}, auth=mcp_headers)
        assets = res.get("assets") or res.get("items") or []
        hit = len(assets) > 0
        unauth_status, auth_status, img_bytes = 0, 0, 0
        shared_flag, risk_flags = False, []
        if hit:
            aid = assets[0]["asset_id"]
            shared_flag = bool(assets[0].get("is_shared_drawing"))
            risk_flags = list(assets[0].get("risk_flags") or [])
            unauth_status, _ = http_req(f"{base_http}/assets/{aid}", "GET", expect_json=False)
            auth_status, raw = http_req(f"{base_http}/assets/{aid}", "GET", headers=auth_headers, expect_json=False)
            img_bytes = len(raw) if isinstance(raw, (bytes, bytearray)) else 0
        items.append({
            "brand": brand,
            "model": model,
            "matched": hit,
            "asset_count": len(assets),
            "unauth_401_ok": unauth_status == 401 if hit else True,
            "auth_200_ok": auth_status == 200 and img_bytes > 500 if hit else False,
            "img_bytes": img_bytes,
            "shared_drawing": shared_flag,
            "risk_flags": risk_flags,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        })
    hit_count = sum(1 for x in items if x["matched"])
    auth_ok_count = sum(1 for x in items if x["matched"] and x["unauth_401_ok"] and x["auth_200_ok"])
    return {
        "total_models": len(items),
        "matched_count": hit_count,
        "match_rate_pct": round(hit_count / len(items) * 100, 1),
        "jwt_protected_ok_count": auth_ok_count,
        "items": items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="W8 验收核对与三项专项改进实测工具")
    parser.add_argument("--out", type=Path, default=None, help="输出 JSON 实测报告路径")
    args = parser.parse_args()

    env = load_dotenv(ROOT_DIR / ".env")
    mcp_port = env_val(env, "MCP_PORT", "8000")
    lc_port = env_val(env, "LIBRECHAT_PORT", "3080")
    base_http = f"http://127.0.0.1:{mcp_port}"
    mcp_url = f"{base_http}/mcp"
    librechat_url = f"http://127.0.0.1:{lc_port}"

    jwt_token = login_jwt(librechat_url)
    auth_headers = {"Authorization": f"Bearer {jwt_token}"}
    mcp_headers: dict[str, str] = {"Authorization": f"Bearer {jwt_token}"}
    api_key = env_val(env, "MCP_API_KEY", "")
    if api_key:
        mcp_headers["X-Api-Key"] = api_key
    identity_key = env_val(env, "VISION_MCP_IDENTITY_KEY", "")
    if identity_key:
        mcp_headers["X-Vision-Identity-Key"] = identity_key
        mcp_headers["X-User-Email"] = os.getenv("VISION_SMOKE_EMAIL", "smoketest@visionkb.local")
        mcp_headers["X-Vision-User-Role"] = "USER"

    case_results = [run_single_case(spec, mcp_url, mcp_headers, auth_headers) for spec in REPRESENTATIVE_CASES]
    asset_audit = run_asset_rag_audit(mcp_url, base_http, mcp_headers, auth_headers)

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "representative_cases": {
            "total": len(case_results),
            "passed": sum(1 for r in case_results if r["passed"]),
            "avg_pipeline_ms": round(sum(r["elapsed_ms"] for r in case_results) / len(case_results), 1),
            "items": case_results,
        },
        "visual_asset_rag_audit": asset_audit,
    }

    print("=" * 74)
    print("W8 验收核对与三项专项改进实测报告")
    print("=" * 74)
    print(f"代表性案例 01~06 全项核对: {report['representative_cases']['passed']}/{report['representative_cases']['total']} PASS (均耗时 {report['representative_cases']['avg_pipeline_ms']} ms)")
    for r in case_results:
        print(f"  [{'PASS' if r['passed'] else 'FAIL'}] {r['case_id']} {r['title']} | 工位={r['stations']} | 光路={r['diagram']} | SVG={r['svg_count']} | 耗时={r['elapsed_ms']}ms | 兼容={r['compat_verdict']} | RBAC={r['rbac_price_isolated']}")
    print(f"已知样图 RAG 匹配与 JWT 鉴权: 命中 {asset_audit['matched_count']}/{asset_audit['total_models']} ({asset_audit['match_rate_pct']}%), JWT 401/200 通过 {asset_audit['jwt_protected_ok_count']}/{asset_audit['matched_count']}")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"实测 JSON 报告已写入: {args.out}")
    return 0 if report["representative_cases"]["passed"] == report["representative_cases"]["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
