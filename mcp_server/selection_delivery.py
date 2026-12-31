"""一次选型形成设备位、规格清单与展示内容。导出从本人审计记录重查，不接受模型提供的组合 BOM。"""
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from formulas import calculate_formula
from renderer import render_solution
from scene_spec import SceneSpec, StationSpec
from selection_budget import load_book, signed
from selection_compare import Option, compare, light_supported, rating, summary
from selection_rules import applies_to
from selection_match import Kit, Part, Stock, choose, load_stock, power_ok
from selection_algorithms import AlgorithmRecommendation, LABELS, NAMES, recommend
from selection_plan import Check, Plan, SCALE, View, assess, workpiece_shape
from solution_models import BomItem, FormulaSummary, OpticalLayout, SelectedHardware, SolutionPayload

LIGHT = {"暗场":"darkfield_strip", "环形":"brightfield_ring", "同轴":"coaxial", "背光":"backlight", "线光":"line_light"}
Reply = dict[str, Any]


@dataclass
class Position:
    part: Part
    groups: list[int]


def _description(i: int, v: View) -> str:
    exposure = f"曝光 {v.exposure_us:g} μs，" if v.exposure_us is not None else ""
    return (f"视角{i+1} {v.station} {v.direction} {NAMES[v.mode]}，视场 {v.fov_x_mm:g}×{v.fov_y_mm:g} mm，"
            + (f"每件 {v.shots} 拍，" if v.shots else "") + exposure + f"WD {v.wd_mm:g} mm，{v.speed_mm_s:g} mm/s，{v.trigger}，{v.lighting or '内置条件待核验'}。"
            + (f"直径 {v.diameter_mm:g} mm，{v.rpm:g} rpm。" if v.mode == "rotary" else "") + (v.share_basis if len(v.tasks) > 1 else ""))


def _task(t: Check) -> str:
    j = t.job
    dep = "使用" + "、".join(j.uses) + "的输出，" if j.uses else ""
    key = SCALE.get(j.kind, "feature_mm")
    label = LABELS[key]
    feature = f"最小定位特征 {j.feature_mm:g} mm，" if t.req.task_type == "positioning" and j.feature_mm else ""
    return (f"视角{t.group+1} {j.region} {j.name}，{dep}{j.datum} {j.criterion} "
            f"{feature}{label} {getattr(j,key):g} mm，k={t.req.oversampling_factor}，"
            f"至少 {t.nx}"+(f"×{t.ny}" if t.ny else " 单行")+" px，输出 "+j.output)


def _station(i: int, v: View, kit: Kit, shape: str | None) -> StationSpec:
    camera, lens, lamp, _ = kit.parts
    return StationSpec(name=f"{v.station}·{v.direction} V{i+1}", camera_type="linescan" if v.line else "area_2d",
                       camera_label=camera.item.model, lens_label=lens.item.model, light_label=lamp.item.model,
                       interface=kit.port, lens_type="linescan" if v.line else "fa", lighting=LIGHT[v.lighting],
                       mount="rotary_axis" if v.mode=="rotary" else "side_angle" if "侧" in v.direction else "overhead_gantry",
                       workpiece=shape or ("cylinder_shaft" if v.mode=="rotary" else "flat_plate"),
                       workpiece_label="、".join(dict.fromkeys(j.region for j in v.tasks)),
                       wd_mm=v.wd_mm, fov_text=f"{v.fov_x_mm:g}×{v.fov_y_mm:g} mm")


def _positions(plan: Plan, kits: dict[int, Kit], issues: list[str]) -> dict[str, Position]:
    positions: dict[str, Position] = {}
    shares: dict[str, str] = {}
    for i, kit in kits.items():
        for part in kit.parts:
            slot = f"v{i+1}_{part.family}"
            share = plan.views[i].share_controller
            if share and part.family == "controller":
                slot = shares.setdefault(share, slot)
            pos = positions.setdefault(slot, Position(part, []))
            if pos.part.key != part.key:
                issues.append(f"视角{i+1} 指定共用的控制器规格不一致")
            pos.groups.append(i)
            if part.family == "controller" and not power_ok(part, [kits[g].parts[2] for g in pos.groups]):
                issues.append(f"视角{i+1} 共用控制器的通道或功率不足")
    return positions


