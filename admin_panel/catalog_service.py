"""管理后台硬件产品参数库、配件关联表与兼容规则只读查询服务（vision schema）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, text

from services import safe_str

FAMILY_LABELS: dict[str, str] = {
    "camera": "工业相机",
    "camera3d": "3D相机",
    "lens": "工业镜头",
    "light": "工业光源",
    "controller": "光源控制器",
    "reader": "智能读码器",
    "accessory": "视觉配件",
}


def _has_vision_schema(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT to_regnamespace('vision') IS NOT NULL")).scalar())


def get_catalog_summary(engine: Engine) -> dict[str, Any]:
    if not _has_vision_schema(engine):
        return {
            "schema_ready": False,
            "counts": {
                "products_total": 0, "variants_total": 0, "published_total": 0,
                "dimensions_total": 0, "accessories_total": 0, "rules_total": 0,
                "brands_total": 0, "categories_total": 0,
            },
            "brands": [], "categories": [], "relation_types": [],
        }

    with engine.connect() as conn:
        cnt = conn.execute(
            text(
                "SELECT "
                "(SELECT COUNT(*) FROM vision.product) AS products_total, "
                "(SELECT COUNT(*) FROM vision.variant) AS variants_total, "
                "(SELECT COUNT(*) FROM vision.v_catalog) AS published_total, "
                "(SELECT COUNT(*) FROM vision.v_dimensions) AS dimensions_total, "
                "(SELECT COUNT(*) FROM vision.accessory_relation) AS accessories_total, "
                "(SELECT COUNT(*) FROM vision.compatibility_rule) AS rules_total, "
                "(SELECT COUNT(*) FROM vision.brand) AS brands_total, "
                "(SELECT COUNT(*) FROM vision.category) AS categories_total"
            )
        ).mappings().one()
        brand_rows = conn.execute(
            text(
                "SELECT b.brand_id, b.name_zh || '/' || b.name_en AS name, COUNT(c.variant_id) AS cnt "
                "FROM vision.brand b LEFT JOIN vision.v_catalog c USING (brand_id) "
                "GROUP BY b.brand_id, b.name_zh, b.name_en ORDER BY cnt DESC, b.brand_id"
            )
        ).mappings().all()
        cat_rows = conn.execute(
            text(
                "SELECT cat.category_id, cat.family, cat.name_zh, COUNT(c.variant_id) AS cnt "
                "FROM vision.category cat LEFT JOIN vision.v_catalog c USING (category_id) "
                "GROUP BY cat.category_id, cat.family, cat.name_zh ORDER BY cnt DESC, cat.category_id"
            )
        ).mappings().all()
        rel_rows = conn.execute(
            text(
                "SELECT relation_type, COUNT(*) AS cnt FROM vision.accessory_relation "
                "GROUP BY relation_type ORDER BY cnt DESC"
            )
        ).mappings().all()

    return {
        "schema_ready": True,
        "counts": {k: int(cnt[k] or 0) for k in cnt.keys()},
        "brands": [
            {"brand_id": safe_str(r["brand_id"]), "name": safe_str(r["name"]), "count": int(r["cnt"] or 0)}
            for r in brand_rows
        ],
        "categories": [
            {
                "category_id": safe_str(r["category_id"]),
                "family": safe_str(r["family"]),
                "family_label": FAMILY_LABELS.get(safe_str(r["family"]), safe_str(r["family"])),
                "name_zh": safe_str(r["name_zh"]),
                "count": int(r["cnt"] or 0),
            }
            for r in cat_rows
        ],
        "relation_types": [
            {"relation_type": safe_str(r["relation_type"]), "count": int(r["cnt"] or 0)}
            for r in rel_rows
        ],
    }


def query_hardware_catalog(
    engine: Engine,
    brand_id: str | None = None,
    family: str | None = None,
    category_id: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    if not _has_vision_schema(engine):
        return {"items": [], "total": 0, "page": 1, "page_size": page_size}

    safe_page = max(1, int(page))
    safe_size = max(10, min(int(page_size), 100))
    offset = (safe_page - 1) * safe_size

    clauses = ["1 = 1"]
    params: dict[str, Any] = {"limit": safe_size, "offset": offset}
    if brand_id:
        clauses.append("c.brand_id = :brand_id")
        params["brand_id"] = brand_id
    if family:
        clauses.append("c.family = :family")
        params["family"] = family
    if category_id:
        clauses.append("c.category_id = :category_id")
        params["category_id"] = category_id
    if keyword:
        clauses.append(
            "(c.model_raw ILIKE :kw OR COALESCE(c.series, '') ILIKE :kw "
            "OR cat.name_zh ILIKE :kw OR s.spec::text ILIKE :kw)"
        )
        params["kw"] = f"%{keyword}%"

    where_sql = " AND ".join(clauses)
    count_sql = (
        "SELECT COUNT(*) FROM vision.v_catalog c "
        "JOIN vision.category cat USING (category_id) "
        "JOIN vision.v_specs s USING (variant_id) WHERE " + where_sql
    )
    list_sql = (
        "SELECT c.variant_id, c.brand_id, c.name_zh || '/' || c.name_en AS brand, "
        "c.family, c.category_id, cat.name_zh AS category_zh, c.model_raw, c.series, "
        "s.spec, s.common_spec, "
        "i.data_interface, i.lens_mount, d.storage_key AS drawing_path, d.notice AS drawing_notice, "
        "(SELECT COUNT(*) FROM vision.accessory_relation ar WHERE ar.source_variant_id = c.variant_id) AS accessory_count "
        "FROM vision.v_catalog c "
        "JOIN vision.category cat USING (category_id) "
        "JOIN vision.v_specs s USING (variant_id) "
        "LEFT JOIN LATERAL ("
        "  SELECT string_agg(interface_code, ', ' ORDER BY interface_code) "
        "           FILTER (WHERE kind IN ('data','communication')) AS data_interface, "
        "         string_agg(interface_code, ', ' ORDER BY interface_code) "
        "           FILTER (WHERE kind = 'mount') AS lens_mount "
        "  FROM vision.v_interfaces WHERE variant_id = c.variant_id"
        ") i ON TRUE "
        "LEFT JOIN LATERAL ("
        "  SELECT storage_key, notice FROM vision.v_dimensions "
        "  WHERE variant_id = c.variant_id ORDER BY is_shared, asset_id LIMIT 1"
        ") d ON TRUE "
        "WHERE " + where_sql + " ORDER BY c.brand_id, c.category_id, c.model_raw LIMIT :limit OFFSET :offset"
    )

    with engine.connect() as conn:
        total = int(conn.execute(text(count_sql), params).scalar() or 0)
        rows = conn.execute(text(list_sql), params).mappings().all()

    items: list[dict[str, Any]] = []
    for r in rows:
        common = r["common_spec"] if isinstance(r["common_spec"], dict) else {}
        spec = r["spec"] if isinstance(r["spec"], dict) else {}
        dims = ""
        if all(common.get(k) is not None for k in ("length_mm", "width_mm", "height_mm")):
            dims = f"{common['length_mm']} × {common['width_mm']} × {common['height_mm']}"
        items.append(
            {
                "variant_id": safe_str(r["variant_id"]),
                "brand": safe_str(r["brand"]),
                "family": safe_str(r["family"]),
                "family_label": FAMILY_LABELS.get(safe_str(r["family"]), safe_str(r["family"])),
                "category_id": safe_str(r["category_id"]),
                "category_zh": safe_str(r["category_zh"]),
                "model_raw": safe_str(r["model_raw"]),
                "series": safe_str(r["series"]),
                "data_interface": safe_str(r["data_interface"]),
                "lens_mount": safe_str(r["lens_mount"]),
                "dimensions_mm": dims,
                "drawing_path": safe_str(r["drawing_path"]),
                "drawing_notice": safe_str(r["drawing_notice"]),
                "accessory_count": int(r["accessory_count"] or 0),
                "spec": spec,
                "common_spec": common,
            }
        )
    return {"items": items, "total": total, "page": safe_page, "page_size": safe_size}


def query_accessory_relations(
    engine: Engine,
    relation_type: str | None = None,
    match_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    if not _has_vision_schema(engine):
        return {"items": [], "total": 0, "page": 1, "page_size": page_size}

    safe_page = max(1, int(page))
    safe_size = max(10, min(int(page_size), 100))
    offset = (safe_page - 1) * safe_size

    clauses = ["1 = 1"]
    params: dict[str, Any] = {"limit": safe_size, "offset": offset}
    if relation_type:
        clauses.append("r.relation_type = :relation_type")
        params["relation_type"] = relation_type
    if match_status:
        clauses.append("r.match_status = :match_status")
        params["match_status"] = match_status
    if keyword:
        clauses.append(
            "(sp.model_raw ILIKE :kw OR r.target_raw ILIKE :kw "
            "OR COALESCE(tp.model_raw, '') ILIKE :kw OR sb.name_zh ILIKE :kw OR r.evidence ILIKE :kw)"
        )
        params["kw"] = f"%{keyword}%"

    where_sql = " AND ".join(clauses)
    joins = (
        "FROM vision.accessory_relation r "
        "JOIN vision.variant sv ON sv.variant_id = r.source_variant_id "
        "JOIN vision.product sp ON sp.product_id = sv.product_id "
        "JOIN vision.brand sb ON sb.brand_id = sp.brand_id "
        "JOIN vision.category sc ON sc.category_id = sp.category_id "
        "LEFT JOIN vision.product tp ON tp.product_id = r.target_product_id "
        "LEFT JOIN vision.brand tb ON tb.brand_id = tp.brand_id "
    )
    count_sql = "SELECT COUNT(*) " + joins + "WHERE " + where_sql
    list_sql = (
        "SELECT r.relation_id, sb.name_zh || '/' || sb.name_en AS source_brand, "
        "sc.name_zh AS source_category_zh, sp.model_raw AS source_model, "
        "r.relation_type, r.target_level, r.target_raw, "
        "COALESCE(tb.name_zh || '/' || tb.name_en, '') AS target_brand, "
        "COALESCE(tp.model_raw, '') AS target_model, "
        "r.match_status, r.evidence, r.status "
        + joins
        + "WHERE " + where_sql + " ORDER BY sp.model_raw, r.relation_id LIMIT :limit OFFSET :offset"
    )

    with engine.connect() as conn:
        total = int(conn.execute(text(count_sql), params).scalar() or 0)
        rows = conn.execute(text(list_sql), params).mappings().all()

    return {
        "items": [{k: safe_str(r[k]) for k in r.keys()} for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
    }


def query_compatibility_rules(engine: Engine) -> list[dict[str, Any]]:
    if not _has_vision_schema(engine):
        return []
    sql = (
        "SELECT rule_id, version, rule_type, subject_type, object_type, scenario, "
        "lhs, operator, rhs, threshold, unit, missing_action, description, evidence, status "
        "FROM vision.compatibility_rule ORDER BY status, rule_type, rule_id"
    )
    with engine.connect() as conn:
        rows = conn.execute(text(sql)).mappings().all()
    return [{k: safe_str(r[k]) for k in r.keys()} for r in rows]
