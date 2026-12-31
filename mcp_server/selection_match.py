"""只在已发布、可订购规格和有明确配接依据的子集内选型。"""
from dataclasses import dataclass, field, replace
from fractions import Fraction
from math import hypot, isclose, pi
from typing import Any

from sqlalchemy import Engine, bindparam, text

from brand_catalog import ALLOWED_BRANDS, canonical_brand
from formulas import FormulaResult, calculate_formula
from published_catalog import PUBLISHED_SQL
from selection_rules import Record, ScopedExclusion, add_relation, rule_issue, scoped_links, applies_to
from selection_plan import Check, View
from selection_guard import check_requirement
from selector import HardwareCandidate, HardwareQuery, _score_candidate, _to_candidate

LIGHTS = {"暗场": {"striplight", "ringlight"}, "环形": {"ringlight"},
          "背光": {"backlight"}, "同轴": {"coaxiallight"}, "线光": {"linelight", "linescanlight"}}
SQL = PUBLISHED_SQL + """
SELECT p.*, c.family
FROM published p JOIN vision.v_catalog c USING(variant_id, product_id)
ORDER BY p.variant_id
"""


@dataclass(frozen=True)
class Part:
    item: HardwareCandidate
    family: str
    category: str
    specs: dict[str, Any]

    @property
    def key(self) -> str:
        return self.item.variant_id

    def ports(self, mount: bool = False) -> set[str]:
        ports = self.item.lens_mount if mount else self.item.interface
        return {p.strip().casefold() for p in (ports or "").split(",") if p.strip()}


@dataclass
class Stock:
    parts: dict[str, Part]
    links: dict[tuple[str, str], str]
    blocked: set[frozenset[str]]
    weights: dict[str, float]
    rules: list[Record]
    exclusions: list[Record | ScopedExclusion] = field(default_factory=list)
    conditional: dict[frozenset[str], list[Record]] = field(default_factory=dict)
    required: dict[str, set[str]] = field(default_factory=dict)

    def children(self, parent: Part, family: str) -> list[Part]:
        return [self.parts[b] for a, b in self.links if a == parent.key and self.parts[b].family == family]


@dataclass
class Kit:
    parts: tuple[Part, ...]
    relations: list[str]
    results: list[FormulaResult]
    port: str


def load_stock(engine: Engine) -> Stock:
    stock = Stock({}, {}, set(), {}, [])
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        for row in conn.execute(text(SQL).bindparams(bindparam("allowed_brands", value=ALLOWED_BRANDS, expanding=True))):
            brand = canonical_brand(row.brand)
            if brand and row.category:
                part = Part(replace(_to_candidate(row), brand=brand), row.family, row.category_id,
                            (row.spec or {}) | (row.common_spec or {}))
                stock.parts[part.key] = part
        for row in conn.execute(text("SELECT * FROM vision.v_verified_accessories ORDER BY relation_id")):
            add_relation(stock, row)
        for rule in conn.execute(text("SELECT * FROM vision.v_active_rules ORDER BY rule_id, version")):
            if rule.rule_type == "soft":
                continue
            exclusive = rule.rule_type == "exclusive"
            if exclusive and rule.lhs in stock.parts and rule.rhs in stock.parts:
                stock.exclusions.append(rule)
            elif (exclusive and rule.subject_type == rule.object_type == "variant"
                  and rule.operator == "excludes" and rule.lhs and rule.rhs and rule.lhs != rule.rhs):
                # 已下架的端点不可能出现在本次组合里，不能把规格对降成全局规则。
                continue
            else:
                stock.rules.append(rule)
        stock.weights = {x.weight_key: float(x.weight_value) for x in
                         conn.execute(text("SELECT weight_key,weight_value FROM selection_weights"))}
    return stock


def _formula(code: str, **params: float) -> FormulaResult:
    result = calculate_formula(code, params)
    if result.status not in ("ok", "warning"):
        raise ValueError(result.message)
    return result


