"""只用于本机一次性 Compose 库，禁止连接已有数据库。"""
import asyncio
from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any, Iterator
from uuid import uuid4

from PIL import Image
import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_published import application, ask, check_text, sample, service
from rag_service.published import Published

COMPOSE = """
services:
  lab:
    image: postgres:16
    mem_limit: 96m
    memswap_limit: 96m
    cpus: 0.5
    tmpfs: ["/var/lib/postgresql/data:size=64m"]
    environment: [POSTGRES_PASSWORD]
    ports: ["127.0.0.1::5432"]
    command: ["postgres","-c","shared_buffers=4MB","-c","work_mem=512kB","-c","maintenance_work_mem=4MB",
              "-c","max_connections=6","-c","jit=off","-c","autovacuum=off"]
"""


@contextmanager
def database(pack: Path) -> Iterator[dict[str, Any]]:
    project = "zp-w204-" + uuid4().hex[:12]
    password = secrets.token_hex(24)
    env = dict(os.environ, POSTGRES_PASSWORD=password)
    cmd = ["docker", "compose", "-p", project, "-f", "-"]

    def compose(*args: str) -> str:
        return subprocess.run([*cmd, *args], input=COMPOSE.encode(), env=env, capture_output=True,
                              check=True, timeout=80).stdout.decode().strip()

    try:
        compose("up", "-d", "--pull", "never", "lab")
        host, port = compose("port", "lab", "5432").rsplit(":", 1)
        if host != "127.0.0.1":
            raise RuntimeError("端口未限定回环地址")
        config = dict(host=host, port=int(port), user="postgres", password=password, dbname="postgres",
                      connect_timeout=4, sslmode="disable")
        for _ in range(40):
            try:
                with closing(psycopg2.connect(**config)) as conn:
                    print(project, "postgres", conn.server_version, "driver", psycopg2.__version__)
                break
            except psycopg2.OperationalError:
                time.sleep(0.5)
        container = compose("ps", "-q", "lab")
        reader = secrets.token_hex(24)
        for prefix in ("01", "02", "04", "05", "08", "07"):
            file, = pack.glob(prefix + "*sql")
            sql = file.read_bytes()
            if prefix == "05":
                sql = b"CREATE ROLE zp_reader LOGIN PASSWORD '" + reader.encode() + b"';\n" + sql
            subprocess.run(["docker", "exec", "-i", container, "psql", "-Xq", "-U", "postgres",
                            "-v", "ON_ERROR_STOP=1", "-v", "reader=zp_reader"], check=True, input=sql,
                           capture_output=True, timeout=45)
        yield dict(admin=config, reader=dict(config, user="zp_reader", password=reader))
    finally:
        compose("down")


def seed(cursor: Any, root: Path) -> str:
    path = root / "synthetic.png"
    Image.new("RGB", (440, 220), "teal").save(path)
    digest = sha256(path.read_bytes()).hexdigest()
    cursor.execute("SET search_path=vision,pg_catalog")
    cursor.execute("""INSERT INTO product(product_id,category_id,family,brand_id,model_raw,model_search,model_kind)
        VALUES ('fake_p','linescancamera','camera','basler','LAB-TEST-77','lab-test-77','exact')""")
    cursor.execute("""INSERT INTO variant VALUES
        ('fake_v','fake_p','camera','lab','{}','approved',true,'demo11_batch')""")
    cursor.execute("INSERT INTO spec_camera(variant_id,width_px,height_px,line_rate_hz) VALUES('fake_v',800,1,1200)")
    cursor.execute("""INSERT INTO variant_interface(variant_id,kind,interface_code) VALUES
        ('fake_v','mount','M42'),('fake_v','data','GigE')""")
    for aid, note in (("fake_png", None), ("fake_conflict", "合成冲突")):
        cursor.execute("""INSERT INTO asset VALUES (%s,'demo11_batch','test','synthetic.png',%s,'PNG',
                        440,220,'dimension','ok',true,true,'approved')""", (aid, digest))
        cursor.execute("INSERT INTO variant_asset VALUES ('fake_v',%s,'合成测试',true,%s,'approved')", (aid, note))
    cursor.execute("""INSERT INTO product(product_id,category_id,family,brand_id,model_raw,model_search,model_kind)
        SELECT 'fake_3p',category_id,'camera3d','basler','SYNTH-900','synth-900','exact'
        FROM category WHERE family='camera3d' LIMIT 1""")
    cursor.execute("""INSERT INTO variant VALUES
        ('fake_3v','fake_3p','camera3d','test','{}','approved',true,'demo11_batch')""")
    cursor.execute("""INSERT INTO spec_camera3d(variant_id,x_resolution_mm,y_resolution_mm)
        VALUES ('fake_3v',0.016,0.041)""")
    return digest


