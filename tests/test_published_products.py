"""发布查询的合成只读记录，真实驱动联调另见 verify_published_postgres.py。"""
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from rag_service.catalog import QueryContext
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.query_adapter import _lines
from rag_service.dispatcher import retrieve
from rag_service.published import Published, PublishedRows
from rag_service.retrieval_intent import CASE_NUMBER, _models
from scripts.local_package import Package

CTX = QueryContext("trace", frozenset({"guide", "var"}), "test")


@pytest.mark.parametrize("anchor,start,end,expected", [
    (None, 2, None, "第 2 页"), (" ", 3, 5, "第 3–5 页"), ("原始定位", 3, 5, "原始定位"),
    (None, None, None, None), ("", 5, 2, None),
])
def test_page(tmp_path: Path, anchor: str | None, start: int | None, end: int | None, expected: str | None) -> None:
    row = dict(chunk_id="part", document_id="guide", case_id=None, title="支架安装手册", version="v1",
               doc_type="manual", category_id=None, brand_id=None, section_path="安装位置",
               page_from=start, page_to=end, anchor=anchor, body="安装位置在支架左侧。")
    source = Published(lambda scopes: PublishedRows((row,), ()), tmp_path, "test")
    hit = retrieve(RetrievalRequest(question="手册安装位置"), CTX, source.dependencies(CTX))
    if expected:
        assert hit.status == "ok" and hit.evidence[0].anchor == expected and hit.evidence[0].page == start
    else:
        assert hit.status == "no_match" and not hit.evidence


@pytest.mark.parametrize("prefix", ["案例 1 ", "案例1", "案例 1 的 ", "案例1的"])
@pytest.mark.parametrize("term", ["2D 尺寸测量", "3D 检测"])
def test_number_boundary(tmp_path: Path, prefix: str, term: str) -> None:
    q = prefix + term
    assert CASE_NUMBER.findall(q) == ["1"] and not _models(q)
    assert "lc-test-77" in _models(prefix + "LC-TEST-77")
    package = Package(tmp_path, {
        "document": [dict(document_id="d", doc_type="article", status="pending", title="检查",
                          redacted=True, version=None, brand_id=None)],
        "solution_case": [dict(case_id="c", document_id="d", status="pending", locator="案例 1", title="检查")],
        "chunk": [dict(document_id="d", case_id="c", seq=3, chunk_id="section", status="pending", redacted=True,
                       body=term + "使用参考件。", anchor="测试段落", section_path=term, page_from=None)]
    }, "lab")
    assert package.query(q)["route"] == "retrieve"


@pytest.mark.parametrize("q,answer", [
    ("有哪些接口", "数据接口 GigE"), ("镜头接口", "镜头接口 M42"),
    ("行频", "1200 Hz"), ("帧率", "参数库未收录"), ("分辨率", "800 px"),
])
def test_targeted_read(tmp_path: Path, q: str, answer: str) -> None:
    row = dict(brand_id="basler", name_zh="巴斯勒", name_en="Basler", variant_id="var", product_id="sample",
               category_id="linescancamera", model_raw="SYNTH-900", spec={"line_rate_hz": 1200, "width_px": 800},
               interfaces=[dict(kind="data", interface_code="GigE"), dict(kind="mount", interface_code="M42")],
               drawings=[])
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = [{"texts": None, "images": None}]
    cursor.description = [(name,) for name in row]
    cursor.fetchall.return_value = [tuple(row.values())]
    source = Published.from_postgres(lambda: connection, tmp_path, "test")
    hit = retrieve(RetrievalRequest(question="SYNTH-900 " + q), CTX, source.dependencies(CTX))
    assert answer in hit.answer and hit.products[0].variant_ids == ["var"] and not hit.images
    sql, params = cursor.execute.call_args.args
    assert "synth-900" not in sql and params[-1] == "synth-900" and "v_catalog" in sql
    if q == "镜头接口":
        assert "GigE" not in hit.answer


