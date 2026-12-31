"""审核和定稿对比共用的技术节选。仅提取已知结构中的文本及实物数量。"""

from typing import Any


def _rows(value: object) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _fields(row: dict[str, Any], *names: str) -> str:
    return " ".join(row[k].strip() for k in names if isinstance(row.get(k), str) and row[k].strip())


def _excerpt(parts: list[str], size: int) -> str:
    parts = [p for p in parts if p]
    if not parts:
        return ""
    # 长任务不可挤掉其他视角，也要为硬件与判据分别留出空间。
    width = max(1, size // len(parts) - 1)
    return "\n".join(p if len(p) <= width else p[:width - 1] + "…" for p in parts)[:size]


def solution_preview(value: Any, limit: int = 1200) -> str:
    if not isinstance(value, dict):
        return ""
    algorithms = []
    for row in _rows(value.get("algorithm_recommendations")):
        task = _fields(row, "station", "direction", "region", "task")
        algorithms.append(" · ".join(filter(None, (task, _fields(row, "method"), _fields(row, "decision")))))
    equipment = []
    for item in _rows(value.get("bom")) or _rows(value.get("selected_hardware")):
        label = _fields(item, "category", "brand", "model")
        qty = item.get("quantity")
        if label:
            equipment.append(f"{label} × {qty}" if type(qty) is int and qty > 0 else label)
    raw = value.get("requirements")
    requirements = [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else [_fields(value, "requirements")]
    groups = [
        ("任务与判据", _excerpt(algorithms, limit * 4 // 10)),
        ("设备", _excerpt(equipment, limit // 4)),
        ("需求", _excerpt(requirements, limit // 4)),
        ("概要", _fields(value, "title", "summary", "requirement_summary", "export_status")),
    ]
    return "\n".join(f"{label}：{part}" for label, part in groups if part)[:limit]
