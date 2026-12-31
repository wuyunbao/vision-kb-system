"""由同源网关单独挂载，登录令牌仅交给 LibreChat 验证。"""
import logging
import os

from fastapi import FastAPI

if __package__:
    from .image_proxy import ProxyAudit, create_image_proxy
    from .image_proxy_client import Channels
else:
    from image_proxy import ProxyAudit, create_image_proxy
    from image_proxy_client import Channels


def _audit(event: ProxyAudit) -> None:
    logging.getLogger("uvicorn.error").info("image proxy %s", event)


def create() -> FastAPI:
    try:
        channels = Channels(os.environ["VISION_CHAT_URL"], os.environ["LIGHTRAG_BASE_URL"],
                            os.environ["LIGHTRAG_API_KEY"], os.environ["VISION_RAG_TOKEN"])
    except (ValueError, KeyError):
        raise RuntimeError("取图代理缺少有效的聊天、检索地址或独立服务凭据") from None
    return create_image_proxy(channels, _audit)
