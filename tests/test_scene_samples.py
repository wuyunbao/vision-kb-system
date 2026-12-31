"""多场景 Mock 样例与统一图示渲染入口测试。"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from scene_layout import SceneSpec, StationSpec  # noqa: E402
from scene_render import (  # noqa: E402
    SceneSampleError,
    list_scene_samples,
    load_scene_sample,
    render_scene_bundle,
    render_scene_sample,
)
from solution_models import SolutionPayload  # noqa: E402


def test_scene_samples_cover_six_scenarios() -> None:
    samples = list_scene_samples()
    assert len(samples) == 6
    ids = {s["id"] for s in samples}
    assert {
        "single_station_scratch", "dual_station_brake_disc", "pallet_depalletizing_3d",
        "shaft_rotary_linescan", "film_web_linescan", "multi_camera_box",
    } == ids
    assert all(s["station_count"] >= 1 for s in samples)
    multi = next(s for s in samples if s["id"] == "multi_camera_box")
    assert multi["station_count"] == 3


def test_mock_samples_are_valid_solution_payloads() -> None:
    for sample in list_scene_samples():
        payload = load_scene_sample(sample["id"])
        model = SolutionPayload.model_validate(payload)
        assert model.title == payload["title"]
        assert len(model.scene_spec.stations) == sample["station_count"]


@pytest.mark.parametrize(
    "sample_id",
    [
        "single_station_scratch", "dual_station_brake_disc", "pallet_depalletizing_3d",
        "shaft_rotary_linescan", "film_web_linescan", "multi_camera_box",
    ],
)
def test_every_sample_renders_valid_bundle(sample_id: str) -> None:
    bundle = render_scene_sample(sample_id)
    assert bundle["station_count"] >= 1
    for key in ("layout_25d", "topology", "workflow", "simple_lightpath"):
        svg = bundle[key]
        ET.fromstring(svg)
        assert "None" not in svg and "nan" not in svg
    assert "2.5D" in bundle["layout_25d"]


def test_layout_bundle_marks_rotary_axis_and_fov() -> None:
    bundle = render_scene_sample("dual_station_brake_disc")
    layout = bundle["layout_25d"]
    assert "旋转轴" in layout
    assert "FOV 29.3×22.0 mm" in layout
    assert "共 2 工位" in layout
    topo = bundle["topology"]
    assert "5GigE" in topo and "10GigE" in topo


def test_bundle_accepts_scene_spec_and_skips_lightpath_when_disabled() -> None:
    spec = SceneSpec(title="单工位", stations=[StationSpec(name="工位1", wd_mm=150)])
    bundle = render_scene_bundle(spec, include_lightpath=False)
    assert set(bundle) == {"station_count", "layout_25d", "topology", "workflow"}
    ET.fromstring(bundle["layout_25d"])
    assert "W 150 mm" in render_scene_bundle(spec)["simple_lightpath"]


def test_unknown_sample_raises() -> None:
    with pytest.raises(SceneSampleError):
        load_scene_sample("no_such_sample")
    with pytest.raises(SceneSampleError):
        render_scene_sample("no_such_sample")
    with pytest.raises(TypeError):
        render_scene_bundle("bad-input")  # type: ignore[arg-type]
