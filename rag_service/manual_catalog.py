"""手册图文只读端口。授权快照不含图片地址、文件内容或访问凭证。"""

from dataclasses import dataclass
from typing import Literal, Protocol

from .candidates import SourceKey
from .catalog import QueryContext, Record
from .contracts import Verification


@dataclass(frozen=True, slots=True, kw_only=True)
class ManualAsset(Record):
    asset_id: str
    revision: str
    kind: Literal["installation", "wiring", "manual", "optical", "other"]
    availability: Literal["ready", "missing", "unreadable", "remote_only"]
    quality: Literal["normal", "low", "unknown"]
    brand_ids: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()
    content_hash: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class FigureLink(Record):
    link_id: str
    source: SourceKey
    asset_id: str
    revision: str
    anchor: str
    evidence_id: str
    verification: Verification
    figure: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class FigureCorrection(Record):
    """上游独立复核记录。相邻图注为原始定位与原文，候选图片位置必须穷举。"""

    source: SourceKey
    original: str
    corrected: str
    chapter_anchor: str
    chapter: str
    neighbors: tuple[tuple[str, str], ...]
    caption_anchor: str
    image_anchors: tuple[str, ...]
    verification: Verification


@dataclass(frozen=True, slots=True, kw_only=True)
class FigureProof(Record):
    """独立回查的图片原始位置与图注，source 同时绑定正文位置与全文摘要。"""

    evidence_id: str
    source: SourceKey
    asset_id: str
    revision: str
    anchor: str
    caption: str
    page: int | None = None
    figure: str | None = None
    correction: FigureCorrection | None = None


@dataclass(frozen=True, slots=True)
class ManualSnapshot:
    assets: tuple[ManualAsset, ...] = ()
    links: tuple[FigureLink, ...] = ()
    proofs: tuple[FigureProof, ...] = ()


class ManualCatalog(Protocol):
    def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
        """上游按当前主体、批次和原始来源返回同一时点的授权记录。"""
        ...


@dataclass(frozen=True, slots=True)
class MemoryManualCatalog:
    snapshot: ManualSnapshot

    def read(self, ctx: QueryContext, sources: frozenset[SourceKey]) -> ManualSnapshot:
        links = tuple(l for l in self.snapshot.links if l.visible(ctx) and l.source in sources)
        targets = {(l.asset_id, l.revision) for l in links}
        ids = {l.evidence_id for l in links}
        return ManualSnapshot(
            tuple(a for a in self.snapshot.assets if a.visible(ctx) and (a.asset_id, a.revision) in targets),
            links,
            tuple(p for p in self.snapshot.proofs if p.visible(ctx) and p.source in sources and p.evidence_id in ids),
        )