def _bom(positions: dict[str, Position]) -> list[Reply]:
    rows: dict[str, Reply] = {}
    for key, pos in positions.items():
        p = pos.part
        item = p.item
        row = rows.setdefault(p.key, dict(product_id=item.product_id, variant_id=p.key, brand=item.brand,
                                         model=item.model, category=item.category, price_tier=item.price_tier,
                                         quantity=0, slots=[], adoption="selected", source="vision.v_catalog / v_specs"))
        row["slots"].append(key)
        row["quantity"] += 1
    return list(rows.values())


def _formula_rows(checks: list[Check], kits: dict[int, Kit]) -> list[FormulaSummary]:
    rows = []
    for t in checks:
        q = t.req
        f = calculate_formula("F01", dict(fov_mm=q.fov_x_mm, min_defect_mm=q.min_defect_mm or q.tolerance_mm,
                                          oversampling_factor=q.oversampling_factor))
        if f.status not in ("ok", "warning") or f.recommended_pixels != t.nx:
            raise ValueError("任务采样结果不一致")
        rows.append(FormulaSummary.model_validate(f, from_attributes=True).model_copy(
            update={"name": f"视角{t.group+1} {t.job.name} 横向采样"}))
    for i, kit in kits.items():
        for f in kit.results:
            rows.append(FormulaSummary.model_validate(f, from_attributes=True).model_copy(
                update={"name": f"视角{i+1} {f.name}"}))
    return rows


class ExactItem(BomItem):
    product_id: str
    variant_id: str
    slots: list[str]
    adoption: str
    source: str


_TECH = frozenset("""
length_mm width_mm height_mm weight_g power_w voltage_v current_a temperature_min_c temperature_max_c
width_px height_px pixel_um sensor_width_mm sensor_height_mm fps line_rate_hz bit_depth exposure_min_us
exposure_max_us bandwidth_mbps spectral_min_nm spectral_max_nm measure_min_c measure_max_c temperature_accuracy_c
focal_min_mm focal_max_mm aperture_min aperture_max image_circle_mm resolution_mp resolution_lp_mm wd_min_mm
wd_max_mm magnification_min magnification_max distortion_pct telecentricity_deg fov_width_mm fov_height_mm
dof_min_mm dof_max_mm wavelength_nm angle_deg total_length_mm active_length_mm active_width_mm outer_diameter_mm
inner_diameter_mm outer_radius_mm inner_radius_mm center_hole_mm has_hole is_parallel channels pwm_hz
total_output_w channel_output_w output_v total_output_a channel_output_a input_min_v input_max_v external_trigger
delay_us pulse_width_us
""".split())


class CombinedSolution(SolutionPayload):
    bom: list[ExactItem]
    algorithm_recommendations: list[AlgorithmRecommendation]

    @property
    def algorithm_sections(self) -> list[list[str]]:
        return [item.lines() for item in self.algorithm_recommendations]


def _payload(plan: Plan, checks: list[Check], kits: dict[int, Kit], slots: dict[str, Position],
             bom: list[Reply]) -> CombinedSolution:
    count = len({v.station for v in plan.views})
    scene = SceneSpec(physical_station_count=count, title=f"系统布局与光路 · {count} 个工位",
                      stations=[_station(i, plan.views[i], kit, workpiece_shape(plan)) for i, kit in kits.items()],
                      controller_label=" / ".join(p.part.item.model for p in slots.values() if p.part.family=="controller"),
                      ipc_label="处理平台（参数库未收录）", downstream_label=" / ".join(t.job.output for t in checks))
    hardware, items = [], []
    for b in bom:
        p = slots[b["slots"][0]].part
        detail = " ".join(f"{k}={v}" for k,v in p.specs.items() if (k in _TECH and isinstance(v,(int,float))) or k in ("color", "optical_path", "trigger_mode"))
        desc = f"{b['product_id']} / {p.key}，{p.item.interface or ''} {p.item.lens_mount or ''} {detail}"
        note = "；".join(f"{slot} → 视角" + "、".join(str(i+1) for i in slots[slot].groups) for slot in b["slots"])
        items.append(ExactItem(**b, key_params=desc, note=note))
        hardware.append(SelectedHardware(**b, reason=f"发布规格与已核验配套，{note}"))
    steps = ["触发采集"] + [f"V{t.group+1} {t.job.name}→{t.job.output}" for t in checks] + ["汇总与追溯"]
    links = [f"视角{i+1} 配接依据 " + "、".join(k.relations) for i,k in kits.items()]
    notes = [w for t in checks for w in t.warnings] + [w for k in kits.values() for f in k.results for w in f.warnings]
    return CombinedSolution(title=plan.workpiece + "机器视觉方案", scene_spec=scene, workflow_steps=steps,
                           layout=OpticalLayout(camera_count=len(kits), notes="每个视角表示一套采集设备，同工位可有多个视角。"),
                           summary=f"{plan.material}，{plan.surface}，节拍 {plan.takt_s:g} 秒/件，"
                                   f"{len(set(v.station for v in plan.views))} 个工位，{len(kits)} 个视角。",
                           requirements=[_description(i,v) for i,v in enumerate(plan.views)] + [_task(t) for t in checks],
                           algorithm_recommendations=[
                               recommend(plan, t, kits[t.group].parts[0].item.model) for t in checks],
                           selected_hardware=hardware, bom=items, formula_results=_formula_rows(checks,kits),
                           notes=links + notes + ["按实际样件复核照明对比度、标定误差和处理节拍。"])


