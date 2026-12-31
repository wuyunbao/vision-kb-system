"""统一评分仅使用查询和已核验原文，不采纳通道自报的分数。"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .candidates import SourceKey
from .embedding_client import EmbeddingClient, EmbeddingError, Encoder, Vector, checked_vector
from .knowledge_catalog import Entry


def _parallel(a: Vector, b: Vector) -> bool:
    # 用输入浮点数的精确二进制比值交叉相乘，避免溢出或把近似平行判成严格平行。
    pivot = next(i for i, v in enumerate(a) if v)
    if not b[pivot]:
        return False
    p, q = a[pivot].as_integer_ratio()
    r, s = b[pivot].as_integer_ratio()
    for x, y in zip(a, b, strict=True):
        u, v = x.as_integer_ratio()
        w, z = y.as_integer_ratio()
        if u * r * z * q != w * p * v * s:
            return False
    return True


def normalized_cosine(left: Vector, right: Vector) -> float:
    a = checked_vector(left, len(left))
    b = checked_vector(right, len(left))
    # 二进制幂缩放保留有效位，避免独立除以最大分量破坏正交点积的抵消。
    sa = math.frexp(max(map(abs, a)))[1]
    sb = math.frexp(max(map(abs, b)))[1]
    x = tuple(math.ldexp(v, -sa) for v in a)
    y = tuple(math.ldexp(v, -sb) for v in b)
    cosine = math.fsum(i * j for i, j in zip(x, y, strict=True)) / (math.hypot(*x) * math.hypot(*y))
    if not math.isfinite(cosine) or abs(cosine) > 1 + 8 * math.ulp(1.0):
        raise EmbeddingError()
    if abs(cosine) >= 1 - 8 * math.ulp(1.0) and _parallel(a, b):
        return 1.0 if cosine > 0 else 0.0
    return (max(-1.0, min(1.0, cosine)) + 1) / 2


@dataclass(frozen=True, slots=True)
class Scored:
    source: SourceKey
    score: float


class Scorer(Protocol):
    def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]: ...


@dataclass(slots=True)
class _RequestVectors:
    encoder: Encoder
    refresh: Callable[[], set[SourceKey]] | None = None
    cache: dict[str, Vector] = field(default_factory=dict, repr=False)

    def scores(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
        active = {SourceKey.of(e): e.fragment.text for e in entries}

        def allowed() -> set[str]:
            if self.refresh is not None:
                current = self.refresh()
                for key in tuple(active):
                    if key not in current:
                        del active[key]
            return {question, *active.values()} if active else set()

        missing = tuple(dict.fromkeys(t for t in (question, *active.values()) if t not in self.cache))
        if missing and isinstance(self.encoder, EmbeddingClient) and self.refresh is not None:
            self.cache.update(self.encoder.encode_allowed(missing, allowed))
            allowed()
        elif missing:
            rows = self.encoder.encode(missing)
            if len(rows) != len(missing):
                raise EmbeddingError()
            dimension = len(next(iter(self.cache.values()))) if self.cache else len(rows[0])
            validated = tuple(checked_vector(row, dimension) for row in rows)
            self.cache.update(zip(missing, validated, strict=True))
        scores = {t: normalized_cosine(self.cache[question], self.cache[t]) for t in set(active.values())}
        return tuple(Scored(key, scores[t]) for key, t in active.items())


@dataclass(frozen=True, slots=True)
class CosineReranker:
    encoder: Encoder
    _session: _RequestVectors | None = field(default=None, repr=False, compare=False)

    def score(self, question: str, entries: tuple[Entry, ...]) -> tuple[Scored, ...]:
        if not entries:
            return ()
        return (self._session or _RequestVectors(self.encoder)).scores(question, entries)
