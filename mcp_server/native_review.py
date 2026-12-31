"""普通聊天只按受信消息父链复核选型，不把模型重填的计划当作用户确认。"""
from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
from time import sleep
from typing import Any, Callable

from sqlalchemy import Engine, text
from starlette.requests import Request

import chat_gateway
from chat_flow import RESET, defer_edit
from chat_inputs import CUES, EDIT, ROOT, Draft, Fact, decode, flatten
from chat_units import NUMBER, capture_fields, illumination, imaging_failed, light_paths, restate, seconds
from feasibility import detect_out_of_scope_text
from retrieval_identity import _single
from selection_plan import Plan
from chat_trial import belongs_to, trial

REQUEST: ContextVar[Request | None] = ContextVar("native_request", default=None)
_ROOT = "00000000-0000-0000-0000-000000000000"
_LIGHT = ROOT + "lighting"
_BASIS = ROOT + "share_basis"
_TOOLS = {"evaluate_requirement_feasibility", "query_hardware_sql", "render_and_export_solution"}


@dataclass(frozen=True)
class Turn:
    key: str
    message: str


def _branch(db: Any, request: Request, email: str) -> list[Turn]:
    owner, conversation, response, parent = (
        _single(request, "X-Vision-" + name) for name in ("User", "Conversation", "Message", "Parent"))
    user = db.users.find_one({"email": email}, {"_id": 1})
    if not all((user, owner, conversation, response, parent)) or str(user["_id"]) != owner:
        raise ValueError
    scope = {"user": owner, "conversationId": conversation}
    turns: list[Turn] = []
    seen = set()
    projection = {"messageId": 1, "parentMessageId": 1, "isCreatedByUser": 1, "text": 1}
    # 工具请求的 messageId 是正在生成的答复，parent 才是本轮用户消息。
    while parent and parent != _ROOT:
        if parent in seen or len(turns) >= 128:
            raise ValueError
        seen.add(parent)
        msg = db.messages.find_one(scope | {"messageId": parent}, projection)
        if not msg and not turns:
            for delay in (.05, .1, .2):
                sleep(delay)
                msg = db.messages.find_one(scope | {"messageId": parent}, projection)
                if msg:
                    break
        if not msg or msg.get("isCreatedByUser") is not True or not isinstance(msg.get("text"), str):
            raise ValueError
        body = msg["text"].strip()
        key = sha256(f"{owner}/{conversation}/{response}/{parent}/{body}".encode()).hexdigest()
        turns.append(Turn(key, body))
        response = msg.get("parentMessageId")
        if response == _ROOT or RESET.fullmatch(body):
            break
        previous = db.messages.find_one(scope | {"messageId": response}, {"parentMessageId": 1, "isCreatedByUser": 1})
        if not previous or previous.get("isCreatedByUser") is not False or not previous.get("parentMessageId"):
            raise ValueError
        parent = previous["parentMessageId"]
    if not turns:
        raise ValueError
    return turns


