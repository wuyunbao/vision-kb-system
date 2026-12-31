"""C1 服务端只读端口。会话与授权目录均由受信调用方注入，不接收客户端路径或摘要。"""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from .case_catalog import Case, CaseAsset, CaseLink, CaseProof
from .catalog import Asset, Product, ProductImage, QueryContext, Source, Variant
from .knowledge_catalog import MemoryKnowledgeCatalog
from .manual_catalog import FigureLink, FigureProof, ManualAsset

PURPOSE = "original_image_lookup"


@dataclass(frozen=True, slots=True, repr=False)
class Session:
    context: QueryContext
    subject: str
    conversation: str
    purpose: str = PURPOSE


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Attachment:
    attachment_id: str
    subject: str
    conversation: str
    expires_at: float
    data: bytes
    purpose: str = PURPOSE
    active: bool = True


class AttachmentReader(Protocol):
    def read(self, context: QueryContext, attachment_id: str) -> bytes | None:
        """适配器持有独立的已认证会话。每次读取都重新鉴权。"""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class MemoryAttachments:
    session: Session
    records: tuple[Attachment, ...]
    clock: Callable[[], float] = time.time

    def read(self, context: QueryContext, attachment_id: str) -> bytes | None:
        s = self.session
        if (s.context != context or s.purpose != PURPOSE
                or not s.subject.strip() or not s.conversation.strip()):
            return None
        matches = [r for r in self.records if r.attachment_id == attachment_id]
        if len(matches) != 1:
            return None
        record = matches[0]
        now = self.clock()
        if (record.active is not True or record.purpose != PURPOSE or record.subject != s.subject
                or record.conversation != s.conversation or not math.isfinite(record.expires_at)
                or not math.isfinite(now) or now >= record.expires_at):
            return None
        return record.data if type(record.data) is bytes else None


@dataclass(frozen=True, slots=True, repr=False)
class OriginalFile:
    """原件与已授权资源版本原子绑定。origins 仅用于独立文件出处，不代替业务映射。"""
    asset: Asset | ManualAsset | CaseAsset
    data: bytes | None
    origins: tuple[Source, ...] = ()
    generation: int | None = None


@dataclass(frozen=True, slots=True, repr=False)
class OriginalSnapshot:
    """同一批次原子快照。不同来源资源使用全局唯一的 asset_id。"""
    files: tuple[OriginalFile, ...]
    products: tuple[Product, ...] = ()
    variants: tuple[Variant, ...] = ()
    product_links: tuple[ProductImage, ...] = ()
    knowledge: MemoryKnowledgeCatalog = MemoryKnowledgeCatalog((), (), ())
    manual_links: tuple[FigureLink, ...] = ()
    manual_proofs: tuple[FigureProof, ...] = ()
    cases: tuple[Case, ...] = ()
    case_links: tuple[CaseLink, ...] = ()
    case_proofs: tuple[CaseProof, ...] = ()
    case_chunks: tuple[tuple[str, str], ...] = ()


class OriginalCatalog(Protocol):
    def read(self, context: QueryContext) -> OriginalSnapshot:
        """每次读取当前快照，原件字节只在授权域内可见。"""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class MemoryOriginals:
    snapshot: OriginalSnapshot

    def read(self, context: QueryContext) -> OriginalSnapshot:
        files = tuple(f for f in self.snapshot.files if f.asset.visible(context))
        return replace(self.snapshot, files=files)
