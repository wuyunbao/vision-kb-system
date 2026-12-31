"""只读硬件型号与参数字典直查模块（不触发工程选型 FOV/缺陷门禁）。

用于直接回答“某具体型号像素/接口/快门/功率/工作距离是多少”或“库内某品牌有哪些产品”类参数问答，
严格遵守：原样输出库内值、空字段显式声明“参数库未收录，需以厂商规格书为准”、禁止输出具体单价、
禁止编造库外品牌参数。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, text

from asset_search import _asset_public_url
from brand_catalog import ALLOWED_BRANDS, canonical_brand
from feasibility import OUTSIDE_BRAND_KEYWORDS
from selector import NOT_FOUND_MESSAGE, canonical_category

FAMILY_KEY_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "camera": (
        ("width_px", "水平像素"), ("height_px", "垂直像素"), ("pixel_um", "像元尺寸(μm)"),
        ("sensor_format", "靶面尺寸"), ("fps", "满帧帧率(fps)"), ("line_rate_hz", "行频(Hz)"),
        ("shutter", "快门类型"), ("bit_depth", "位深"), ("color", "黑白/彩色"),
    ),
    "camera3d": (
        ("principle", "3D原理"), ("center_distance_mm", "标称工作距离(mm)"),
        ("near_width_mm", "近距视场(mm)"), ("mid_width_mm", "中距视场(mm)"),
        ("far_width_mm", "远距视场(mm)"), ("depth_range_mm", "检测范围/景深(mm)"),
        ("x_resolution_mm", "X分辨率(mm)"), ("accuracy_mm", "检测精度(mm)"), ("laser_type", "激光类型"),
    ),
    "lens": (
        ("focal_min_mm", "焦距(mm)"), ("magnification_min", "倍率"), ("wd_min_mm", "最小工作距离(mm)"),
        ("sensor_format", "支持靶面"), ("resolution_mp", "镜头分辨率(MP)"),
        ("distortion_pct", "畸变(%)"), ("dof_min_mm", "景深(mm)"),
    ),
    "light": (
        ("color", "光源颜色"), ("angle_deg", "照射角度(°)"), ("outer_diameter_mm", "外径(mm)"),
        ("inner_diameter_mm", "内径(mm)"), ("total_length_mm", "总长(mm)"),
        ("has_hole", "是否带中孔"), ("is_parallel", "是否平行光"), ("terminal", "接头端子"),
    ),
    "controller": (
        ("controller_type", "控制器类型"), ("driver_mode", "驱动模式"), ("channels", "通道数"),
        ("output_v", "输出电压(V)"), ("total_output_w", "总功率(W)"),
        ("channel_output_w", "单路功率(W)"), ("external_trigger", "外触发支持"), ("delay_us", "发光延迟(μs)"),
    ),
    "reader": (
        ("width_px", "水平像素"), ("height_px", "垂直像素"), ("fps", "帧率(fps)"),
        ("reads_per_s", "readspeed(参数库未标单位，需规格书确认)"), ("focal_mm", "焦距(mm)"),
        ("wd_min_mm", "最小工作距离(mm)"), ("wd_max_mm", "最大工作距离(mm)"), ("communication", "通讯协议"),
    ),
}


def detect_outside_brand(text_value: str | None) -> str | None:
    if not text_value:
        return None
    lowered = text_value.strip().lower()
    for kw in OUTSIDE_BRAND_KEYWORDS:
        if kw in lowered:
            return kw
    return None


def _has_vision_schema(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT to_regnamespace('vision') IS NOT NULL")).scalar())


def _missing_fields_for_family(family: str, spec: dict[str, Any], common: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for key, label in FAMILY_KEY_FIELDS.get(family, ()):
        if spec.get(key) is None and common.get(key) is None:
            if key == "line_rate_hz" and spec.get("fps") is not None:
                continue
            if key == "fps" and spec.get("line_rate_hz") is not None:
                continue
            missing.append(f"{label}({key}): {NOT_FOUND_MESSAGE}")
    return missing


def lookup_product_spec(
    engine: Engine,
    model: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """直查已核准硬件规格、尺寸图、拆分电压/功率、疑似脏数据提示与缺失字段声明。"""
    for probe in (model, brand, keyword):
        outside = detect_outside_brand(probe)
        if outside:
            return {
                "status": "outside_brand",
                "message": f"命中库外品牌（{outside}），严禁编造其型号或参数；仅支持 14 个标准品牌（{'、'.join(ALLOWED_BRANDS[:5])}等）或请提供官方规格书。",
                "items": [],
            }

    norm_brand: str | None = None
    if brand and brand.strip():
        norm_brand = canonical_brand(brand)
        if not norm_brand:
            return {
                "status": "invalid_brand",
                "message": f"品牌「{brand}」不在 14 个标准品牌库中，严禁编造参数。",
                "items": [],
            }

    if not any((model and model.strip(), norm_brand, category and category.strip(), keyword and keyword.strip())):
        return {
            "status": "missing_fields",
            "message": "请至少提供型号、品牌、品类或关键词中的一项进行参数字典直查。",
            "missing_fields": ["model_or_brand_or_category"],
            "items": [],
        }

    if not _has_vision_schema(engine):
        return {"status": "not_found", "message": NOT_FOUND_MESSAGE, "items": []}

    clauses = ["1 = 1"]
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 20))}
    if model and model.strip():
        cleaned_model = model.strip()
        clauses.append("(lower(c.model_raw) = lower(:model_exact) OR c.model_raw ILIKE :model_like)")
        params["model_exact"] = cleaned_model
        params["model_like"] = f"%{cleaned_model}%"
    if norm_brand:
        clauses.append("(c.name_zh || '/' || c.name_en) = :brand")
        params["brand"] = norm_brand
    if category and category.strip():
        norm_cat = canonical_category(category)
        clauses.append("(c.category_id = :cat OR cat.name_zh = :cat OR c.family = :cat)")
        params["cat"] = norm_cat
    if keyword and keyword.strip():
        clauses.append("(c.model_raw ILIKE :kw OR cat.name_zh ILIKE :kw OR s.spec::text ILIKE :kw)")
        params["kw"] = f"%{keyword.strip()}%"

    sql = text(
        "SELECT c.variant_id, c.name_zh || '/' || c.name_en AS brand, c.family, "
        "c.category_id, cat.name_zh AS category_zh, c.model_raw, c.series, c.variant_key, "
        "s.spec, s.common_spec, "
        "i.data_interface, i.lens_mount, i.all_interfaces, "
        "d.asset_id AS drawing_asset_id, d.storage_key AS drawing_path, d.notice AS drawing_notice "
        "FROM vision.v_catalog c "
        "JOIN vision.category cat USING (category_id) "
        "JOIN vision.v_specs s USING (variant_id) "
        "LEFT JOIN LATERAL ("
        "  SELECT string_agg(interface_code, ', ' ORDER BY interface_code) "
        "           FILTER (WHERE kind IN ('data','communication')) AS data_interface, "
        "         string_agg(interface_code, ', ' ORDER BY interface_code) "
        "           FILTER (WHERE kind = 'mount') AS lens_mount, "
        "         jsonb_agg(jsonb_build_object('kind', kind, 'code', interface_code, 'ports', port_count)) AS all_interfaces "
        "  FROM vision.v_interfaces WHERE variant_id = c.variant_id"
        ") i ON TRUE "
        "LEFT JOIN LATERAL ("
        "  SELECT asset_id, storage_key, notice FROM vision.v_dimensions "
        "  WHERE variant_id = c.variant_id ORDER BY is_shared, asset_id LIMIT 1"
        ") d ON TRUE "
        "WHERE " + " AND ".join(clauses) + " "
        "ORDER BY CASE WHEN lower(c.model_raw) = lower(COALESCE(:model_exact, '')) THEN 0 ELSE 1 END, "
        "c.brand_id, c.model_raw LIMIT :limit"
    )
    params.setdefault("model_exact", "")

    with engine.connect() as conn:
        rows = conn.execute(sql, params).mappings().all()
        if not rows and model and model.strip():
            # 兜底查合并型号/系列参数行（如 Basler a2A2440-98g5m/g5cBAS，model_kind=combined），仅作参数字典参考并标注不可直接下单
            fallback_sql = text(
                "SELECT * FROM vision.v_reference_models "
                "WHERE (lower(model_raw)=lower(:model_exact) OR model_raw ILIKE :model_like) "
                "AND brand=ANY(:brands) AND (:wanted='' OR brand=:wanted) "
                "ORDER BY CASE WHEN lower(model_raw)=lower(:model_exact) THEN 0 ELSE 1 END LIMIT :limit"
            )
            rows = conn.execute(fallback_sql, dict(params, brands=list(ALLOWED_BRANDS),
                                wanted=canonical_brand(brand or "") or "")).mappings().all()
        if not rows:
            return {"status": "not_found", "message": NOT_FOUND_MESSAGE, "items": []}

        variant_ids = [str(r["variant_id"]) for r in rows]
        issue_rows = conn.execute(
            text(
                "SELECT variant_id, source_field, issue_type, severity "
                "FROM vision.v_catalog_notices WHERE variant_id = ANY(:vids) AND severity IN ('warning', 'error') "
                "LIMIT 40"
            ),
            {"vids": variant_ids},
        ).mappings().all()
        acc_rows = conn.execute(
            text(
                "SELECT source_variant_id, relation_type, target_raw, match_status "
                "FROM vision.v_accessory_models WHERE source_variant_id = ANY(:vids) LIMIT 50"
            ),
            {"vids": variant_ids},
        ).mappings().all()

    issues_by_vid: dict[str, list[dict[str, str]]] = {}
    for ir in issue_rows:
        issues_by_vid.setdefault(str(ir["variant_id"]), []).append(
            {
                "field": str(ir["source_field"] or ""),
                "severity": str(ir["severity"]),
                "reason": str(ir["issue_type"] or ""),
            }
        )
    acc_by_vid: dict[str, list[dict[str, str]]] = {}
    for ar in acc_rows:
        acc_by_vid.setdefault(str(ar["source_variant_id"]), []).append(
            {
                "relation_type": str(ar["relation_type"]),
                "target": str(ar["target_raw"]),
                "match_status": str(ar["match_status"]),
            }
        )

    items: list[dict[str, Any]] = []
    for r in rows:
        vid = str(r["variant_id"])
        spec = dict(r["spec"]) if isinstance(r["spec"], dict) else {}
        common = dict(r["common_spec"]) if isinstance(r["common_spec"], dict) else {}
        electrical = {
            "voltage_v": common.get("voltage_v"),
            "power_w": common.get("power_w"),
            "current_a": common.get("current_a"),
        }
        items.append(
            {
                "variant_id": vid,
                "brand": str(r["brand"]),
                "family": str(r["family"]),
                "category_id": str(r["category_id"]),
                "category_zh": str(r["category_zh"]),
                "model": str(r["model_raw"]),
                "series": r["series"],
                "data_interface": r["data_interface"] or NOT_FOUND_MESSAGE,
                "lens_mount": r["lens_mount"] or NOT_FOUND_MESSAGE,
                "electrical_split": electrical,
                "spec": spec,
                "common_spec": common,
                "price_tier": NOT_FOUND_MESSAGE,
                "drawing_asset_id": r["drawing_asset_id"],
                "drawing_path": _asset_public_url(r["drawing_asset_id"]) if r["drawing_asset_id"] else NOT_FOUND_MESSAGE,
                "drawing_notice": r["drawing_notice"] or "",
                "missing_fields_notice": _missing_fields_for_family(str(r["family"]), spec, common),
                "data_quality_notices": issues_by_vid.get(vid, [])[:5],
                "accessories": acc_by_vid.get(vid, [])[:8],
            }
        )

    return {
        "status": "ok",
        "message": f"参数库命中 {len(items)} 条已核准记录（未收录字段已显式标注，不含具体单价）",
        "count": len(items),
        "items": items,
    }
