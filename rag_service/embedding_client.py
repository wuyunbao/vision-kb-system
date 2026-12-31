"""仅由服务端构造的内网文本编码客户端。部署标识由部署方保证，协议不提供权重摘要。"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

Vector = tuple[float, ...]


class EmbeddingError(Exception):
    def __init__(self) -> None:
        super().__init__("本地文本编码不可用或响应无法核验。")


class Encoder(Protocol):
    def encode(self, texts: tuple[str, ...]) -> tuple[Vector, ...]: ...


class EmbeddingConfig(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True,
                              str_strip_whitespace=True, allow_inf_nan=False)
    base_url: str = Field(repr=False)
    model: str = Field(min_length=1)
    dimension: int = Field(gt=0)
    deployment: str = Field(min_length=1)
    timeout: float = Field(default=10.0, gt=0)
    batch_size: int = Field(default=8, ge=1, le=128)

    @field_validator("base_url")
    @classmethod
    def internal_base(cls, value: str) -> str:
        try:
            url = httpx.URL(value)
        except (httpx.InvalidURL, ValueError):
            raise ValueError("无效内网服务配置") from None
        if (url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.query
                or url.fragment or url.path.rstrip("/") not in {"", "/v1"}):
            raise ValueError("无效内网服务配置")
        # 单标签由可信内网 DNS / Compose 解析，禁止外网域名及公网地址。
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", url.host):
            try:
                addr = ip_address(url.host)
            except ValueError:
                raise ValueError("无效内网服务配置") from None
            if not addr.is_private or addr.is_unspecified or addr.is_link_local or addr.is_multicast:
                raise ValueError("仅允许内网服务")
        return str(url.copy_with(path="/")).rstrip("/")


def checked_vector(raw: object, dimension: int) -> Vector:
    if not isinstance(raw, (list, tuple)) or len(raw) != dimension or not raw:
        raise EmbeddingError()
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in raw) or not any(raw):
        raise EmbeddingError()
    return tuple(float(x) for x in raw)


@dataclass(frozen=True, slots=True)
class EmbeddingClient:
    config: EmbeddingConfig
    transport: httpx.BaseTransport | None = field(default=None, repr=False)

    def _ready(self, client: httpx.Client, allowed: Callable[[], set[str]] | None) -> bool:
        health = client.get("/health").raise_for_status().json()
        cfg = self.config
        if (health["status"] != "ok" or health["model"] != cfg.model
                or type(health["dim"]) is not int or health["dim"] != cfg.dimension):
            raise EmbeddingError()
        if allowed is not None and not allowed():
            return False
        models = client.get("/v1/models").raise_for_status().json()
        if (models["object"] != "list" or not isinstance(models["data"], list)
                or len(models["data"]) != 1 or models["data"][0]["object"] != "model"
                or models["data"][0]["id"] != cfg.model):
            raise EmbeddingError()
        return True

    def _batch(self, client: httpx.Client, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        cfg = self.config
        body = dict(input=texts, model=cfg.model, encoding_format="float", dimensions=cfg.dimension)
        result = client.post("/v1/embeddings", json=body).raise_for_status().json()
        rows = result["data"]
        if (result["model"] != cfg.model or result["object"] != "list"
                or not isinstance(rows, list) or len(rows) != len(texts)):
            raise EmbeddingError()
        ordered: dict[int, Vector] = {}
        for row in rows:
            i = row["index"]
            if type(i) is not int or i in ordered or not 0 <= i < len(texts) or row["object"] != "embedding":
                raise EmbeddingError()
            ordered[i] = checked_vector(row["embedding"], cfg.dimension)
        return tuple(ordered[i] for i in range(len(texts)))

    def encode(self, texts: tuple[str, ...]) -> tuple[Vector, ...]:
        return tuple(v for _, v in self.encode_allowed(texts))

    def encode_allowed(self, texts: tuple[str, ...], allowed: Callable[[], set[str]] | None = None
                       ) -> tuple[tuple[str, Vector], ...]:
        """按实际发送的子批次绑定文本和向量，授权决策由请求方提供。"""
        if not texts:
            return ()
        cfg = self.config
        try:
            if isinstance(texts, str) or not all(isinstance(t, str) and t.strip() for t in texts):
                raise EmbeddingError()
            with httpx.Client(base_url=cfg.base_url, transport=self.transport, timeout=cfg.timeout,
                              trust_env=False, follow_redirects=False) as client:
                if not self._ready(client, allowed):
                    return ()
                pairs: list[tuple[str, Vector]] = []
                for i in range(0, len(texts), cfg.batch_size):
                    batch = texts[i:i + cfg.batch_size]
                    current = allowed() if allowed is not None else set(batch)
                    if not current:
                        break
                    batch = tuple(t for t in batch if t in current)
                    if batch:
                        pairs.extend(zip(batch, self._batch(client, batch), strict=True))
                return tuple(pairs)
        except Exception:
            raise EmbeddingError() from None
