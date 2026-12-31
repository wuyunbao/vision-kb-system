"""保留工具的结构化输出。迁移前继续使用旧审计表，迁移后由同一事务写入生成快照。"""
import json
import re
from contextvars import ContextVar
from typing import Any

from fastapi import Request
from pydantic import BaseModel
from sqlalchemy import Engine, text


TRACE: ContextVar[dict[str, str] | None] = ContextVar("trace", default=None)


def request_trace(request: Request) -> dict[str, str]:
    # 部分客户端无法提供消息 ID。忽略未展开的模板，不按用户或时间拼接不同轮次。
    fields = {"conversation": request.headers.get("x-vision-conversation", ""),
              "message": request.headers.get("x-vision-message", "")}
    return {k: v for k, v in fields.items()
            if v.lower() not in {"new", "null", "undefined"} and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", v)}


def snapshot(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      default=lambda x: x.model_dump(mode="json") if isinstance(x, BaseModel) else str(x))


def write_event(engine: Engine, params: dict[str, Any], result: dict[str, Any],
                want_id: bool = False) -> tuple[bool, int | None]:
    # 不把本机导出位置和固定公式手册写入每次技能调用结果。
    output = {k: v for k, v in result.items() if k not in {"files", "available_formulas", "solution"}}
    with engine.begin() as conn:
        extended = conn.scalar(text("""
            SELECT EXISTS (SELECT FROM pg_attribute
             WHERE attrelid='public.audit_logs'::regclass AND attname='tool_result' AND NOT attisdropped)
        """))
        fields = "question,tool_name,tool_args,missing_fields,result_summary,solution_json,solution_category,user_email,error_message"
        values = """:question,:tool_name,CAST(:tool_args AS jsonb),CAST(:missing_fields AS jsonb),
                    :result_summary,CAST(:solution_json AS jsonb),:solution_category,:user_email,:error_message"""
        if extended:
            fields += ",tool_result"
            values += ",CAST(:tool_result AS jsonb)"
            params["tool_result"] = snapshot(output)
        sql = "INSERT INTO public.audit_logs (" + fields + ") VALUES (" + values + ")"
        inserted = conn.execute(text(sql + (" RETURNING id" if want_id else "")), params)
        return inserted.rowcount != 0, inserted.scalar_one() if want_id else None
