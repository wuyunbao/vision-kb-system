"""2.5D 等轴测矢量元件素材库加载器（纯标准库，零外网依赖）。

职责：
1. 读取并校验 ``assets/svg_2_5d/manifest.json`` 与各元件 SVG；
2. 提供 ``inline_asset()`` 把元件内联进整体布局图（只保留内层图元 + 平移/缩放/旋转）；
3. 提供 ``render_asset_gallery_svg()`` 生成素材库总览图，供验收与前端选型弹窗复用。

约定：元件局部坐标以底面中心为原点，``anchors`` 为局部坐标，调用方按锚点定位与连线。
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from svg_primitives import C_BORDER, C_MUTED, C_TEXT, esc, rect, svg_document, text

ASSETS_2_5D_DIR = Path(__file__).resolve().parent / "assets" / "svg_2_5d"
MANIFEST_NAME = "manifest.json"

_SVG_WRAPPER_RE = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?<svg\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SVG_CLOSE_RE = re.compile(r"</svg>\s*$", re.IGNORECASE)


class AssetLibraryError(RuntimeError):
    """素材清单或元件文件缺失/损坏时抛出，调用方转结构化提示。"""


@dataclass(frozen=True)
class AssetSpec:
    """单个 2.5D 元件的清单描述。"""

    id: str
    name: str
    category: str
    file: str
    view_box: str
    anchors: dict[str, list[float]] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    description: str = ""

    @property
    def view_box_size(self) -> tuple[float, float]:
        parts = self.view_box.replace(",", " ").split()
        if len(parts) != 4:
            raise AssetLibraryError(f"元件 {self.id} 的 viewBox 非法：{self.view_box!r}")
        return float(parts[2]), float(parts[3])


def _parse_asset(raw: dict[str, Any]) -> AssetSpec:
    return AssetSpec(
        id=str(raw.get("id") or "").strip(),
        name=str(raw.get("name") or "").strip(),
        category=str(raw.get("category") or "").strip(),
        file=str(raw.get("file") or "").strip(),
        view_box=str(raw.get("viewBox") or "").strip(),
        anchors={str(k): [float(v[0]), float(v[1])] for k, v in (raw.get("anchors") or {}).items()},
        tags=tuple(str(t) for t in (raw.get("tags") or [])),
        description=str(raw.get("description") or ""),
    )


def _manifest_path() -> Path:
    return ASSETS_2_5D_DIR / MANIFEST_NAME


@lru_cache(maxsize=4)
def _load_manifest_cached(path_str: str, mtime_ns: int) -> tuple[AssetSpec, ...]:
    raw = json.loads(Path(path_str).read_text(encoding="utf-8"))
    return tuple(_parse_asset(item) for item in raw.get("assets") or [])


def load_manifest(force_reload: bool = False) -> dict[str, Any]:
    """读取原始 manifest（含版本与分类）；文件缺失时返回空清单。"""
    path = _manifest_path()
    if not path.is_file():
        return {"version": "0", "categories": [], "assets": []}
    if force_reload:
        _load_manifest_cached.cache_clear()
    return json.loads(path.read_text(encoding="utf-8"))


def list_assets(category: str | None = None, tag: str | None = None) -> tuple[AssetSpec, ...]:
    """按分类 / 标签过滤元件清单；分类名支持 cameras/lenses/lights/mechanics/workpieces。"""
    path = _manifest_path()
    if not path.is_file():
        return ()
    assets = _load_manifest_cached(str(path), path.stat().st_mtime_ns)
    if category:
        assets = tuple(a for a in assets if a.category == category)
    if tag:
        needle = tag.lower()
        assets = tuple(a for a in assets if needle in {t.lower() for t in a.tags})
    return assets


def get_asset(asset_id: str) -> AssetSpec:
    """按 id 获取元件描述，不存在时抛 AssetLibraryError（不静默返回空元件）。"""
    for asset in list_assets():
        if asset.id == asset_id:
            return asset
    raise AssetLibraryError(f"素材库未收录元件：{asset_id}")


def _asset_file(asset: AssetSpec) -> Path:
    return ASSETS_2_5D_DIR / asset.file


@lru_cache(maxsize=64)
def _read_inner_svg(file_str: str, mtime_ns: int) -> str:
    raw = Path(file_str).read_text(encoding="utf-8")
    inner = _SVG_WRAPPER_RE.sub("", raw, count=1)
    inner = _SVG_CLOSE_RE.sub("", inner)
    return inner.strip()


def read_asset_svg(asset_id: str) -> str:
    """读取元件完整 SVG 源码（用于独立预览或下载）。"""
    asset = get_asset(asset_id)
    path = _asset_file(asset)
    if not path.is_file():
        raise AssetLibraryError(f"元件文件缺失：{asset.file}")
    return path.read_text(encoding="utf-8")


def _fmt(value: float) -> str:
    text_value = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text_value in ("-0", "") else text_value


def inline_asset(
    asset_id: str,
    x: float = 0.0,
    y: float = 0.0,
    *,
    scale: float = 1.0,
    rotate: float = 0.0,
    opacity: float | None = None,
    extra_attrs: str = "",
) -> str:
    """把元件内联为 ``<g>`` 片段（剥离外层 ``<svg>``，避免嵌套 svg 文档）。

    参数 x/y 为元件局部原点在目标画布上的位置；rotate 绕该原点旋转（度）。
    """
    asset = get_asset(asset_id)
    path = _asset_file(asset)
    if not path.is_file():
        raise AssetLibraryError(f"元件文件缺失：{asset.file}")
    inner = _read_inner_svg(str(path), path.stat().st_mtime_ns)
    transforms = [f"translate({_fmt(x)} {_fmt(y)})"]
    if scale != 1.0:
        transforms.append(f"scale({_fmt(scale)})")
    if rotate:
        transforms.append(f"rotate({_fmt(rotate)})")
    opacity_attr = f' opacity="{opacity:.2f}"' if opacity is not None else ""
    extra = f" {extra_attrs.strip()}" if extra_attrs.strip() else ""
    return f'<g transform="{" ".join(transforms)}"{opacity_attr}{extra}>{inner}</g>'


def validate_library() -> list[str]:
    """校验素材库完整性，返回问题列表（空列表表示全部通过）。

    校验项：id/分类/文件字段齐全、id 与文件唯一、文件存在、XML 可解析、viewBox 合法、
    锚点坐标为数值且落在 viewBox 范围内。
    """
    issues: list[str] = []
    path = _manifest_path()
    if not path.is_file():
        return [f"缺少素材清单：{MANIFEST_NAME}"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"素材清单 JSON 解析失败：{exc}"]

    categories = set(raw.get("categories") or [])
    seen_ids: set[str] = set()
    seen_files: set[str] = set()
    for index, item in enumerate(raw.get("assets") or []):
        try:
            asset = _parse_asset(item)
        except (TypeError, ValueError, IndexError) as exc:
            issues.append(f"assets[{index}] 字段格式错误：{exc}")
            continue
        prefix = asset.id or f"assets[{index}]"
        if not asset.id or not asset.file or not asset.category or not asset.view_box:
            issues.append(f"{prefix} 缺少 id/category/file/viewBox")
            continue
        if asset.category not in categories:
            issues.append(f"{prefix} 分类 {asset.category} 不在 categories 中")
        if asset.id in seen_ids:
            issues.append(f"{prefix} id 重复")
        if asset.file in seen_files:
            issues.append(f"{prefix} 文件重复：{asset.file}")
        seen_ids.add(asset.id)
        seen_files.add(asset.file)

        target = ASSETS_2_5D_DIR / asset.file
        if not target.is_file():
            issues.append(f"{prefix} 文件不存在：{asset.file}")
            continue
        try:
            ET.fromstring(target.read_text(encoding="utf-8"))
        except ET.ParseError as exc:
            issues.append(f"{prefix} SVG 解析失败：{exc}")
        try:
            width, height = asset.view_box_size
        except (AssetLibraryError, ValueError):
            issues.append(f"{prefix} viewBox 非法：{asset.view_box}")
            continue
        for anchor_name, point in asset.anchors.items():
            if not (-width / 2 <= point[0] <= width / 2 and -height / 2 <= point[1] <= height / 2):
                # 仅提示，不阻断：部分元件原点在底面中心，允许锚点略超出对称范围
                issues.append(f"{prefix} 锚点 {anchor_name}={point} 超出 viewBox 范围")
    return issues


def render_asset_gallery_svg(category: str | None = None, columns: int = 4) -> str:
    """生成素材库总览图（每个元件一张卡片 + 名称/分类/锚点数），用于验收与前端预览。"""
    assets = list_assets(category=category)
    if not assets:
        raise AssetLibraryError("素材库为空或分类不存在")
    cols = max(1, min(columns, 6))
    card_w, card_h, gap = 200, 170, 14
    rows = (len(assets) + cols - 1) // cols
    width = cols * card_w + (cols + 1) * gap
    height = rows * card_h + (rows + 1) * gap + 46
    parts: list[str] = [
        text(20, 30, f"2.5D 标准图形组件素材库（{category or '全部'} · 共 {len(assets)} 项）",
             size=15, fill=C_TEXT, anchor="start", weight="bold"),
    ]
    for idx, asset in enumerate(assets):
        row, col = divmod(idx, cols)
        x = gap + col * (card_w + gap)
        y = 46 + gap + row * (card_h + gap)
        parts.append(rect(x, y, card_w, card_h, fill="#ffffff", stroke=C_BORDER, sw=1, rx=8))
        try:
            vw, vh = asset.view_box_size
            scale = min((card_w - 28) / vw, (card_h - 66) / vh)
            parts.append(inline_asset(asset.id, x + card_w / 2, y + (card_h - 56) / 2, scale=scale))
        except AssetLibraryError as exc:
            parts.append(text(x + card_w / 2, y + 70, str(exc), size=10, fill="#b42318"))
        parts.append(text(x + card_w / 2, y + card_h - 30, asset.name, size=11, fill=C_TEXT, weight="bold"))
        parts.append(text(x + card_w / 2, y + card_h - 13, f"{asset.id} · 锚点 {len(asset.anchors)}",
                          size=9, fill=C_MUTED))
    return svg_document(width, height, "2.5D 素材库总览", "".join(parts))
