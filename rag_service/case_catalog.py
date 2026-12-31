"""B2 只读消费端口。案例版本与原文版本绑定，图片版本独立。"""

import re
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import unquote

from .candidates import SourceKey
from .catalog import QueryContext, Record, safe_label
from .contracts import Verification


def public(value: str) -> bool:
    return bool(value.strip() and safe_label(value) and not re.search(
        r"[\x00-\x08\x0b-\x1f]|(?:^|\s)(?:sk-|bearer_|token_|api_key_)|(?:sig|secret|auth|key)\s*=",
        unquote(value), re.I))


@dataclass(frozen=True, slots=True, kw_only=True)
class Case(Record):
    """可信上游元数据。一个文档版本只绑定一个案例。"""
    case_id: str
    document_id: str
    revision: str
    title: str
    industry: str = ""
    scenarios: tuple[str, ...] = ()
    task_tags: tuple[str, ...] = ()


class CaseCatalog(Protocol):
    def read(self, context: QueryContext) -> tuple[Case, ...]: ...


@dataclass(frozen=True, slots=True)
class MemoryCases:
    cases: tuple[Case, ...]
    chunks: tuple[tuple[str, str], ...] = ()

    def read(self, context: QueryContext) -> tuple[Case, ...]:
        return tuple(c for c in self.cases if c.visible(context))


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseAsset(Record):
    asset_id: str
    revision: str
    availability: Literal["ready", "remote_only", "missing", "unreadable"]
    quality: Literal["normal", "low", "unknown"] = "unknown"
    content_hash: str | None = None
    brand_ids: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseProof(Record):
    """独立图片位置证据。章节取自完整 source，anchor 为章节内图片位置。"""
    case_id: str
    source: SourceKey
    asset_id: str
    revision: str
    evidence_id: str
    anchor: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseLink(Record):
    case_id: str
    source: SourceKey
    asset_id: str
    revision: str
    evidence_id: str
    anchor: str
    link_id: str
    verification: Verification


@dataclass(frozen=True, slots=True)
class CaseSnapshot:
    assets: tuple[CaseAsset, ...] = ()
    links: tuple[CaseLink, ...] = ()
    proofs: tuple[CaseProof, ...] = ()


@dataclass(frozen=True, slots=True)
class Owner:
    case_id: str
    source: SourceKey


class CasePictures(Protocol):
    def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot: ...


@dataclass(frozen=True, slots=True)
class MemoryPictures:
    snapshot: CaseSnapshot

    def read(self, context: QueryContext, owners: frozenset[Owner]) -> CaseSnapshot:
        links = tuple(l for l in self.snapshot.links
                      if l.visible(context) and Owner(l.case_id, l.source) in owners)
        keys = {(l.asset_id, l.revision) for l in links}
        ids = {l.evidence_id for l in links}
        return CaseSnapshot(
            tuple(a for a in self.snapshot.assets if a.visible(context) and (a.asset_id, a.revision) in keys),
            links,
            tuple(p for p in self.snapshot.proofs if p.visible(context) and p.evidence_id in ids
                  and Owner(p.case_id, p.source) in owners),
        )
