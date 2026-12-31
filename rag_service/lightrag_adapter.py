"""解析 1.5.8 的 aquery_data 结构。无 LightRAG 导入或网络实现。"""

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .candidates import Candidate, ChunkKey, Index, SourceKey, digest
from .catalog import QueryContext
from .contracts import ResourceId
from .source_mapping import Partition, SourceMapping, resolve


class GraphError(Exception):
    def __init__(self, reason: Literal["partition", "unavailable", "malformed"]) -> None:
        self.reason = reason
        super().__init__(reason)


class Wire(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)


class Envelope(Wire):
    status: Literal["success", "failure"]
    message: str = ""
    data: dict[str, object]
    metadata: dict[str, object]


class Chunk(Wire):
    chunk_id: ResourceId
    content: str = Field(min_length=1)
    reference_id: str | None = None
    file_path: str | None = None


class Data(Wire):
    chunks: list[object]
    entities: list[dict[str, object]] = Field(default_factory=list)
    relationships: list[dict[str, object]] = Field(default_factory=list)
    references: list[dict[str, object]] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ParsedChunk:
    key: ChunkKey
    text_hash: str
    reference_id: str | None


@dataclass(frozen=True, slots=True)
class Parsed:
    chunks: tuple[ParsedChunk, ...]
    damaged: bool = False


def parse_result(payload: object, index: Index) -> Parsed:
    try:
        envelope = Envelope.model_validate(payload)
        if envelope.status == "failure":
            if envelope.metadata.get("failure_reason") == "no_results" and not envelope.data:
                return Parsed(())
            raise GraphError("unavailable")
        data = Data.model_validate(envelope.data)
    except ValidationError:
        raise GraphError("malformed") from None
    # 先遍历完整响应，不能让先到的同 ID 数据绕过后续冲突。
    unique: dict[ChunkKey, ParsedChunk] = {}
    conflicts: set[str] = set()
    damaged = False
    for raw in data.chunks:
        try:
            item = Chunk.model_validate(raw)
        except ValidationError:
            damaged = True
            if isinstance(raw, dict) and isinstance(raw.get("chunk_id"), str):
                conflicts.add(raw["chunk_id"])
            continue
        key = ChunkKey(index=index, engine_chunk_id=item.chunk_id)
        current = ParsedChunk(key, digest(item.content), item.reference_id)
        previous = unique.setdefault(key, current)
        if previous.text_hash != current.text_hash:
            conflicts.add(item.chunk_id)
    valid = tuple(c for key, c in unique.items() if key.engine_chunk_id not in conflicts)
    return Parsed(valid, damaged or bool(conflicts))


class GraphReader(Protocol):
    def query(self, question: str, index: Index) -> object: ...


@dataclass(frozen=True, slots=True)
class GraphChannel:
    reader: GraphReader
    mapping: SourceMapping
    partition: Partition | None

    def candidates(self, question: str, ctx: QueryContext,
                   allowed: frozenset[SourceKey]) -> tuple[tuple[Candidate, ...], bool]:
        partition = self.partition
        if partition is None or not partition.permits(ctx, allowed):
            raise GraphError("partition")
        parsed = parse_result(self.reader.query(question, partition.index), partition.index)
        items = []
        damaged = parsed.damaged
        # 公开块无可比较分数，按稳定 ID 排序，避免依赖同分结果的输入顺序。
        for rank, c in enumerate(sorted(parsed.chunks, key=lambda c: c.key.engine_chunk_id), 1):
            sources = resolve(self.mapping, ctx, partition, c.key, c.text_hash)
            if not sources:
                damaged = True
            items.extend(Candidate(channel="graph", source=s, chunk=c.key, rank=rank) for s in sources)
        return tuple(items), damaged
