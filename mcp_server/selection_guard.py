"""正式选型与交付使用同一份需求和判定。"""
from typing import Any

from feasibility import FeasibilityVerdict, RequirementInput, evaluate_feasibility, detect_out_of_scope_text
from formulas import calculate_formula
from solution_models import FormulaSummary, SolutionPayload


def selection_gate(req: RequirementInput) -> FeasibilityVerdict:
    """保留可计算的指标。缺拍数时初步测算不能授权正式选型。"""
    result = evaluate_feasibility(req)
    if (req.scene_mode != "linescan" and req.shots_per_part is None
            and (result.allow_selection or result.verdict == "missing_params")):
        result.verdict = "missing_params"
        result.allow_selection = False
        result.title = "需求尚未齐备，请补充必填条件后再选型"
        result.missing_fields.append("shots_per_part")
        result.follow_up_questions.append("请确认每件拍摄次数，不能从速度或节拍推定。")
    return result


def check_requirement(req: RequirementInput | None, payload: SolutionPayload | None = None,
                      *, formal: bool = False) -> dict[str, Any]:
    if req is None:
        return {"status": "rejected", "message": "请提交结构化需求", "missing_fields": ["requirement"]}
    verdict = selection_gate(req) if formal else evaluate_feasibility(req)
    if not verdict.allow_selection:
        return {"status": "rejected", "message": "，".join([verdict.title, *verdict.reasons]),
                **verdict.model_dump()}
    if payload is not None:
        reason = _align_layout(payload, req)
        if reason:
            return {"status": "rejected", "message": reason}
        if verdict.verdict == "feasible_with_warnings":
            payload.notes.extend(verdict.reasons)
    return {"status": "ok", **verdict.model_dump()}


def _align_layout(payload: SolutionPayload, req: RequirementInput) -> str | None:
    if reason := payload.legacy_conflict():
        return reason
    blocked = detect_out_of_scope_text(" ".join([payload.title, payload.summary, *payload.requirements]))
    if blocked:
        return blocked.title
    layout = payload.layout
    if req.single_camera_only and (layout.camera_count or 1) > 1:
        return "单相机要求与多工位配置冲突"
    if layout.working_distance_mm is not None and layout.working_distance_mm != req.wd_mm:
        return "工作距离与已评估需求不一致，请补充 wd_mm 后重新评估"
    layout.working_distance_mm = req.wd_mm
    if payload.scene_spec:
        for station in payload.scene_spec.stations:
            if station.wd_mm is not None and station.wd_mm != req.wd_mm:
                return "工位工作距离与需求不一致"
            station.wd_mm = req.wd_mm
            if not station.fov_text or station.fov_text == "见参数表":
                station.fov_text = f"{req.fov_x_mm} mm"
    expected = {"fov_mm": req.fov_x_mm, "min_defect_mm": min(v for v in (req.min_defect_mm, req.tolerance_mm) if v is not None),
                "oversampling_factor": req.oversampling_factor}
    for name, value in expected.items():
        if getattr(layout, name) not in (None, value):
            return "方案参数与已评估需求不一致，" + name
        setattr(layout, name, value)
    for i, item in enumerate(payload.formula_results):
        if item.formula_id.upper() == "F01":
            result = calculate_formula("F01", expected)
            if result.status not in ("ok", "warning"):
                return result.message
            payload.formula_results[i] = FormulaSummary.model_validate(result, from_attributes=True)
    return None