def _compatible(plan: Plan, stock: Stock, selected: dict[int, Kit]) -> bool:
    keys = {p.key for k in selected.values() for p in k.parts}
    if any(pair <= keys for pair in stock.blocked):
        return False
    for rule in stock.exclusions:
        if {rule.lhs,rule.rhs} <= keys:
            pair = (stock.parts[rule.lhs],stock.parts[rule.rhs])
            if any(applies_to(rule,pair,plan.views[i]) is not False for i,k in selected.items()
                   if any(p in pair for p in k.parts)):
                return False
    errors: list[str] = []
    _positions(plan, selected, errors)
    return not errors


_SEARCH_LIMIT = 4096


def _combinations(plan: Plan, stock: Stock, options: dict[int, list[Kit]]) -> Iterator[dict[int, Kit]]:
    # 只在已完成组内校验的候选之间回退。先裁掉不可能共用的控制器。
    groups: dict[str, set[str]] = {}
    for i, choices in options.items():
        group = plan.views[i].share_controller
        if group:
            keys = {k.parts[-1].key for k in choices}
            groups.setdefault(group, keys).intersection_update(keys)
    selected: dict[int, Kit] = {}
    attempts = 0

    def extend(i: int) -> Iterator[dict[int, Kit]]:
        nonlocal attempts
        if i == len(options):
            yield selected.copy()
            return
        group = plan.views[i].share_controller
        for kit in options[i]:
            if group and kit.parts[-1].key not in groups[group]:
                continue
            attempts += 1
            if attempts > _SEARCH_LIMIT:
                raise OverflowError
            selected[i] = kit
            if _compatible(plan, stock, selected):
                yield from extend(i + 1)
            del selected[i]

    yield from extend(0)


def _pick(plan: Plan, stock: Stock, options: dict[int, list[Kit]]) -> dict[int, Kit]:
    return next(_combinations(plan, stock, options), {})


def _check_variants(plan: Plan, stock: Stock, choices: dict[int, list[Kit]], kits: dict[int, Kit],
                    issues: list[str]) -> None:
    for i, best in kits.items():
        # 只有仍能完成整套配置的同型号不同规格才需要消歧。
        variants = [k for k in choices[i] if any(a.item.product_id == b.item.product_id and a.key != b.key
                                                  for a,b in zip(best.parts,k.parts))]
        if variants and _pick(plan, stock, choices | {i:variants}):
            issues.append(f"视角{i+1} 同型号有多种合格规格，请确认接口、镜头卡口或光源颜色")


def _models(kit: Kit) -> tuple[str | None, ...]:
    return tuple(part.item.product_id for part in kit.parts)


def _resolve(plan: Plan, stock: Stock, choices: dict[int, list[Kit]], issues: list[str]) -> dict[int, Kit]:
    try:
        kits = _pick(plan, stock, choices)
        if not kits:
            issues.append("无满足跨视角互斥、共享控制器通道及总功率要求的组合")
        # 无其他型号可退时，报价不能消歧，先保留原有追问和免查价行为。
        if plan.budget is None or all(len({_models(k) for k in group}) <= 1 for group in choices.values()):
            _check_variants(plan, stock, choices, kits, issues)
        return kits
    except OverflowError:
        issues.append("组合候选过多，请先限定接口、品牌或共用条件")
        return {}


