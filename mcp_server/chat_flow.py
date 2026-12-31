"""统一 REST 会话只保留需求与本轮引用，所有正式决策走已审计工具。"""
from __future__ import annotations

import os
import re
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError
from pymongo.errors import PyMongoError

import chat_gateway as gateway
from chat_trial import trial_changes, update_trial
from chat_units import capture_fields, restate
from chat_inputs import (CUES, Draft, EDIT, Extraction, INHERIT, ROOT, TASK, checks,
                         edit_path, form_delta, form_input, prompt, task_changes)
from feasibility import OUTSIDE_BRAND_KEYWORDS, detect_out_of_scope_text, evaluate_feasibility

if TYPE_CHECKING:
    from api_v1 import VisionChatRequest

receipt: ContextVar[int | None] = ContextVar("rest_audit", default=None)
Tool = Callable[..., dict[str, Any]]
CONFIRM = re.compile(r"(?:请|我)?(?:确认|确定)(?:生成|导出)(?:上一轮选定的|当前|这份|该|正式)?(?:方案)?[。！!]?")
HOLD = re.compile(r"(?:暂时|先)?(?:不要|不|暂缓|取消)(?:生成|导出)(?:方案)?[。！!]?")
RESET = re.compile(r"(?:重新开始|更换工件|换工件|新建方案)[。！!]?")
UNAVAILABLE = "服务或审计暂不可用，未确认交付，请核对历史方案后重试。"


@dataclass(frozen=True)
class Tools:
    identity: ContextVar[str]
    evaluate: Tool
    select: Tool
    export: Tool

    def run(self, email: str, fn: Tool, **kwargs: Any) -> tuple[dict[str, Any], int]:
        token = self.identity.set(email)
        marker = receipt.set(0)
        try:
            result = fn(**kwargs)
            key = receipt.get()
            if type(key) is not int or key <= 0:
                raise RuntimeError("未取得审计回执")
            return result, key
        finally:
            receipt.reset(marker)
            self.identity.reset(token)


class Reply(BaseModel):
    status: str
    reply_markdown: str
    model: str = "deterministic-guardrail"
    degraded: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    solution_id: int | None = None
    solution_summary: str = ""
    files: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class Session(BaseModel):
    draft: Draft = Field(default_factory=Draft)
    pending: str | None = None
    delivered: Reply | None = None
    missing: list[str] = Field(default_factory=list)
    updated: bool = Field(False, exclude=True)

    def invalidate(self) -> None:
        self.pending = None
        self.delivered = None


def ask(questions: list[str], status: str = "clarify", title: str = "请补充或核对以下条件") -> Reply:
    return Reply(status=status, reply_markdown="\n\n".join(dict.fromkeys([title, *questions])),
                 missing_fields=questions, follow_up_questions=questions)


def failure(message: str = UNAVAILABLE) -> Reply:
    return Reply(status="unavailable", reply_markdown=message, degraded=True)


def business(result: dict[str, Any]) -> Reply:
    status = result["status"]
    if status == "error":
        return failure()
    questions = result.get("missing_fields") or result.get("required_pending") or result.get("follow_up_questions")
    return ask(questions or [], status, result.get("message") or "技术条件尚未核实，不能导出。")


def select(state: Session, tools: Tools | None, email: str) -> Reply:
    questions, notes = checks(state.draft)
    if questions:
        answer = ask(questions)
    elif not tools:
        answer = failure()
    else:
        try:
            plan = state.draft.plan()
        except ValidationError:
            return ask(["请核对各视角的任务类型、名称、单位、数值范围及预算条件。"])
        result, _ = tools.run(email, tools.evaluate, plan=plan)
        if result["status"] == "ok":
            result, _ = tools.run(email, tools.select, plan=plan)
        if result["status"] != "ok":
            answer = business(result)
        elif not result.get("selection_ref") or not result.get("bom"):
            answer = failure()
        else:
            state.pending = result["selection_ref"]
            parts = [f"{b['category']} {b['model']} × {b['quantity']}" for b in result["bom"]]
            summary = f"{plan.workpiece}选型通过，" + "；".join(parts)
            if plan.budget:
                summary += "\n\n" + result["message"].partition("导出。")[2]
            answer = Reply(status="pending_confirmation", solution_summary=summary,
                           reply_markdown=summary + "\n\n核对后请回复“确认生成方案”，也可继续修改。")
    answer.warnings.extend(notes)
    answer.reply_markdown += "".join("\n\n" + note for note in notes)
    return answer


