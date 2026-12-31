"""单进程短期待审凭据。进程重启或版本变化均需重新预览。"""
from dataclasses import dataclass
import json
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, Engine, text

from publication import Change, Conflict, Snapshot, digest, publish, snapshot
from services import history_filter, record_action


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["preview", "approve", "reject", "cancel"]
    change: Change
    ticket: str = ""


@dataclass(frozen=True)
class Receipt:
    owner: str
    content: str
    baseline: str
    expires: float


_pending: dict[str, Receipt] = {}
_lock = Lock()


def _ticket(request: Decision, operator: str, baseline: str) -> str:
    content = digest(request.change.model_dump_json())
    with _lock:
        now = monotonic()
        for key in [k for k, v in _pending.items() if v.expires < now]:
            del _pending[key]
        if request.action == "preview":
            if len(_pending) >= 500:
                raise Conflict
            key = token_urlsafe(32)
            _pending[key] = Receipt(operator, content, baseline, now + 600)
            return key
        current = _pending.get(request.ticket)
        if not current or current.owner != operator:
            raise Conflict
        del _pending[request.ticket]
        if current.content != content or current.baseline != baseline:
            raise Conflict
        return ""


def _feedback(conn: Connection, change: Change) -> str:
    if not change.feedback:
        return ""
    lock = " FOR UPDATE" if conn.dialect.name == "postgresql" else ""
    row = conn.execute(text("SELECT id,user_email,created_at,question,solution_json,solution_category,"
                            "review_note,issue_category FROM audit_logs WHERE id=:id "
                            "AND tool_name='render_and_export_solution' AND review_status='pending' AND "
                            + history_filter(conn.engine) + lock), {"id": change.feedback}).mappings().first()
    if not row:
        raise Conflict
    # Row 的显示形式会省略长文本中部，签名必须取完整字段。
    return digest(json.dumps(dict(row), sort_keys=True, ensure_ascii=False, default=str))


def _apply(conn: Connection, req: Decision, old: Snapshot, operator: str, auth: str) -> dict[str, Any]:
    change = req.change
    proposed = json.dumps(change.weights, sort_keys=True) if change.weights else change.value
    source_changed = change.kind == "knowledge" and change.source != old.source
    if proposed == old.current and not source_changed:
        raise Conflict
    baseline = digest(repr(old) + _feedback(conn, change))
    ticket = _ticket(req, operator, baseline)
    result = {"version": old.version, "kind": change.kind, "feedback": change.feedback}
    if change.feedback and req.action in ("approve", "reject"):
        status = "approved" if req.action == "approve" else "rejected"
        if conn.execute(text("UPDATE audit_logs SET review_status=:s WHERE id=:i AND review_status='pending'"),
                        {"s": status, "i": change.feedback}).rowcount != 1:
            raise Conflict
    if req.action == "approve":
        result["published"] = publish(conn, change, old, auth, operator)
        if change.kind == "weights":
            previous = json.loads(old.current)
            result["changes"] = {k: {"before": previous[k], "after": value}
                                 for k, value in change.weights.items() if value != previous[k]}
        if change.kind in ("prompt", "skill"):
            result["before_digest"] = digest(old.current)
            result["after_digest"] = digest(proposed)
    record_action(conn, operator, "review_" + req.action, change.target, result)
    if ticket:
        return dict(result, ticket=ticket, current=old.current, proposed=proposed, impact=old.impact,
                    target=change.target, source=change.source, current_source=old.source)
    return result


def decide(engine: Engine, req: Decision, operator: str, auth: str) -> dict[str, Any]:
    remote = req.change.kind in ("skill", "prompt") and req.action == "approve"
    if remote:
        # 原生 Skill 与操作日志跨系统。先持久化尝试，超时后必须回读远端版本。
        with engine.begin() as conn:
            record_action(conn, operator, "review_attempt", req.change.target, {"kind": req.change.kind})
    try:
        with engine.begin() as conn:
            old = snapshot(conn, req.change, auth)
            return _apply(conn, req, old, operator, auth)
    except Exception:
        with engine.begin() as conn:
            record_action(conn, operator, "review_failed", req.change.target,
                          {"action": req.action, "kind": req.change.kind, "recheck_remote": remote})
        raise
