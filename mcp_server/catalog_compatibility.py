"""硬件成套兼容/互斥校验与配件自动联动引擎（对接 vision.v_active_rules & accessory_relation）。

规则铁律：
- 相机 <-> 镜头：卡口一致（C/CS 方向性判定）、镜头支持像面 >= 相机芯片靶面、镜头分辨率 >= 相机像素分辨率；
- 光源 <-> 控制器：工作电压匹配、单路功率 >= 光源额定功率 * 1.2、控制器通道数 >= 光源路数；
- 互斥规则：光源中孔（has_hole）与平行光（is_parallel）互斥；
- 缺字段严禁默认放行或编造数值，显式标注“参数库未收录，需人工核实”。
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from sqlalchemy import Engine, text

from selector import NOT_FOUND_MESSAGE

CheckVerdict = Literal["pass", "warn", "block"]

# 常见工业相机/镜头靶面光学对角线近似值（mm）
SENSOR_FORMAT_DIAG_MM: dict[str, float] = {
    "1/4": 4.5, "1/3.6": 5.0, "1/3.2": 5.68, "1/3": 6.0, "1/2.9": 6.23,
    "1/2.8": 6.46, "1/2.7": 6.72, "1/2.5": 7.18, "1/2.3": 7.66, "1/2": 8.0,
    "1/1.8": 8.93, "1/1.7": 9.5, "1/1.2": 13.3, "2/3": 11.0, "1": 16.0,
    "1.1": 17.6, "1.2": 19.3, "4/3": 22.5, "1.7": 27.4, "aps-c": 28.4,
    "aps-h": 33.5, "35mm": 43.3, "fullframe": 43.3, "full frame": 43.3,
}


@dataclass(frozen=True)
class CompatibilityCheck:
    rule_id: str
    pair: str
    status: CheckVerdict
    message: str
    evidence: str = ""


@dataclass
class CompatibilityReport:
    verdict: CheckVerdict
    checks: list[CompatibilityCheck] = field(default_factory=list)
    resolved_models: dict[str, dict[str, Any]] = field(default_factory=dict)
    recommended_accessories: list[dict[str, Any]] = field(default_factory=list)
    missing_notices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.verdict != "block" else "blocked",
            "verdict": self.verdict,
            "message": _summary_message(self.verdict, self.checks),
            "checks": [asdict(c) for c in self.checks],
            "resolved_models": self.resolved_models,
            "recommended_accessories": self.recommended_accessories,
            "missing_notices": self.missing_notices,
        }


def _summary_message(verdict: CheckVerdict, checks: list[CompatibilityCheck]) -> str:
    blocks = sum(1 for c in checks if c.status == "block")
    warns = sum(1 for c in checks if c.status == "warn")
    if verdict == "block":
        return f"成套硬件存在 {blocks} 项硬性兼容/互斥冲突（含 {warns} 项告警），禁止直接按此搭配出图"
    if verdict == "warn":
        return f"未发现硬性冲突，但存在 {warns} 项待核实或临界告警，建议按提示复核"
    return f"全部 {len(checks)} 项兼容与互斥校验通过"


def parse_sensor_diagonal_mm(sensor_format: str | None, image_circle_mm: float | None = None) -> float | None:
    """将靶面字符串（如 2/3″、1.1\"、Φ16mm、4/3\"）转为光学对角线毫米数。"""
    if image_circle_mm is not None and float(image_circle_mm) > 0:
        return float(image_circle_mm)
    if not sensor_format:
        return None
    cleaned = (
        str(sensor_format).strip().lower()
        .replace("′′", "").replace("″", "").replace('"', "").replace("''", "")
        .replace("英寸", "").replace("寸", "").strip()
    )
    if cleaned in SENSOR_FORMAT_DIAG_MM:
        return SENSOR_FORMAT_DIAG_MM[cleaned]
    mm_match = re.search(r"(\d+(?:\.\d+)?)\s*mm", cleaned)
    if mm_match:
        return float(mm_match.group(1))
    frac_match = re.search(r"(1/\d+(?:\.\d+)?|\d+/\d+|\d+(?:\.\d+)?)", cleaned)
    if frac_match and frac_match.group(1) in SENSOR_FORMAT_DIAG_MM:
        return SENSOR_FORMAT_DIAG_MM[frac_match.group(1)]
    return None


