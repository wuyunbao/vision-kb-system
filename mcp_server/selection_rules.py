"""发布视图适配。只识别有本地校验依据的配套条件，未知硬条件保留待核。"""
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import Row

if TYPE_CHECKING:
    from selection_match import Part, Stock
    from selection_plan import View

@dataclass(frozen=True)
class ScopedExclusion:
    lhs: str
    rhs: str
    conditions: object
    scenario: str | None = None


Record = Row[Any]
FAMILIES = {"相机": "camera", "工业相机": "camera", "镜头": "lens", "光源": "light",
            "光源控制器": "controller", "控制器": "controller", "3d相机": "camera3d", "读码器": "reader"}
MODES = {"3d": "3d", "面阵": "area", "线扫": "line", "旋转线扫": "rotary", "读码器": "reader"}
# 这些约束在 _optics 或 power_ok 已经对实际入选规格检查过。
CHECKED = {
    ("lens.mount", "=", "camera.mount"): (None, None),
    ("lens.image_circle_mm", ">=", "camera.sensor_diagonal_mm"): (None, "mm"),
    ("spec_controller.channel_output_w", ">=", "spec_common.power_w × 1.2"): (1.2, "W"),
    ("spec_controller.channels", ">=", "spec_light.channels"): (None, "路"),
    ("spec_controller.external_trigger", "=", "true"): (None, None),
}


def add_relation(stock: "Stock", row: Record) -> None:
    a, b = row.source_variant_id, row.target_variant_id
    if (not b or a not in stock.parts or b not in stock.parts or a == b
            or getattr(row, "status", "approved") != "approved"
            or getattr(row, "target_level", "variant") != "variant"
            or getattr(row, "match_status", "verified") != "verified"):
        return
    kind = row.relation_type
    pair = frozenset((a,b))
    if kind in ("exclusive", "excludes", "incompatible", "light_controller_exclusion") or row.exclusions:
        if row.conditions:
            stock.exclusions.append(ScopedExclusion(a, b, row.conditions))
        else:
            stock.blocked.add(pair)
        return
    if kind == "required" and not row.conditions:
        stock.required.setdefault(a, set()).add(b)
    roles = {"lens_mount": ("camera","lens"), "light_controller": ("light","controller")}
    if kind in roles and roles[kind] != (stock.parts[a].family, stock.parts[b].family):
        return
    if kind not in (*roles, "compatible", "paired_with", "required", "配套"):
        return
    if row.conditions:
        stock.conditional.setdefault(pair, []).append(row)
        return
    stock.links[a,b] = stock.links[b,a] = row.relation_id


def _conditions(data: object, parts: tuple["Part", ...], view: "View") -> bool | None:
    if data is None or data == {}:
        return True
    if not isinstance(data, dict):
        return None
    checks = {"靶面覆盖", "工作距离", "单通道功率及余量", "通道数", "外触发"}
    for key, value in data.items():
        if key in ("variant_id", "source_variant_id", "target_variant_id", "model", "product_id"):
            if not isinstance(value, str):
                return None
            field = "variant_id" if key.endswith("variant_id") else key
            if all(getattr(p.item, field) != value for p in parts):
                return False
            continue
        if key in ("source_note", "original_decision", "source_reference", "lens_variant_count"):
            continue
        if key == "spot_check" and not value:
            continue
        if key == "required_checks" and isinstance(value, list) and all(isinstance(v,str) and v in checks for v in value):
            continue
        if key in ("if", "scenario") and isinstance(value,str):
            mode = MODES.get(value.lower(), value.lower())
            if mode not in ("area","line","rotary","reader","3d"):
                return None
            if mode != view.mode and not (view.line and mode == "line"):
                return False
        elif key in ("mount","interface") and isinstance(value,str):
            mount = key == "mount"
            port = view.mount if mount else view.interface
            relevant = [p for p in parts if p.family == "camera" or mount and p.family == "lens"]
            if not relevant:
                return None
            if port and value.casefold() != port.casefold():
                return False
            if any(value.casefold() not in p.ports(mount) for p in relevant):
                return False
        else:
            return None
    return True


def scoped_links(stock: "Stock", view: "View") -> tuple[dict[tuple[str,str], str], dict[str, list[str]], dict[str, set[str]]]:
    links = stock.links.copy()
    required = {key: targets.copy() for key, targets in stock.required.items()}
    pending: dict[str, list[str]] = {}
    for rows in stock.conditional.values():
        for row in rows:
            a, b = row.source_variant_id, row.target_variant_id
            matched = _conditions(row.conditions, (stock.parts[a],stock.parts[b]), view)
            if row.relation_type == "required" and matched is not False:
                required.setdefault(a, set()).add(b)
            if matched:
                links[a,b] = links[b,a] = row.relation_id
            elif matched is None:
                pending.setdefault(a, []).append(row.relation_id)
    return links, pending, required


def applies_to(rule: Record | ScopedExclusion, parts: tuple["Part", ...], view: "View") -> bool | None:
    if rule.scenario:
        scope = _conditions({"scenario":rule.scenario}, parts, view)
        if scope is not True:
            return scope
    return _conditions(rule.conditions, parts, view)


def rule_issue(rule: Record, parts: tuple["Part", ...], view: "View") -> str:
    by_role = {p.family:p for p in parts}
    for name in (rule.subject_type, rule.object_type):
        role = FAMILIES.get(name.lower(), name.lower().removeprefix("spec_"))
        if role in {"camera","lens","light","controller","reader","camera3d"} and role not in by_role:
            return ""
    signature = rule.lhs, rule.operator, rule.rhs
    backlight = signature == ("spec_light.has_hole", "NOT BOTH", "spec_light.is_parallel")
    if rule.rule_type == "exclusive" and backlight and "light" in by_role and by_role["light"].category != "backlight":
        return ""
    pending = f"规则 {rule.rule_id} 条件或证据待核验"
    applies = applies_to(rule, parts, view)
    if applies is not True:
        return pending if applies is None else ""
    if rule.rule_type == "exclusive":
        if backlight and "light" in by_role:
            lamp = by_role["light"].specs
            if any(lamp.get(k) is False for k in ("has_hole","is_parallel")):
                return ""
            if lamp.get("has_hole") and lamp.get("is_parallel"):
                return f"规则 {rule.rule_id} 中孔与平行光互斥"
        return pending
    if signature in CHECKED and len(parts) == 4:
        threshold, unit = CHECKED[signature]
        if rule.unit not in (None, unit) or rule.threshold is not None and str(rule.threshold) != str(threshold):
            return pending
        return ""
    if signature == ("lens.resolution", ">=", "camera.required_resolution") and "lens" in by_role:
        if by_role["lens"].specs.get("resolution_mp") and rule.threshold is None and not rule.unit:
            return ""
    return pending