def _optics(view: View, camera: Part, lens: Part, checks: list[Check]) -> tuple[list[FormulaResult], float]:
    c, l = camera.specs, lens.specs
    shared = camera.ports(True) & lens.ports(True)
    if not shared or view.mount and view.mount.casefold() not in shared:
        raise ValueError("镜头接口不符")
    width = c["sensor_width_mm"]
    height = c["sensor_height_mm"]
    if l["image_circle_mm"] < hypot(width, height) or not l["wd_min_mm"] <= view.wd_mm <= l["wd_max_mm"]:
        raise ValueError("像圈或工作距离不足")
    if l["focal_min_mm"] != l["focal_max_mm"]:
        raise ValueError("变焦位置待确认")
    focal = l["focal_min_mm"]
    params = dict(working_distance_mm=view.wd_mm, focal_length_mm=focal)
    results = [_formula("B01", sensor_size_mm=width, **params)]
    x = width * view.wd_mm / focal
    scale = x / c["width_px"]
    if x < view.fov_x_mm or any(c["width_px"] < t.nx * x / view.fov_x_mm for t in checks):
        raise ValueError("回代视场或横向采样不满足")
    if not view.line:
        y = height * view.wd_mm / focal
        if y < view.fov_y_mm or any(c["height_px"] < t.ny * y / view.fov_y_mm for t in checks):
            raise ValueError("纵向视场或采样不满足")
        scale = min(scale, y / c["height_px"])
        results.append(_formula("B01", sensor_size_mm=height, **params))
    for t in checks:
        if t.req.task_type == "positioning" and t.job.feature_mm:
            # 用输入的十进制量回代，避免先舍入像素当量再乘 k 改变临界判定。
            pitch = Fraction(str(width)) / c["width_px"]
            if not view.line:
                pitch = max(pitch, Fraction(str(height)) / c["height_px"])
            pixels = Fraction(str(t.job.feature_mm)) * Fraction(str(focal)) / (pitch * Fraction(str(view.wd_mm)))
            if pixels < t.req.oversampling_factor:
                raise ValueError(f"{t.job.name} 最小定位特征仅覆盖 {float(pixels):g} px，采样不足")
    if "resolution_mp" in l and l["resolution_mp"] * 1e6 < c["width_px"] * (1 if view.line else c["height_px"]):
        raise ValueError("镜头分辨率不足")
    for check in checks:
        if check.req.tolerance_mm:
            results.append(_formula("F10", tolerance_mm=check.req.tolerance_mm,
                                    pixel_equivalent_mm=max(scale, x/c["width_px"], y/c["height_px"] if not view.line else scale)))
    return results, scale


def _capture(view: View, camera: Part, checks: list[Check], scale: float) -> list[FormulaResult]:
    c = camera.specs
    takt = checks[0].req.takt_s
    speed = view.speed_mm_s
    results = []
    if view.trigger.casefold() != c["trigger_mode"].casefold():
        raise ValueError("相机触发不符")
    if view.line:
        if view.mode == "rotary" and view.fov_y_mm < pi * view.diameter_mm:
            raise ValueError("扫描长度不足一周")
        if view.mode == "rotary":
            if not isclose(speed, pi * view.diameter_mm * view.rpm / 60, rel_tol=0.001) or 60/view.rpm > takt:
                raise ValueError("转速、线速或节拍不符")
        if not speed or view.fov_y_mm > speed * takt or "编码" not in view.trigger:
            raise ValueError("线扫需要有效线速、扫描长度及编码器同步")
        rate = _formula("B04", line_speed_mm_s=speed, pixel_equivalent_y_mm=scale,
                        camera_max_line_rate_hz=c["line_rate_hz"])
        results.append(rate)
        fps = rate.extra["line_rate_setting_hz"]
    else:
        rate = _formula("F02", shots_per_piece=view.shots, takt_s=takt, camera_max_fps=c["fps"])
        results.append(rate)
        fps = rate.extra["selection_fps"]
    if not view.line:
        for check in checks:
            locked = check.req.model_copy(update=dict(locked_resolution_w=c["width_px"], locked_resolution_h=c["height_px"],
                                                     bit_depth=c["bit_depth"], locked_fps=fps))
            if check_requirement(locked)["status"] != "ok":
                raise ValueError("实际相机的分辨率、曝光或带宽未通过任务复核")
    if view.exposure_us is not None:
        if not c["exposure_min_us"] <= view.exposure_us <= c["exposure_max_us"] or view.exposure_us*fps > 1e6:
            raise ValueError("曝光范围或周期不符")
    if speed:
        if not view.line and c["shutter"].lower() not in ("global", "全局"):
            raise ValueError("运动快门待核实")
        results.append(_formula("F06", speed_mm_s=speed, exposure_us=view.exposure_us, pixel_equivalent_mm=scale))
    results.append(_formula("F03", width_px=c["width_px"], height_px=1 if view.line else c["height_px"],
                            fps=fps, bit_depth=c["bit_depth"], interface_limit_gbps=c["bandwidth_mbps"]/1000))
    return results


