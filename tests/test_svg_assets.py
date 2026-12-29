"""2.5D 矢量元件素材库加载器与 scene_layout 复用测试。"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_server"))
from scene_layout import SceneSpec, StationSpec, render_25d_layout_svg  # noqa: E402
from svg_assets import (  # noqa: E402
    ASSETS_2_5D_DIR,
    AssetLibraryError,
    get_asset,
    inline_asset,
    list_assets,
    load_manifest,
    read_asset_svg,
    render_asset_gallery_svg,
    validate_library,
)


def test_asset_library_is_complete_and_valid() -> None:
    assert validate_library() == []
    manifest = load_manifest()
    assert manifest["version"].startswith("2.")
    assert set(manifest["categories"]) == {"cameras", "lenses", "lights", "mechanics", "workpieces"}
    assert len(list_assets()) >= 20
    for category in manifest["categories"]:
        assert len(list_assets(category=category)) >= 3, category


def test_every_asset_file_is_standalone_valid_svg() -> None:
    for asset in list_assets():
        path = ASSETS_2_5D_DIR / asset.file
        assert path.is_file(), asset.file
        root = ET.fromstring(path.read_text(encoding="utf-8"))
        assert root.tag.endswith("svg")
        assert root.attrib.get("viewBox") == asset.view_box
        assert read_asset_svg(asset.id).startswith("<?xml")


def test_inline_asset_wraps_inner_elements_without_nested_svg() -> None:
    snippet = inline_asset("camera_area_2d_iso", 120.5, 80, scale=0.8, rotate=15)
    assert snippet.startswith("<g transform=\"translate(120.5 80) scale(0.8) rotate(15)\"")
    assert "<svg" not in snippet
    ET.fromstring(f'<svg xmlns="http://www.w3.org/2000/svg">{snippet}</svg>')
    assert get_asset("camera_area_2d_iso").category == "cameras"


def test_unknown_asset_raises_explicit_error() -> None:
    with pytest.raises(AssetLibraryError):
        get_asset("not_exist_asset")
    with pytest.raises(AssetLibraryError):
        inline_asset("not_exist_asset")


def test_gallery_svg_valid_and_lists_assets() -> None:
    svg = render_asset_gallery_svg(columns=4)
    ET.fromstring(svg)
    assert "2.5D 标准图形组件素材库" in svg
    assert "camera_area_2d_iso" in svg
    assert "workpiece_disc_ring" in svg
    category_svg = render_asset_gallery_svg(category="lights")
    ET.fromstring(category_svg)
    assert "light_ring_iso" in category_svg
    with pytest.raises(AssetLibraryError):
        render_asset_gallery_svg(category="not_exist")


def test_scene_layout_reuses_workpiece_assets_for_all_kinds() -> None:
    kinds = ["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"]
    for kind in kinds:
        svg = render_25d_layout_svg(
            SceneSpec(
                title=f"{kind} 测试",
                stations=[StationSpec(name="工位1", workpiece=kind, wd_mm=200, fov_text="100×80 mm")],
            )
        )
        ET.fromstring(svg)
        assert "<g transform=\"translate(" in svg
        assert "None" not in svg and "nan" not in svg
