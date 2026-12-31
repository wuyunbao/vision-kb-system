"""内部取图端口。提供器负责联查当前有效的资源、映射、来源和主体授权。"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal, Protocol, runtime_checkable

from pydantic import ConfigDict, Field

from .contracts import Contract, ImageResource, ResourceId, Revision, Verification
from .original_image import ImageLimits, valid_image
from .request_context import Authorized


class ImageKey(Contract):
    model_config = ConfigDict(frozen=True)
    asset_id: ResourceId
    revision: Revision


class Version(ImageResource):
    """摘要由可信资源登记端产生，不能用检索共图标记代替。"""
    model_config = ConfigDict(frozen=True)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    media_type: Literal["image/png", "image/jpeg"]


class Permission(Contract):
    """一条独立的读取依据，必须由上游同时核验资源、映射、来源及原图读取权限。"""
    model_config = ConfigDict(frozen=True)
    resource: Version
    scope: ResourceId
    batch: Revision
    user: str = Field(min_length=1, repr=False)
    conversation: str = Field(min_length=1, repr=False)
    active: bool
    link_id: ResourceId
    evidence_id: ResourceId | None
    verification: Verification
    displayable: bool

    def visible(self, auth: Authorized, key: ImageKey) -> bool:
        return (self.active and self.user == auth.actor.user and self.conversation == auth.actor.conversation
                and self.scope in auth.context.scopes and self.batch == auth.context.batch
                and (self.resource.asset_id, self.resource.revision) == (key.asset_id, key.revision))


@dataclass(frozen=True, slots=True)
class ImageBytes:
    key: ImageKey
    batch: str
    data: bytes = field(repr=False)


@runtime_checkable
class ImageProvider(Protocol):
    def permissions(self, auth: Authorized, key: ImageKey) -> tuple[Permission, ...]:
        """仅查当前授权域、批次、用户、会话、精确资源版本的元数据，不读取内容。"""
        ...

    def read(self, auth: Authorized, key: ImageKey, limit: int) -> ImageBytes | None:
        """只读指定版本，存储端必须限制读取字节量，不自动回退其他版本。"""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class MemoryImages:
    permissions_by_key: Mapping[ImageKey, tuple[Permission, ...]]
    contents: Mapping[tuple[str, ImageKey], bytes]

    def permissions(self, auth: Authorized, key: ImageKey) -> tuple[Permission, ...]:
        return tuple(p for p in self.permissions_by_key.get(key, ()) if p.visible(auth, key))

    def read(self, auth: Authorized, key: ImageKey, limit: int) -> ImageBytes | None:
        data = self.contents.get((auth.context.batch, key))
        if data is None or len(data) > limit:
            return None
        return ImageBytes(key, auth.context.batch, data)


@dataclass(frozen=True, slots=True)
class ImageAccess:
    provider: ImageProvider
    limits: ImageLimits = ImageLimits()

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ImageProvider) or not isinstance(self.limits, ImageLimits):
            raise ValueError("图片读取装配不完整")


def _eligible(access: ImageAccess, auth: Authorized, key: ImageKey) -> frozenset[Permission]:
    rows = [p for p in access.provider.permissions(auth, key) if p.visible(auth, key)]
    if not rows or any(p.verification == "conflict" for p in rows):
        raise PermissionError
    version = rows[0].resource
    if version.availability != "ready" or any(p.resource != version for p in rows):
        raise PermissionError
    if version.kind == "dimension" and version.quality != "normal":
        raise PermissionError
    usable = frozenset(p for p in rows if p.verification == "verified" and p.displayable and p.evidence_id)
    if not usable:
        raise PermissionError
    return usable


class ImageUnavailable(Exception):
    """可信存储返回的内容未通过完整性检查，或解码器不可用。"""


def read_image(access: ImageAccess, auth: Authorized, key: ImageKey) -> tuple[Version, bytes]:
    if not auth.actor.conversation:
        raise PermissionError
    initial = _eligible(access, auth, key)
    version = next(iter(initial)).resource
    blob = access.provider.read(auth, key, access.limits.max_bytes)
    if blob is None:
        raise PermissionError
    if blob.key != key or blob.batch != auth.context.batch:
        raise ImageUnavailable
    data = blob.data
    if type(data) is not bytes or not 0 < len(data) <= access.limits.max_bytes:
        raise ImageUnavailable
    if sha256(data).hexdigest() != version.digest:
        raise ImageUnavailable
    try:
        if not valid_image(data, access.limits):
            raise ImageUnavailable
    except ImportError:
        raise ImageUnavailable from None
    actual = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    if actual != version.media_type:
        raise ImageUnavailable
    # 读取期间发生撤权或来源替换时，必须仍有同一条有效依据。
    if initial.isdisjoint(_eligible(access, auth, key)):
        raise PermissionError
    return version, data
