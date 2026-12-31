"""仅合成片段和内存生成的图片。模拟受信发布视图，禁止从客户目录加载测试。"""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

from PIL import Image
import pytest

from rag_service.candidates import digest
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.dispatcher import retrieve
from rag_service.image_access import ImageAccess, ImageKey, read_image
from rag_service.manual_index import Manifest, agrees, grouped, originals, pieces
from rag_service.original_catalog import Attachment, MemoryAttachments, Session
from rag_service.published import Published, PublishedRows
from rag_service.published_originals import reverse
from rag_service.request_context import Authorized, Identity
from test_manual_index import INDEX

CTX = QueryContext("req", frozenset({"book", "faq", "algo", "one", "two", "hidden"}), "demo")
AUTH = Authorized(Identity("tools", "alice", "chat"), CTX)


def row(doc: str, kind: str, text: str, owner: str | None = None, **fields: Any) -> dict[str, Any]:
    return dict(document_id=doc, chunk_id=owner or doc, version="V2.9", title="实验手册", doc_type=kind,
                case_id=owner, case_title=text.split("。")[0], section_path="方案描述", page_from=None,
                anchor="正文第3段", body=text, brand_id=None, category_id=None) | fields


def ask(source: Published, question: str) -> RetrievalResult:
    result = retrieve(RetrievalRequest(question=question), CTX, source.dependencies(CTX))
    return RetrievalResult.model_validate_json(result.model_dump_json())


def test_split_and_bind(tmp_path: Path) -> None:
    body = "安装注意事项。\n" + "左侧卡扣" * 300 + "。\n图3-1 结构图\n" + "|速度 300 mm/s " * 80
    source = Published(lambda _: PublishedRows((row("book", "manual", body),), ()), tmp_path, "demo")
    parents = originals(source.dependencies(CTX).knowledge, CTX, "book")
    chunks = grouped(parents)
    assert len(chunks) > 2 and all(len(t.encode()) <= 500 for t in chunks)
    assert "".join("".join(pieces(body)).split()) == "".join(body.split())
    assert pieces("短句。") == ("短句。",)
    child = {str(i): digest(k) for i, k in enumerate(chunks)}
    meta = Manifest(index=INDEX, document="book", batch="demo", engine="test", deployment="offline",
                    files={}, children=child, chunks={str(i): v for i, v in enumerate(chunks.values())})
    assert agrees(meta, parents)
    assert not agrees(meta, {})
    assert not agrees(meta, {k.model_copy(update={"revision": "V3"}): t for k, t in parents.items()})
    meta.children["0"] = digest("替换")
    assert not agrees(meta, parents)
    with pytest.raises(ValueError):
        grouped({next(iter(parents)): body + "篡改"})


@pytest.mark.parametrize("kind", ["internal_backlog", "evaluation", "unclassified"])
def test_public_docs(tmp_path: Path, kind: str) -> None:
    rows = (row("faq", "faq", "相机掉线如何排查？检查供电及接头。"),
            row("algo", "knowledge", "边缘提取算法根据梯度识别边界。"),
            row("hidden", kind, "边缘提取算法错误引用。"))
    source = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    assert {f.fragment_id for f in ask(source, "边缘提取算法").fragments} == {"algo"}
    ref = ask(source, "相机掉线如何排查").evidence[0]
    assert ref.document_id == "faq" and ref.page is None and ref.anchor == "正文第3段"


def test_case_isolation(tmp_path: Path) -> None:
    rows = (row("all", "implemented_cases", "案例 1：分切机毛刺检测。检测分切机毛刺。", "one"),
            row("all", "implemented_cases", "案例 10：电芯上料定位。电芯上料定位输出抓取坐标。", "two"))
    source = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    for question, expected in [("分切机毛刺检测案例", "one"), ("电芯上料定位案例", "two"),
                               ("案例 10 的电芯上料定位", "two")]:
        hit = ask(source, question)
        assert [c.case_id for c in hit.cases] == [expected]
        assert {f.fragment_id for f in hit.fragments} == {expected}
    assert ask(source, "玻璃划伤检测案例").status == "no_match"


@pytest.mark.parametrize("case", [True, False])
def test_view_to_bytes_and_reverse(tmp_path: Path, case: bool) -> None:
    fmt = "JPEG" if case else "PNG"
    path = tmp_path / "asset"
    Image.new("RGB", (64, 48), "orange").save(path, format=fmt)
    raw = path.read_bytes()
    question = "焊锡检测案例及配图" if case else "手册图3-2 光路图"
    text = (row("all", "industry_case", "焊锡检测。通过轮廓仪检测焊锡高度。", "one") if case
            else row("book", "manual", "图3-2 光路图，检查光路和反射方向。"))
    pic = dict(chunk_id=text["chunk_id"], asset_id="photo", case_id=text["case_id"], link_id="link",
               sha256=sha256(raw).hexdigest(), caption="焊锡检测配图" if case else "图3-2 光路图", locator="插图",
               purpose="workpiece" if case else "optical", storage_key="asset", format=fmt)
    rows = PublishedRows((text,), (pic,))
    source = Published(lambda _: rows, tmp_path, "demo")
    asset = ask(source, question).images[0].resources[0]
    key = ImageKey(asset_id=asset.asset_id, revision=asset.revision)
    assert read_image(ImageAccess(source), AUTH, key)[1] == raw
    req = RetrievalRequest(intent="upload", attachment_id="ref12345678")
    rec = Attachment(attachment_id=req.attachment_id, subject="alice", conversation="chat", expires_at=100, data=raw)
    reader = MemoryAttachments(Session(CTX, "alice", "chat"), (rec,), lambda: 5)
    hit = reverse(source, AUTH, reader, req)
    assert hit.status == "ok" and hit.fragments[0].fragment_id == text["chunk_id"] and not hit.products
    other = replace(AUTH, actor=Identity("tools", "alice", "other"))
    assert reverse(source, other, reader, req).error_code == "access_denied"
    rows = PublishedRows(rows.texts, ())
    assert reverse(source, AUTH, reader, req).status == "no_match"
    with pytest.raises(PermissionError):
        read_image(ImageAccess(source), AUTH, key)