def _parameter_hit(root: Path, question: str) -> RetrievalResult:
    row = dict(brand_id="basler", name_zh="巴斯勒", name_en="Basler", variant_id="var", product_id="sample",
               category_id="camera3d", model_raw="SYNTH-900", spec={"x_resolution_mm": 0.016,
               "y_resolution_mm": 0.041, "line_rate_hz": 1200},
               interfaces=[dict(kind="data", interface_code="GigE"), dict(kind="mount", interface_code="M42")],
               drawings=[])
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = [{"texts": None, "images": None}]
    cursor.description = [(name,) for name in row]
    cursor.fetchall.return_value = [tuple(row.values())]
    source = Published.from_postgres(lambda: connection, root, "test")
    hit = retrieve(RetrievalRequest(question=question), CTX, source.dependencies(CTX))
    sql, params = cursor.execute.call_args.args
    assert "c.model_search=%s" in sql and params[-1] == "synth-900"
    return hit


@pytest.mark.parametrize("suffix,answer", [
    (" X向分辨率", "X向分辨率 0.016 mm"), ("的X向分辨率", "X向分辨率 0.016 mm"),
    (" y向分辨率", "Y向分辨率 0.041 mm"), ("的Z向分辨率", "Z向分辨率 参数库未收录"),
    (" 触发接口", "触发接口 参数库未收录"), (" 行频和帧率", "行频 1200 Hz、帧率 参数库未收录"),
    (" 接口和帧率", "数据接口 GigE、镜头接口 M42、帧率 参数库未收录"),
    (" 数据接口和电源接口", "数据接口 GigE、电源接口 参数库未收录"),
    (" 接口和分辨率", "数据接口 GigE、镜头接口 M42、X向分辨率 0.016 mm、Y向分辨率 0.041 mm"),
])
def test_parameters(tmp_path: Path, suffix: str, answer: str) -> None:
    hit = _parameter_hit(tmp_path, "SYNTH-900" + suffix)
    assert hit.status == ("partial" if "未收录" in answer else "ok")
    assert hit.answer == answer and _lines(hit)[0].text == answer


@pytest.mark.parametrize("model", ["SYNTH-900X", "LAB 900 X", "SYNTH-900-Y", "X900 Z2"])
def test_direction_boundary(model: str) -> None:
    assert list(_models(model + " X向分辨率").values()) == [model]


@pytest.mark.parametrize("fault", ["product", "variant", "doc", "revision", "anchor", "missing",
                                   "incomplete", "ownership", "interface"])
def test_unverified_parameters(tmp_path: Path, fault: str) -> None:
    hit = _parameter_hit(tmp_path, "SYNTH-900 接口")
    if fault == "product":
        hit.products[0].product_id = "other"
    elif fault == "variant":
        hit.products[0].variant_ids = ["other"]
    elif fault == "doc":
        hit.documents.pop()
    elif fault == "revision":
        hit.documents[0].revision = "v2"
    elif fault == "anchor":
        hit.evidence[1].anchor = "variant_id=other"
    elif fault == "missing":
        hit.evidence.clear()
    elif fault == "incomplete":
        hit.evidence[1].completeness = "incomplete"
    elif fault == "ownership":
        hit.products[0].evidence_ids.pop()
    else:
        removed = next(e for e in hit.evidence if e.document_id == "v_interfaces")
        hit.evidence.remove(removed)
        hit.products[0].evidence_ids.remove(removed.evidence_id)
        hit.documents = [d for d in hit.documents if d.document_id != "v_interfaces"]
    with pytest.raises(ValueError):
        _lines(hit)


@pytest.mark.parametrize("suffix,answer", [
    ("的X向和Y向分辨率", "X向分辨率 0.016 mm、Y向分辨率 0.041 mm"),
    (" 的X、Y、Z向分辨率", "X向分辨率 0.016 mm、Y向分辨率 0.041 mm、Z向分辨率 参数库未收录"),
    (" x、z向分辨率", "X向分辨率 0.016 mm、Z向分辨率 参数库未收录"),
    (" 数据和电源接口", "数据接口 GigE、电源接口 参数库未收录"),
    (" 电源、触发接口", "电源接口 参数库未收录、触发接口 参数库未收录"),
])
def test_shared_suffix(tmp_path: Path, suffix: str, answer: str) -> None:
    hit = _parameter_hit(tmp_path, "SYNTH-900" + suffix)
    assert hit.answer == answer
    assert hit.status == ("partial" if "未收录" in answer else "ok")


def test_model_suffix_not_axis() -> None:
    assert list(_models("SYNTH-900 X 分辨率").values()) == ["SYNTH-900 X"]
