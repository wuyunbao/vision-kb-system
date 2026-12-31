"""图片纳入 RAG 资料匹配与受控厂商尺寸图/样图安全出图模块。

能力边界：
- 仅公开 vision.v_dimensions / v_image_info / v_chunk_image_sources / v_case_image_sources 中已核准可展示图片；
- 自动识别并如实报告低清（low_res）、损坏（undecodable）、缺失（missing）、外链（external）、
  孤儿（orphan）及型号共图冲突（conflict_note），严禁据图编造尺寸；
- 物理文件访问严格限制在 VISION_ASSETS_DIR 根目录内，禁止路径穿越。
"""

from __future__ import annotations

import hashlib
from urllib.parse import quote
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from brand_catalog import canonical_brand
from selector import canonical_category

RISK_LABELS: dict[str, str] = {
    "low_res": "低分辨率图片（宽度不足 400px，严禁凭图读数，请核对官方 PDF 参数表）",
    "undecodable": "图片文件损坏无法解码，需业务重新提供原图",
    "missing": "尺寸图文件缺失，暂无法提供图样",
    "external": "受限外链图片（离线内网不可直连，需本地化归档）",
    "orphan": "孤儿图（未稳定绑定精确型号，仅作核查线索）",
    "review": "待人工核实图片，暂未对外发布",
}


def _assets_base_dir() -> Path | None:
    raw = (os.getenv("VISION_ASSETS_DIR") or "").strip()
    if not raw:
        return None
    p = Path(raw).resolve()
    return p if p.is_dir() else None


def resolve_safe_asset_path(storage_key: str, base_dir: Path | None = None) -> Path | None:
    """将数据库 storage_key（如 _尺寸图/camera/...）安全映射到受控只读目录，杜绝路径穿越。"""
    root = base_dir or _assets_base_dir()
    if root is None or not storage_key or not storage_key.strip():
        return None
    cleaned = storage_key.strip().replace("\\", "/").lstrip("/")
    for prefix in ("_尺寸图/", "尺寸图/"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    candidate = (root / cleaned).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    # 兼容大小写或挂载到父目录的情形
    alt = (root / "_尺寸图" / cleaned).resolve()
    try:
        alt.relative_to(root)
    except ValueError:
        return None
    return alt if alt.is_file() else None


def _asset_public_url(asset_id: str) -> str:
    asset_id = quote(asset_id, safe="")
    base = (os.getenv("EXPORT_BASE_URL") or "").rstrip("/")
    if base.endswith("/exports"):
        base = base[: -len("/exports")]
    return f"{base}/assets/{asset_id}" if base else f"/assets/{asset_id}"


def resolve_asset_for_download(engine: Engine, asset_id: str) -> tuple[Path | None, str]:
    """仅允许下载 vision.v_image_info 中已核准可展示的图片。"""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT storage_key, format, sha256 FROM vision.v_image_info WHERE asset_id = :aid LIMIT 1"),
            {"aid": asset_id.strip()},
        ).mappings().first()
    if not row or not row["storage_key"]:
        return None, ""
    file_path = resolve_safe_asset_path(str(row["storage_key"]))
    if file_path is None:
        return None, ""
    media = {"PNG": "image/png", "JPG": "image/jpeg", "JPEG": "image/jpeg", "WEBP": "image/webp"}
    mime = media.get(str(row["format"]).upper())
    if not mime or not row["sha256"]:
        return None, ""
    with file_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
            return None, ""
    return file_path, mime


