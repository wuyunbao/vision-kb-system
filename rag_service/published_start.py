"""显式启用受信委托和只读发布视图，可选加载本地手册索引。"""
from contextlib import closing
from dataclasses import replace
from hmac import compare_digest
import os
from pathlib import Path
import re
from typing import Any

from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict, TypeAdapter

from .catalog import QueryContext
from .dispatcher import RetrievalDependencies
from .image_access import ImageAccess
from .published import Published
from .request_context import AccessPolicy, Grant, Identity
from .retrieval_api import RetrievalAccess


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    user: str
    conversation: str
    scopes: list[str]


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError("缺少 " + name)
    return value


def _grants(path: Path, batch: str) -> dict[tuple[str, str], Grant]:
    grants = {}
    try:
        for entry in TypeAdapter(list[Binding]).validate_json(path.read_bytes()):
            Identity("tools", entry.user, entry.conversation)
            key = (entry.user, entry.conversation)
            ctx = QueryContext("startup", frozenset(entry.scopes), batch)
            if key in grants:
                raise ValueError
            grants[key] = Grant(ctx.scopes, batch)
        if not grants:
            raise ValueError
    except (ValueError, OSError):
        raise RuntimeError("VISION_GRANTS_FILE 或发布批次无效") from None
    return grants


def _connection(dsn: str) -> Any:
    try:
        import psycopg2
        return psycopg2.connect(dsn, connect_timeout=5, options="-c default_transaction_read_only=on")
    except ImportError:
        raise RuntimeError("缺少 PostgreSQL 驱动") from None
    except Exception:
        raise RuntimeError("发布库连接失败") from None


def create() -> FastAPI:
    dsn = _required("VISION_READ_DSN")
    root = Path(_required("VISION_IMAGE_ROOT"))
    if not root.is_absolute() or not root.is_dir():
        raise RuntimeError("VISION_IMAGE_ROOT 必须是已存在的绝对目录")
    batch = _required("VISION_BATCH")
    grants_path = Path(_required("VISION_GRANTS_FILE"))
    _grants(grants_path, batch)
    key, token = _required("LIGHTRAG_API_KEY"), _required("VISION_RAG_TOKEN")
    if key == token or not all(re.fullmatch(r"[A-Za-z0-9._~+/-]{16,4096}=*", v) for v in (key, token)):
        raise RuntimeError("需要独立的服务密钥和委托凭据")

    def verify(request: Request) -> str | None:
        received = request.headers.get("authorization", "").encode()
        return "tools" if compare_digest(received, ("Bearer " + token).encode()) else None

    def authorize(actor: Identity) -> Grant | None:
        # 授权文件由管理员原子替换。更新失败时不得复用旧权限。
        try:
            grants = _grants(grants_path, batch)
        except RuntimeError:
            return None
        return grants.get((actor.user, actor.conversation or ""))

    from .server import create_app
    with closing(_connection(dsn)) as conn, conn.cursor() as cursor:
        try:
            cursor.execute("SELECT has_table_privilege('vision.variant','SELECT')")
            if cursor.fetchone() != (False,):
                raise ValueError
            cursor.execute("SELECT variant_id FROM vision.v_catalog LIMIT 0")
        except Exception:
            raise RuntimeError("发布视图或只读角色核验失败") from None
    source = Published.from_postgres(lambda: _connection(dsn), root, batch)
    index = None
    if directory := os.getenv("VISION_MANUAL_INDEX"):
        from .manual_index import PublishedIndexes
        index = PublishedIndexes(Path(directory))

    def dependencies(ctx: QueryContext) -> RetrievalDependencies:
        deps = source.dependencies(ctx)
        if index and deps.knowledge is not None:
            return replace(deps, graph=index.bind(ctx, deps.knowledge))
        return deps

    access = RetrievalAccess(policy=AccessPolicy("tools", verify, authorize, True),
                             service_key=lambda: key, dependencies=dependencies)
    app = create_app(access, unified_query=True, images=ImageAccess(source), published_only=True)
    if index:
        app.router.lifespan_context = index.lifespan
    return app
