"""仅使用合成数据核对离线引用、案例和图片授权范围。"""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
import pytest

from scripts.demo_preview import Demo, authorized
from scripts.local_package import Package, Row


def fragment(seq: int, body: str) -> Row:
    return dict(document_id="book", seq=seq, chunk_id=f"part{seq}", body=body, anchor=f"段落 {seq}",
                page_from=None, section_path="", status="pending", redacted=True)


def package(tmp_path: Path, rows: list[Row]) -> Package:
    doc = dict(document_id="book", title="检查指南", doc_type="article", brand_id=None, version=None,
               status="pending", redacted=True)
    return Package(tmp_path, {"document": [doc], "chunk": rows}, "demo")


def test_ranked_sources(tmp_path: Path) -> None:
    data = package(tmp_path, [fragment(1, "检查相机的安装位置再准备工具。"),
                              dict(fragment(2, "相机安装位置应避开强光。"), section_path="相机安装位置")])
    result = data.query("相机安装位置")
    assert [r["seq"] for r in result["sources"]] == [2, 1]
    assert result["answer"].index("强光") < result["answer"].index("工具")


def test_bound_case(tmp_path: Path) -> None:
    original = fragment(1, "相机安装位置在上方。")
    data = package(tmp_path, [original])
    data.tables["solution_case"] = [dict(document_id="book", case_id=f"c{i}", locator=f"案例 {i}",
                                        title=f"检查{i}", redacted=True, status="pending") for i in (2, 20)]
    snapshot = tmp_path / "map.json"
    records = [dict(original, case_id="c2"), dict(fragment(2, "相机安装位置在下方。"), case_id="c20")]
    snapshot.write_text(json.dumps(records))
    bound = data.with_cases(snapshot)
    assert len(bound.rows("chunk")) == 2 and len(data.rows("chunk")) == 1
    for i, word, other in ((2, "上方", "下方"), (20, "下方", "上方")):
        result = bound.query(f"案例{i} 相机安装位置")
        assert word in result["answer"] and other not in result["answer"]
        assert [r["case_id"] for r in result["sources"]] == [f"c{i}"]
    snapshot.write_text(json.dumps(records + [dict(original, case_id="c20")]))
    with pytest.raises(ValueError, match="冲突"):
        data.with_cases(snapshot)


def test_demo_scope(tmp_path: Path) -> None:
    stream = BytesIO()
    Image.new("RGB", (5, 5), "blue").save(stream, format="PNG")
    raw = stream.getvalue()
    (tmp_path / "image.png").write_bytes(raw)
    info = dict(asset_id="example", purpose="dimension", storage_key="image.png", sha256=sha256(raw).hexdigest(),
                format="PNG")
    views = dict(v_catalog=[dict(model_search="test", model_raw="TEST", variant_id="v", name_zh="测试")],
                 v_interfaces=[dict(variant_id="v", kind=k, interface_code="test") for k in ("mount", "data")],
                 v_dimensions=[], v_image_info=[info], v_cases=[dict(case_id="c", title="测试")],
                 v_case_image_sources=[dict(info, case_id="c")])
    source = dict(chunk_id="piece", document_id="book", version=None, seq=2, page_from=1)
    views.update(v_case_chunks=[dict(source, case_id="c")], v_chunks=[dict(source, body="示例")],
                 v_chunk_sources=[dict(source, anchor="定位")])
    demo = Demo(views)
    product = demo.product("TEST")
    assert not asyncio.run(authorized(demo, product, demo.storage(tmp_path, product)))
    case = demo.text("c", True)
    assert asyncio.run(authorized(demo, case, demo.storage(tmp_path, case))) == {"example": raw}
    info["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="冲突"):
        demo.storage(tmp_path, case)