async def page_check(client: Any, cursor: Any) -> None:
    cursor.execute("""INSERT INTO document(document_id,batch_id,title,doc_type,source_path,version,text_quality,
                   image_status,is_current,redacted,status) VALUES
                   ('labguide','demo11_batch','实验支架手册','manual','lab/manual','v1','test','test',true,true,'approved')""")
    cursor.execute("""INSERT INTO chunk(chunk_id,document_id,seq,kind,section_path,page_from,anchor,body,redacted,status)
                   VALUES ('labpart','labguide',1,'text','支架测试',2,NULL,'支架测试使用定位块。',true,'approved')""")
    for end, expected in ((None, "第 2 页"), (4, "第 2–4 页")):
        cursor.execute("UPDATE chunk SET page_to=%s WHERE chunk_id='labpart'", (end,))
        hit = await ask(client, "手册中支架测试如何进行")
        assert hit["evidence"][0]["anchor"] == expected and hit["evidence"][0]["page"] == 2


async def compare(client: Any, question: str, state: str, answer: str = "") -> None:
    from mcp_server.retrieval_client import _convert

    hit = await ask(client, question)
    response = await client.post("/query", headers=sample.headers(),
                                 json=dict(query=question, mode="hybrid", top_k=8))
    assert response.status_code == 200, (question, response.status_code)
    result = _convert(response, "hybrid", sample.PROOF)
    refs = result["references"]
    print("compat", question, result["status"], result["retrieval_status"], len(refs))
    assert hit["status"] == result["retrieval_status"] == state and result["status"] == "ok"
    assert refs and result["answer"] == response.json()["response"]
    if answer:
        assert hit["answer"] == answer and result["answer"].startswith(answer)
        assert {(r["document_id"], r["revision"], r["anchor"], r["evidence_id"]) for r in refs} == {
            (e["document_id"], e["revision"], e["anchor"], e["evidence_id"]) for e in hit["evidence"]}
        if state == "partial":
            assert hit["warnings"] and hit["warnings"] == result["warnings"]


async def parameters(client: Any, cursor: Any) -> None:
    ports = "数据接口 GigE、镜头接口 M42"
    pixels = "水平分辨率 800 px、垂直分辨率 1 px"
    for label, answer in [
        ("有哪些接口", ports), ("分辨率", pixels), ("帧率", "帧率 参数库未收录"),
        ("触发接口", "触发接口 参数库未收录"), ("行频和帧率", "行频 1200 Hz、帧率 参数库未收录"),
        ("接口和帧率", ports + "、帧率 参数库未收录"), ("接口和分辨率", ports + "、" + pixels),
        ("数据接口和电源接口", "数据接口 GigE、电源接口 参数库未收录"),
        ("镜头接口", "镜头接口 M42"), ("数据接口", "数据接口 GigE"), ("电源接口", "电源接口 参数库未收录"),
    ]:
        await compare(client, "LAB-TEST-77 " + label, "partial" if "未收录" in answer else "ok", answer)
    for axis, value in zip("XYZ", ("0.016 mm", "0.041 mm", "参数库未收录"), strict=True):
        for suffix in (" " + axis, "的" + axis, " " + axis.lower()):
            await compare(client, "SYNTH-900" + suffix + "向分辨率", "partial" if axis == "Z" else "ok",
                          axis + "向分辨率 " + value)
    assert (await ask(client, "SYNTH-900B X向分辨率"))["status"] == "no_match"
    for q in ("LAB-TEST-77 尺寸图", "手册中相机安装位置在哪里", "案例 1 的控制器安装配图"):
        await compare(client, q, "partial" if "配图" in q else "ok")
    cursor.execute("UPDATE spec_camera3d SET z_resolution_mm=0.055 WHERE variant_id='fake_3v'")
    await compare(client, "SYNTH-900 z向分辨率", "ok", "Z向分辨率 0.055 mm")
    cursor.execute("INSERT INTO variant_interface(variant_id,kind,interface_code) VALUES ('fake_v','trigger','TTL')")
    await compare(client, "LAB-TEST-77 触发接口", "ok", "触发接口 TTL")