def confirm(state: Session, tools: Tools | None, email: str) -> Reply:
    if state.delivered:
        return state.delivered
    if not state.pending:
        return ask([restate(state.draft.unresolved) if state.draft.unresolved else "当前没有可确认的选型，请先补齐条件并完成选型。"])
    if not tools:
        return failure()
    ref, state.pending = state.pending, None
    result, key = tools.run(email, tools.export, selection_ref=ref)
    if result["status"] not in ("ok", "partial"):
        return business(result)
    solution = result.get("solution", {})
    if solution.get("selection_ref") != ref or not result.get("html_url"):
        return failure()
    files = {kind: "/exports/" + url.split("/")[-1] for kind in ("html", "docx", "xlsx", "pptx")
             if (url := result.get(kind+"_url")) and re.search(r"/exports/[\w.-]+\."+kind+r"$", url)}
    warnings = list(result.get("pptx_warnings") or [])
    if result["status"] == "partial" and not warnings:
        warnings.append("PPT 导出未完成，请先使用其他已交付文件。")
    summary = solution["title"] + " " + solution.get("summary", "")
    text = f"方案 #{key} 已生成。{summary}\n\n" + " ".join(f"[{k}]({v})" for k,v in files.items())
    state.delivered = Reply(status="generated" if result["status"] == "ok" else "partial",
                            solution_id=key, files=files, solution_summary=summary, warnings=warnings,
                            reply_markdown="\n\n".join([text, *warnings]))
    return state.delivered


def consult(text: str, history: list[dict[str, Any]]) -> Reply:
    recent = [{"role": m["role"], "content": m["content"]} for m in history[-8:]
              if not m.get("solution_id") and "/exports/" not in m["content"]]
    reply = gateway.consult(text, recent)
    if re.search(r"/exports/|selection_ref|(?:[￥¥$]\s*\d|\d[\d,.]*\s*万?元)", reply, re.I):
        return ask(["仅提供技术咨询，选型和交付请走正式核验流程。"], "rejected")
    return Reply(status="consult", reply_markdown=reply, model=os.getenv("LLM_MODEL") or "deepseek-flash")


def patch(state: Session, fields: dict[str, Any], restart: bool, text: str = "") -> None:
    if restart or ("workpiece" in fields and state.draft.fields.get("workpiece") not in (None, fields["workpiece"])):
        state.draft = Draft()
    target = state.draft.fields
    if "budget.limit" in fields and fields["budget.limit"] is None:
        for key in ("limit", "currency", "unit"):
            target.pop("budget."+key, None)
        if target.get("budget.preference", "limit") == "limit":
            target.pop("budget.preference", None)
    task_changes(target, fields, text, state.draft.constraints.get("categories", []))
    update_trial(state.draft, fields, text)
    for key in state.draft.unresolved:
        if fields.get(key) in (None, "") or (not text and fields.get(key) == target.get(key)):
            fields.pop(key, None)
    state.draft.unresolved = [k for k in state.draft.unresolved if k not in fields]
    for key, value in fields.items():
        if value is None:
            target.pop(key, None)
    target.update({k: v for k, v in fields.items() if v is not None})


def scoped(draft: Draft, fields: dict[str, Any], text: str) -> bool:
    """多视角、多任务修改不能只靠模型给出的数组下标。"""
    labels = {k: v for k, v in draft.fields.items() if k.endswith((".station", ".direction", ".name"))}
    for path in fields:
        if not path.startswith("views."):
            continue
        view = ".".join(path.split(".")[:2]) + "."
        if any(k.startswith("views.1.") for k in draft.fields):
            others = {v for k, v in labels.items() if not k.startswith(view)}
            if not any(v and v not in others and v in text for v in labels.values()):
                return False
        if ".tasks." in path and any(k.startswith(view+"tasks.1.") for k in draft.fields):
            name = labels.get(path.rpartition(".")[0]+".name")
            if not name or name not in text:
                return False
    return True


def natural(state: Session, text: str, history: list[dict[str, Any]]) -> Reply | None:
    if re.fullmatch(r"(?:请问)?(?:什么是|如何理解|怎么理解)[^，,。；;]+[?？。]?", text):
        return consult(text, history)
    messages = [{"role": "system", "content": prompt(state.draft)}, {"role": "user", "content": text}]
    raw = gateway.complete(messages, extract=True)
    try:
        result = Extraction.model_validate_json(raw)
    except ValidationError:
        raise gateway.ExtractionError("模型未返回合规的结构化需求，请重试。") from None
    if result.intent == "consult" and not result.facts and not EDIT.search(text) and not re.search("选型|补充", text):
        return consult(text, history)
    state.invalidate()
    if result.intent not in ("update", "restart"):
        return ask(["请明确要补充或修改的条件及所属工位和任务。"])
    fields, missing = trial_changes(state.draft, result, text)
    if re.search("换工件|更换工件|重新开始", text) and not fields.get("workpiece"):
        state.draft = Draft()
        return ask(["已清除旧条件，请说明新工件。"])
    if result.intent != "restart" and not scoped(state.draft, fields, text):
        return ask(["请同时注明待修改的工位、方向或具体任务名。"])
    if not fields and state.draft.fields:
        return ask(["未识别到可核验的修改，请注明字段、数值和单位。"])
    if re.search("取消(?:预算|上限)|预算不限", text) and fields.get("budget.limit", 1) is not None:
        raise ValueError
    patch(state, fields, result.intent == "restart", text)
    state.draft.unresolved.extend(missing)
    return None


