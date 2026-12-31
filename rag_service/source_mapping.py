"""可信服务端提供分区清单和只读来源映射，用户请求不参与分区选择。"""

from dataclasses import dataclass
from typing import Protocol

from .candidates import ChunkKey, Index, SourceKey
from .catalog import QueryContext, Record


@dataclass(frozen=True, slots=True, kw_only=True)
class Partition(Record):
    """上游确认物理或逻辑隔离的完整索引清单，不能从查询返回值推导。"""

    index: Index
    members: frozenset[SourceKey]

    def permits(self, ctx: QueryContext, allowed: frozenset[SourceKey]) -> bool:
        return (self.visible(ctx) and isinstance(self.index, Index) and isinstance(self.members, frozenset)
                and bool(self.members) and self.members <= allowed)


@dataclass(frozen=True, slots=True, kw_only=True)
class MappingRecord(Record):
    key: ChunkKey
    source: SourceKey
    child_hash: str | None = None


class SourceMapping(Protocol):
    def read(self, key: ChunkKey, ctx: QueryContext) -> tuple[MappingRecord, ...]: ...


@dataclass(frozen=True, slots=True)
class MemoryMapping:
    records: tuple[MappingRecord, ...]

    def read(self, key: ChunkKey, ctx: QueryContext) -> tuple[MappingRecord, ...]:
        return tuple(r for r in self.records if r.visible(ctx) and r.key == key)


def resolve(mapping: SourceMapping, ctx: QueryContext, partition: Partition,
            key: ChunkKey, content_hash: str) -> tuple[SourceKey, ...]:
    """分块映射由绑定时重算父文验证，普通映射仍要求全文一致，不按文件名或正文相似度反查。"""
    if key.index != partition.index or not partition.visible(ctx):
        return ()
    sources = {r.source for r in mapping.read(key, ctx)
               if r.visible(ctx) and r.key == key and r.source in partition.members
               and (r.child_hash or r.source.text_hash) == content_hash}
    return tuple(sorted(sources, key=lambda s: s.fragment_id))