def power_ok(controller: Part, lights: list[Part]) -> bool:
    c = controller.specs
    channels = sum(x.specs["channels"] for x in lights)
    total = sum(x.specs["power_w"] for x in lights)
    return (c["external_trigger"] is True and c["channels"] >= channels and c["total_output_w"] >= total * 1.2
            and all(x.specs["voltage_v"] == c["output_v"] and
                    0 < x.specs["power_w"] * 1.2 <= c["channel_output_w"] for x in lights))


def _lights(view: View, stock: Stock, camera: Part, issues: set[str]) -> list[tuple[Part, Part]]:
    pairs = []
    for lamp in stock.children(camera, "light"):
        if lamp.category not in LIGHTS.get(view.lighting, set()):
            continue
        if view.lighting == "暗场" and "暗场" not in (lamp.specs.get("optical_path") or ""):
            continue
        if view.color and view.color != lamp.specs.get("color"):
            continue
        controllers = stock.children(lamp, "controller")
        if not controllers:
            issues.add(f"{lamp.item.model} 参数库未收录已核验的控制器配套")
        for ctrl in controllers:
            try:
                if power_ok(ctrl, [lamp]):
                    pairs.append((lamp, ctrl))
            except KeyError as exc:
                issues.add(f"{lamp.item.model} 与 {ctrl.item.model} 参数库未收录 {exc}")
            except TypeError:
                issues.add("光源或控制器参数缺失，参数库未收录")
    return pairs


def _integrated(v: View, cam: Part, checks: list[Check], port: str) -> Kit | None:
    c = cam.specs
    nx, ny = max(x.nx for x in checks), max(x.ny for x in checks)
    if v.mode == "reader":
        if any(x.job.kind != "code" or x.job.criterion not in c["symbologies"] for x in checks):
            return None
        if not c["wd_min_mm"] <= v.wd_mm <= c["wd_max_mm"] or c["move_mm_s"] < v.speed_mm_s:
            return None
        if c["reads_per_s"] < v.shots / checks[0].req.takt_s:
            return None
        for axis, size, needed in (("width", v.fov_x_mm, nx), ("height", v.fov_y_mm, ny)):
            if c["near_"+axis+"_mm"] < size or c[axis+"_px"] * size < needed * c["far_"+axis+"_mm"]:
                return None
    else:
        if (v.wd_mm != c["center_distance_mm"] or not c["range_min_mm"] <= v.wd_mm <= c["range_max_mm"]
                or c["mid_width_mm"] < v.fov_x_mm or c["mid_height_mm"] < v.fov_y_mm
                or c["x_resolution_mm"]*nx > v.fov_x_mm or c["y_resolution_mm"]*ny > v.fov_y_mm):
            return None
    # 发布视图没有内置照明、触发及整机配套核验结论，不能确认整套设备。
    return Kit((cam,), [], [], port)


