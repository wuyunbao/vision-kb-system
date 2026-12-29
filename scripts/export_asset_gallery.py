"""导出 2.5D 素材库总览图（离线 SVG / PNG），用于人工目检 24 个标准元件。

用法：
    python scripts/export_asset_gallery.py [--output exports/asset_gallery.svg] [--png]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
from svg_assets import list_assets, render_asset_gallery_svg, validate_library  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 2.5D 素材库总览图")
    parser.add_argument("--output", default="exports/asset_gallery.svg", help="SVG 输出路径")
    parser.add_argument("--png", action="store_true", help="同时光栅化为同名 PNG")
    args = parser.parse_args()

    problems = validate_library()
    if problems:
        print("素材库校验失败：\n- " + "\n- ".join(problems), file=sys.stderr)
        return 1
    target = (ROOT / args.output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    svg = render_asset_gallery_svg()
    target.write_text(svg, encoding="utf-8")
    print(f"已导出 {len(list_assets())} 个元件总览：{target}")
    if args.png:
        try:
            import cairosvg  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001 - PNG 为可选能力
            print("未安装 cairosvg，跳过 PNG 导出（SVG 已生成）", file=sys.stderr)
            return 0
        png_target = target.with_suffix(".png")
        cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(png_target), output_width=1600)
        print(f"已导出国览 PNG：{png_target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
