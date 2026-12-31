"""登录用户按文本或原图查询。原图只流式计算摘要，不保存、不转发。"""
import hashlib
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import Engine

from access import current_user
from image_index import IMAGE_ROUTE, MAX_UPLOAD, match_images, read_image


def image_router(engine: Callable[[], Engine | None]) -> APIRouter:
    router = APIRouter(prefix=IMAGE_ROUTE.rstrip("/"), dependencies=[Depends(current_user)])

    @router.get("")
    def find_images(q: str, limit: int = 6) -> dict[str, Any]:
        return match_images(engine(), q, limit)

    @router.post("/match")
    async def match_original(request: Request, limit: int = 6) -> dict[str, Any]:
        digest = hashlib.sha256()
        size = 0
        async for block in request.stream():
            size += len(block)
            if size > MAX_UPLOAD:
                raise HTTPException(413, "原图不能超过 12 MiB")
            digest.update(block)
        if not size:
            raise HTTPException(400, "缺少原图")
        return match_images(engine(), digest.hexdigest(), limit)

    @router.get("/{asset_id}")
    def get_image(asset_id: str) -> Response:
        return read_image(engine(), asset_id)

    return router
