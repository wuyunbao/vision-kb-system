"""只扫描已授权的小集合。保留全部身份，最终名额由业务核验和统一评分决定。"""

from collections.abc import Callable
from dataclasses import dataclass, field

from .candidates import Candidate, SourceKey, VectorRecall
from .embedding_client import Encoder
from .knowledge_catalog import Entry
from .reranking import CosineReranker, Scorer, _RequestVectors


@dataclass(frozen=True, slots=True)
class DenseRecall:
    encoder: Encoder
    _session: _RequestVectors | None = field(default=None, repr=False, compare=False)

    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Candidate, ...]:
        rows = CosineReranker(self.encoder, self._session).score(question, allowed)
        ordered = sorted(rows, key=lambda r: (-r.score, r.source.fragment_id))
        return tuple(Candidate(channel="vector", source=r.source, rank=i,
                               score=r.score, metric="normalized_cosine")
                     for i, r in enumerate(ordered, 1))


def request_channels(vector: VectorRecall | None, scorer: Scorer | None,
                     refresh: Callable[[], set[SourceKey]] | None = None
                     ) -> tuple[VectorRecall | None, Scorer | None]:
    # 只从原始编码器创建会话，不继承调用方预包装的缓存或授权回调。
    local = None
    if type(vector) is DenseRecall:
        local = _RequestVectors(vector.encoder, refresh)
        vector = DenseRecall(vector.encoder, local)
    if type(scorer) is CosineReranker:
        if local is None or local.encoder is not scorer.encoder:
            local = _RequestVectors(scorer.encoder, refresh)
        scorer = CosineReranker(scorer.encoder, local)
    return vector, scorer