@dataclass(repr=False)
class Pricing:
    engine: Engine
    email: str
    seal: str = ""


def _compare(plan: Plan, stock: Stock, choices: dict[int, list[Kit]], first: dict[int, Kit],
             pricing: Pricing, response: Reply) -> dict[int, Kit]:
    budget = plan.budget
    if budget is None:
        return first
    candidates = []
    truncated = light_gap = False
    try:
        for kits in _combinations(plan, stock, choices):
            if not light_supported(first, kits):
                light_gap = True
                continue
            candidates.append((kits, _bom(_positions(plan, kits, []))))
    except OverflowError:
        truncated = True
    variants = {item["variant_id"] for _, bom in candidates for item in bom}
    book = load_book(pricing.engine, pricing.email, budget, variants)
    options = [Option(kits, book.quote(bom), rating(budget, kits)) for kits, bom in candidates]
    if budget.preference == "limit":
        # 同型号的规格可能被其他型号隔开。按型号组合首次出现的顺序判断是否有可行报价。
        groups: dict[tuple[tuple[str | None, ...], ...], list[Option]] = {}
        for option in options:
            models = tuple(_models(kit) for kit in option.kits.values())
            groups.setdefault(models, []).append(option)
        options = [item for group in groups.values() for item in group]
    decision = compare(budget, options, truncated, light_gap)
    selected = decision.selected.kits
    report = decision.public()
    if decision.status != "ok":
        response.update(budget=report, message=summary(report), status=decision.status)
        response["technical_candidate"] = _bom(_positions(plan, selected, []))
        if decision.status == "clarify":
            response["missing_fields"] = [decision.reason]
        return {}
    issues: list[str] = []
    # 只核验拟选型号，但不得用报价排除其余技术可行规格。
    try:
        _check_variants(plan, stock, choices, selected, issues)
    except OverflowError:
        issues.append("规格核验达到上限，请限定规格")
    if issues:
        response.update(status="clarify", message="；".join(issues), missing_fields=issues)
        return {}
    response.update(budget=report, message=summary(report))
    pricing.seal = book.seal(pricing.email, variants)
    return selected


def _match(plan: Plan, checks: list[Check], stock: Stock, response: Reply, pricing: Pricing) -> CombinedSolution | None:
    choices: dict[int, list[Kit]] = {}
    issues: list[str] = []
    for i, view in enumerate(plan.views):
        options, reasons = choose(view, stock, [t for t in checks if t.group == i])
        choices[i] = options
        issues.extend(f"视角{i+1} " + reason for reason in reasons)
        if options and view.mode in ("reader","3d"):
            issues.append(f"视角{i+1} 整机的照明与触发配套待核实")
    kits = {} if issues else _resolve(plan, stock, choices, issues)
    for t in checks:
        if t.job.angle_deg:
            issues.append(f"{t.job.name} 角度精度 {t.job.angle_deg}° 尚需标定基线与角误差验证")
    if issues:
        if plan.budget:
            state = "unknown" if any("组合候选过多" in s for s in issues) else "technical_unconfirmed"
            response["budget"] = dict(budget_status=state, quote_status="unpriced", checked_items=0)
        alternatives = [[p.key for p in k.parts] for group in choices.values() for k in group]
        response["candidate_specs"] = [
            dict(product_id=p.item.product_id, variant_id=p.key, model=p.item.model, interface=p.item.interface,
                 mount=p.item.lens_mount, color=p.specs.get("color"))
            for p in (stock.parts[key] for key in sorted({k for group in alternatives for k in group}))]
        response.update(status="clarify" if alternatives and any("多种" in s for s in issues) else
                        "partial" if kits or alternatives else "no_match", message="；".join(issues),
                        required_pending=issues, alternative=alternatives)
        return None
    kits = _compare(plan, stock, choices, kits, pricing, response)
    if not kits:
        return None
    slots = _positions(plan, kits, issues)
    bom = _bom(slots)
    response.update(bom=bom, pairing_evidence=[k.relations for k in kits.values()])
    if len(kits)>6 or len(checks)+2>7:
        response.update(status="partial", message="完整选型已保留，当前预览最多6个采集组、7个流程步骤。超出容量，暂不能完整导出。")
        return None
    return _payload(plan, checks, kits, slots, bom)


