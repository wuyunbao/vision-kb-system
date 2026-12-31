"""联调脚本回归，只使用合成的内存图片与临时资料。"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from rag_service.brands import load_brands
from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalResult
from scripts.local_documents import read_documents
from scripts.local_products import drawing, load_rows
from scripts.verify_local_rag import Session

CTX = QueryContext("local", frozenset({"local"}), "snapshot")


@pytest.fixture
def session(tmp_path: Path) -> Session:
    raw = BytesIO()
    Image.new("RGB", (15, 9)).save(raw, "PNG")
    (tmp_path / "drawing.png").write_bytes(raw.getvalue())
    brand = load_brands().config.brands[0].canonical
    (tmp_path / "demo.csv").write_text(
        "brand,productmodel,color,power,dimension\n"
        f"{brand},TEST-888,蓝,4W,drawing.png\n"
        f"{brand},TEST-888,白,3W,drawing.png\n"
        f"{brand},TEST-666,红,,missing.png\n", encoding="utf8")
    article = tmp_path / "知识.md"
    article.write_text("### 1.1 光学测试\n光学测试要求记录成像条件。\n", encoding="utf8")
    manual = tmp_path / "手册" / "Demo系列使用手册.md"
    manual.parent.mkdir()
    manual.write_text("# 接线图\n![图](https://example.invalid/a)\n图2-3 输入接线图\n", encoding="utf8")
    case = tmp_path / "零件上料.html"
    case.write_text("<h1>零件上料</h1>\n<p>定位零件上料。</p>\n<h3>架设示意图</h3>\n"
                    '<img src="https://example.invalid/b">', encoding="utf8")
    return Session(tmp_path, load_rows(tmp_path, load_brands()), read_documents(tmp_path, [manual, article, case]),
                   frozenset({sha256(raw.getvalue()).hexdigest()}))


def test_specs(session: Session) -> None:
    result = session.query("TEST-888 有哪些颜色和功率？", CTX)
    assert result.route == "product" and not result.hit.images
    assert all(x in result.hit.answer for x in ("蓝", "4W", "白", "3W"))
    assert len(result.hit.evidence) == 2
    assert "参数库未收录" in session.query("TEST-666 功率", CTX).hit.answer
    assert session.query("TEST-777 功率", CTX).hit.status == "no_match"


def test_drawing(session: Session) -> None:
    hit = session.query("TEST-888 尺寸图", CTX).hit
    assert len(hit.images) == 1 and hit.images[0].resources[0].shared
    assert len(hit.images[0].associations) == 2
    assert RetrievalResult.model_validate_json(hit.model_dump_json()) == hit
    assert session.query("TEST-666 尺寸图", CTX).hit.images[0].resources[0].availability == "missing"
    session.reviewed = frozenset()
    assert not session.query("TEST-888 尺寸图", CTX).hit.images
    (session.drawings / "drawing.png").write_bytes(b"bad")
    assert drawing(session.drawings, "drawing.png", session.reviewed).availability == "unreadable"
    assert drawing(session.drawings, "../outside.png", session.reviewed).availability == "missing"


@pytest.mark.parametrize("question", ["TEST-888 功率", "TEST-888 尺寸图", "光学测试", "Demo 系列接线图"])
def test_isolation(session: Session, question: str) -> None:
    for ctx in (QueryContext("x", frozenset({"other"}), "snapshot"),
                QueryContext("x", frozenset({"local"}), "old")):
        hit = session.query(question, ctx).hit
        assert not (hit.products or hit.fragments or hit.evidence or hit.images)


def test_document_refs(session: Session) -> None:
    assert "成像条件" in session.query("光学测试", CTX).hit.answer
    for q in ("Demo 系列接线图", "零件上料案例架设示意图"):
        hit = session.query(q, CTX).hit
        assert hit.images and hit.images[0].resources[0].availability == "remote_only"
        assert hit.status == "partial" and "example.invalid" not in hit.model_dump_json()


def test_two_sources(session: Session) -> None:
    product, article = session.parts("TEST-888 颜色；光学测试", CTX)
    assert product.route == "product" and article.route == "knowledge"
    assert product.hit.products and article.hit.fragments
    assert product.hit.evidence[0].document_id != article.hit.evidence[0].document_id

@pytest.mark.parametrize("color,power,line", [("蓝色", "4W", 2), ("白色", "3W", 3)])
def test_one_color(session: Session, color: str, power: str, line: int) -> None:
    out = session.query(f"TEST-888 {color}的功率是多少？", CTX)
    assert out.hit.answer == f"功率={power}"
    assert [e.anchor for e in out.hit.evidence] == [f"第{line}行"]
    assert out.hit.products[0].variant_ids == [f"demo_{line}"]


def test_color_scope(session: Session) -> None:
    hit = session.query("TEST-888 黄色功率", CTX).hit
    assert hit.status == "no_match" and not hit.products and not hit.evidence
    hit = session.query("TEST-888 功率", CTX).hit
    assert hit.status == "ok" and len(hit.evidence) == 2
    assert all(x in hit.answer for x in ("颜色=蓝", "颜色=白"))
    hit = session.query("TEST-888 蓝色和黄色功率", CTX).hit
    assert hit.status == "partial" and len(hit.evidence) == 1


def test_camera_and_lens(session: Session, tmp_path: Path) -> None:
    brand = load_brands().config.brands[0].canonical
    (tmp_path / "normallens.csv").write_text(
        "brand,productmodel,interface,focallength,resolution\n"
        f"{brand},DEMO-521,C,18,8MP\n", encoding="utf8")
    (tmp_path / "camera.csv").write_text(
        "brand,productmodel,datainterface,lensinterface,resolutionlength,resolutionheight\n"
        f"{brand},DEMO-522,USB,F,800,600\n", encoding="utf8")
    session.rows = load_rows(tmp_path, load_brands())
    for term in ("接口", "镜头接口"):
        assert session.query(f"DEMO-521 的{term}是什么？", CTX).hit.answer == "镜头接口=C"
    assert session.query("DEMO-521 分辨率", CTX).hit.answer == "标称分辨率=8MP"
    assert session.query("DEMO-521 数据接口", CTX).hit.answer == "数据接口=参数库未收录"
    assert "适配器" in session.query("DEMO-521 工作温度", CTX).hit.answer
    hit = session.query("DEMO-522 接口", CTX).hit
    assert "数据接口=USB" in hit.answer and "镜头接口=F" in hit.answer
    assert session.query("DEMO-522 水平分辨率", CTX).hit.answer == "水平分辨率=800"
    assert session.query("DEMO-522 M42 的分辨率", CTX).hit.status == "no_match"


@pytest.mark.parametrize("term,index", [("ｐｎｐ", 1), ("NPN", 2), ("帧触发", 3), ("编码器触发", 4)])
def test_wiring_scope(session: Session, term: str, index: int) -> None:
    root = session.drawings
    path = root / "手册" / "Sample系列说明书.md"
    captions = ("PNP输出", "NPN输出", "帧触发输入", "编码器触发输入")
    path.write_text("# 接线图\n" + "".join(
        f"![图](https://example.invalid/{i})\n图5-{i} {caption}接线图\n"
        for i, caption in enumerate(captions, 1)), encoding="utf8")
    session.library = read_documents(root, [path])
    hit = session.query(f"Sample {term}接线图", CTX).hit
    assert hit.status == "partial" and len(hit.images) == len(hit.fragments) == 1
    assert hit.images[0].resources[0].availability == "remote_only"
    assert captions[index - 1] in hit.answer
    assert {e.anchor for e in hit.evidence} == {f"第{2*index+1}至{2*index+1}行", f"第{2*index}行"}
    assert len(session.query("Sample 接线图", CTX).hit.images) == 4
    assert session.query("Sample XYZ接线图", CTX).hit.status == "no_match"


def test_common_phrasing(session: Session) -> None:
    hit = session.query("请给我看零件上料方案示意图", CTX).hit
    assert hit.images and hit.images[0].resources[0].availability == "remote_only"
    root = session.drawings
    path = root / "手册" / "Demo系列说明书.md"
    path.write_text("# Demo 安装\n1 打开安装程序\n2 选择安装目录\n", encoding="utf8")
    session.library = read_documents(root, [path])
    for term in ("如何", "怎样"):
        assert "选择安装目录" in session.query(f"Demo {term}安装？", CTX).hit.answer