def _baseline(engine: Engine, email: str, turns: list[Turn]) -> tuple[Plan | None, str]:
    keys = [turn.key for turn in turns]
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT tool_args->'plan', result_summary, tool_args->>'_turn'
            FROM audit_logs WHERE user_email=:email AND tool_name='query_hardware_sql'
              AND tool_args->>'_turn' = ANY(:keys) AND result_summary ~ '^[a-f0-9]{24}$'
            ORDER BY id DESC LIMIT 1"""), {"email": email, "keys": keys}).first()
    if not row:
        return None, ""
    del turns[keys.index(row[2]):]
    return Plan.model_validate(row[0]), row[1]


def _value(path: str, clause: str) -> object:
    key = path.rsplit(".", 1)[-1]
    if re.search(r"未确认|尚未|待定|是否|可能|考虑|不要|不用|不确认|[?？吗]|撤销|取消|不再|或者", clause):
        raise ValueError
    if key == "lighting":
        return illumination(clause, clause)
    if key == "takt_s":
        raw = re.sub(r"^(?:仅|只)?(?:确认|确定)?(?:生产)?节拍(?:改为|为|是|保持|[:：])?", "", clause)
        return seconds(raw)
    if key in CUES and (n := re.search(NUMBER, clause)):
        return decode(Fact(path=path, quote=clause, value=n[0]), clause)
    raise ValueError


def _review(previous: Plan | None, proposed: Plan | None, messages: list[str]) -> str:
    draft = Draft(fields=flatten(previous.model_dump()) if previous else {})
    original = draft.fields.get(_LIGHT)
    required: dict[str, object] = {}
    shared = previous and len(previous.views[0].tasks) > 1
    for message in messages:
        if detect_out_of_scope_text(message):
            if defer_edit(draft, message, bool(EDIT.search(message))):
                for path in draft.unresolved:
                    required.pop(path, None)
            continue
        for clause in re.split(r"[，,；;。\n]", message):
            if (original and "lighting" in capture_fields(clause, draft.fields)
                    and not re.search("咨询|能否|是否|吗|撤销|取消", clause)):
                if _LIGHT not in draft.unresolved:
                    if light_paths(clause) == {draft.fields.get(_LIGHT)} and not imaging_failed(clause):
                        continue
                    draft.unresolved.append(_LIGHT)
                    required.pop(_LIGHT, None)
            for path in draft.unresolved.copy():
                try:
                    value = _value(path, clause.strip())
                except ValueError:
                    continue
                draft.fields[path] = required[path] = value
                draft.unresolved.remove(path)
                if path == _LIGHT and shared and _BASIS not in draft.unresolved:
                    draft.unresolved.append(_BASIS)
        if shared and _BASIS in draft.unresolved and trial(previous.views[0], message, required.get(_LIGHT)):
            draft.unresolved.remove(_BASIS)
    actual = flatten(proposed.model_dump()) if proposed else required
    missing = draft.unresolved + [k for k, value in required.items() if actual.get(k) != value]
    if not proposed and required and not draft.unresolved:
        return "条件已重述，请先核对当前方案并重新选型。"
    if shared and proposed and actual.get(_LIGHT) != original:
        if _LIGHT not in required or actual.get(_BASIS) == draft.fields.get(_BASIS):
            missing.append(_BASIS)
    if _BASIS in missing:
        return "请确认当前照明下已试拍，同一帧覆盖全部任务、光照兼容且同步采集。" + (
            restate([k for k in missing if k != _BASIS]) if set(missing) != {_BASIS} else "")
    return restate(missing) if missing else ""


def review(previous: Plan | None, proposed: Plan | None, messages: list[str]) -> str:
    if not previous or len(previous.views) == 1:
        return _review(previous, proposed, messages)
    if issue := _review(previous, proposed, [m for m in messages if detect_out_of_scope_text(m)]):
        return issue
    fields = flatten(previous.model_dump())
    for i, view in enumerate(previous.views):
        if len(view.tasks) < 2:
            continue
        scoped = [m for m in messages if belongs_to(fields, f"views.{i}", m)]
        old = previous.model_copy(update={"views": [view]})
        new = None
        if proposed and i < len(proposed.views):
            new = proposed.model_copy(update={"views": [proposed.views[i]]})
        if issue := _review(old, new, scoped):
            return issue
    return ""


def guard(tool: str, args: dict[str, Any], email: str, get_engine: Callable[[], Engine | None]) -> str:
    request = REQUEST.get()
    if tool not in _TOOLS or not request or not any(
            h in request.headers for h in ("X-Vision-Message", "X-Vision-Parent", "X-Vision-Chat")):
        return ""
    try:
        engine = get_engine()
        if not email or engine is None:
            raise ValueError
        client, db = chat_gateway._mongo_db()
        try:
            turns = _branch(db, request, email)
        finally:
            client.close()
        request.state.turn_key = turns[0].key
        request.state.branch_keys = [t.key for t in turns]
        baseline, ref = _baseline(engine, email, turns)
        proposed = args.get("plan")
        if tool == "render_and_export_solution" and args.get("selection_ref"):
            if not ref or ref != args["selection_ref"]:
                return "请先在当前会话分支重新选型，再确认生成。"
            # 即使重述后数值与旧方案相同，也须先通过当前分支的新选型。
            proposed = None
        return review(baseline, proposed, [t.message for t in reversed(turns)])
    except Exception:
        return "未能核实当前用户消息和选型记录，请在原会话重新确认。"


def audited_args(args: dict[str, Any]) -> dict[str, Any]:
    request = REQUEST.get()
    key = getattr(request.state, "turn_key", None) if request else None
    return args | {"_turn": key} if key else args


def branch_keys() -> list[str]:
    request = REQUEST.get()
    return getattr(request.state, "branch_keys", []) if request else []