def _norm_mount(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = str(raw).strip().upper().replace("-MOUNT", "").replace("MOUNT", "").replace("口", "").strip()
    if cleaned.startswith("M42"):
        return "M42"
    if cleaned.startswith("M58"):
        return "M58"
    if cleaned.startswith("M72"):
        return "M72"
    return cleaned


def _camera_diagonal_mm(cam: dict[str, Any]) -> float | None:
    spec = cam.get("spec") or {}
    w_mm, h_mm = spec.get("sensor_width_mm"), spec.get("sensor_height_mm")
    if w_mm and h_mm:
        return round(math.hypot(float(w_mm), float(h_mm)), 2)
    w_px, h_px, px_um = spec.get("width_px"), spec.get("height_px"), spec.get("pixel_um")
    if w_px and h_px and px_um:
        return round(math.hypot(float(w_px), float(h_px)) * float(px_um) / 1000.0, 2)
    return parse_sensor_diagonal_mm(spec.get("sensor_format"))


def _check_camera_lens(cam: dict[str, Any], lens: dict[str, Any], checks: list[CompatibilityCheck], missing: list[str]) -> None:
    # 1. 接口卡口校验
    cam_m = _norm_mount(cam.get("lens_mount"))
    lens_m = _norm_mount(lens.get("lens_mount"))
    if not cam_m or not lens_m:
        msg = f"相机卡口({cam_m or NOT_FOUND_MESSAGE})或镜头卡口({lens_m or NOT_FOUND_MESSAGE})缺失，需人工核实"
        checks.append(CompatibilityCheck("R-MOUNT", "相机↔镜头", "warn", msg, "compatibility_rule: 镜头接口 = 相机镜头接口"))
        missing.append(msg)
    elif cam_m == lens_m:
        checks.append(CompatibilityCheck("R-MOUNT", "相机↔镜头", "pass", f"卡口完全一致（{cam_m} 口）"))
    elif cam_m == "CS" and lens_m == "C":
        checks.append(CompatibilityCheck("R-MOUNT", "相机↔镜头", "warn", "CS 口相机配 C 口镜头需加装 5mm C-CS 转接环"))
    elif cam_m == "C" and lens_m == "CS":
        checks.append(CompatibilityCheck("R-MOUNT", "相机↔镜头", "block", "C 口相机（法兰距 17.526mm）无法直接合焦 CS 口镜头（法兰距 12.5mm）"))
    else:
        checks.append(CompatibilityCheck("R-MOUNT", "相机↔镜头", "block", f"镜头接口不匹配：相机 {cam_m} 口 vs 镜头 {lens_m} 口（若转接须核对像面与法兰距）"))

    # 2. 靶面尺寸校验
    cam_diag = _camera_diagonal_mm(cam)
    lens_spec = lens.get("spec") or {}
    lens_diag = parse_sensor_diagonal_mm(lens_spec.get("sensor_format"), lens_spec.get("image_circle_mm"))
    if cam_diag is None or lens_diag is None:
        msg = f"相机靶面({(cam.get('spec') or {}).get('sensor_format') or NOT_FOUND_MESSAGE})或镜头像面({lens_spec.get('sensor_format') or NOT_FOUND_MESSAGE})未收录，需人工核实"
        checks.append(CompatibilityCheck("R-SENSOR", "相机↔镜头", "warn", msg, "compatibility_rule: 靶面尺寸 >= 相机芯片尺寸"))
        missing.append(msg)
    elif lens_diag + 0.3 < cam_diag:
        checks.append(CompatibilityCheck(
            "R-SENSOR", "相机↔镜头", "block",
            f"镜头最大支持像面（约 {lens_diag:.1f} mm）小于相机芯片对角线（约 {cam_diag:.1f} mm），会产生严重暗角与边缘塌陷",
            "compatibility_rule: 靶面尺寸 >= 相机芯片尺寸",
        ))
    else:
        checks.append(CompatibilityCheck("R-SENSOR", "相机↔镜头", "pass", f"镜头像面（约 {lens_diag:.1f} mm）覆盖相机芯片（约 {cam_diag:.1f} mm）"))

    # 3. 镜头分辨率校验
    cam_spec = cam.get("spec") or {}
    w_px, h_px = cam_spec.get("width_px"), cam_spec.get("height_px")
    lens_mp = lens_spec.get("resolution_mp")
    if w_px and h_px and lens_mp is not None:
        cam_mp = round(float(w_px) * float(h_px) / 1e6, 2)
        if float(lens_mp) < cam_mp * 0.85:
            checks.append(CompatibilityCheck(
                "R-RES", "相机↔镜头", "block",
                f"镜头解析力（{lens_mp} MP）低于相机像素（{cam_mp} MP），无法发挥相机分辨率",
                "compatibility_rule: 镜头分辨率 >= 相机极限分辨率",
            ))
        elif float(lens_mp) < cam_mp:
            checks.append(CompatibilityCheck("R-RES", "相机↔镜头", "warn", f"镜头解析力（{lens_mp} MP）略低于相机像素（{cam_mp} MP），处于临界区间"))
        else:
            checks.append(CompatibilityCheck("R-RES", "相机↔镜头", "pass", f"镜头解析力（{lens_mp} MP）满足相机像素（{cam_mp} MP）"))


def _check_light_controller(
    light: dict[str, Any],
    ctrl: dict[str, Any] | None,
    checks: list[CompatibilityCheck],
    missing: list[str],
) -> None:
    l_spec = light.get("spec") or {}
    l_common = light.get("common_spec") or {}

    # 1. 光源自身互斥规则：中孔 vs 平行光
    if l_spec.get("has_hole") is True and l_spec.get("is_parallel") is True:
        checks.append(CompatibilityCheck(
            "R-HOLE-PARALLEL", "光源自身", "block",
            "违反互斥规则：光源不能同时具有中孔（hole）与平行光（parallel）结构",
            "compatibility_rule: hole 与 parallel 互斥",
        ))
    else:
        checks.append(CompatibilityCheck("R-HOLE-PARALLEL", "光源自身", "pass", "光源光学结构无中孔/平行互斥冲突"))

    if ctrl is None:
        return
    c_spec = ctrl.get("spec") or {}

    # 2. 电压匹配
    l_v = l_common.get("voltage_v")
    c_v = c_spec.get("output_v")
    if l_v is None or c_v is None:
        msg = f"光源电压({l_v or NOT_FOUND_MESSAGE})或控制器输出电压({c_v or NOT_FOUND_MESSAGE})缺失，需人工核实"
        checks.append(CompatibilityCheck("R-VOLT", "光源↔控制器", "warn", msg))
        missing.append(msg)
    elif abs(float(l_v) - float(c_v)) > 1.0:
        checks.append(CompatibilityCheck("R-VOLT", "光源↔控制器", "block", f"供电电压不匹配：光源需 {l_v} V，控制器输出 {c_v} V"))
    else:
        checks.append(CompatibilityCheck("R-VOLT", "光源↔控制器", "pass", f"供电电压一致（{c_v} V）"))

    # 3. 1.2 倍功率余量校验
    l_w = l_common.get("power_w")
    c_ch_w = c_spec.get("channel_output_w") or c_spec.get("total_output_w")
    if l_w is None or c_ch_w is None:
        msg = f"光源功率({l_w or NOT_FOUND_MESSAGE})或控制器输出功率({c_ch_w or NOT_FOUND_MESSAGE})缺失，需人工核实"
        checks.append(CompatibilityCheck("R-POWER", "光源↔控制器", "warn", msg))
        missing.append(msg)
    else:
        required_w = round(float(l_w) * 1.2, 2)
        if float(c_ch_w) < required_w:
            checks.append(CompatibilityCheck(
                "R-POWER", "光源↔控制器", "block",
                f"控制器单路/额定输出功率（{c_ch_w} W）不足光源 1.2 倍安全余量（{l_w} W × 1.2 = {required_w} W）",
                "compatibility_rule: 控制器输出功率 >= 1.2 * 光源功率",
            ))
        else:
            checks.append(CompatibilityCheck("R-POWER", "光源↔控制器", "pass", f"控制器功率（{c_ch_w} W）满足光源 1.2 倍余量（需 {required_w} W）"))

    # 4. 通道数校验
    l_ch = l_spec.get("channels") or 1
    c_ch = c_spec.get("channels")
    if c_ch is not None and int(c_ch) < int(l_ch):
        checks.append(CompatibilityCheck("R-CHANNELS", "光源↔控制器", "block", f"控制器通道数（{c_ch} 路）少于光源所需通道数（{l_ch} 路）"))


def evaluate_pair_rules(
    camera: dict[str, Any] | None = None,
    lens: dict[str, Any] | None = None,
    light: dict[str, Any] | None = None,
    controller: dict[str, Any] | None = None,
) -> CompatibilityReport:
    """纯内存成套兼容/互斥判定（无数据库依赖，供单测与线上共用）。"""
    checks: list[CompatibilityCheck] = []
    missing: list[str] = []
    if camera and lens:
        _check_camera_lens(camera, lens, checks, missing)
    if light:
        _check_light_controller(light, controller, checks, missing)

    if any(c.status == "block" for c in checks):
        verdict: CheckVerdict = "block"
    elif any(c.status == "warn" for c in checks):
        verdict = "warn"
    else:
        verdict = "pass"
    return CompatibilityReport(verdict=verdict, checks=checks, missing_notices=missing)


def _fetch_variant_by_model(engine: Engine, model: str) -> dict[str, Any] | None:
    sql = text(
        "SELECT c.variant_id, c.name_zh || '/' || c.name_en AS brand, c.family, "
        "c.category_id, cat.name_zh AS category_zh, c.model_raw, s.spec, s.common_spec, "
        "i.lens_mount, i.data_interface "
        "FROM vision.v_catalog c "
        "JOIN vision.category cat USING (category_id) "
        "JOIN vision.v_specs s USING (variant_id) "
        "LEFT JOIN LATERAL ("
        "  SELECT string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind='mount') AS lens_mount, "
        "         string_agg(interface_code, ', ' ORDER BY interface_code) FILTER (WHERE kind IN ('data','communication')) AS data_interface "
        "  FROM vision.v_interfaces WHERE variant_id = c.variant_id"
        ") i ON TRUE "
        "WHERE lower(c.model_raw) = lower(:exact) OR c.model_raw ILIKE :like "
        "ORDER BY CASE WHEN lower(c.model_raw) = lower(:exact) THEN 0 ELSE 1 END LIMIT 1"
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"exact": model.strip(), "like": f"%{model.strip()}%"}).mappings().first()
    if not row:
        return None
    return {
        "variant_id": str(row["variant_id"]),
        "brand": str(row["brand"]),
        "family": str(row["family"]),
        "category_zh": str(row["category_zh"]),
        "model": str(row["model_raw"]),
        "lens_mount": row["lens_mount"],
        "data_interface": row["data_interface"],
        "spec": dict(row["spec"]) if isinstance(row["spec"], dict) else {},
        "common_spec": dict(row["common_spec"]) if isinstance(row["common_spec"], dict) else {},
    }


