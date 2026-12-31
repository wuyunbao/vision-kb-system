"""多任务换光后，只用本轮用户原话核实共用试拍。"""
from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from chat_inputs import Draft, EDIT, Extraction, Fact, collected
from selection_plan import View, _sharing


def trial(view: View, message: str, light: object) -> str:
    evidence = "，".join(part for part in re.split(r"[，,；;。]", message)
                        if part and not re.search("撤销|取消", part))
    if not light or not re.search("试拍|实拍", evidence):
        return ""
    if re.search("未|不再|没有|待确认|是否|失败|[?？]|原先|此前|之前|以前|打算|计划|准备|假如|如果", evidence):
        return ""
    candidate = view.model_copy(update={"lighting": light, "share_basis": evidence, "sharing": "confirmed"})
    return "" if _sharing(candidate) else evidence


def coverage_only(fact: Fact, pending: set[str], text: str) -> bool:
    # “同视野”描述覆盖范围，不能据此把已确认的视场尺寸清空。
    prefix, _, key = fact.path.rpartition(".")
    if fact.value is not None or key not in ("fov_x_mm", "fov_y_mm") or prefix + ".share_basis" not in pending:
        return False
    return (fact.quote in text and bool(re.search("同一?视[场野]", fact.quote))
            and bool(re.search("试拍|实拍", text))
            and not re.search(r"\d|尺寸|宽|高", fact.quote)
            and not re.search("取消|清除|不限|撤|去掉|不使用|不要|不是", text)
            and not EDIT.search(text))


def trial_changes(draft: Draft, result: Extraction, text: str) -> tuple[dict[str, Any], list[str]]:
    # 证据不能用模型改写的摘要，尤其不能只摘取失败描述中的肯定片段。
    pending = {k for k in draft.unresolved if k.endswith(".share_basis")}
    if pending and result.intent == "update":
        facts = [f for f in result.facts if f.path not in pending and not coverage_only(f, pending, text)]
        result = result.model_copy(update={"facts": facts})
    fields, missing = collected(draft, result, text)
    if result.intent == "update" and len(pending) == 1 and re.search("试拍|实拍", text):
        fields[next(iter(pending))] = text
    return fields, missing


def belongs_to(fields: dict[str, Any], prefix: str, message: str) -> bool:
    labels = {p: value for p, value in fields.items() if p.endswith((".station", ".direction", ".name"))}
    others = {v for p, v in labels.items() if not p.startswith(prefix + ".")}
    return any(v and v not in others and v in message for v in labels.values())


def update_trial(draft: Draft, fields: dict[str, Any], message: str) -> None:
    old = draft.fields
    paths = {p.rpartition(".")[0] for p in fields if p.endswith(".lighting") and old.get(p)
             and fields[p] != old[p]}
    paths.update(p.rpartition(".")[0] for p in draft.unresolved if p.endswith(".share_basis"))
    for prefix in sorted(paths):
        if not any(k.startswith(prefix + ".tasks.1.") for k in old):
            continue
        key = prefix + ".lighting"
        basis = prefix + ".share_basis"
        sharing = prefix + ".sharing"
        fields.pop(basis, None)
        fields.pop(sharing, None)
        if basis not in draft.unresolved:
            draft.unresolved.append(basis)
        old.pop(basis, None)
        old[sharing] = "unknown"
        if not message:
            continue
        if any(k.startswith("views.1.") for k in old) and not belongs_to(old, prefix, message):
            continue
        try:
            view = draft.plan().views[int(prefix.split(".")[1])]
        except ValidationError:
            continue
        if proof := trial(view, message, fields.get(key, old.get(key))):
            fields.update({basis: proof, sharing: "confirmed"})
