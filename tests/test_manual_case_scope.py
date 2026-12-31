"""正式发布适配的跨手册、用途和案例口语回归，仅用合成资料。"""
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from rag_service import manual_index as mi
from rag_service.contracts import RetrievalRequest
from rag_service.dispatcher import retrieve
from rag_service.manual_targets import manual_titles, versions
from rag_service.published import Published, PublishedRows
from test_manual_index import INDEX
from test_published import fixture
from test_published_knowledge import CTX, ask, row


def books(root: Path, second: str = "2", version: str = "2.0") -> Published:
    link = fixture(root).images[0]
    titles = {"book": "Alpha 相机手册", "algo": "Beta 镜头手册"}
    texts, pictures = [], []
    for doc, n in (("book", "1"), ("algo", second)):
        caption = f"图3-{n} 结构图"
        texts.append(row(doc, "manual", caption, title=titles[doc], version=version))
        pictures.append(dict(link, asset_id=doc, chunk_id=doc, caption=caption, locator=caption))
    return Published(lambda _: PublishedRows(tuple(texts), tuple(pictures)), root, "demo")


@pytest.mark.parametrize("question", ["Alpha 手册图3-2", "Beta 镜头手册图3-1", "Gamma 手册图3-1"])
def test_never_borrow_other_manual(tmp_path: Path, question: str) -> None:
    hit = ask(books(tmp_path), question)
    assert hit.status == "no_match"
    assert not (hit.images or hit.fragments or hit.evidence)


@pytest.mark.parametrize("pattern", [
    "{} 的手册图3-1", "{} 镜头的手册图3-1", "请查看 {} 的手册图3-1",
    "手册里的{}相机部件图", "{}相机的说明书图3-1", "说明书中的{}镜头图3-1",
])
def test_manual_series_connectors(tmp_path: Path, pattern: str) -> None:
    caption = "图3-1 相机部件图"
    texts = (row("book", "manual", caption, title="Alpha 系列硬件手册"),
             row("algo", "manual", "Gamma 镜头技术参数。", title="光学产品目录"))
    link = dict(fixture(tmp_path).images[0], chunk_id="book", caption=caption, locator=caption)
    source = Published(lambda _: PublishedRows(texts, (link,)), tmp_path, "demo")
    miss = ask(source, pattern.format("Gamma"))
    assert miss.status == "no_match" and not (miss.images or miss.fragments or miss.evidence)
    hit = ask(source, pattern.format("Alpha"))
    assert hit.status == "ok" and hit.images and [d.document_id for d in hit.documents] == ["book"]


@pytest.mark.parametrize("count", [0, 1, 2])
def test_same_number_across_partitions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    deps = books(tmp_path, "1").dependencies(CTX)
    channels = []
    readers = {}
    for doc in ("algo", "book")[:count]:
        entries = mi.originals(deps.knowledge, CTX, doc)
        body, = entries.values()
        meta = mi.Manifest(index=INDEX.model_copy(update={"workspace": "manual_" + doc}), document=doc,
                           batch=CTX.batch, engine="test", deployment="offline", files={},
                           chunks={"piece": list(entries)})
        monkeypatch.setattr(mi, "load", lambda path: meta)
        index = mi.ManualIndex(tmp_path)
        readers[doc] = Mock(return_value=dict(status="success", metadata={}, data={"chunks": [
            {"chunk_id": "piece", "content": body}]}))
        monkeypatch.setattr(index, "query", readers[doc])
        channels.append(index.bind(CTX, deps.knowledge))
        assert channels[-1]
    graph = channels[0] if count == 1 else tuple(channels) or None
    req = RetrievalRequest(question="Alpha 手册图3-1 结构图")
    hit = retrieve(req, CTX, replace(deps, graph=graph))
    assert hit.status == "ok"
    assert [d.document_id for d in hit.documents] == ["book"]
    assert [r.asset_id for i in hit.images for r in i.resources] == ["book"]
    if count:
        readers["algo"].assert_not_called()
    if count == 2:
        readers["book"].assert_called_once()


def test_unqualified_and_technical_terms(tmp_path: Path) -> None:
    titles = {"Alpha USB 相机手册", "Beta 镜头手册"}
    for term in ("GPIO", "TTL", "GigE", "USB", "3D", "USB3.0"):
        assert manual_titles(term + " 手册图3-1", titles) == titles
        assert manual_titles("手册里的" + term + "相机部件图", titles) == titles
    hit = ask(books(tmp_path, "1"), "手册图3-1 结构图")
    assert {d.document_id for d in hit.documents} == {"book", "algo"}


@pytest.mark.parametrize("revision", ["2.0", "V2.0", "v2.0"])
def test_original_revision(tmp_path: Path, revision: str) -> None:
    source = books(tmp_path, version=revision)
    hit = ask(source, "Alpha V2.0 手册图3-1")
    assert hit.status == "ok" and hit.documents[0].revision == revision
    assert ask(source, "Alpha V2.1 手册图3-1").status == "no_match"


def test_numeric_order(tmp_path: Path) -> None:
    from rag_service.candidates import SourceKey

    entries = {}
    for version in ("2.9", "v2.10"):
        for entry in books(tmp_path, version=version).dependencies(CTX).knowledge.read(CTX):
            entries[SourceKey.of(entry)] = entry
    selected = versions(entries, "手册中 2.9 mm 的尺寸")
    assert len(selected) == 2 and {e.document.revision for e in selected.values()} == {"v2.10"}


def test_wiring_figure_scope(tmp_path: Path) -> None:
    link = fixture(tmp_path).images[0]
    captions = ("图3-1 相机部件图", "图3-2 相机接线图")
    text = row("book", "manual", "。".join(captions), title="Alpha 相机手册")
    images = tuple(dict(link, chunk_id="book", asset_id=f"pic{i}", locator=cap, caption=cap)
                   for i, cap in enumerate(captions))
    source = Published(lambda _: PublishedRows((text,), images), tmp_path, "demo")
    for q, aid in (("手册接线图", "pic1"), ("手册接线示意图", "pic1"), ("图3-2 接线图", "pic1"),
                   ("手册部件图", "pic0")):
        hit = ask(source, "Alpha " + q)
        assert [r.asset_id for i in hit.images for r in i.resources] == [aid]
    assert ask(source, "Alpha 图3-1 接线图").status == "no_match"


@pytest.mark.parametrize("topic", ["装箱定位", "焊锡检测", "分切机毛刺检测"])
def test_case_prefix(tmp_path: Path, topic: str) -> None:
    title = topic + "方案"
    text = row("example", "industry_case", topic + "使用工业相机。", "one", case_title=title, section_path=title)
    link = dict(fixture(tmp_path).images[0], chunk_id="one", case_id="one", link_id="view", caption=topic + "配图")
    source = Published(lambda _: PublishedRows((text,), (link,)), tmp_path, "demo")
    base = ask(source, topic + "案例及配图")
    assert base.status == "ok" and base.images and base.cases
    for prefix in ("请帮我找一个", "帮我找一下", "我想看一下"):
        hit = ask(source, prefix + topic + "案例及配图")
        assert hit.model_copy(update={"question": base.question}) == base
    assert ask(source, "请帮我找一个玻璃裂纹检测案例").status == "no_match"