async def workflow(client: Any, cursor: Any, digest: str) -> None:
    await parameters(client, cursor)
    await check_text(client)
    await page_check(client, cursor)
    for prefix in ("案例 1 ", "案例1", "案例1的", "案例 1 的 "):
        for suffix in ("2D 尺寸测量", "3D 检测"):
            hit = await ask(client, prefix + suffix)
            assert hit["status"] == "no_match" and "采用依据" not in hit["answer"]
    for q in ("DEMO11-CAM 尺寸图", "LAB-TEST-99 尺寸图"):
        assert (await ask(client, q))["status"] == "no_match"
    spec = await ask(client, "LAB-TEST-77 有哪些接口")
    assert spec["status"] == "ok" and all(x in spec["answer"] for x in ("GigE", "M42"))
    assert not spec["images"] and "800 px" in (await ask(client, "LAB-TEST-77 分辨率"))["answer"]
    assert "参数库未收录" in (await ask(client, "LAB-TEST-77 帧率"))["answer"]
    q = "LAB-TEST-77 尺寸图"
    hit = await ask(client, q)
    image, = hit["images"]
    resource, = image["resources"]
    print("retrieved", resource["asset_id"], resource["revision"], hit["warnings"])
    assert resource["asset_id"] == "fake_png" and resource["shared"] and "通用示意" in str(hit["warnings"])
    key = {k: resource[k] for k in ("asset_id", "revision")}
    for chat, status in (("chat1", 200), ("chat2", 403)):
        response = await client.post("/images/read", headers=sample.headers(chat=chat), json=key)
        print("image", chat, response.status_code)
        assert response.status_code == status
        if status == 200:
            assert sha256(response.content).hexdigest() == digest
            print("digest", digest)
    assert (await ask(client, q, "chat2"))["status"] == "no_match"
    stale = dict(key, revision="dim_" + "0" * 32)
    assert (await client.post("/images/read", headers=sample.headers(), json=stale)).status_code == 403
    cursor.execute("UPDATE variant_asset SET status='retired' WHERE asset_id='fake_png'")
    assert (await client.post("/images/read", headers=sample.headers(), json=key)).status_code == 403
    print("wrong version / revoked 403")
    missing = await ask(client, q)
    assert missing["status"] == "partial" and not missing["images"] and missing["products"]
    cursor.execute("INSERT INTO variant VALUES ('fake_b','fake_p','camera','lab2','{}','approved',true,'demo11_batch')")
    assert (await ask(client, "LAB-TEST-77 有哪些接口"))["status"] == "clarify"
    cursor.execute("UPDATE variant_asset SET status='approved' WHERE asset_id='fake_png'")
    assert (await ask(client, q))["status"] == "clarify"
    chosen = await client.post("/retrieve", headers=sample.headers(), json=dict(question=q, variant_id="fake_v"))
    selected = chosen.json()["parts"][0]["result"]
    assert selected["status"] == "ok" and selected["products"][0]["variant_ids"] == ["fake_v"]
    assert selected["images"][0]["resources"][0]["revision"] == key["revision"]
    print("specified variant / restored link OK")


async def main(pack: Path, root: Path) -> None:
    service._engine()
    os.environ["WORKING_DIR"] = str(root)
    with database(pack) as credentials, closing(psycopg2.connect(**credentials["admin"])) as admin:
        admin.autocommit = True
        with admin.cursor() as cursor:
            digest = seed(cursor, root)
            with closing(psycopg2.connect(**credentials["reader"])) as conn, conn.cursor() as reader:
                reader.execute("""SELECT i.interface_code,d.notice,d.asset_id FROM vision.v_catalog c
                    JOIN vision.v_interfaces i USING(variant_id) JOIN vision.v_dimensions d USING(variant_id)
                    WHERE c.model_search=%s""", ("demo11-cam",))
                rows = reader.fetchall()
                assert {r[0] for r in rows} == {"M42", "GigE"} and len({r[2] for r in rows}) == 1
                print("demo views", rows)
                reader.execute("SELECT has_table_privilege('vision.variant','SELECT'),current_user")
                assert reader.fetchone() == (False, "zp_reader")
            connections = []

            def connect() -> Any:
                try:
                    connection = psycopg2.connect(**credentials["reader"])
                except psycopg2.Error as exc:
                    print("DB connection failed", type(exc).__name__, exc.pgcode)
                    raise
                connections.append(connection)
                return connection

            source = Published.from_postgres(connect, root, "lab")
            scopes = frozenset({"demo11_camera","demo11_case1","demo11_case10","demo11_manual","fake_3v","fake_v","fake_b","labguide"})
            async with service._client(application(source, scopes)) as client:
                await workflow(client, cursor, digest)
            assert all(conn.closed for conn in connections)
            print("closed connections", len(connections))


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        asyncio.run(main(Path(sys.argv[1]), Path(temp)))