def prepare(plan: Plan, engine: Engine | None, evaluate: bool = False, *, email: str = "") -> tuple[Reply, SolutionPayload | None]:
    if plan.budget and (question := plan.budget.question([v.mode for v in plan.views])):
        return dict(status="clarify", message=question, missing_fields=[question], follow_up_questions=[question]), None
    try:
        checks, questions = assess(plan)
    except ValueError:
        return dict(status="clarify", message="请核对任务名称、依赖方向和重复或循环引用。"), None
    if questions:
        return dict(status="rejected" if checks or any("E-" in q for q in questions) else "clarify",
                    message="暂不能选型，请核对全部必填条件", missing_fields=questions,
                    follow_up_questions=questions, verified_tasks=[_task(t) for t in checks]), None
    response = dict(status="ok", message="各任务可进入选型", tasks=[_task(t) for t in checks],
                    views=[_description(i,v) for i,v in enumerate(plan.views)])
    if evaluate:
        return response, None
    if engine is None:
        return dict(status="error", message="选型数据库未连接"), None
    try:
        pricing = Pricing(engine, email)
        payload = _match(plan, checks, load_stock(engine), response, pricing)
    except SQLAlchemyError:
        return dict(status="error", message="发布规格或配套服务不可用"), None
    if payload:
        response["bom"] = [item.model_dump() for item in payload.bom]
        response["algorithm_recommendations"] = [a.model_dump() for a in payload.algorithm_recommendations]
        response["formula_results"] = [f.model_dump() for f in payload.formula_results]
        message = "组合选型通过，用户明确要求生成后仅传 selection_ref 导出。"
        if plan.budget:
            payload.summary += response["message"]
            payload.notes.append(response["message"])
            ref = signed([plan.model_dump(), payload.model_dump(), pricing.seal])[:24]
            message += response["message"]
        else:
            content = [plan.model_dump(exclude={"budget"}), payload.model_dump(), response["bom"]]
            ref = sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        response["parameter_basis"] = "F02 为理论需求和选型下限，设备 fps 为产品库额定帧率，现场性能需另行实测。"
        response.update(selection_ref=ref, message=message)
    return response, payload


def export_selected(engine: Engine | None, email: str, ref: str, formats: list[str] | None = None) -> Reply:
    if not email or engine is None:
        return dict(status="rejected", message="请使用已验证身份和可用审计库")
    from native_review import branch_keys
    with engine.connect() as conn:
        row = conn.execute(text("""SELECT tool_args->'plan', result_summary FROM audit_logs
            WHERE user_email=:email AND tool_name IN ('query_hardware_sql','evaluate_requirement_feasibility')
              AND tool_args->>'plan' IS NOT NULL AND COALESCE(tool_args->>'_turn','') = ANY(:keys)
            ORDER BY id DESC LIMIT 1"""), dict(email=email, keys=branch_keys() or [""])).first()
    if not row or row[1] != ref:
        return dict(status="rejected", message="组合选型已变更或未核验，请重新选型")
    result, payload = prepare(Plan.model_validate(row[0]), engine, email=email)
    if not payload or result.get("selection_ref") != ref:
        return dict(status="rejected", message="规格或选型依据已变化，请重新选型")
    from compat_guard import apply_compatibility_notes, block_message, evaluate_payload_compatibility
    from compatibility import CompatibilitySourceError
    try:
        compat = evaluate_payload_compatibility(payload, engine=engine)
    except CompatibilitySourceError:
        return dict(status="error", message="兼容规则不可用，请核对配置")
    if not compat.allow_selection:
        return dict(status="rejected", message=block_message(compat), compatibility=compat.to_dict())
    apply_compatibility_notes(payload, compat)
    exported = render_solution(payload) if formats is None else render_solution(payload, formats=formats)
    exported["compatibility"] = compat.to_dict()
    exported.pop("files", None)
    exported["solution"] = payload.model_dump() | {"selection_ref":ref}
    return exported