def turn(req: VisionChatRequest, state: Session, tools: Tools | None, email: str,
         history: list[dict[str, Any]], form: dict[str, Any]) -> Reply:
    text = req.message.strip()
    blocked = detect_out_of_scope_text(text)
    if blocked:
        return ask(blocked.reasons, "rejected", blocked.title)
    if not text:
        return ask(["请输入问题。"])
    supplied = bool(form or req.requirement or req.plan)
    if not supplied and HOLD.fullmatch(text):
        return Reply(status="paused", reply_markdown="未生成方案，您可以继续修改条件。")
    if req.action == "confirm" or CONFIRM.fullmatch(text):
        if not supplied and req.action in (None, "confirm") and CONFIRM.fullmatch(text):
            return confirm(state, tools, email)
        state.invalidate()
        return ask(["请先单独核对选型条件，确认生成时请单独回复“确认生成方案”。"])
    if req.action == "restart" or RESET.fullmatch(text):
        state.draft = Draft()
        state.invalidate()
        if not supplied and RESET.fullmatch(text):
            return ask(["已清除本次需求，请说明新工件及任务。"])
    if supplied:
        previous = state.delivered
        state.invalidate()
        if req.requirement:
            verdict = evaluate_feasibility(req.requirement)
            if verdict.verdict not in ("missing_params", "ok") and not verdict.allow_selection:
                return ask(verdict.reasons + verdict.follow_up_questions, "rejected", verdict.title)
        incoming = form_input(form, req.requirement, req.plan)
        if req.plan:
            state.draft = incoming
        else:
            if state.draft.fields and form.get("categories") and state.draft.constraints.get("categories") != form["categories"]:
                return ask(["切换任务组合请先回复“重新开始”，或提供完整的新需求。"])
            form_delta(state.draft, incoming, form)
            before = state.draft.model_copy(deep=True)
            patch(state, incoming.fields, False)
            state.draft.constraints.update(incoming.constraints)
            if previous and state.draft == before:
                state.delivered = previous
                state.updated = True
                return previous
    elif req.action == "consult" and not EDIT.search(text):
        return consult(text, history)
    elif req.action == "select" and re.fullmatch(r"(?:重新|开始|确认)?选型[。！!]?", text):
        state.invalidate()
    else:
        response = natural(state, text, history)
        if response:
            return response
    state.updated = True
    return select(state, tools, email)


EDIT_CUES = INHERIT | CUES | {
    "lighting": "光照|照明|布光|光源|背光|暗场|同轴光|环形光|线光", "trigger": "触发",
    "mount": "卡口", "direction": "拍摄方向|观察方向", "station": "工位", "mode": "成像方式|采集模式",
    "shots": "拍数|拍摄次数", "takt_s": "节拍", "k": "采样|系数", "view": "比较视角",
    "limit": "预算|限额", "interface": "接口", "brand": "品牌", "accuracy_mm": "定位精度|位置精度",
}

def defer_edit(draft: Draft, text: str, editing: bool) -> bool:
    """拒答不采纳新值。字段归属不明时保留全量重核要求。"""
    paths: set[str] = set()
    parts = re.split(r"[，,；;。\n]|同时|并且|以及|另外|还要|并|再把|再将|[和及、](?=[^，,；;。\n]*(?:改|换|调|变))", text)
    for part in parts:
        edits = EDIT.findall(part)
        numbers = re.findall(r"\d+(?:\.\d+)?", part)
        local = set(map(edit_path, capture_fields(part, draft.fields)))
        if not (editing or numbers or local):
            continue
        if any(brand in part.lower() for brand in OUTSIDE_BRAND_KEYWORDS):
            local.add(ROOT+"brand")
        for key, cue in EDIT_CUES.items():
            if not re.search(cue, part, re.I) or (not edits and not numbers and local and key.endswith("_mm")):
                continue
            path = edit_path(key)
            if not edits and key.endswith("_mm") and len(numbers) == 1 and re.search(r"毫米|mm", part, re.I):
                if draft.fields.get(path) == float(numbers[0]):
                    continue
            local.add(path)
        # 某一分句的已知字段不能替另一处无法归属的修改解锁。
        if len(edits) > len(local):
            local = {"*"}
        paths.update(local)
    if not (paths or editing):
        return False
    if (not paths or any(k.startswith("views.1.") for k in draft.fields)
            or any(k.startswith(TASK) for k in paths) and any(".tasks.1." in k for k in draft.fields)):
        paths = {"*"}
    draft.unresolved = sorted(set(draft.unresolved) | paths)
    return True


