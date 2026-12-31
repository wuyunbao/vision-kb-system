"""方案导出前的兼容互斥校验适配层。

职责边界：
- 从 ``SolutionPayload``（推荐硬件 + BOM 的 ``attrs``）构造硬件校验项，不编造缺失参数；
- 把校验结论合并到方案 ``notes``，并由调用方决定是否阻断导出；
- 为 MCP 工具与 REST 接口提供同一实现入口 ``run_compatibility_tool``。
规则本身在 ``compatibility.py``，本模块只做适配，不写死任何规则或阈值。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from compatibility import CompatibilityResult, CompatibilitySourceError, check_compatibility
from solution_models import SolutionPayload

NOTE_PREFIX = "[兼容校验]"


def _build_item(
    category: str, brand: str, model: str, attrs: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    cleaned_category = (category or "").strip()
    merged: dict[str, Any] = dict(attrs or {})
    if not cleaned_category and not merged:
        return None
    return {"category": cleaned_category, "brand": brand or "", "model": model or "", "attrs": merged}


def items_from_payload(payload: SolutionPayload) -> list[dict[str, Any]]:
    """从推荐硬件与 BOM 构造校验项；同 (类别, 型号) 去重，推荐硬件的 attrs 覆盖 BOM。"""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for hardware in payload.selected_hardware:
        item = _build_item(hardware.category, hardware.brand, hardware.model, hardware.attrs)
        if item is not None:
            merged[(item["category"], item["model"])] = item
    for bom in payload.bom:
        item = _build_item(bom.category, bom.brand, bom.model, bom.attrs)
        if item is None:
            continue
        key = (item["category"], item["model"])
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
        else:
            existing["attrs"] = {**item["attrs"], **existing["attrs"]}
            existing["brand"] = existing["brand"] or item["brand"]
    return list(merged.values())


def evaluate_payload_compatibility(
    payload: SolutionPayload,
    requirement: Any = None,
    *,
    engine: Any = None,
    source: str | None = None,
) -> CompatibilityResult:
    """对方案硬件组合执行兼容校验（requirement 支持 RequirementInput / dict / None）。"""
    return check_compatibility(items_from_payload(payload), requirement, engine=engine, source=source)


def compatibility_notes(result: CompatibilityResult) -> list[str]:
    """校验结论转方案备注：冲突逐条列出，缺失字段显式说明跳过规则，绝不默认放行。"""
    notes = [
        f"{NOTE_PREFIX}[{conflict.code}] {conflict.title}：{conflict.message}"
        + (f"；建议：{conflict.suggestion}" if conflict.suggestion else "")
        for conflict in result.conflicts
    ]
    if result.missing_attrs and result.skipped_rules:
        notes.append(
            f"{NOTE_PREFIX}缺少硬件参数，已跳过 {len(result.skipped_rules)} 条规则："
            f"{'、'.join(result.missing_attrs)}（未用默认值猜测）"
        )
    elif result.rules_checked == 0:
        notes.append(f"{NOTE_PREFIX}未提供可校验的硬件参数 attrs，本次未执行兼容规则")
    return notes


def apply_compatibility_notes(payload: SolutionPayload, result: CompatibilityResult) -> list[str]:
    """将兼容结论追加到方案 notes（重复导出同一 payload 时不重复追加）。"""
    added = [note for note in compatibility_notes(result) if note not in payload.notes]
    payload.notes.extend(added)
    return added


def block_message(result: CompatibilityResult) -> str:
    """阻断时的可读提示，列出全部 error 级冲突编码与标题。"""
    details = "；".join(f"{conflict.code} {conflict.title}" for conflict in result.errors)
    summary = f"阻断 {len(result.errors)} 项 / 告警 {len(result.warnings)} 项"
    return f"硬件兼容互斥校验未通过（{summary}）：{details}"


def run_compatibility_tool(
    items: Sequence[Mapping[str, Any]],
    requirement: Any = None,
    *,
    engine: Any = None,
    source: str | None = None,
) -> dict[str, Any]:
    """MCP / REST 共用入口：返回 status(ok|blocked|error) + 校验完整结果，不向外抛异常。"""
    try:
        result = check_compatibility(list(items or []), requirement, engine=engine, source=source)
    except CompatibilitySourceError as exc:
        return {"status": "error", "message": str(exc)}
    data = result.to_dict()
    data["status"] = "ok" if result.allow_selection else "blocked"
    if result.verdict == "pass":
        data["message"] = f"兼容校验通过（{data['summary']}）"
    elif result.allow_selection:
        data["message"] = f"兼容校验存在告警（{data['summary']}），可继续选型但请核对"
    else:
        data["message"] = block_message(result)
    return data
