"""聊天身份与内部图片读取的两条独立信任通道。"""
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import httpx
from pydantic import Field

if __package__:
    from .image_retrieval_contracts import ResourceKey
    from .retrieval_identity import Identity
else:
    from image_retrieval_contracts import ResourceKey
    from retrieval_identity import Identity

TOKEN = re.compile(r"[A-Za-z0-9._~+/-]{1,4096}={0,2}")
TRACE = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")
MAX_IMAGE = 16 * 1024 * 1024


class Target(ResourceKey):
    conversationId: str = Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.:@-]{0,127}$")


@dataclass(frozen=True, slots=True, repr=False)
class Channels:
    chat: str
    rag: str
    service_key: str
    proof: str
    chat_transport: httpx.AsyncBaseTransport | None = None
    rag_transport: httpx.AsyncBaseTransport | None = None

    def __post_init__(self) -> None:
        try:
            for base in (self.chat, self.rag):
                url = httpx.URL(base)
                if (url.scheme not in ("http", "https") or not url.host or url.userinfo
                        or url.raw_path != b"/" or url.fragment or str(url).rstrip("/") != base):
                    raise ValueError
            if (self.chat == self.rag or self.service_key == self.proof
                    or not TOKEN.fullmatch(self.proof) or not re.fullmatch(r"[!-~]{1,4096}", self.service_key)):
                raise ValueError
        except (httpx.InvalidURL, ValueError, TypeError):
            raise ValueError("取图通道配置无效") from None


@dataclass(frozen=True, slots=True)
class Picture:
    data: bytes
    mime: str
    quality: str
    trace: str


class Failure(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def parse(data: bytes) -> dict[str, object]:
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError
    return obj


async def bounded(stream: AsyncIterator[bytes], limit: int, lengths: list[str]) -> bytes:
    if lengths and (len(lengths) != 1 or not re.fullmatch("[0-9]{1,9}", lengths[0])):
        raise ValueError
    size = int(lengths[0]) if lengths else None
    if size is not None and size > limit:
        raise OverflowError
    data = bytearray()
    async for block in stream:
        if len(data) + len(block) > limit:
            raise OverflowError
        data.extend(block)
    if not data or (size is not None and len(data) != size):
        raise ValueError
    return bytes(data)


async def _body(response: httpx.Response, limit: int) -> bytes:
    if response.headers.get_list("content-encoding") not in ([], ["identity"]):
        raise ValueError
    # 受控内存传输可以直接返回已缓冲的响应；网络传输始终按原始流限量读取。
    stream = response.aiter_bytes() if response.is_stream_consumed else response.aiter_raw()
    return await bounded(stream, limit, response.headers.get_list("content-length"))


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    # 每次调用独立 Cookie 容器，用户接口返回的 Cookie 也不转发给会话接口。
    return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                             timeout=httpx.Timeout(6, connect=2), headers={"Accept-Encoding": "identity"})


async def _chat(cfg: Channels, bearer: str, path: str) -> dict[str, object]:
    async with _client(cfg.chat_transport) as client:
        async with client.stream("GET", cfg.chat + path, headers={"Authorization": bearer}) as res:
            if res.status_code == 401:
                raise Failure(401, "login_required")
            if res.status_code == 403:
                raise Failure(403, "access_denied")
            if res.status_code == 404 and path.startswith("/api/convos/"):
                raise Failure(404, "conversation_unavailable")
            if res.status_code != 200:
                raise Failure(503, "chat_unavailable")
            types = res.headers.get_list("content-type")
            if len(types) != 1 or types[0].split(";")[0].strip().lower() != "application/json":
                raise ValueError
            return parse(await _body(res, 1024 * 1024))


def _tenant(obj: dict[str, object]) -> str | None:
    value = obj.get("tenantId")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


async def login(cfg: Channels, bearer: str, chat: str) -> tuple[Identity, str | None]:
    user = await _chat(cfg, bearer, "/api/user")
    uid = user.get("id", user.get("_id"))
    if not isinstance(uid, str) or user.get("_id", uid) != uid:
        raise ValueError
    return Identity("image-proxy", uid, chat), _tenant(user)


async def ownership(cfg: Channels, bearer: str, actor: Identity, tenant: str | None) -> None:
    convo = await _chat(cfg, bearer, "/api/convos/" + str(actor.conversation))
    scope = _tenant(convo)
    if (convo.get("conversationId") != actor.conversation or convo.get("user") != actor.user
            or (scope is not None and scope != tenant)):
        raise Failure(403, "access_denied")


def _one(response: httpx.Response, name: str) -> str:
    values = response.headers.get_list(name)
    return values[0] if len(values) == 1 else ""


async def _picture(res: httpx.Response, marker: str, secrets: set[str]) -> Picture:
    if res.status_code == 401:
        raise Failure(502, "service_auth")
    if res.status_code in (403, 404):
        raise Failure(403, "image_denied")
    if res.status_code == 504:
        raise Failure(504, "timeout")
    if res.status_code != 200:
        raise Failure(503, "image_unavailable")
    trace = _one(res, "X-Retrieval-Trace")
    if (not TRACE.fullmatch(trace) or trace in secrets
            or _one(res, "X-Vision-Authorized") != marker + "." + trace):
        raise Failure(502, "confirmation_failed")
    mime = _one(res, "content-type")
    quality = _one(res, "X-Image-Quality")
    if mime not in ("image/png", "image/jpeg") or quality not in ("normal", "low", "unknown"):
        raise ValueError
    data = await _body(res, MAX_IMAGE)
    # H-4 已对原件完整解码；这里检查传输边界和格式声明。
    if mime == "image/png":
        if not (len(data) > 45 and data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
                and data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82")):
            raise ValueError
    elif not (len(data) > 10 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
              and b"\xff\xda" in data):
        raise ValueError
    return Picture(data, mime, quality, trace)


async def read(cfg: Channels, actor: Identity, key: ResourceKey) -> Picture:
    marker = "v1." + uuid4().hex
    headers = {"X-API-Key": cfg.service_key, "Authorization": "Bearer " + cfg.proof,
               "X-Vision-User": actor.user, "X-Vision-Conversation": str(actor.conversation),
               "X-Vision-Delegation": marker}
    async with _client(cfg.rag_transport) as client:
        async with client.stream("POST", cfg.rag + "/images/read", headers=headers,
                                 json=key.model_dump(include={"asset_id", "revision"})) as res:
            return await _picture(res, marker, {cfg.service_key, cfg.proof, actor.user,
                                                actor.conversation or "", marker[3:]})