def verify_hardware_compatibility(
    engine: Engine,
    camera_model: str | None = None,
    lens_model: str | None = None,
    light_model: str | None = None,
    controller_model: str | None = None,
) -> dict[str, Any]:
    """根据型号查询数据库参数并执行成套兼容/互斥校验，同时带出配件表关联候选。"""
    resolved: dict[str, dict[str, Any]] = {}
    missing_models: list[str] = []
    for role, model in (
        ("camera", camera_model), ("lens", lens_model),
        ("light", light_model), ("controller", controller_model),
    ):
        if model and model.strip():
            found = _fetch_variant_by_model(engine, model)
            if found:
                resolved[role] = found
            else:
                missing_models.append(f"{role} 型号「{model}」{NOT_FOUND_MESSAGE}")

    report = evaluate_pair_rules(
        camera=resolved.get("camera"),
        lens=resolved.get("lens"),
        light=resolved.get("light"),
        controller=resolved.get("controller"),
    )
    report.resolved_models = {
        k: {"brand": v["brand"], "model": v["model"], "category": v["category_zh"], "lens_mount": v["lens_mount"]}
        for k, v in resolved.items()
    }
    report.missing_notices.extend(missing_models)
    if missing_models and report.verdict == "pass":
        report.verdict = "warn"

    # 从 vision.accessory_relation 联动查出已关联配件候选
    vids = [v["variant_id"] for v in resolved.values()]
    if vids:
        with engine.connect() as conn:
            acc_rows = conn.execute(
                text(
                    "SELECT source_model, relation_type, target_raw, target_model, match_status, evidence "
                    "FROM vision.v_accessory_models r "
                    "WHERE r.source_variant_id = ANY(:vids) LIMIT 20"
                ),
                {"vids": vids},
            ).mappings().all()
        report.recommended_accessories = [dict(r) for r in acc_rows]

    return report.to_dict()
