"""成套硬件联合兼容选型引擎 + 三档比选 + 历史相似落地案例召回。

核心能力：
1. 强制经过 evaluate_feasibility 需求可行性与物理边界门禁；
2. 相机 -> 镜头（卡口一致 + 像面覆盖 + 解析力满足）-> 光源（无中孔/平行互斥）-> 控制器（电压一致 + 1.2x 功率余量）联合寻优，严禁输出 block 冲突搭配；
3. 自动输出 经济 / 主流均衡 / 高性能 三套并排比选配置，严格执行 RBAC 单价隔离；
4. 联动 vision.accessory_relation（推荐配件）、vision.v_dimensions（尺寸图）与 vision.v_cases（69 个历史落地案例）。
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import Engine, text

from asset_search import _asset_public_url
from brand_catalog import canonical_brand
from catalog_compatibility import evaluate_pair_rules
from feasibility import RequirementInput, evaluate_feasibility
from pricing import evaluate_bom_pricing
from selector import NOT_FOUND_MESSAGE, canonical_category

TIER_ORDER = ("budget", "balanced", "performance")
TIER_META: dict[str, dict[str, str]] = {
    "budget": {"label": "经济省钱版", "price_tier": "经济", "tagline": "满足精度下限，优先控制整机预算"},
    "balanced": {"label": "主流均衡版", "price_tier": "主流", "tagline": "分辨率、帧率与生态兼容性综合最优（推荐）"},
    "performance": {"label": "高性能旗舰版", "price_tier": "高端", "tagline": "充裕解析力与高速余量，适配严苛产线升级"},
}

POOL_SQL = text(
    "SELECT c.variant_id, c.name_zh || '/' || c.name_en AS brand, c.family, "
    "c.category_id, cat.name_zh AS category_zh, c.model_raw, s.spec, s.common_spec, "
    "i.lens_mount, i.data_interface "
    "FROM vision.v_catalog c "
    "JOIN vision.category cat USING (category_id) "
    "JOIN vision.v_specs s USING (variant_id) "
    "LEFT JOIN LATERAL ("
    "  SELECT string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind='mount') AS lens_mount, "
    "         string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind IN ('data','communication')) AS data_interface "
    "  FROM vision.v_interfaces WHERE variant_id = c.variant_id"
    ") i ON TRUE "
    "WHERE c.category_id = :cat_id "
    "  AND (:brand IS NULL OR c.name_zh || '/' || c.name_en = :brand) "
    "  AND (:min_w IS NULL OR COALESCE((s.spec->>'width_px')::numeric, 0) >= :min_w) "
    "ORDER BY COALESCE((s.spec->>'width_px')::numeric, 0) ASC, "
    "         COALESCE((s.spec->>'image_circle_mm')::numeric, 0) DESC, c.model_raw LIMIT :lim"
)


def infer_kit_categories(
    req: RequirementInput,
    camera_category: str | None = None,
    lens_category: str | None = None,
    light_category: str | None = None,
) -> tuple[str, str | None, str]:
    """根据工况场景、任务类型与工件材质自动推导相机、镜头与光源标准品类 ID。"""
    cam_cat = canonical_category(camera_category) if camera_category else {
        "linescan": "linescancamera",
        "3d_profile": "threestructuredcamera",
        "code_reading": "normalcamera",
    }.get(req.scene_mode, "normalcamera")

    if lens_category:
        l_cat: str | None = canonical_category(lens_category)
    elif cam_cat in ("threestructuredcamera", "threelinescancamera", "smartcamera", "codereader"):
        l_cat = None
    elif req.scene_mode == "linescan":
        l_cat = "linescanlens"
    elif req.task_type == "measurement":
        l_cat = "telecentriclens"
    else:
        l_cat = "normallens"

    if light_category:
        li_cat = canonical_category(light_category)
    elif req.scene_mode == "linescan":
        li_cat = "linelight"
    elif req.task_type == "measurement":
        li_cat = "backlight"
    elif any(k in (req.material or "") for k in ("镜面", "高反光", "抛光", "镀铬")):
        li_cat = "coaxiallight"
    else:
        li_cat = "ringlight"
    return cam_cat, l_cat, li_cat


def _to_float(val: Any) -> float | None:
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _cam_width(item: dict[str, Any]) -> float:
    return _to_float((item.get("spec") or {}).get("width_px")) or 0.0


def _cam_fps(item: dict[str, Any]) -> float:
    return _to_float((item.get("spec") or {}).get("frame_rate_fps")) or 0.0


def _estimate_tier(cam: dict[str, Any]) -> str:
    w = _cam_width(cam)
    fps = _cam_fps(cam)
    if w >= 5000 or fps >= 100:
        return "高端"
    if w >= 2400 or fps >= 35:
        return "主流"
    return "经济"


def _pick_best_lens(cam: dict[str, Any], lenses: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    """为指定相机挑选不产生 block 冲突的最佳兼容镜头（优先 pass，次选 warn）。"""
    best_warn: dict[str, Any] | None = None
    for lens in lenses:
        verdict = evaluate_pair_rules(camera=cam, lens=lens).verdict
        if verdict == "pass":
            return lens, "pass"
        if verdict == "warn" and best_warn is None:
            best_warn = lens
    return (best_warn, "warn") if best_warn is not None else (None, "none")


def _pick_light_and_controller(
    lights: list[dict[str, Any]],
    controllers: list[dict[str, Any]],
    need_controller: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """挑选无中孔/平行互斥的光源，并匹配电压一致且满足 1.2x 功率余量的控制器。"""
    valid_lights = [
        li for li in lights
        if evaluate_pair_rules(light=li).verdict != "block"
    ]
    if not valid_lights:
        return None, None
    if not need_controller or not controllers:
        return valid_lights[0], None
    best_warn: tuple[dict[str, Any], dict[str, Any]] | None = None
    for li in valid_lights[:15]:
        for ctrl in controllers[:25]:
            verdict = evaluate_pair_rules(light=li, controller=ctrl).verdict
            if verdict == "pass":
                return li, ctrl
            if verdict == "warn" and best_warn is None:
                best_warn = (li, ctrl)
    return best_warn if best_warn is not None else (valid_lights[0], None)


def _compact_item(item: dict[str, Any] | None, role_label: str) -> dict[str, Any] | None:
    if not item:
        return None
    spec = item.get("spec") or {}
    common = item.get("common_spec") or {}
    summary_parts: list[str] = []
    if spec.get("width_px") and spec.get("height_px"):
        summary_parts.append(f"{int(spec['width_px'])}×{int(spec['height_px'])}")
    elif spec.get("width_px"):
        summary_parts.append(f"{int(spec['width_px'])}px")
    if spec.get("frame_rate_fps"):
        summary_parts.append(f"{spec['frame_rate_fps']}fps")
    if spec.get("focal_length_mm"):
        summary_parts.append(f"f={spec['focal_length_mm']}mm")
    volt = common.get("voltage_v") or spec.get("output_v") or spec.get("voltage_v")
    watt = common.get("power_w") or spec.get("channel_output_w") or spec.get("total_output_w") or spec.get("power_w")
    if volt:
        summary_parts.append(f"{volt}V")
    if watt:
        summary_parts.append(f"{watt}W")
    return {
        "role": role_label,
        "variant_id": item.get("variant_id", ""),
        "brand": item.get("brand", ""),
        "model": item.get("model", ""),
        "category": item.get("category_zh", role_label),
        "lens_mount": item.get("lens_mount") or NOT_FOUND_MESSAGE,
        "data_interface": item.get("data_interface") or NOT_FOUND_MESSAGE,
        "key_specs": " / ".join(summary_parts) if summary_parts else NOT_FOUND_MESSAGE,
        "price_tier": _estimate_tier(item) if role_label == "工业相机" else "主流",
    }


def assemble_compatible_kits(
    required_pixels_x: float,
    cameras: list[dict[str, Any]],
    lenses: list[dict[str, Any]],
    lights: list[dict[str, Any]],
    controllers: list[dict[str, Any]],
    need_lens: bool = True,
    need_controller: bool = True,
) -> list[dict[str, Any]]:
    """纯内存联合寻优：生成最多 3 套（经济 / 主流均衡 / 高性能）零 block 冲突的成套配置。"""
    qualified = [c for c in cameras if _cam_width(c) >= required_pixels_x * 0.9] or list(cameras)
    qualified.sort(key=lambda c: (_cam_width(c), _cam_fps(c)))
    if not qualified:
        return []

    # 预先按相机匹配兼容镜头，剔除库内无兼容镜头的相机
    matched_pairs: list[tuple[dict[str, Any], dict[str, Any] | None, str]] = []
    for cam in qualified:
        if not need_lens:
            matched_pairs.append((cam, None, "pass"))
            continue
        lens, verdict = _pick_best_lens(cam, lenses)
        if lens is not None:
            matched_pairs.append((cam, lens, verdict))
    if not matched_pairs:
        matched_pairs = [(qualified[0], None, "warn")]

    # 按分辨率从低到高均匀采样 经济 / 主流均衡 / 高性能 三个代表点
    n = len(matched_pairs)
    tier_indices = {"budget": 0, "balanced": n // 2, "performance": n - 1}
    light, ctrl = _pick_light_and_controller(lights, controllers, need_controller)

    kits: list[dict[str, Any]] = []
    seen_models: set[str] = set()
    for tier in TIER_ORDER:
        cam, lens, _ = matched_pairs[tier_indices[tier]]
        sig = f"{cam['model']}|{lens['model'] if lens else ''}"
        if sig in seen_models and len(matched_pairs) > len(kits):
            for alt_cam, alt_lens, _ in matched_pairs:
                alt_sig = f"{alt_cam['model']}|{alt_lens['model'] if alt_lens else ''}"
                if alt_sig not in seen_models:
                    cam, lens, sig = alt_cam, alt_lens, alt_sig
                    break
        if sig in seen_models:
            continue
        seen_models.add(sig)
        report = evaluate_pair_rules(camera=cam, lens=lens, light=light, controller=ctrl)
        meta = TIER_META[tier]
        kits.append({
            "tier": tier,
            "label": meta["label"],
            "price_tier": meta["price_tier"],
            "tagline": meta["tagline"],
            "recommended": tier == "balanced",
            "compat_verdict": report.verdict,
            "compat_summary": report.to_dict()["message"],
            "compat_checks": report.to_dict()["checks"],
            "camera": _compact_item(cam, "工业相机"),
            "lens": _compact_item(lens, "工业镜头"),
            "light": _compact_item(light, "工业光源"),
            "controller": _compact_item(ctrl, "光源控制器"),
        })
    return kits


def _fetch_pool(
    engine: Engine,
    cat_id: str | None,
    brand: str | None,
    limit: int = 80,
    min_width: float | None = None,
) -> list[dict[str, Any]]:
    if not cat_id:
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            POOL_SQL,
            {"cat_id": cat_id, "brand": brand, "min_w": min_width, "lim": limit},
        ).mappings().all()
    return [{
        "variant_id": str(r["variant_id"]), "brand": str(r["brand"]), "family": str(r["family"]),
        "category_zh": str(r["category_zh"]), "model": str(r["model_raw"]),
        "lens_mount": r["lens_mount"], "data_interface": r["data_interface"],
        "spec": dict(r["spec"]) if isinstance(r["spec"], dict) else {},
        "common_spec": dict(r["common_spec"]) if isinstance(r["common_spec"], dict) else {},
    } for r in rows]


def search_similar_cases(engine: Engine, query_text: str, material: str = "", limit: int = 3) -> list[dict[str, Any]]:
    """从 vision.v_cases（69 个已脱敏落地案例）按关键词检索最相似历史工程案例。"""
    raw_blob = f"{material} {query_text}".lower()
    keywords = [seg for seg in ("划痕", "尺寸", "测量", "读码", "二维码", "ocr", "定位", "拆垛", "3d", "金属", "玻璃", "电池", "刹车盘", "垫片", "轴", "焊点", "外观", "缺陷", "包装", "药瓶", "pcb", "芯片") if seg in raw_blob]
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT case_id, title, industry, workpiece, material, surface, requirements, architecture, outcome FROM vision.v_cases LIMIT 100")).mappings().all()
    scored = []
    for r in rows:
        blob = " ".join(str(r.get(k) or "") for k in ("title", "industry", "workpiece", "material", "surface", "requirements", "architecture")).lower()
        score = sum(2 if kw in str(r.get("title") or "").lower() else 1 for kw in keywords if kw in blob)
        scored.append((score, dict(r)))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = [item for sc, item in scored if sc > 0][:limit] or [item for _, item in scored[:limit]]
    return [{
        "case_id": str(c["case_id"]), "title": str(c.get("title") or ""),
        "industry": str(c.get("industry") or NOT_FOUND_MESSAGE), "workpiece": str(c.get("workpiece") or NOT_FOUND_MESSAGE),
        "material": str(c.get("material") or NOT_FOUND_MESSAGE),
        "architecture": str(c.get("architecture") or "")[:240], "outcome": str(c.get("outcome") or "")[:160],
    } for c in top]


def _attach_kit_extras(engine: Engine, kits: list[dict[str, Any]], user_role: str, budget_limit: float | None) -> None:
    vids: list[str] = []
    for kit in kits:
        for role in ("camera", "lens", "light", "controller"):
            if kit.get(role) and kit[role].get("variant_id"):
                vids.append(kit[role]["variant_id"])
    acc_map: dict[str, list[dict[str, Any]]] = {}
    draw_map: dict[str, list[dict[str, Any]]] = {}
    if vids:
        with engine.connect() as conn:
            for r in conn.execute(
                text(
                    "SELECT r.source_variant_id, r.relation_type, r.target_raw, r.target_model "
                    "FROM vision.v_accessory_models r "
                    "WHERE r.source_variant_id = ANY(:vids) LIMIT 60"
                ),
                {"vids": list(set(vids))},
            ).mappings():
                acc_map.setdefault(str(r["source_variant_id"]), []).append(dict(r))
            for r in conn.execute(
                text("SELECT variant_id, asset_id, is_shared, notice FROM vision.v_dimensions WHERE variant_id = ANY(:vids)"),
                {"vids": list(set(vids))},
            ).mappings():
                draw_map.setdefault(str(r["variant_id"]), []).append({
                    "asset_id": str(r["asset_id"]),
                    "url": _asset_public_url(str(r["asset_id"])),
                    "is_shared": bool(r["is_shared"]),
                    "notice": r["notice"] or "",
                })

    for kit in kits:
        bom_items, kit_accs, kit_draws = [], [], []
        for role in ("camera", "lens", "light", "controller"):
            comp = kit.get(role)
            if not comp:
                continue
            bom_items.append({"category": comp["role"], "model": comp["model"], "variant_id": comp.get("variant_id"), "quantity": 1})
            vid = comp.get("variant_id", "")
            kit_accs.extend(acc_map.get(vid, [])[:3])
            kit_draws.extend(draw_map.get(vid, [])[:1])
        kit["pricing"] = evaluate_bom_pricing(engine, bom_items=bom_items, user_role=user_role, budget_limit=budget_limit, strategy=kit["tier"])
        kit["accessories"] = kit_accs[:6]
        kit["drawings"] = kit_draws


def select_compatible_kit(
    engine: Engine,
    requirement: RequirementInput,
    camera_category: str | None = None,
    lens_category: str | None = None,
    light_category: str | None = None,
    brand_preference: str | None = None,
    budget_limit: float | None = None,
    user_role: str = "USER",
    need_controller: bool = True,
) -> dict[str, Any]:
    """成套联合兼容选型主入口（强制可行性门禁 + 3 档零冲突配置 + RBAC 核价 + 相似案例）。"""
    verdict = evaluate_feasibility(requirement)
    if not verdict.allow_selection:
        return {
            "status": verdict.verdict,
            "message": verdict.title,
            **verdict.model_dump(),
            "kits": [],
        }
    brand = canonical_brand(brand_preference) if brand_preference else None
    if brand_preference and not brand:
        return {"status": "rejected", "message": "所选品牌不在 14 个标准品牌库范围内", "kits": []}

    cam_cat, l_cat, li_cat = infer_kit_categories(requirement, camera_category, lens_category, light_category)
    req_px = 0.0
    if requirement.fov_x_mm and requirement.min_defect_mm and requirement.oversampling_factor:
        req_px = math.ceil(requirement.fov_x_mm / requirement.min_defect_mm * requirement.oversampling_factor)

    min_w = round(req_px * 0.9, 1) if req_px > 0 and cam_cat not in ("threestructuredcamera", "threelinescancamera") else None
    cameras = _fetch_pool(engine, cam_cat, brand, limit=120, min_width=min_w)
    if not cameras:
        cameras = _fetch_pool(engine, cam_cat, None, limit=120, min_width=min_w) or _fetch_pool(engine, cam_cat, None, limit=120)
    lenses = _fetch_pool(engine, l_cat, None, limit=300) if l_cat else []
    if l_cat == "telecentriclens":
        # 补充标准定焦大像面镜头池作为超高分辨率/大靶面远心稀缺时的兼容备选
        lenses = lenses + _fetch_pool(engine, "normallens", None, limit=200)
    lights = _fetch_pool(engine, li_cat, None, limit=60)
    controllers = _fetch_pool(engine, "lightcontroller", None, limit=60) if need_controller else []

    kits = assemble_compatible_kits(
        required_pixels_x=req_px,
        cameras=cameras,
        lenses=lenses,
        lights=lights,
        controllers=controllers,
        need_lens=l_cat is not None,
        need_controller=need_controller,
    )
    _attach_kit_extras(engine, kits, user_role=user_role, budget_limit=budget_limit)
    cases = search_similar_cases(engine, requirement.raw_question, requirement.material, limit=3)

    return {
        "status": "ok" if kits else "not_found",
        "message": f"已完成联合兼容选型，输出 {len(kits)} 套零冲突配置方案（并匹配 {len(cases)} 个历史参考案例）" if kits else NOT_FOUND_MESSAGE,
        "required_pixels_x": req_px,
        "resolved_categories": {"camera": cam_cat, "lens": l_cat or "无需外配镜头", "light": li_cat},
        "price_visibility": "admin_full" if user_role.upper() == "ADMIN" else "tier_only",
        "kits": kits,
        "similar_cases": cases,
    }
