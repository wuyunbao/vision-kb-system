"""硬件参数 SQL 查询、品牌护栏与规则加权打分模块。

业务护栏：
- 仅允许 14 个标准品牌（中文名/英文名 格式）；
- 只输出价格档位（经济/主流/高端），不涉及任何具体金额；
- 未命中或字段为空时显式返回“参数库未收录”，绝不编造默认参数。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import quote

from sqlalchemy import Engine, bindparam, text

if __package__:
    from .published_catalog import PUBLISHED_SQL
    from .brand_catalog import ALLOWED_BRANDS, canonical_brand, canonical_term
else:
    from published_catalog import PUBLISHED_SQL
    from brand_catalog import ALLOWED_BRANDS, canonical_brand, canonical_term
ALLOWED_PRICE_TIERS: tuple[str, ...] = ("经济", "主流", "高端")
NOT_FOUND_MESSAGE = "参数库未收录"
CATEGORY_ALIASES: dict[str, str] = {
    "相机": "工业相机", "面阵相机": "normalcamera", "普通相机": "normalcamera",
    "线阵相机": "linescancamera", "线扫相机": "linescancamera", "智能相机": "smartcamera",
    "近红外相机": "nircamera", "近红外": "nircamera", "红外测温相机": "infraredtemperaturecamera",
    "红外相机": "infraredtemperaturecamera", "红外测温": "infraredtemperaturecamera",
    "3d线激光": "threelinescancamera", "3d 线激光": "threelinescancamera", "线激光": "threelinescancamera",
    "3d轮廓仪": "threelinescancamera", "激光轮廓仪": "threelinescancamera",
    "3d结构光": "threestructuredcamera", "3d 结构光": "threestructuredcamera", "结构光相机": "threestructuredcamera",
    "镜头": "工业镜头", "普通镜头": "normallens", "定焦镜头": "normallens", "fa镜头": "normallens",
    "线扫镜头": "linescanlens", "线阵镜头": "linescanlens", "远心镜头": "telecentriclens",
    "双远心镜头": "telecentriclens", "微距镜头": "macrolens", "工业光源": "光源",
    "线光源": "linelight", "高亮线光源": "linelight", "线扫光源": "linescanlight", "线阵光源": "linescanlight",
    "环形光": "ringlight", "环形光源": "ringlight", "条形光": "striplight", "条形光源": "striplight",
    "背光": "backlight", "背光源": "backlight", "同轴光": "coaxiallight", "同轴光源": "coaxiallight",
    "圆顶光": "bowlight", "穹顶光": "bowlight", "穹顶光源": "bowlight", "碗光": "bowlight", "无影光": "bowlight",
    "拱形光": "archedlight", "拱形光源": "archedlight", "弧形光": "arclight", "弧形光源": "arclight",
    "点光源": "pointlight", "面光源": "arealight", "控制器": "光源控制器",
    "线扫控制器": "linescancontroller", "智能读码器": "codereader", "扫码器": "codereader",
}


def canonical_category(value: str) -> str:
    cleaned = canonical_term(value.strip())
    return CATEGORY_ALIASES.get(cleaned.lower(), CATEGORY_ALIASES.get(value.strip().lower(), cleaned))


@dataclass(frozen=True)
class HardwareQuery:
    """硬件选型查询条件。"""

    category: str | None = None
    brand: str | None = None
    min_resolution_w: int | None = None
    interface: str | None = None
    price_tier: str | None = None
    keyword: str | None = None
    limit: int = 5
    min_resolution_h: int | None = None
    locked_w: int | None = None
    locked_h: int | None = None
    weights: dict[str, float] = field(
        default_factory=lambda: {"resolution": 0.4, "fps": 0.2, "price": 0.2, "compat": 0.2}
    )


@dataclass(frozen=True)
class HardwareCandidate:
    """标准化硬件候选结果。"""

    brand: str
    model: str
    category: str
    sensor_format: str | None
    pixel_size_um: float | None
    resolution_w: int | None
    resolution_h: int | None
    max_fps: float | None
    interface: str | None
    lens_mount: str | None
    price_tier: str
    dimensions_mm: str | None
    drawing_path: str | None
    notes: str | None
    product_id: str | None = None
    variant_id: str | None = None
    spec: dict[str, Any] = field(default_factory=dict)
    common_spec: dict[str, Any] = field(default_factory=dict)
    verified_accessories: list[dict[str, Any]] = field(default_factory=list)
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SelectionResult:
    """选型结果契约。"""

    status: str
    message: str
    candidates: list[HardwareCandidate] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "candidates": [asdict(candidate) for candidate in self.candidates],
        }


def validate_query(query: HardwareQuery) -> str | None:
    """校验查询条件是否违反品牌/价格档位护栏。"""
    if query.brand is not None and not canonical_brand(query.brand):
        return f"品牌不在标准品牌库中，仅支持 14 个标准品牌（格式：中文名/英文名）"
    if query.price_tier is not None and query.price_tier not in ALLOWED_PRICE_TIERS:
        return "价格档位仅支持：经济 / 主流 / 高端"
    if query.min_resolution_w is not None and query.min_resolution_w <= 0:
        return "最小水平分辨率必须大于 0"
    return None


def _build_sql(query: HardwareQuery, published: bool = False) -> tuple[str, dict[str, Any]]:
    if problem := validate_query(query):
        raise ValueError(problem)
    clauses = ["1 = 1"]
    params: dict[str, Any] = {}
    if query.category:
        clauses.append("(category = :category OR category_id = :category OR category_zh = :category)" if published else "category = :category")
        params["category"] = canonical_category(query.category) if published else query.category
    if query.brand:
        clauses.append("brand = :brand")
        params["brand"] = canonical_brand(query.brand)
    if query.min_resolution_w is not None:
        clauses.append("resolution_w >= :min_resolution_w")
        params["min_resolution_w"] = query.min_resolution_w
    for column, key, operator in (("resolution_h", "min_resolution_h", ">="),
                                  ("resolution_w", "locked_w", "="), ("resolution_h", "locked_h", "=")):
        if getattr(query, key) is not None:
            clauses.append(f"{column} {operator} :{key}")
            params[key] = getattr(query, key)
    if query.interface:
        clauses.append("lower(:interface) = ANY(string_to_array(lower(interface), ', '))")
        params["interface"] = query.interface
    if query.price_tier:
        clauses.append("price_tier = :price_tier")
        params["price_tier"] = query.price_tier
    if query.keyword:
        clauses.append("(model ILIKE :keyword OR notes ILIKE :keyword)")
        params["keyword"] = f"%{query.keyword}%"
    clauses.append("brand IN :allowed_brands")
    params["allowed_brands"] = list(ALLOWED_BRANDS)
    safe_limit = max(1, min(int(query.limit), 50))
    params["limit"] = safe_limit
    source = PUBLISHED_SQL + "SELECT * FROM published" if published else "SELECT * FROM hardware_cameras"
    sql = source + " WHERE " + " AND ".join(clauses) + " ORDER BY id LIMIT :limit"
    return sql, params


def _to_candidate(row: Any) -> HardwareCandidate:
    asset = getattr(row, "drawing_asset_id", None)
    return HardwareCandidate(
        product_id=getattr(row, "product_id", None),
        variant_id=getattr(row, "variant_id", None),
        brand=row.brand,
        model=row.model,
        category=row.category,
        sensor_format=row.sensor_format,
        pixel_size_um=float(row.pixel_size_um) if row.pixel_size_um is not None else None,
        resolution_w=row.resolution_w,
        resolution_h=row.resolution_h,
        max_fps=float(row.max_fps) if row.max_fps is not None else None,
        interface=row.interface,
        lens_mount=row.lens_mount,
        price_tier=row.price_tier,
        dimensions_mm=row.dimensions_mm,
        drawing_path="/api/v1/vision/images/" + quote(asset, safe="") if asset else getattr(row, "drawing_path", None),
        spec=getattr(row, "spec", None) or {},
        common_spec=getattr(row, "common_spec", None) or {},
        verified_accessories=getattr(row, "accessories", None) or [],
        notes=row.notes,
    )


def _score_candidate(candidate: HardwareCandidate, query: HardwareQuery) -> HardwareCandidate:
    weights = query.weights
    resolution_score = 0.5
    if query.min_resolution_w is not None and candidate.resolution_w is not None:
        resolution_score = 1.0 if candidate.resolution_w >= query.min_resolution_w else 0.0
    fps_score = min(candidate.max_fps / 60.0, 1.0) if candidate.max_fps is not None else 0.0
    price_pref = {"经济": 1.0, "主流": 0.7, "高端": 0.4}
    price_score = 1.0 if query.price_tier and candidate.price_tier == query.price_tier else price_pref.get(candidate.price_tier, 0.5)
    compat_score = 1.0 if query.interface and candidate.interface == query.interface else (0.6 if not query.interface else 0.2)
    score = (
        weights.get("resolution", 0.0) * resolution_score
        + weights.get("fps", 0.0) * fps_score
        + weights.get("price", 0.0) * price_score
        + weights.get("compat", 0.0) * compat_score
    )
    reasons = [
        f"分辨率满足要求: {candidate.resolution_w}x{candidate.resolution_h}" if resolution_score >= 1.0 else "分辨率未达筛选下限或未指定",
        f"最大帧率: {candidate.max_fps} fps" if candidate.max_fps is not None else "帧率字段为空",
        f"价格档位: {candidate.price_tier}",
        f"接口: {candidate.interface or '字段未收录'}",
    ]
    return HardwareCandidate(**{**asdict(candidate), "score": round(score, 4), "reasons": reasons})


def _load_db_weights(engine: Engine, fallback: dict[str, float]) -> dict[str, float]:
    """优先从 PostgreSQL selection_weights 表读取可调选型权重，失败时回退默认权重。"""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT weight_key, weight_value FROM selection_weights")).fetchall()
        if not rows:
            return fallback
        loaded = dict(fallback)
        for key, value in rows:
            loaded[str(key)] = float(value)
        return loaded
    except Exception:  # noqa: BLE001 - 权重表未初始化时优雅回退默认权重
        return fallback


def query_hardware(engine: Engine, query: HardwareQuery) -> SelectionResult:
    """执行参数化 SQL 查询并按规则权重排序，未命中统一返回“参数库未收录”。"""
    validation_error = validate_query(query)
    if validation_error is not None:
        return SelectionResult(status="invalid_query", message=validation_error)

    active_weights = _load_db_weights(engine, query.weights)
    effective_query = HardwareQuery(**{**asdict(query), "weights": active_weights})

    try:
        with engine.connect() as conn:
            published = conn.scalar(text("SELECT to_regnamespace('vision') IS NOT NULL"))
            sql, params = _build_sql(effective_query, published)
            statement = text(sql).bindparams(bindparam("allowed_brands", expanding=True))
            rows = conn.execute(statement, params).fetchall()
    except Exception:
        return SelectionResult(status="error", message="硬件参数库查询失败，请检查数据库连接或表结构")

    if not rows:
        return SelectionResult(status="not_found", message=NOT_FOUND_MESSAGE)
    candidates = [_score_candidate(_to_candidate(row), effective_query) for row in rows]
    candidates.sort(key=lambda item: (-item.score, item.model))
    return SelectionResult(status="ok", message="查询成功", candidates=candidates)
