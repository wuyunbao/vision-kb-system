"""兼容互斥校验规则引擎（纯标准库，无数据库强依赖）。

职责：
- 对选型后的硬件组合（相机 / 镜头 / 光源 / 控制器）做两两兼容与互斥校验；
- 规则数据与执行逻辑分离：Mock 阶段读取 ``data/compatibility_rules.json``，
  参数库落地后由 ``load_rules_from_db()`` 读取 ``vision.v_compat_rules``（字段语义一致）；
- 字段缺失时显式记录到 ``missing_attrs`` 并跳过对应规则，绝不用默认值猜测；
- 输出 ``verdict``：pass / warning / block，``allow_selection`` 仅在无阻断错误时为 True。

预留接口（供 MCP 工具 / REST v1 / 渲染前校验调用）：
- ``check_compatibility(items, requirement, source="mock", engine=None) -> CompatibilityResult``
- ``CompatibilityResult.to_dict()`` 可直接作为工具返回值。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "data" / "compatibility_rules.json"
RULE_CONFIG_KEYS = (
    "left", "right", "target", "target_attr", "when_values", "allowed",
    "forbidden", "req_attr", "limit_attr",
)
CATEGORY_ALIASES: dict[str, str] = {
    "camera": "camera", "cameras": "camera", "相机": "camera", "工业相机": "camera",
    "3d相机": "camera", "3d轮廓相机": "camera", "读码器": "camera", "读码相机": "camera",
    "lens": "lens", "lenses": "lens", "镜头": "lens", "工业镜头": "lens",
    "light": "light", "lights": "light", "光源": "light", "照明": "light", "照明光源": "light",
    "controller": "controller", "controllers": "controller", "光源控制器": "controller", "控制器": "controller",
}
IGNORED_ITEM_KEYS = {"category", "brand", "model", "attrs", "reason", "price_tier", "drawing_path", "note"}


class CompatibilitySourceError(RuntimeError):
    """规则源不可用（DB 视图未初始化 / 文件缺失 / source 非法）时抛出。"""


@dataclass(frozen=True)
class CompatibilityRule:
    """单条兼容规则（kind 决定求值方式，config 保存阈值与提示模板）。"""

    rule_id: str
    code: str
    kind: str
    severity: str
    title: str
    message: str = ""
    suggestion: str = ""
    config: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CompatibilityRule":
        config = {k: raw[k] for k in RULE_CONFIG_KEYS if k in raw}
        return cls(
            rule_id=str(raw["rule_id"]),
            code=str(raw["code"]),
            kind=str(raw["kind"]),
            severity=str(raw.get("severity") or "error"),
            title=str(raw.get("title") or ""),
            message=str(raw.get("message") or ""),
            suggestion=str(raw.get("suggestion") or ""),
            config=config,
        )


@dataclass(frozen=True)
class HardwareItem:
    """参与兼容校验的单个硬件项；attrs 为参数库字段（接口/靶面/工作距离等）。"""

    category: str
    brand: str = ""
    model: str = ""
    attrs: Mapping[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        text_value = f"{self.brand} {self.model}".strip()
        return text_value or self.category


@dataclass(frozen=True)
class Conflict:
    """一条命中的冲突或告警。"""

    rule_id: str
    code: str
    severity: str
    title: str
    message: str
    suggestion: str
    involved: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "code": self.code,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "suggestion": self.suggestion,
            "involved": list(self.involved),
        }


@dataclass(frozen=True)
class CompatibilityResult:
    """兼容校验结果契约（可直接序列化给 MCP / REST / 小程序）。"""

    verdict: str
    allow_selection: bool
    conflicts: tuple[Conflict, ...] = ()
    missing_attrs: tuple[str, ...] = ()
    skipped_rules: tuple[str, ...] = ()
    rules_checked: int = 0
    source: str = "mock"

    @property
    def errors(self) -> tuple[Conflict, ...]:
        return tuple(c for c in self.conflicts if c.severity == "error")

    @property
    def warnings(self) -> tuple[Conflict, ...]:
        return tuple(c for c in self.conflicts if c.severity == "warning")

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "allow_selection": self.allow_selection,
            "conflicts": [c.to_dict() for c in self.conflicts],
            "missing_attrs": list(self.missing_attrs),
            "skipped_rules": list(self.skipped_rules),
            "rules_checked": self.rules_checked,
            "source": self.source,
            "summary": (
                f"阻断 {len(self.errors)} 项 / 告警 {len(self.warnings)} 项 / 跳过 {len(self.skipped_rules)} 条规则"
            ),
        }


@dataclass
class _Context:
    cameras: list[HardwareItem]
    lenses: list[HardwareItem]
    lights: list[HardwareItem]
    controllers: list[HardwareItem]
    requirement: Mapping[str, Any] | None

    def items(self, category: str) -> list[HardwareItem]:
        return {
            "camera": self.cameras, "lens": self.lenses,
            "light": self.lights, "controller": self.controllers,
        }.get(category, [])


def normalize_category(raw: str) -> str | None:
    """把中文/英文/带修饰的硬件类别归一化为 camera/lens/light/controller。"""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return None
    if cleaned in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[cleaned]
    if "控制" in cleaned:
        return "controller"
    if "镜头" in cleaned or cleaned.endswith("lens"):
        return "lens"
    if "光源" in cleaned or "照明" in cleaned or cleaned == "light":
        return "light"
    if "相机" in cleaned or "读码" in cleaned or cleaned.endswith("camera"):
        return "camera"
    return None


def _parse_item(raw: Mapping[str, Any]) -> HardwareItem | None:
    category = normalize_category(str(raw.get("category") or ""))
    if category is None:
        return None
    attrs = dict(raw.get("attrs") or {})
    for key, value in raw.items():
        if key not in IGNORED_ITEM_KEYS and key not in attrs:
            attrs[key] = value
    return HardwareItem(
        category=category,
        brand=str(raw.get("brand") or ""),
        model=str(raw.get("model") or ""),
        attrs=attrs,
    )


def _parse_rules_payload(payload: Mapping[str, Any]) -> tuple[CompatibilityRule, ...]:
    rules = tuple(CompatibilityRule.from_dict(item) for item in payload.get("rules") or [])
    ids = [r.rule_id for r in rules]
    if len(ids) != len(set(ids)):
        raise CompatibilitySourceError("兼容规则表存在重复 rule_id")
    return rules


def load_rules(source: str | None = None, engine: Any = None) -> tuple[CompatibilityRule, ...]:
    """按规则源加载规则：mock（JSON 文件）或 db（vision.v_compat_rules）。"""
    resolved = (source or os.getenv("VISION_COMPAT_RULE_SOURCE") or "mock").strip().lower()
    if resolved == "mock":
        path = Path(os.getenv("VISION_COMPAT_RULES_PATH") or DEFAULT_RULES_PATH)
        if not path.is_file():
            raise CompatibilitySourceError(f"Mock 规则文件不存在：{path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CompatibilitySourceError(f"Mock 规则文件 JSON 解析失败：{exc}") from exc
        return _parse_rules_payload(payload)
    if resolved == "db":
        if engine is None:
            raise CompatibilitySourceError("source='db' 需要传入 SQLAlchemy engine")
        return load_rules_from_db(engine)
    raise CompatibilitySourceError(f"未知规则源：{resolved}（仅支持 mock / db）")


def load_rules_from_db(engine: Any) -> tuple[CompatibilityRule, ...]:
    """读取参数库兼容规则视图；表未初始化时给出可读错误而非裸露堆栈。

    约定视图字段：rule_id, code, kind, severity, title, message, suggestion, config(JSONB), enabled。
    """
    from sqlalchemy import text

    sql = text(
        "SELECT rule_id, code, kind, severity, title, message, suggestion, config "
        "FROM vision.v_compat_rules WHERE enabled = TRUE ORDER BY rule_id"
    )
    try:
        with engine.connect() as conn:
            rows = conn.execute(sql).mappings().all()
    except Exception as exc:  # noqa: BLE001 - 统一转为可读的规则源错误
        raise CompatibilitySourceError(
            "兼容规则视图 vision.v_compat_rules 尚未初始化或不可读；请先使用 Mock 规则源（source='mock'）"
        ) from exc
    rules: list[CompatibilityRule] = []
    for row in rows:
        config = row["config"]
        if isinstance(config, str):
            config = json.loads(config or "{}")
        rules.append(
            CompatibilityRule(
                rule_id=str(row["rule_id"]),
                code=str(row["code"]),
                kind=str(row["kind"]),
                severity=str(row["severity"] or "error"),
                title=str(row["title"] or ""),
                message=str(row["message"] or ""),
                suggestion=str(row["suggestion"] or ""),
                config=dict(config or {}),
            )
        )
    return tuple(rules)


def _build_context(
    items: Sequence[Mapping[str, Any]],
    requirement: Mapping[str, Any] | None,
) -> _Context:
    buckets: dict[str, list[HardwareItem]] = {"camera": [], "lens": [], "light": [], "controller": []}
    for raw in items:
        if not isinstance(raw, Mapping):
            continue
        item = _parse_item(raw)
        if item is not None:
            buckets[item.category].append(item)
    return _Context(
        cameras=buckets["camera"], lenses=buckets["lens"],
        lights=buckets["light"], controllers=buckets["controller"],
        requirement=requirement,
    )


def check_compatibility(
    items: Sequence[Mapping[str, Any]],
    requirement: Mapping[str, Any] | None = None,
    *,
    rules: Sequence[CompatibilityRule] | None = None,
    source: str | None = None,
    engine: Any = None,
) -> CompatibilityResult:
    """执行兼容互斥校验；返回结构化结果（不抛业务异常）。"""
    from compatibility_eval import evaluate_rules

    if hasattr(requirement, "model_dump"):
        requirement = requirement.model_dump()  # type: ignore[union-attr]
    resolved_source = (source or os.getenv("VISION_COMPAT_RULE_SOURCE") or "mock").strip().lower()
    rule_list = tuple(rules) if rules is not None else load_rules(source=source, engine=engine)
    conflicts, missing, skipped, checked = evaluate_rules(rule_list, items, requirement)

    order = {"error": 0, "warning": 1}
    conflicts.sort(key=lambda c: (order.get(c.severity, 2), c.rule_id))
    has_error = any(c.severity == "error" for c in conflicts)
    has_warning = any(c.severity == "warning" for c in conflicts)
    verdict = "block" if has_error else ("warning" if has_warning else "pass")
    return CompatibilityResult(
        verdict=verdict,
        allow_selection=not has_error,
        conflicts=tuple(conflicts),
        missing_attrs=tuple(sorted(missing)),
        skipped_rules=tuple(sorted(skipped)),
        rules_checked=checked,
        source=resolved_source,
    )
