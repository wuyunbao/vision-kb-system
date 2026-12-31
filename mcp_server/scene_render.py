"""多场景图示统一渲染入口与 Mock 样例加载器（供 #3 图示打磨 / 小程序联调复用）。

对外接口：
- ``list_scene_samples()``：列出内置 Mock 场景（id / 名称 / 标签 / 工位数）；
- ``load_scene_sample(sample_id)``：读取完整 Mock 方案 payload；
- ``render_scene_bundle(payload_or_spec)``：一次生成 2.5D 布局图、硬件拓扑图、工作流程图与简单光路图；
- ``render_scene_sample(sample_id)``：按样例 id 渲染上述四类图示。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from scene_layout import (
    SceneSpec,
    infer_scene_spec_from_payload,
    render_25d_layout_svg,
    render_hardware_topology_svg,
    render_workflow_svg,
)
from svg_simple_lightpath import render_simple_lightpath

SAMPLES_PATH = Path(__file__).resolve().parent / "data" / "scene_samples.json"


class SceneSampleError(KeyError):
    """Mock 场景样例不存在或文件损坏。"""


def _load_payload() -> dict[str, Any]:
    if not SAMPLES_PATH.is_file():
        raise SceneSampleError(f"Mock 场景文件不存在：{SAMPLES_PATH}")
    try:
        return json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SceneSampleError(f"Mock 场景文件 JSON 解析失败：{exc}") from exc


def list_scene_samples() -> list[dict[str, Any]]:
    """返回样例摘要（不包含完整 payload，便于前端/文档展示）。"""
    items: list[dict[str, Any]] = []
    for sample in _load_payload().get("samples") or []:
        payload = sample.get("payload") or {}
        spec = infer_scene_spec_from_payload(payload)
        items.append(
            {
                "id": sample["id"],
                "name": sample.get("name") or sample["id"],
                "description": sample.get("description") or "",
                "tags": list(sample.get("tags") or []),
                "station_count": len(spec.stations),
            }
        )
    return items


def load_scene_sample(sample_id: str) -> dict[str, Any]:
    """按 id 读取 Mock 方案 payload（返回副本，避免调用方误改缓存）。"""
    for sample in _load_payload().get("samples") or []:
        if sample.get("id") == sample_id:
            return json.loads(json.dumps(sample.get("payload") or {}, ensure_ascii=False))
    raise SceneSampleError(f"未找到 Mock 场景样例：{sample_id}")


def render_scene_bundle(
    source: Mapping[str, Any] | SceneSpec,
    *,
    include_lightpath: bool = True,
) -> dict[str, Any]:
    """统一渲染入口：输入方案 payload 或 SceneSpec，输出四类内联 SVG。"""
    if isinstance(source, SceneSpec):
        spec = source
        payload: dict[str, Any] = {}
    elif isinstance(source, Mapping):
        payload = dict(source)
        spec = infer_scene_spec_from_payload(payload)
    else:
        raise TypeError("render_scene_bundle 仅接受方案 payload 映射或 SceneSpec")

    layout = payload.get("layout") if isinstance(payload.get("layout"), Mapping) else {}
    wd = spec.stations[0].wd_mm if spec.stations else None
    if wd is None:
        wd = layout.get("working_distance_mm")
    bundle: dict[str, Any] = {
        "station_count": len(spec.stations),
        "layout_25d": render_25d_layout_svg(spec),
        "topology": render_hardware_topology_svg(spec),
        "workflow": render_workflow_svg(spec.workflow_steps),
    }
    if include_lightpath:
        bundle["simple_lightpath"] = render_simple_lightpath({"working_distance_mm": wd})
    return bundle


def render_scene_sample(sample_id: str, *, include_lightpath: bool = True) -> dict[str, Any]:
    """按样例 id 渲染四类图示。"""
    return render_scene_bundle(load_scene_sample(sample_id), include_lightpath=include_lightpath)
