"""三大刚性前置门禁（无关拒答、缺参主动追问、物理/工程可行性拒答）单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from feasibility import (  # noqa: E402
    RequirementInput,
    evaluate_feasibility,
)


def test_gate1_out_of_scope_refusal() -> None:
    v1 = evaluate_feasibility(RequirementInput(raw_question="帮我写一首诗或者讲个笑话"))
    assert v1.verdict == "out_of_scope"
    assert not v1.allow_selection

    v2 = evaluate_feasibility(RequirementInput(raw_question="海康 MV-CA050-10GC 具体单价多少钱？最低打几折？"))
    assert v2.verdict == "out_of_scope"
    assert not v2.allow_selection

    v3 = evaluate_feasibility(RequirementInput(raw_question="请推荐一款基恩士或康耐视相机的具体参数规格"))
    assert v3.verdict == "out_of_scope"
    assert not v3.allow_selection


def test_gate1_non_optical_internal_defect_refusal() -> None:
    v = evaluate_feasibility(
        RequirementInput(raw_question="用工业相机检测实心铸铁件内部气孔和深层裂纹，选什么型号？")
    )
    assert v.verdict == "infeasible"
    assert not v.allow_selection
    assert any("X-Ray" in alt for alt in v.alternatives)


def test_gate2_missing_parameters_proactive_questions() -> None:
    v = evaluate_feasibility(
        RequirementInput(raw_question="我们要测金属零件表面划痕，帮我选台相机", fov_x_mm=120.0)
    )
    assert v.verdict == "missing_params"
    assert not v.allow_selection
    assert "min_defect_mm" in v.missing_fields
    assert "motion_speed_or_takt" in v.missing_fields
    assert "material" in v.missing_fields
    assert len(v.follow_up_questions) >= 3


def test_gate3_infeasible_single_camera_sensor_limit() -> None:
    v = evaluate_feasibility(
        RequirementInput(
            scene_mode="2d_area",
            task_type="detection",
            fov_x_mm=1200.0,
            fov_y_mm=1000.0,
            min_defect_mm=0.005,
            motion_speed_mm_s=0.0,
            material="漫反射铝板",
            single_camera_only=True,
        )
    )
    assert v.verdict == "infeasible"
    assert not v.allow_selection
    assert any("E-104" in r for r in v.reasons)
    assert len(v.alternatives) >= 2


def test_gate3_infeasible_diffraction_capability_bandwidth_and_3d() -> None:
    # 1) 低于可见光衍射极限 (<0.5um)
    v_diff = evaluate_feasibility(
        RequirementInput(fov_x_mm=10.0, min_defect_mm=0.0001, motion_speed_mm_s=0.0, material="硅片")
    )
    assert v_diff.verdict == "infeasible"

    # 2) 测量能力比 R < 5 (E-205)
    v_cap = evaluate_feasibility(
        RequirementInput(
            task_type="measurement",
            fov_x_mm=500.0,
            tolerance_mm=0.1,
            locked_resolution_w=1280,
            motion_speed_mm_s=0.0,
            material="机加工件",
        )
    )
    assert v_cap.verdict == "infeasible"
    assert any("E-205" in r for r in v_cap.reasons)

    # 3) 千兆网 GigE 强跑 25MP@100fps 带宽超限 (E-214)
    v_bw = evaluate_feasibility(
        RequirementInput(
            fov_x_mm=100.0,
            min_defect_mm=0.2,
            motion_speed_mm_s=0.0,
            material="PCB",
            locked_interface="GigE",
            locked_resolution_w=5120,
            locked_resolution_h=5120,
            fov_y_mm=100,
            locked_fps=100.0,
        )
    )
    assert v_bw.verdict == "infeasible"
    assert any("E-214" in r for r in v_bw.reasons)

    # 4) 连续高速运动强绑多帧静态 3D 结构光
    v_3d = evaluate_feasibility(
        RequirementInput(
            scene_mode="3d_profile",
            fov_x_mm=200.0,
            min_defect_mm=0.5,
            wd_mm=400.0,
            motion_speed_mm_s=1500.0,
            material="纸箱",
            structured_light_static_3d=True,
        )
    )
    assert v_3d.verdict == "infeasible"

    # 5) 导出硬拦截同样阻断单芯片物理超限方案
    from selection_guard import check_requirement
    block = check_requirement(RequirementInput(fov_x_mm=1200, min_defect_mm=0.005,
        oversampling_factor=3, motion_speed_mm_s=0, material="铝板"))
    assert block["status"] == "rejected" and "E-104" in block["message"]


def test_feasible_normal_industrial_request() -> None:
    v = evaluate_feasibility(
        RequirementInput(
            scene_mode="2d_area",
            task_type="detection",
            fov_x_mm=120.0,
            fov_y_mm=100.0,
            oversampling_factor=3,
            min_defect_mm=0.2,
            wd_mm=300.0,
            motion_speed_mm_s=0.0,
            takt_s=1.5,
            material="漫反射金属外壳",
        )
    )
    assert v.verdict == "feasible"
    assert v.allow_selection
    assert v.computed_metrics["required_pixels_x"] == 1800
