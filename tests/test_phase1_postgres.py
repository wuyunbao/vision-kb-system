"""显式指定独立空测试库后执行，所有 DDL、样例和审计记录随事务回滚。"""
from contextlib import nullcontext
import hashlib
import os
from pathlib import Path
import sys
from typing import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
import access
import image_index
import server
from feasibility import RequirementInput
from selector import HardwareQuery, query_hardware
from solution_models import SolutionPayload

pytestmark = pytest.mark.skipif(not os.getenv("PHASE1_TEST_DSN"), reason="需另备独立 PostgreSQL 空测试库")
DATA = b"image fixture for digest test only"

SEED = """
SET LOCAL search_path=vision,public,pg_catalog;
INSERT INTO import_batch VALUES ('batch','test','test',repeat('a',64));
INSERT INTO brand VALUES ('opt','奥普特','OPT');
INSERT INTO category VALUES ('cam','camera','测试相机'),('lens','lens','测试镜头');
INSERT INTO product VALUES
 ('prod','cam','camera','opt','DEMO-CAM','demo-cam',NULL,'exact','测试产品'),
 ('glass','lens','lens','opt','DEMO-LENS','demo-lens',NULL,'exact','测试配件');
INSERT INTO variant VALUES
 ('cam1','prod','camera','base','{}','approved',true,'batch'),
 ('cam2','prod','camera','other','{}','pending',false,'batch'),
 ('lens1','glass','lens','base','{}','approved',true,'batch');
INSERT INTO spec_common(variant_id) VALUES ('cam1'),('lens1');
INSERT INTO spec_camera(variant_id,width_px,height_px,pixel_um) VALUES ('cam1',4000,3000,3);
INSERT INTO spec_lens(variant_id,focal_min_mm) VALUES ('lens1',16);
INSERT INTO accessory_relation(relation_id,source_variant_id,relation_type,target_level,target_raw,
 target_variant_id,match_status,evidence,status,batch_id) VALUES
 ('r1','cam1','lens','variant','demo','lens1','verified','test','approved','batch'),
 ('r2','cam1','lens','variant','demo','lens1','candidate','test','pending','batch');
INSERT INTO asset SELECT id,'batch','secret',id,:digest,'PNG',500,500,purpose,'ok',true,true,'approved'
 FROM (VALUES ('dim','dimension'),('photo','product'),('illus','illustration'),('process','workflow')) x(id,purpose);
INSERT INTO variant_asset VALUES
 ('cam1','dim','test',true,NULL,'approved'),('cam2','dim','test',true,NULL,'approved'),
 ('cam1','photo','test',false,NULL,'approved'),('cam1','illus','test',false,'conflict','approved');
INSERT INTO document(document_id,batch_id,title,doc_type,source_path,text_quality,image_status,is_current,redacted,status)
 VALUES ('manual','batch','检测手册','manual','hidden','ok','ok',true,true,'approved');
INSERT INTO chunk(chunk_id,document_id,seq,kind,page_from,body,redacted,status)
 VALUES ('section','manual',1,'text',3,'表面划痕',true,'approved');
INSERT INTO asset_chunk(asset_id,chunk_id,caption,locator,status)
 VALUES ('illus','section','打光示意','page3','approved');
INSERT INTO solution_case(case_id,document_id,locator,source_kind,title,redacted,status)
 VALUES ('sample','manual','test','other','端面定位',true,'approved');
INSERT INTO case_asset VALUES ('link','sample',NULL,'process','流程图','test','approved');
SET LOCAL search_path=public,pg_catalog;
"""


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[Connection]:
    engine = create_engine(os.environ["PHASE1_TEST_DSN"])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT current_database()")).startswith("phase1_test")
        assert not conn.scalar(text("SELECT to_regnamespace('vision') IS NOT NULL OR to_regclass('public.audit_logs') IS NOT NULL"))
        for script in ("config/init.sql", "vision_db/01_schema.sql", "vision_db/04_readonly_v11.sql",
                       "vision_db/07_image_index.sql", "vision_db/08_generation_trace.sql", "vision_db/09_rule_audit.sql",
                       "vision_db/10_catalog_views.sql"):
            sql = (ROOT / script).read_text()
            sql = "\n".join(line for line in sql.splitlines() if line.strip() not in {"BEGIN;", "COMMIT;"})
            conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
        conn.execute(text(SEED), {"digest": hashlib.sha256(DATA).hexdigest()})
        # 复用外层事务，防止应用内部的事务边界提交测试数据。
        monkeypatch.setattr(engine, "connect", lambda: nullcontext(conn))
        monkeypatch.setattr(engine, "begin", lambda: nullcontext(conn))
        monkeypatch.setattr(server, "_ENGINE", engine)
        yield conn
        conn.rollback()
    engine.dispose()


