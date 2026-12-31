"""图片安全路径解析与路径穿越防御单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))

from asset_search import resolve_safe_asset_path


def test_resolve_safe_asset_path_blocks_traversal(tmp_path: Path) -> None:
    img = tmp_path / "camera" / "normalcamera" / "a.png"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"\x89PNG\r\n\x1a\n")

    assert resolve_safe_asset_path("_尺寸图/camera/normalcamera/a.png", tmp_path) == img.resolve()
    assert resolve_safe_asset_path("camera/normalcamera/a.png", tmp_path) == img.resolve()
    assert resolve_safe_asset_path("../../etc/passwd", tmp_path) is None
    assert resolve_safe_asset_path("/etc/passwd", tmp_path) is None
    assert resolve_safe_asset_path("_尺寸图/missing.png", tmp_path) is None
