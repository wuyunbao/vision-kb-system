"""兼容互斥规则求值器：按 rule.kind 分派到各求值函数，由 compatibility.check_compatibility 调用。

与规则加载/数据模型分离，便于新增规则类型时只改本文件；字段缺失统一记录到 missing/skipped。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from compatibility import CompatibilityRule, Conflict, HardwareItem, _Context, _build_context

def _attr(item: HardwareItem, key: str) -> Any:
    value = item.attrs.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    number = _num(value)
    if number is None:
        return str(value)
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _render(template: str, values: Mapping[str, Any]) -> str:
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _conflict(rule: CompatibilityRule, values: Mapping[str, Any], involved: Sequence[str]) -> Conflict:
    return Conflict(
        rule_id=rule.rule_id,
        code=rule.code,
        severity=rule.severity,
        title=rule.title,
        message=_render(rule.message, values),
        suggestion=_render(rule.suggestion, values),
        involved=tuple(involved),
    )


def _req_value(ctx: _Context, key: str) -> tuple[Any, bool]:
    """返回 (需求字段值, 是否缺失)；未提供 requirement 时不算缺失（规则静默跳过）。"""
    if ctx.requirement is None:
        return None, False
    value = ctx.requirement.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, True
    return value, False


def _eval_attr_compare(
    rule: CompatibilityRule, ctx: _Context, *, mode: str,
) -> tuple[list[Conflict], set[str], set[str]]:
    left_path = str(rule.config["left"])
    right_path = str(rule.config["right"])
    left_cat, left_key = left_path.split(".", 1)
    right_cat, right_key = right_path.split(".", 1)
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    right_items = ctx.items(right_cat)
    left_items = ctx.items(left_cat)
    for right_item in right_items:
        right_raw = _attr(right_item, right_key)
        for left_item in left_items:
            left_raw = _attr(left_item, left_key)
            if left_raw is None or right_raw is None:
                if left_raw is None:
                    missing.add(f"{left_cat}.{left_key}")
                if right_raw is None:
                    missing.add(f"{right_cat}.{right_key}")
                skipped.add(rule.rule_id)
                continue
            if mode == "eq":
                if str(left_raw).strip().lower() != str(right_raw).strip().lower():
                    conflicts.append(
                        _conflict(rule, {"left": str(left_raw), "right": str(right_raw)},
                                  (left_item.label, right_item.label))
                    )
                continue
            left_num, right_num = _num(left_raw), _num(right_raw)
            if left_num is None or right_num is None:
                missing.add(f"{left_cat}.{left_key}" if left_num is None else f"{right_cat}.{right_key}")
                skipped.add(rule.rule_id)
                continue
            values = {"left": _fmt(left_num), "right": _fmt(right_num)}
            if mode == "min" and left_num < right_num:
                conflicts.append(_conflict(rule, values, (left_item.label, right_item.label)))
            elif mode == "max" and left_num > right_num:
                conflicts.append(_conflict(rule, values, (left_item.label, right_item.label)))
    return conflicts, missing, skipped


def _eval_camera_type_requires(
    rule: CompatibilityRule, ctx: _Context,
) -> tuple[list[Conflict], set[str], set[str]]:
    target_cat = str(rule.config.get("target") or "lens")
    target_attr = str(rule.config.get("target_attr") or "")
    when_values = {str(v).lower() for v in rule.config.get("when_values") or []}
    allowed = {str(v).lower() for v in rule.config.get("allowed") or []}
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    targets = ctx.items(target_cat)
    for cam in ctx.cameras:
        cam_type = _attr(cam, "camera_type")
        if cam_type is None:
            missing.add("camera.camera_type")
            skipped.add(rule.rule_id)
            continue
        if str(cam_type).lower() not in when_values:
            continue
        for target in targets:
            value = _attr(target, target_attr)
            if value is None:
                missing.add(f"{target_cat}.{target_attr}")
                skipped.add(rule.rule_id)
                continue
            if str(value).lower() not in allowed:
                values = {
                    "value": value, "camera_type": cam_type,
                    "allowed": "/".join(sorted(allowed)),
                }
                conflicts.append(_conflict(rule, values, (cam.label, target.label)))
    return conflicts, missing, skipped


def _eval_lens_light_requires(
    rule: CompatibilityRule, ctx: _Context,
) -> tuple[list[Conflict], set[str], set[str]]:
    when_values = {str(v).lower() for v in rule.config.get("when_values") or []}
    allowed = {str(v).lower() for v in rule.config.get("allowed") or []}
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    for lens in ctx.lenses:
        lens_type = _attr(lens, "lens_type")
        if lens_type is None:
            missing.add("lens.lens_type")
            skipped.add(rule.rule_id)
            continue
        if str(lens_type).lower() not in when_values:
            continue
        for light in ctx.lights:
            lighting = _attr(light, "lighting")
            if lighting is None:
                missing.add("light.lighting")
                skipped.add(rule.rule_id)
                continue
            if str(lighting).lower() not in allowed:
                conflicts.append(_conflict(rule, {"value": lighting}, (lens.label, light.label)))
    return conflicts, missing, skipped


def _eval_requirement_forbidden(
    rule: CompatibilityRule, ctx: _Context,
) -> tuple[list[Conflict], set[str], set[str]]:
    req_attr = str(rule.config.get("req_attr") or "")
    when_values = {str(v).lower() for v in rule.config.get("when_values") or []}
    forbidden = {str(v).lower() for v in rule.config.get("forbidden") or []}
    target_cat = str(rule.config.get("target") or "light")
    target_attr = str(rule.config.get("target_attr") or "lighting")
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    req_val, req_missing = _req_value(ctx, req_attr)
    if req_missing:
        missing.add(f"requirement.{req_attr}")
        skipped.add(rule.rule_id)
        return conflicts, missing, skipped
    if req_val is None or str(req_val).lower() not in when_values:
        return conflicts, missing, skipped
    for target in ctx.items(target_cat):
        value = _attr(target, target_attr)
        if value is None:
            missing.add(f"{target_cat}.{target_attr}")
            skipped.add(rule.rule_id)
            continue
        if str(value).lower() in forbidden:
            conflicts.append(_conflict(rule, {"value": value, "req_value": req_val}, (target.label,)))
    return conflicts, missing, skipped


def _eval_wd(
    rule: CompatibilityRule, ctx: _Context, *, mode: str,
) -> tuple[list[Conflict], set[str], set[str]]:
    limit_attr = str(rule.config.get("limit_attr") or "min_wd_mm")
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    wd_raw, wd_missing = _req_value(ctx, "wd_mm")
    if wd_missing:
        missing.add("requirement.wd_mm")
        skipped.add(rule.rule_id)
        return conflicts, missing, skipped
    wd = _num(wd_raw)
    if wd is None:
        return conflicts, missing, skipped
    for lens in ctx.lenses:
        limit = _num(_attr(lens, limit_attr))
        if limit is None:
            missing.add(f"lens.{limit_attr}")
            skipped.add(rule.rule_id)
            continue
        hit = wd < limit if mode == "min" else wd > limit
        if hit:
            conflicts.append(_conflict(rule, {"wd": _fmt(wd), "value": _fmt(limit)}, (lens.label,)))
    return conflicts, missing, skipped


def _eval_bandwidth(
    rule: CompatibilityRule, ctx: _Context,
) -> tuple[list[Conflict], set[str], set[str]]:
    required = ("width_px", "height_px", "fps", "bit_depth", "interface_bandwidth_mbps")
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    for cam in ctx.cameras:
        values: dict[str, float] = {}
        for key in required:
            number = _num(_attr(cam, key))
            if number is None:
                missing.add(f"camera.{key}")
                skipped.add(rule.rule_id)
                values = {}
                break
            values[key] = number
        if not values:
            continue
        need = values["width_px"] * values["height_px"] * values["fps"] * values["bit_depth"] / 8.0 * 1.15 / 1e6
        # 接口标称带宽为 Mbps，换算为 MB/s 后取 85% 可用上限（与 F03 口径一致）
        limit = values["interface_bandwidth_mbps"] * 0.85 / 8.0
        if need > limit:
            conflicts.append(
                _conflict(
                    rule,
                    {
                        "need": f"{need:.1f}", "limit": f"{limit:.1f}",
                        "bw": _fmt(values["interface_bandwidth_mbps"]),
                    },
                    (cam.label,),
                )
            )
    return conflicts, missing, skipped


_EVALUATORS: dict[str, Callable[[CompatibilityRule, _Context], tuple[list[Conflict], set[str], set[str]]]] = {
    "attr_eq": lambda rule, ctx: _eval_attr_compare(rule, ctx, mode="eq"),
    "attr_min": lambda rule, ctx: _eval_attr_compare(rule, ctx, mode="min"),
    "attr_max": lambda rule, ctx: _eval_attr_compare(rule, ctx, mode="max"),
    "camera_type_requires": _eval_camera_type_requires,
    "lens_light_requires": _eval_lens_light_requires,
    "requirement_forbidden": _eval_requirement_forbidden,
    "wd_min": lambda rule, ctx: _eval_wd(rule, ctx, mode="min"),
    "wd_max": lambda rule, ctx: _eval_wd(rule, ctx, mode="max"),
    "bandwidth": _eval_bandwidth,
}


def evaluate_rules(
    rules: Sequence[CompatibilityRule],
    items: Sequence[Mapping[str, Any]],
    requirement: Mapping[str, Any] | None,
) -> tuple[list[Conflict], set[str], set[str], int]:
    """逐条求值，返回 (conflicts, missing_attrs, skipped_rules, rules_checked)。"""
    ctx = _build_context(items, requirement)
    conflicts: list[Conflict] = []
    missing: set[str] = set()
    skipped: set[str] = set()
    checked = 0
    for rule in rules:
        evaluator = _EVALUATORS.get(rule.kind)
        if evaluator is None:
            skipped.add(rule.rule_id)
            missing.add(f"rule_kind.{rule.kind}")
            continue
        rule_conflicts, rule_missing, rule_skipped = evaluator(rule, ctx)
        conflicts.extend(rule_conflicts)
        missing |= rule_missing
        skipped |= rule_skipped
        if rule.rule_id not in rule_skipped:
            checked += 1
    return conflicts, missing, skipped, checked