def search_visual_assets(
    engine: Engine,
    query: str = "",
    model: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """按型号/品牌/品类/关键词检索匹配的厂商尺寸图、文档配图与案例样图，并同步输出图表风险告警。"""
    safe_limit = max(1, min(int(limit), 20))
    kw = (query or model or "").strip()
    norm_brand = canonical_brand(brand) if brand and brand.strip() else None
    norm_cat = canonical_category(category) if category and category.strip() else None

    clauses = ["1 = 1"]
    params: dict[str, Any] = {"limit": safe_limit}
    if model and model.strip():
        clauses.append("(lower(c.model_raw) = lower(:m_exact) OR c.model_raw ILIKE :m_like)")
        params["m_exact"] = model.strip()
        params["m_like"] = f"%{model.strip()}%"
    elif kw:
        clauses.append("(c.model_raw ILIKE :kw OR cat.name_zh ILIKE :kw OR c.name_zh ILIKE :kw OR d.storage_key ILIKE :kw)")
        params["kw"] = f"%{kw}%"
    if norm_brand:
        clauses.append("(c.name_zh || '/' || c.name_en) = :brand")
        params["brand"] = norm_brand
    if norm_cat:
        clauses.append("(c.category_id = :cat OR cat.name_zh = :cat OR c.family = :cat)")
        params["cat"] = norm_cat

    dim_sql = text(
        "SELECT DISTINCT ON (d.asset_id, c.model_raw) "
        "d.asset_id, c.name_zh || '/' || c.name_en AS brand, cat.name_zh AS category_zh, "
        "c.model_raw, d.storage_key, d.width_px, d.height_px, d.is_shared, d.notice "
        "FROM vision.v_dimensions d "
        "JOIN vision.v_catalog c USING (variant_id) "
        "JOIN vision.category cat USING (category_id) "
        "WHERE " + " AND ".join(clauses) + " "
        "ORDER BY d.asset_id, c.model_raw LIMIT :limit"
    )

    # 同步检查命中型号是否存在未发布/低清/冲突/缺失的图表风险
    risk_params = {"query": "%" + kw + "%", "limit": 10}
    risk_sql = text("SELECT * FROM vision.v_drawing_notices WHERE model_raw ILIKE :query LIMIT :limit")

    case_sql = text(
        "SELECT ci.asset_id, s.title AS case_title, s.industry, ci.purpose, ci.storage_key, ci.caption "
        "FROM vision.v_case_image_sources ci "
        "JOIN vision.v_cases s USING (case_id) "
        "WHERE (:ckw = '' OR s.title ILIKE :ckw_like OR COALESCE(ci.caption, '') ILIKE :ckw_like OR COALESCE(s.industry, '') ILIKE :ckw_like) "
        "LIMIT :clim"
    )

    with engine.connect() as conn:
        dim_rows = conn.execute(dim_sql, params).mappings().all()
        case_rows = conn.execute(case_sql, {"ckw": kw, "ckw_like": f"%{kw}%", "clim": max(2, safe_limit // 2)}).mappings().all()
        risk_rows = conn.execute(risk_sql, risk_params).mappings().all() if (model or kw) else []

    assets: list[dict[str, Any]] = []
    for r in dim_rows:
        aid = str(r["asset_id"])
        storage_key = str(r["storage_key"])
        has_file = resolve_safe_asset_path(storage_key) is not None
        assets.append(
            {
                "asset_id": aid,
                "kind": "dimension",
                "brand": str(r["brand"]),
                "category": str(r["category_zh"]),
                "model": str(r["model_raw"]),
                "caption": f"{r['brand']} {r['model_raw']} 官方尺寸图",
                "width_px": r["width_px"],
                "height_px": r["height_px"],
                "is_shared": bool(r["is_shared"]),
                "notice": str(r["notice"] or ""),
                "image_url": _asset_public_url(aid),
                "file_available": has_file,
            }
        )
    for r in case_rows:
        aid = str(r["asset_id"])
        storage_key = str(r["storage_key"])
        assets.append(
            {
                "asset_id": aid,
                "kind": "case_image",
                "title": str(r["case_title"]),
                "industry": str(r["industry"] or ""),
                "caption": str(r["caption"] or r["case_title"]),
                "image_url": _asset_public_url(aid),
                "file_available": resolve_safe_asset_path(storage_key) is not None,
            }
        )

    risk_alerts: list[dict[str, str]] = []
    for rr in risk_rows:
        q = str(rr["quality"] or "")
        advice = RISK_LABELS.get(q, "存在型号配图风险，请以官方规格书为准")
        if rr["conflict_note"]:
            advice = f"配图冲突：{rr['conflict_note']}（禁止据图猜测尺寸，请核对原厂图纸）"
        risk_alerts.append({"model": str(rr["model_raw"]), "quality": q, "advice": advice})

    if not assets and not risk_alerts:
        return {"status": "not_found", "message": "未匹配到已核准的尺寸图或案例样图（参数库未收录）", "assets": [], "risk_alerts": []}

    return {
        "status": "ok",
        "message": f"匹配到 {len(assets)} 张可展示图文资料" + (f"，同时识别出 {len(risk_alerts)} 条配图风险提示" if risk_alerts else ""),
        "assets": assets,
        "risk_alerts": risk_alerts,
    }
