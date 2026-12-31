"""离线包仅用合成记录，不依赖业务资料及模型。"""
import hashlib
import json
from pathlib import Path

import pytest

from scripts.local_package import Package, _check


def test_contract(tmp_path: Path) -> None:
    schema = {"import_batch": {"pk": ["batch_id"], "columns": {"batch_id": "code"}},
              "spec_camera3d": {"pk": ["variant_id"], "columns": {"x_resolution_mm": "pos"}}}
    (tmp_path / "contract.json").write_text(json.dumps(schema))
    data = [dict(table="import_batch", row=dict(batch_id="demo")),
            dict(table="spec_camera3d", row=dict(variant_id="v", x_resolution_mm="0.120"))]
    path = tmp_path / "sample.jsonl"
    path.write_text("\n".join(map(json.dumps, data)))
    package = Package.load(tmp_path)
    assert str(package.rows("spec_camera3d")[0]["x_resolution_mm"]) == "0.120"
    path.write_text("\n".join(map(json.dumps, data + data)))
    with pytest.raises(ValueError, match="主键"):
        Package.load(tmp_path)


def test_variants(tmp_path: Path) -> None:
    s = Package(tmp_path, {
        "product": [dict(model_raw="LAB-25", model_search="lab-25", product_id="p")],
        "variant": [dict(product_id="p", variant_id=v, status="pending", is_orderable=False,
                         batch_id="old" if v == "F" else "demo") for v in ("C", "M42", "F")],
        "variant_interface": [dict(variant_id=v, interface_code=v, kind="mount") for v in ("C", "M42", "F")],
        "spec_camera3d": [dict(variant_id="C", x_resolution_mm="0.120")],
        "variant_asset": [dict(variant_id=v, asset_id="a", status="approved", conflict_note="共图")
                          for v in ("C", "M42")],
        "asset": [dict(asset_id="a", purpose="dimension", quality="review", status="pending",
                       displayable=False, storage_key=None)]
    }, "demo")
    hit = s.query("LAB-25 接口")
    assert hit["status"] == "clarify" and len(hit["variants"]) == 2
    image, = hit["images"]
    assert not image["publishable"] and len(image["links"]) == 2
    assert all(x["blocked_by"] == "conflict_note" for x in image["links"])
    assert s.query("LAB-25 C口 X向分辨率")["variants"][0]["x_resolution_mm"] == "0.120"
    assert s.query("LAB-25 M42 X向分辨率")["variants"][0]["x_resolution_mm"] == "参数库未收录"
    assert s.query("LAB-25 F口")["status"] == "no_match"
    assert s.query("LAB-250 尺寸图")["status"] == "no_match"


def test_local_files(tmp_path: Path) -> None:
    data = b"synthetic"
    (tmp_path / "test").write_bytes(data)
    asset = dict(storage_key="test", sha256=hashlib.sha256(data).hexdigest())
    assert _check(tmp_path, asset) == "本地摘要一致"
    assert _check(tmp_path, dict(asset, sha256="")) == "摘要冲突"
    assert _check(tmp_path, dict(asset, storage_key="../test")) == "路径拒绝"
    assert _check(tmp_path, dict(asset, storage_key="https://invalid")) == "路径拒绝"
    assert _check(tmp_path, dict(storage_key=None, quality="external")) == "外链缺图"


def test_text_and_images(tmp_path: Path) -> None:
    doc = dict(document_id="d", doc_type="faq", version=None, brand_id=None, title="演示/故障",
               status="pending", redacted=True)
    chunk = dict(document_id="d", chunk_id="part", seq=1, anchor="段落 7", page_from=None,
                 section_path="测试", body="相机掉线怎么排查？检查供电线路。", status="pending", redacted=True)
    s = Package(tmp_path, {
        "document": [doc], "chunk": [chunk],
        "asset_chunk": [dict(chunk_id="part", asset_id=i, status="pending") for i in ("a", "b")],
        "asset": [dict(asset_id=i, quality="external", displayable=False,
                       storage_key=None, status="pending") for i in ("a", "b")]
    }, "demo")
    q = "相机掉线怎么排查？"
    hit = s.query(q)
    assert hit["status"] == "ok" and hit["internal_only"]
    source, = hit["sources"]
    assert source["chunk_id"] == "part" and source["anchor"] == "段落 7"
    assert source["version"] is None and source["page"] is None
    assert len(hit["images"]) == 2 and "供电线路" in hit["answer"]
    chunk["redacted"] = False
    assert not s.query(q)["sources"]


def test_shared_document(tmp_path: Path) -> None:
    doc = dict(document_id="d", doc_type="implemented_cases", status="pending", redacted=True, version=None)
    s = Package(tmp_path, {
        "document": [doc],
        "solution_case": [dict(case_id=i, document_id="d", status="pending", title="样例/测量",
                               locator="案例 " + i, redacted=True) for i in ("2", "20")],
        "case_bom": [dict(case_id=i, bom_id=i, line_no=1, component="相机", variant_id=None,
                          match_status="missing") for i in ("2", "20")]
    }, "demo")
    assert not s.library([doc]).fragments
    for i in ("2", "20"):
        row, = s.query("案例" + i)["configuration"]
        assert row["bom_id"] == i and row["match_status"] == "missing"
