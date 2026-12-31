"""引用预算和提示归属。沿用受控业务目录，仅给图片关联追加人工出处。"""
import asyncio
import os
import re
import subprocess
import sys
from dataclasses import replace
from itertools import permutations
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import knowledge_samples as k
from rag_service import retrieval_api as api
from rag_service.catalog import MemoryCatalog
from rag_service.dispatcher import RetrievalDependencies
from rag_service.query_adapter import QueryResponse
from test_query_adapter import checked
from test_query_service import ACCESS, EVENTS, HEAD, _client, _engine
from test_retrieval_composite import DEPS, FAQ, LAMP, RIG, UNKNOWN, run

TARGETS = (RIG, "MV-ID3050PM尺寸图", "MV-ID3013PM尺寸图", "R5016MG-12M-WGG01尺寸图")
ORDERS = tuple("；".join(order) for order in permutations(TARGETS))
BOTH = (RIG+"；"+LAMP, LAMP+"；"+RIG)
MISSING = "JL-COX2-150X120尺寸图"
CATEGORY = "MC2501A尺寸图"
SPEC = "MV-CH250-90YM尺寸图"


def pictures(count: int) -> RetrievalDependencies:
    data = DEPS.products.data
    links = []
    for link in data.links:
        if link.product_id == "mal":
            sources = tuple(replace(link.sources[0], evidence_id=f"pic{i}", anchor=f"图纸依据{i}")
                            for i in range(count))
            link = replace(link, sources=sources)
        links.append(link)
    return replace(DEPS, products=MemoryCatalog(replace(data, links=tuple(links))))


def verify(text: str, deps: RetrievalDependencies) -> QueryResponse:
    hit = run(text, deps=deps)
    out = checked(hit)
    assert hit.status == out.status == "ok"
    numbers = {e.evidence_id: e.number for e in out.references}
    assert {"a1", "a2"} <= numbers.keys() and len(numbers) == len(out.references) <= 10
    assert set(map(int, re.findall(r"\[(\d+)\]", out.response))) == set(numbers.values())
    blocks = out.response.split("\n提示：")[0].split("第1项（ok）")[-1]
    for n, part in enumerate(hit.parts, 1):
        r = part.result
        block, _, blocks = blocks.partition(f"第{n+1}项（ok）")
        for f in r.fragments:
            assert f"{f.excerpt} [{numbers[f.evidence_ids[0]]}]" in block
        for product in r.products:
            assert product.model in block
            ids = set(product.evidence_ids).union(*(image.evidence_ids for image in r.images))
            assert (r.answer in block) == (ids <= numbers.keys())
            if not ids <= numbers.keys():
                assert "未展开尺寸图结论" in block and "十条" in out.message
                assert f"[{numbers[product.evidence_ids[0]]}]" in block
    return out


@pytest.mark.parametrize("text", ORDERS)
def test_permutations(text: str) -> None:
    out = verify(text, DEPS)
    assert {ref.evidence_id for ref in out.references} == {
        "a1", "a2", *(f"codereader_{i}" for i in (2, 39, 66, 129, 130, 131, 173, 174))}
    assert out.response.count("未展开尺寸图结论") == 1
    assert out.response.count("所列规格共用尺寸图") == 2
    assert out.response.count("系列通用示意") == 2


@pytest.mark.parametrize("text", BOTH)
@pytest.mark.parametrize("count", range(7, 11))
def test_picture_budget(count: int, text: str) -> None:
    out = verify(text, pictures(count))
    assert len(out.references) == (10 if count == 7 else 3)
    assert ("十条" in out.response) == (count > 7)
    assert out.response.count("未展开尺寸图结论") == int(count > 7)


def test_same_variant_distinct_sources() -> None:
    hit = run(TARGETS[-1])
    assert len(hit.parts[0].result.products[0].variant_ids) == 1
    assert [e.evidence_id for e in checked(hit).references] == ["codereader_2", "codereader_97"]


def test_shared_evidence() -> None:
    out = checked(run(RIG, "如何检测倾倒"))
    assert out.response.count("[1]") == 2
    assert [e.evidence_id for e in out.references] == ["a2", "a1"]


def test_repeated_excerpt() -> None:
    docs = (k.FAQ, replace(k.FAQ, document_id="other"))
    rows = tuple(k.fragment(d, f"doc{i}", "段1", "接口维护", "接口维护 A[1]、B[10]。")
                 for i, d in enumerate(docs))
    hit = run("接口维护", deps=replace(DEPS, knowledge=k.memory(docs, rows)))
    out = checked(hit)
    assert {e.document_id for e in out.references} == {"faq", "other"}
    assert out.response.count(rows[0].text) == 1 and "[1][2]" in out.response


@pytest.mark.parametrize("text,phrase,state", [
    (UNKNOWN, "参数库未收录", "no_match"), ("相机如何做饭", "知识库未收录", "no_match"),
    (MISSING, "尺寸图缺失", "partial"), (CATEGORY, "请确认是线扫镜头", "clarify"),
    (SPEC, "各规格可用的尺寸图不同", "clarify"), (LAMP+"；"+UNKNOWN, "参数库未收录", "partial"),
    (LAMP+"；"+CATEGORY, "请确认是线扫镜头", "partial"), (FAQ+"；"+UNKNOWN, "参数库未收录", "partial"),
])
def test_notice(text: str, phrase: str, state: str) -> None:
    hit = run(text)
    out = checked(hit)
    assert out.retrieval_status == state and out.response.count(phrase) == 1
    if state == "partial":
        assert out.message and out.message in out.response and out.status == "ok"
    for part in hit.parts:
        for warning in part.result.warnings:
            assert warning in out.response


def test_warning_owners() -> None:
    out = checked(run(TARGETS[1], TARGETS[2], MISSING, FAQ))
    assert len(out.warnings) == len(set(out.warnings))
    for n in (1, 2):
        assert out.response.count(f"第{n}项（ok）系列通用示意") == 1
    assert out.response.count("尺寸图缺失") == 1 and "当前使用本地词项匹配" in out.message


async def _http() -> None:
    engine = _engine().return_value
    from rag_service import server
    for count in (0, 7, 8, 9, 10):
        deps = pictures(count) if count else DEPS
        app = server.create_app(replace(ACCESS, dependencies=lambda ctx: deps), unified_query=True)
        texts = BOTH if count else (*ORDERS, UNKNOWN, MISSING, LAMP+"；"+CATEGORY)
        async with app.router.lifespan_context(app), _client(app) as client:
            for text in texts:
                expected = checked(run(text, deps=deps))
                before = len(EVENTS)
                with patch.object(api, "retrieve_composite", wraps=api.retrieve_composite) as spy:
                    res = await client.post("/query", headers=HEAD, json={"query": text})
                    spy.assert_called_once()
                assert res.status_code == 200 and QueryResponse.model_validate_json(res.content) == expected
                assert len(EVENTS) == before + 1 and EVENTS[-1].endpoint == "/query"
                assert EVENTS[-1].correlation_id == res.headers["X-Retrieval-Trace"]
    engine.aquery.assert_not_awaited()


def test_http(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "HOME"}}
    env.update(WORKING_DIR=str(tmp_path), EMBEDDING_MODEL="test-embedding", LLM_MODEL="test-model")
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                   cwd=ROOT, env=env, check=True, timeout=90)


if __name__ == "__main__":
    asyncio.run(_http())
