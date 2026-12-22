"""PPT 导出契约测试（需安装 python-pptx；在完整环境中运行）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
pytest.importorskip("pptx")

from pptx import Presentation  # noqa: E402

from renderer import SolutionPayload, render_pptx, render_solution  # noqa: E402


def _sample_payload() -> SolutionPayload:
    return SolutionPayload(
        title="2D 金属外壳表面划痕检测视觉方案",
        customer="示例客户",
        summary="采用环形明场照明配合面阵相机，检测外壳表面划痕与脏污。",
        requirements=["检测工件：2D 金属电源外壳", "最小缺陷：0.1 mm 划痕"],
        formula_results=[
            {
                "formula_id": "F01",
                "name": "所需像素（单边）",
                "result": 3000,
                "unit": "px",
                "formatted": "3000 px",
                "message": "所需单边像素 3000 px，向上取整。",
            }
        ],
        selected_hardware=[
            {
                "category": "工业相机",
                "brand": "海康机器人/Hikrobot",
                "model": "MV-CS200-10GC",
                "reason": "分辨率满足 3000 px 需求",
                "price_tier": "主流",
            }
        ],
        bom=[
            {
                "category": "工业相机",
                "brand": "海康机器人/Hikrobot",
                "model": "MV-CS200-10GC",
                "quantity": 1,
                "key_params": "2000 万像素 GigE",
                "price_tier": "主流",
            }
        ],
        layout={
            "fov_mm": 100,
            "working_distance_mm": 300,
            "lighting_method": "环形明场",
            "camera_count": 1,
            "stations": [{"name": "工位 1 外观检测", "camera_type": "area", "note": "划痕/脏污"}],
        },
        workflow_steps=["上料触发", "拍照", "检测", "判定"],
        notes=["参数库未收录品类以“参数库未收录”标注"],
    )


def test_render_pptx_builds_expected_slides(tmp_path: Path) -> None:
    target = tmp_path / "demo.pptx"
    warnings = render_pptx(_sample_payload(), "2026-12-20 15:00:00", target)
    assert target.is_file() and target.stat().st_size > 10_000
    presentation = Presentation(str(target))
    # 封面 + 概述 + 公式 + 光路示意 + 照明详图 + 布局图 + 工作流程图 + 选型 + BOM + 备注 = 10 页
    assert len(presentation.slides) >= 8
    assert isinstance(warnings, list)


def test_render_solution_exposes_pptx_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    monkeypatch.setenv("EXPORT_BASE_URL", "")
    result = render_solution(_sample_payload())
    assert result["status"] == "ok"
    assert result["pptx_url"].endswith(".pptx")
    assert {"html", "docx", "xlsx", "pptx"} <= set(result["files"])
    assert Path(result["files"]["pptx"]).is_file()
    assert isinstance(result["pptx_warnings"], list)
