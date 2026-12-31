"""通道候选只携带身份和内部排序信息，不携带可直接发布的答案。"""

from hashlib import sha256
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import ResourceId, Revision
from .knowledge_catalog import Entry


def digest(text: str) -> str:
    """对完整原文的 UTF-8 字节计算 SHA-256，不裁空白、不转换换行或 Unicode。"""
    return sha256(text.encode("utf-8")).hexdigest()


class Internal(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


class SourceKey(Internal):
    document_id: ResourceId
    revision: Revision
    fragment_id: ResourceId
    evidence_id: ResourceId
    anchor: str = Field(min_length=1)
    section: str
    page: int | None = Field(default=None, ge=1)
    text_hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @classmethod
    def of(cls, entry: Entry) -> Self:
        f = entry.fragment
        return cls(document_id=f.document_id, revision=f.revision, fragment_id=f.fragment_id,
                   evidence_id=f.evidence_id or f.fragment_id, anchor=f.anchor, section=f.section,
                   page=f.page, text_hash=digest(f.text))


class Index(Internal):
    index_generation: Revision
    workspace: ResourceId


class ChunkKey(Internal):
    index: Index
    engine_chunk_id: ResourceId


class Candidate(Internal):
    channel: Literal["text", "vector", "graph"]
    source: SourceKey
    rank: int = Field(ge=1)
    chunk: ChunkKey | None = None
    score: float | None = Field(default=None, allow_inf_nan=False)
    metric: Literal["cosine", "normalized_cosine"] | None = None

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        if (self.channel == "graph") != (self.chunk is not None):
            raise ValueError("图谱候选须关联引擎片段")
        if (self.metric is None) != (self.score is None):
            raise ValueError("评分与度量必须成对提供")
        if self.score is not None:
            lower = -1 if self.metric == "cosine" else 0
            if self.channel == "text" or not lower <= self.score <= 1:
                raise ValueError("无效的通道评分")
        return self


class VectorRecall(Protocol):
    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]: ...
