"""检索已发布的图文关联，原图按摘要反查。向客户端仅暴露受鉴权的资源地址。"""
import hashlib
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import Engine, bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from brand_catalog import ALLOWED_BRANDS

IMAGE_DIR = Path(__file__).resolve().parent / "approved-images"
IMAGE_ROUTE = "/api/v1/vision/images/"
MAX_UPLOAD = 12 * 1024 * 1024
_MEDIA = {"PNG": "image/png", "JPEG": "image/jpeg", "JPG": "image/jpeg", "WEBP": "image/webp"}


class ImageHit(BaseModel):
    asset_id: str
    purpose: str
    source_kind: str
    source_id: str
    title: str
    brand: str | None
    product_id: str | None
    document_id: str | None
    case_id: str | None
    section_path: str | None
    page_from: int | None
    caption: str | None
    width_px: int
    height_px: int
    excerpt: str | None

    def public(self) -> dict[str, Any]:
        return {**self.model_dump(exclude_none=True), "url": IMAGE_ROUTE + quote(self.asset_id, safe="")}


_SEARCH = text("""
 WITH ranked AS (
   SELECT asset_id, purpose, source_kind, source_id, title, brand, product_id,
          document_id, case_id, section_path, page_from, caption, width_px, height_px,
          left(context,200) AS excerpt,
          CASE WHEN asset_id=:q OR sha256=lower(:q) OR source_id=:q OR product_id=:q
                    OR case_id=:q OR document_id=:q OR source_id=ANY(CAST(:refs AS text[])) THEN 1
               WHEN lower(title)=lower(:q) THEN 2
               WHEN length(title)>=3 AND strpos(lower(:q),lower(title))>0 THEN 3
               WHEN strpos(lower(title),lower(:q))>0 THEN 4
               WHEN length(caption)>=3 AND strpos(lower(:q),lower(caption))>0 THEN 5
               WHEN strpos(lower(concat_ws(' ',caption,section_path,context)),lower(:q))>0 THEN 5
          END AS priority
   FROM vision.v_image_links
   WHERE (brand IS NULL OR brand IN :brands)
     AND (NOT :digest_only OR sha256=lower(:q))
 )
 SELECT * FROM ranked WHERE priority IS NOT NULL
 ORDER BY priority, length(title) DESC, source_kind, source_id, asset_id, caption LIMIT :n
""").bindparams(bindparam("brands", expanding=True))


def match_images(engine: Engine | None, query: str, limit: int = 6,
                 references: list[Any] | None = None) -> dict[str, Any]:
    q = query.strip()
    if not 2 <= len(q) <= 512:
        return {"status": "invalid_query", "message": "请输入 2 至 512 字的型号、关键词、资料 ID 或原图摘要", "images": []}
    if engine is None:
        return {"status": "error", "message": "图文索引未配置", "images": []}
    refs = [r["chunk_id"] for r in (references or [])[:20]
            if isinstance(r, dict) and isinstance(r.get("chunk_id"), str)]
    params = dict(q=q, n=max(1, min(limit, 20)), brands=ALLOWED_BRANDS, refs=refs,
                  digest_only=bool(re.fullmatch("[0-9a-fA-F]{64}", q)))
    try:
        with engine.connect() as conn:
            hits = [ImageHit.model_validate(r).public() for r in conn.execute(_SEARCH, params).mappings()]
    except SQLAlchemyError:
        return {"status": "error", "message": "图文索引暂不可用，请检查数据库迁移", "images": []}
    return {"status": "ok" if hits else "not_found",
            "message": "已审核图文关联，系列共图不能唯一确定型号" if hits else "参数库未收录",
            "images": hits}


def read_image(engine: Engine | None, asset_id: str) -> Response:
    if engine is None:
        raise HTTPException(503, "图文索引未配置")
    statement = text("""
        SELECT sha256, format FROM vision.v_image_links
        WHERE asset_id=:asset AND (brand IS NULL OR brand IN :brands) LIMIT 1
    """).bindparams(bindparam("brands", expanding=True))
    try:
        with engine.connect() as conn:
            row = conn.execute(statement, dict(asset=asset_id, brands=ALLOWED_BRANDS)).first()
    except SQLAlchemyError as exc:
        raise HTTPException(503, "图文索引暂不可用") from exc
    if not row or not re.fullmatch("[a-f0-9]{64}", row.sha256):
        raise HTTPException(404, "图片未收录")
    file = IMAGE_DIR / row.sha256
    if file.is_symlink() or not file.is_file():
        raise HTTPException(404, "图片未收录")
    try:
        data = file.read_bytes()
    except OSError as exc:
        raise HTTPException(503, "图片暂不可用") from exc
    if hashlib.sha256(data).hexdigest() != row.sha256:
        raise HTTPException(503, "图片校验失败")
    return Response(data, media_type=_MEDIA[row.format.upper()],
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
