"""按 1.5.8 实验结构构造输入，不连接真实服务。"""

import pytest

from rag_service.candidates import Index, digest
from rag_service.lightrag_adapter import GraphError, parse_result

INDEX = Index(index_generation="v1", workspace="isolated")
CHUNK = dict(chunk_id="chunk-1", content="原文", reference_id="1", file_path="D:/private/source.csv")


def test_parse_only_chunk_hints() -> None:
    data = dict(entities=[{"entity_name": "node"}], relationships=[{"keywords": "SELECTS"}],
                chunks=[CHUNK, CHUNK], references=[{"file_path": "D:/private/source.csv"}])
    result = parse_result(dict(status="success", message="ok", data=data, metadata={}), INDEX)
    assert not result.damaged and len(result.chunks) == 1
    item = result.chunks[0]
    assert item.reference_id == "1" and item.key.engine_chunk_id == "chunk-1"
    assert item.text_hash == digest("原文") and "private" not in repr(result)


@pytest.mark.parametrize("payload", [
    dict(status="success", data={"chunks": []}, metadata={}),
    dict(status="failure", data={}, metadata={"failure_reason": "no_results"}),
])
def test_empty_not_failure(payload: dict[str, object]) -> None:
    result = parse_result(payload, INDEX)
    assert not result.chunks and not result.damaged


@pytest.mark.parametrize("payload", [
    None, [], {"status": "success"}, dict(status="success", data={}, metadata={}),
    dict(status="success", data={"chunks": "bad"}, metadata={}),
    dict(status="success", data={"chunks": [], "entities": [123]}, metadata={}),
    dict(status="success", data={"chunks": []}, metadata=2),
    dict(status="success", message=42, data={"chunks": []}, metadata={}),
])
def test_malformed(payload: object) -> None:
    with pytest.raises(GraphError) as exc:
        parse_result(payload, INDEX)
    assert exc.value.reason == "malformed"


def test_engine_failure() -> None:
    with pytest.raises(GraphError) as exc:
        parse_result(dict(status="failure", message="internal", data={}, metadata={}), INDEX)
    assert exc.value.reason == "unavailable" and "internal" not in str(exc.value)


@pytest.mark.parametrize("bad", [{"content": "原文"}, dict(CHUNK, content=42),
                                 dict(CHUNK, reference_id=3), dict(CHUNK, file_path=1)])
def test_invalid_item(bad: dict[str, object]) -> None:
    result = parse_result(dict(status="success", data={"chunks": [bad]}, metadata={}), INDEX)
    assert not result.chunks and result.damaged


def test_conflicting_ids_excluded_in_both_orders() -> None:
    items = [CHUNK, dict(CHUNK, content="篡改"), dict(CHUNK, chunk_id="safe")]
    for values in (items, items[::-1]):
        parsed = parse_result(dict(status="success", data={"chunks": values}, metadata={}), INDEX)
        assert parsed.damaged and [c.key.engine_chunk_id for c in parsed.chunks] == ["safe"]