@pytest.mark.parametrize("port", ["C口", "F口", "M42", "M58", "M60", ""])
def test_mount(tmp_path: Path, port: str) -> None:
    from unittest.mock import MagicMock

    rows = [dict(brand_id="basler", name_zh="巴斯勒", name_en="Basler", variant_id="v" + mount,
                 product_id="sample", category_id="linescancamera", model_raw="LAB-TEST-77", spec={},
                 interfaces=[dict(kind="mount", interface_code=mount)],
                 drawings=[dict(asset_id="shared", sha256="a"*64, storage_key="stub.png", format="PNG",
                                notice="授权共图", is_shared=True)]) for mount in ("C", "F", "M42", "M58")]
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = [{"texts": None, "images": None}]
    cursor.description = [(name,) for name in rows[0]]
    cursor.fetchall.return_value = [tuple(item.values()) for item in rows]
    ctx = replace(CTX, scopes=frozenset(item["variant_id"] for item in rows))
    source = Published.from_postgres(lambda: connection, tmp_path, "demo")
    hit = retrieve(RetrievalRequest(question=f"LAB-TEST-77 {port}尺寸图"), ctx, source.dependencies(ctx))
    if not port:
        assert hit.images[0].resources[0].shared and set(hit.products[0].variant_ids) == ctx.scopes
    elif port == "M60":
        assert hit.status == "no_match" and not hit.images
    else:
        assert hit.images and hit.products[0].variant_ids == ["v" + port.rstrip("口")]


def test_versions(tmp_path: Path) -> None:
    rows = tuple(row("book", "manual", "安装位置在支架左侧。", chunk_id=k, version=v)
                 for k, v in [("early", "V2.9"), ("late", "V2.10")])
    source = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    for q, key in [("手册安装位置", "late"), ("V2.9 手册安装位置", "early")]:
        assert [f.fragment_id for f in ask(source, q).fragments] == [key]


def test_optical_plan() -> None:
    from rag_service.brands import load_brands
    from rag_service.composite_plan import Clarify, plan

    assert len(plan(RetrievalRequest(question="手册图3-2 光路图"), load_brands())) == 1
    with pytest.raises(Clarify):
        plan(RetrievalRequest(question="设计一张光路图"), load_brands())


def test_duplicate_references(tmp_path: Path) -> None:
    path = tmp_path / "shared"
    Image.new("RGB", (45, 48), "blue").save(path, format="PNG")
    raw = path.read_bytes()
    rows = tuple(row(k, "manual", "图3-2 光路图。") for k in ("book", "algo"))
    pics = tuple(dict(chunk_id=t["chunk_id"], asset_id="same", sha256=sha256(raw).hexdigest(),
                      caption="图3-2 光路图", locator="插图", purpose="optical", storage_key="shared", format="PNG")
                 for t in rows)
    source = Published(lambda _: PublishedRows(rows, pics), tmp_path, "demo")
    req = RetrievalRequest(intent="upload", attachment_id="ref12345678")
    rec = Attachment(attachment_id=req.attachment_id, subject="alice", conversation="chat", expires_at=100, data=raw)
    reader = MemoryAttachments(Session(CTX, "alice", "chat"), (rec,), lambda: 5)
    hit = reverse(source, AUTH, reader, req)
    assert {e.document_id for e in hit.evidence} == {"book", "algo"}
    assert len(hit.images) == 1 and len(hit.images[0].associations) == 2
    path.unlink()
    assert reverse(source, AUTH, reader, req).status == "no_match"
    reply = ask(source, "手册图3-2 光路图")
    assert reply.fragments and reply.status == "partial"
    assert not any(a.availability == "ready" for i in reply.images for a in i.resources)


def test_tied_cases(tmp_path: Path) -> None:
    rows = tuple(row("all", "industry_case", "电芯上料定位。定位电芯抓取位置。", k) for k in ("one", "two"))
    source = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    assert ask(source, "电芯上料定位案例").status == "clarify"
    assert {c.case_id for c in ask(source, "列举电芯上料定位案例").cases} == {"one", "two"}
    rows = (row("all", "industry_case", "3D激光轮廓仪焊锡检测。用3D激光轮廓仪测量焊点高度。", "one"), rows[1])
    hit = ask(source, "给我找一个3D激光轮廓仪焊锡检测的案例及配图。")
    assert hit.status == "partial" and [c.case_id for c in hit.cases] == ["one"]