def process(req: VisionChatRequest, state: Session, tools: Tools | None, email: str,
            history: list[dict[str, Any]]) -> Reply:
    form = req.structured_params.model_dump(exclude_unset=True) if req.structured_params else {}
    supplied = bool(form or req.requirement or req.plan)
    editing = supplied or EDIT.search(req.message) or req.action == "restart"
    state.updated = False
    try:
        answer = turn(req, state, tools, email, history, form)
    except gateway.ExtractionError as error:
        answer = failure(str(error))
    except RuntimeError:
        answer = failure("模型或审计服务暂不可用，请核对历史记录后重试。")
    except ValueError:
        answer = ask(["条件有冲突、单位不明确或模型未能可靠解析。请分项说明任务、参数及单位。"])
    except Exception:
        answer = failure()
    early = not state.updated and answer.status not in ("consult", "paused")
    if early and state.draft.fields and defer_edit(state.draft, req.message, bool(editing)):
        state.invalidate()
        answer.follow_up_questions.append(restate(state.draft.unresolved))
        answer.reply_markdown += "\n\n" + answer.follow_up_questions[-1]
    if answer.degraded or answer.status == "clarify":
        state.invalidate()
    if answer.status not in ("consult", "paused"):
        state.missing = answer.missing_fields
    return answer


def persist(col: Any, req: VisionChatRequest, email: str, client: str, tools: Tools | None) -> dict[str, Any]:
    cid = req.conversation_id or "conv_"+uuid.uuid4().hex
    owner = {"conversation_id": cid, "user_id": email}
    now = datetime.now(timezone.utc)
    if not req.conversation_id:
        if req.revision:
            raise HTTPException(409, "新会话请勿提交旧版本")
        col.insert_one({**owner, "title": req.message[:40], "created_at": now.isoformat(), "revision": 0})
    query = {**owner, "$or": [{"busy_until": {"$exists": False}}, {"busy_until": {"$lt": now}}]}
    if req.revision is not None:
        query["revision"] = req.revision
    # 先消费待确认引用。若导出后连接中断，不允许重试盲目重放同一份引用。
    doc = col.find_one_and_update(query, {"$set": {"busy_until": now+timedelta(minutes=6)},
                                       "$inc": {"revision": 1}, "$unset": {"selection.pending": ""}})
    if not doc:
        if not col.find_one(owner, {"_id": 1}):
            raise HTTPException(404, "会话不存在或无法续聊")
        raise HTTPException(409, "会话处理中或已变更，请刷新后再试")
    revision = doc.get("revision", 0)+1
    state = Session.model_validate(doc.get("selection", {}))
    answer = process(req, state, tools, email, doc.get("messages", []))
    stamp = datetime.now(timezone.utc).isoformat()
    pair = [{"role": "user", "content": req.message, "created_at": stamp},
            {"role": "assistant", "content": answer.reply_markdown, "created_at": stamp,
             "status": answer.status, "solution_id": answer.solution_id}]
    updated = dict(selection=state.model_dump(), status=answer.status, client_type=client, updated_at=stamp)
    updated["solution_id"] = state.delivered.solution_id if state.delivered else None
    saved = col.update_one({**owner, "revision": revision}, {"$set": updated, "$unset": {"busy_until": ""},
                                                          "$addToSet": {"clients": client},
                                                          "$push": {"messages": {"$each": pair}}})
    if not saved.matched_count:
        raise HTTPException(409, "会话已更新，请先核对历史记录")
    return dict(**answer.model_dump(), conversation_id=cid, client_type=client, revision=revision,
                pending_confirmation=bool(state.pending))


def chat(req: VisionChatRequest, email: str, client: str, tools: Tools | None) -> dict[str, Any]:
    try:
        conn = gateway._mongo_db()
        if conn is None:
            raise HTTPException(503, "会话存储未配置")
        mongo, db = conn
        try:
            return persist(db["vision_unified_conversations"], req, email, client, tools)
        finally:
            mongo.close()
    except (PyMongoError, TimeoutError, ValueError):
        raise HTTPException(503, "会话服务异常，请核对历史记录后重试") from None