def test_products_and_images(db: Connection) -> None:
    match = image_index.match_images
    hits = match(db.engine, "请查看 demo-cam 的尺寸图")["images"]
    assert {h["asset_id"] for h in hits} == {"dim", "photo"}
    assert all(h["source_id"] == "cam1" and "secret" not in str(h) for h in hits)
    assert "系列通用" in next(h["caption"] for h in hits if h["asset_id"] == "dim")
    assert not match(db.engine, "%_")["images"]
    assert len(match(db.engine, hashlib.sha256(DATA).hexdigest())["images"]) == 4
    result = query_hardware(db.engine, HardwareQuery(category="工业相机", brand="OPT"))
    assert result.status == "ok", result
    camera, = result.candidates
    assert camera.drawing_path == "/api/v1/vision/images/dim" and camera.variant_id == "cam1"
    assert camera.spec["width_px"] == 4000 and camera.price_tier == "参数库未收录"
    accessory, = camera.verified_accessories
    assert accessory["variant_id"] == "lens1"
    db.execute(text("UPDATE vision.variant SET status='retired',is_orderable=false WHERE variant_id='cam1'"))
    assert not match(db.engine, "DEMO-CAM")["images"]


def test_case_and_chunk(db: Connection) -> None:
    match = image_index.match_images
    assert match(db.engine, "端面定位")["images"][0]["case_id"] == "sample"
    assert match(db.engine, "划痕")["images"][0]["page_from"] == 3
    assert match(db.engine, "关联检索", references=[{"chunk_id": "section"}])["images"][0]["asset_id"] == "illus"
    db.execute(text("UPDATE vision.document SET is_current=false"))
    assert not match(db.engine, "端面定位")["images"] and not match(db.engine, "划痕")["images"]


def test_image_access(db: Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image_index, "IMAGE_DIR", tmp_path)
    path = tmp_path / hashlib.sha256(DATA).hexdigest()
    server.api.dependency_overrides[access.current_user] = lambda: access.Principal("demo@example.org")
    try:
        client = TestClient(server.api)
        hits = client.post("/api/v1/vision/images/match", content=DATA).json()["images"]
        url = next(h["url"] for h in hits if h["asset_id"] == "dim")
        assert client.get(url).status_code == 404
        path.write_bytes(DATA)
        assert client.get(url).content == DATA
        path.write_bytes(b"changed")
        assert client.get(url).status_code == 503
        db.execute(text("UPDATE vision.variant_asset SET status='rejected'"))
        assert client.get(url).status_code == 404
    finally:
        server.api.dependency_overrides.pop(access.current_user)


