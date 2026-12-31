"""人工索引和多来源样本。"""

from dataclasses import replace
from hashlib import sha256

import pytest

from knowledge_samples import CTX, FAQ, fragment, memory
from rag_service.candidates import ChunkKey, Index, SourceKey, digest
from rag_service.catalog import QueryContext
from rag_service.knowledge_catalog import MemoryKnowledgeCatalog
from rag_service.source_mapping import MappingRecord, MemoryMapping, Partition, resolve

INDEX = Index(index_generation="g1", workspace="east")
KEY = ChunkKey(index=INDEX, engine_chunk_id="engine_1")
TEXT = "人工接口维护说明"


def corpus() -> MemoryKnowledgeCatalog:
    docs = (FAQ, replace(FAQ, revision="next"), replace(FAQ, document_id="other"))
    rows = tuple(replace(fragment(d, k, k, "接口维护", TEXT), evidence_id="ev_" + k, page=1)
                 for d, k in zip(docs, "abc", strict=True))
    return memory(docs, (*rows, replace(rows[0], anchor="附录", fragment_id="d", evidence_id="ev_d")))


def partition(data: MemoryKnowledgeCatalog) -> Partition:
    return Partition(scope="demo", batch="batch", index=INDEX,
                     members=frozenset(SourceKey.of(e) for e in data.read(CTX)))


def records(part: Partition) -> tuple[MappingRecord, ...]:
    return tuple(MappingRecord(scope="demo", batch="batch", key=KEY, source=s)
                 for s in sorted(part.members, key=lambda s: s.fragment_id))


def test_digest_raw_utf8() -> None:
    text = " Ａ\r\n原文 "
    assert digest(text) == sha256(text.encode("utf-8")).hexdigest()
    assert len({digest(x) for x in (text, text.strip(), text.replace("Ａ", "A"), text.replace("\r", ""))}) == 4


def test_one_to_many() -> None:
    part = partition(corpus())
    rows = records(part)
    sources = resolve(MemoryMapping(rows[::-1] + rows), CTX, part, KEY, digest(TEXT))
    assert [s.evidence_id for s in sources] == ["ev_a", "ev_b", "ev_c", "ev_d"]
    assert not resolve(MemoryMapping(rows), CTX, part, KEY, digest(TEXT + "合并了下一页"))


@pytest.mark.parametrize("change", [dict(workspace="west"), dict(index_generation="g2")])
def test_no_cross_index(change: dict[str, str]) -> None:
    part = partition(corpus())
    other = ChunkKey(index=INDEX.model_copy(update=change), engine_chunk_id=KEY.engine_chunk_id)
    mapping = MemoryMapping((replace(records(part)[0], key=other),))
    assert not resolve(mapping, CTX, part, KEY, digest(TEXT))
    assert not resolve(mapping, CTX, part, other, digest(TEXT))


@pytest.mark.parametrize("change", [dict(text_hash="0" * 64), dict(document_id="bad"), dict(revision="old"),
                                    dict(anchor="错误"), dict(section="错误"), dict(page=2),
                                    dict(fragment_id="bad"), dict(evidence_id="ev_c")])
def test_bad_source_cannot_substitute(change: dict[str, object]) -> None:
    part = partition(corpus())
    first, second = records(part)[:2]
    bad = replace(first, source=first.source.model_copy(update=change))
    assert resolve(MemoryMapping((bad, second)), CTX, part, KEY, digest(TEXT)) == (second.source,)


@pytest.mark.parametrize("change", [dict(scope="private"), dict(batch="previous"), dict(active=False)])
def test_check_access_even_if_provider_returns_extra(change: dict[str, object]) -> None:
    part = partition(corpus())
    first, second = records(part)[:2]

    class Unfiltered:
        def read(self, key: ChunkKey, ctx: QueryContext) -> tuple[MappingRecord, ...]:
            return replace(first, **change), second

    assert resolve(Unfiltered(), CTX, part, KEY, digest(TEXT)) == (second.source,)
