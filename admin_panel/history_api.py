"""原生后台的历史记录、全量 CSV 和维护日志。读取同一套审计数据，不复制业务表。"""
import csv
import io
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from admin_http import _err, _ok, _require_admin
from services import (ISSUE_CATEGORIES, get_engine, list_solution_categories, write_admin_op_log,
                      query_solutions, solution_filters)


class Filters(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_max_length=256, extra="forbid")
    category: str = ""
    issue_category: str = ""
    user_email: str = ""
    keyword: str = ""
    review_status: Literal["", "pending", "approved", "rejected"] = ""
    limit: int = Field(default=150, ge=1, le=300)
    before_id: int | None = Field(default=None, gt=0, le=9223372036854775807)


def get_solutions(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    try:
        q = Filters.model_validate(dict(request.query_params))
    except ValidationError:
        return _err("筛选条件或分页参数无效", 422)
    engine = get_engine()
    items = query_solutions(engine, **q.model_dump(exclude={"limit"}), limit=q.limit + 1)
    return _ok({"items": items[:q.limit], "has_more": len(items) > q.limit,
                "categories": list_solution_categories(engine), "issue_categories": list(ISSUE_CATEGORIES)})


def get_solution(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    log_id = request.path_params["log_id"]
    if log_id > 9223372036854775807:
        return _err("记录编号无效", 422)
    with get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT id, created_at, user_email, solution_category, tool_args->'requirement' AS requirement,
                   solution_json, review_status, issue_category, review_note
            FROM public.audit_logs WHERE id=:id AND tool_name='render_and_export_solution'
              AND solution_json IS NOT NULL
        """), {"id": log_id}).mappings().first()
    if not row:
        return _err("方案不存在", 404)
    response = _ok({**row, "created_at": row["created_at"].isoformat()})
    response.headers["Cache-Control"] = "private, no-store"
    return response


def csv_cell(value: Any) -> str:
    raw = "" if value is None else str(value)
    # 引号不能阻止表格软件把外部文本解释为公式。
    if raw.lstrip(" \t\r\n\ufeff\u3000").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + raw
    return raw


def _csv(file: BinaryIO, q: Filters, operator: str) -> None:
    clauses, params = solution_filters(get_engine(), **q.model_dump(exclude={"limit", "before_id"}))
    sql = text("""
        SELECT id, created_at, solution_category, user_email,
               coalesce(nullif(solution_json->>'title',''),question,'机器视觉选型方案'),
               issue_category, review_status, review_note, solution_json->>'export_status'
        FROM public.audit_logs WHERE """ + " AND ".join(clauses) + " ORDER BY id DESC")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(["ID", "生成时间", "分类", "生成人", "方案标题", "问题标注", "审核状态", "备注", "导出状态"])
    file.write(buf.getvalue().encode("utf-8-sig"))
    count = 0
    with get_engine().begin() as conn:
        with conn.execute(sql.execution_options(yield_per=250), params) as result:
            for row in result:
                buf.seek(0)
                buf.truncate()
                writer.writerow([csv_cell(v) for v in row])
                file.write(buf.getvalue().encode())
                count += 1
        write_admin_op_log(conn, operator, "export_solutions", "audit_logs",
                           {"rows": count, "filters": sorted(params)})
    file.seek(0)


def _blocks(file: BinaryIO) -> Iterator[bytes]:
    try:
        while block := file.read(65536):
            yield block
    finally:
        file.close()


def export_solutions(request: Request) -> Response:
    operator, err = _require_admin(request)
    if err or not operator:
        return err or _err("未授权", 401)
    try:
        q = Filters.model_validate(dict(request.query_params))
    except ValidationError:
        return _err("筛选条件无效", 422)
    file = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    try:
        _csv(file, q, operator)
    except Exception:
        file.close()
        raise
    return StreamingResponse(_blocks(file), media_type="text/csv", background=BackgroundTask(file.close),
                             headers={"Content-Disposition": 'attachment; filename="vision_solutions.csv"',
                                      "Cache-Control": "private, no-store"})


def get_operations(request: Request) -> JSONResponse:
    _, err = _require_admin(request)
    if err:
        return err
    q = request.query_params
    try:
        page = Filters(limit=q.get("limit", "150"), before_id=q.get("before_id"))
    except ValidationError:
        return _err("日志分页参数无效", 422)
    params: dict[str, Any] = {"n": page.limit + 1}
    clauses = ["TRUE"]
    for key in ("operator_email", "action", "target"):
        if q.get(key):
            clauses.append(key + " = :" + key)
            params[key] = q[key]
    if page.before_id:
        clauses.append("id < :cursor")
        params["cursor"] = page.before_id
    statement = text("SELECT id,created_at,operator_email,action,target,detail FROM admin_operation_logs WHERE "
                     + " AND ".join(clauses) + " ORDER BY id DESC LIMIT :n")
    with get_engine().connect() as conn:
        rows = conn.execute(statement, params).mappings().all()
    return _ok({"items": [{**r, "created_at": r["created_at"].isoformat()} for r in rows[:page.limit]],
                "has_more": len(rows) > page.limit})


history_routes = [
    Route("/api/admin/solutions", get_solutions),
    Route("/api/admin/solutions/export.csv", export_solutions),
    Route("/api/admin/solutions/{log_id:int}", get_solution),
    Route("/api/admin/operation-logs", get_operations),
]