def test_formal_export(db: Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXPORT_DIR", str(tmp_path))
    owner = access.Principal("tester@example.org")
    token = server._CURRENT_USER_EMAIL.set(owner.email)
    req = RequirementInput(fov_x_mm=100, min_defect_mm=0.1, motion_speed_mm_s=0,
                           material="金属", oversampling_factor=3)
    sol = SolutionPayload(title="测试检测", formula_results=[{"formula_id": "F01"}])
    try:
        server.calc_vision_formula("F01", 100, 0.1, 3)
        assert server.render_and_export_solution(sol)["status"] == "rejected"
        result = server.render_and_export_solution(sol, req)
        assert result["status"] == "ok", result
        for file in result["files"].values():
            assert Path(file).is_file() and access.can_download(db.engine, owner, Path(file).name)
            assert not access.can_download(db.engine, access.Principal("other@example.org"), Path(file).name)
        monkeypatch.setattr(server, "render_solution", MagicMock(return_value={
            "status": "partial", "message": "PPT 失败", "html_url": "/exports/trial.html"}))
        assert server.render_and_export_solution(sol, req)["status"] == "partial"
    finally:
        server._CURRENT_USER_EMAIL.reset(token)
    events = db.execute(text("SELECT * FROM public.audit_logs ORDER BY id")).all()
    assert events[0].tool_args["formula_id"] == "F01" and events[0].tool_result["result"] == 3000
    assert "files" not in events[2].tool_result and events[2].tool_args["solution"]["layout"]["fov_mm"] is None
    failed, done, partial = db.execute(text("SELECT * FROM vision.generation_record ORDER BY submitted_at, generation_id")).all()
    assert failed.state == "failed" and failed.error_summary
    assert done.actor_ref == owner.email and done.state == "done" and done.evidence_snapshot["audit_id"] == events[2].id
    assert done.input_snapshot["requirement"]["motion_speed_mm_s"] == 0
    assert done.result_snapshot["layout"]["fov_mm"] == 100 and done.calculation_snapshot[0]["result"] == 3000
    assert partial.state == "done" and partial.error_summary and partial.result_snapshot["export_status"] == "partial"


def test_mcp_image_rpc(db: Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    from secrets import token_hex

    key, identity = token_hex(), token_hex()
    monkeypatch.setenv("MCP_API_KEY", key)
    monkeypatch.setenv("VISION_MCP_IDENTITY_KEY", identity)
    headers = {"X-Vision-Conversation": "chat-1", "X-Vision-Message": "turn-2",
               "X-Api-Key": key, "X-Vision-Identity-Key": identity, "X-User-Email": "rpc@example.org",
               "Accept": "application/json, text/event-stream"}
    with TestClient(server.api) as client:
        response = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "search_image_assets", "arguments": {"query": "DEMO-CAM"}}})
    assert response.status_code == 200
    payload = next((line[6:] for line in response.text.splitlines() if line.startswith("data: ")), response.text)
    result = json.loads(json.loads(payload)["result"]["content"][0]["text"])
    assert len(result["images"]) == 2
    row = db.execute(text("SELECT * FROM public.audit_logs WHERE tool_name='search_image_assets'")).one()
    assert row.tool_args["query"] == "DEMO-CAM" and row.user_email == "rpc@example.org"
    assert row.tool_result == result
    assert row.tool_args["_trace"] == {"conversation": "chat-1", "message": "turn-2"}


def test_integrated_catalog_as_mcp(db: Connection) -> None:
    """使用部署脚本授权的真实受限角色覆盖三个分支的共享视图和 SQL。"""
    import asset_search
    import catalog_lookup
    import catalog_compatibility
    import selection_match
    import pricing
    from sqlalchemy import bindparam
    from brand_catalog import ALLOWED_BRANDS

    db.exec_driver_sql("CREATE ROLE phase1_reader_test NOLOGIN")
    for path in ["vision_db/05_grant_reader.psql", "deploy/phase1_grants.psql"]:
        sql = (ROOT / path).read_text().replace(':"reader"', 'phase1_reader_test')
        db.exec_driver_sql("\n".join(s for s in sql.splitlines()
                                    if not s.startswith("\\") and s not in ("BEGIN;", "COMMIT;")))
    db.exec_driver_sql("SET LOCAL ROLE phase1_reader_test")
    assert not db.scalar(text("SELECT has_table_privilege('vision.variant','SELECT')"))
    assert not db.scalar(text("SELECT has_table_privilege('vision.product_price','SELECT')"))
    pricing_result = pricing.evaluate_bom_pricing(db.engine, [{"model": "DEMO-CAM", "quantity": 1}])
    assert pricing_result["quote_status"] == "unpriced" and pricing_result["within_budget"] is None
    items = catalog_lookup.lookup_product_spec(db.engine, model="DEMO-CAM")["items"]
    assert len(items) == 1 and items[0]["variant_id"] == "cam1"
    assert len(items[0]["accessories"]) == 1 and "secret" not in str(items)
    assert not catalog_lookup.lookup_product_spec(db.engine, model="absent")["items"]
    report = catalog_compatibility.verify_hardware_compatibility(db.engine, "DEMO-CAM", "DEMO-LENS")
    assert len(report["recommended_accessories"]) == 1
    result = asset_search.search_visual_assets(db.engine, model="DEMO-CAM")
    assert "dim" in {a["asset_id"] for a in result["assets"]} and "secret" not in str(result)
    sql = text(selection_match.SQL).bindparams(bindparam("allowed_brands", value=ALLOWED_BRANDS, expanding=True))
    assert {r.variant_id for r in db.execute(sql)} == {"cam1", "lens1"}
    assert query_hardware(db.engine, HardwareQuery(category="工业相机")).status == "ok"