def _kits(v: View, stock: Stock, cam: Part, checks: list[Check], issues: set[str]) -> list[Kit]:
    ports = cam.ports()
    if v.interface and v.interface.casefold() not in ports or not ports:
        return []
    port = v.interface or cam.item.interface
    if v.mode in ("reader", "3d"):
        kit = _integrated(v, cam, checks, port)
        return [kit] if kit else []
    result = []
    lights = _lights(v, stock, cam, issues)
    lenses = stock.children(cam, "lens")
    if not lenses:
        issues.add("参数库未收录已核验的相机与镜头配套")
    if not lights:
        issues.add("光源、控制器配套或功率、电压、通道、触发参数未通过核验，缺项按参数库未收录处理")
    for lens in lenses:
        try:
            formulas, scale = _optics(v, cam, lens, checks)
            formulas += _capture(v, cam, checks, scale)
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            issues.add(str(exc) if isinstance(exc, ValueError) else "参数库未收录或光学规格无效")
            continue
        for light, ctrl in lights:
            parts = (cam, lens, light, ctrl)
            if any(pair <= {p.key for p in parts} for pair in stock.blocked):
                issues.add("候选规格存在互斥或排除条件")
                continue
            keys = {p.key for p in parts}
            if any(stock.required.get(k, set()) - keys for k in keys):
                issues.add("必要配件未能确认，需核验配件规格和数量")
                continue
            links = [stock.links[a.key,b.key] for a,b in ((cam,lens),(cam,light),(light,ctrl))]
            result.append(Kit(parts, links, formulas, port))
    return result


def choose(v: View, stock: Stock, checks: list[Check]) -> tuple[list[Kit], list[str]]:
    family = {"reader":"reader", "3d":"camera3d"}.get(v.mode,"camera")
    issues: set[str] = set()
    candidates = []
    allowed, pending_kits = [], []
    links, pending, required = scoped_links(stock, v)
    exclusions = {frozenset((rule.lhs,rule.rhs)) for rule in stock.exclusions
                  if applies_to(rule,(stock.parts[rule.lhs],stock.parts[rule.rhs]),v) is not False}
    stock = replace(stock, links=links, blocked=stock.blocked | exclusions, required=required)
    for cam in stock.parts.values():
        if cam.family != family or v.brand and canonical_brand(v.brand) != cam.item.brand:
            continue
        if family == "camera" and (cam.category == "linescancamera") != v.line:
            continue
        try:
            related = [cam, *stock.children(cam, "light"), *stock.children(cam, "lens")]
            gaps = {"配套条件待核验 " + ref for p in related for ref in pending.get(p.key, [])}
            kits = _kits(v, stock, cam, checks, gaps)
            issues.update(gaps)
            unresolved = any("参数库未收录" in reason or "待核验" in reason for reason in gaps)
            if not kits and unresolved and cam.ports() and (not v.interface or v.interface.casefold() in cam.ports()):
                candidates.append(Kit((cam,), [], [], v.interface or cam.item.interface))
            for kit in kits:
                problems = {rule_issue(rule, kit.parts, v) for rule in stock.rules} - {""}
                if problems:
                    issues.update(problems)
                    pending_kits.append(kit)
                else:
                    allowed.append(kit)
        except (TypeError, AttributeError):
            issues.add("参数库未收录或规格无效")
        except KeyError as exc:
            issues.add("参数库未收录 " + str(exc))
    query = HardwareQuery(min_resolution_w=max(x.nx for x in checks), interface=v.interface, weights=stock.weights)
    allowed.sort(key=lambda kit: (-_score_candidate(kit.parts[0].item, query).score, tuple(p.key for p in kit.parts)))
    if not allowed:
        return pending_kits or candidates, sorted(issues) or ["未找到满足规格及经核验配套的组合，缺失依据按参数库未收录处理"]
    return allowed, []
