"""以独立进程装配正式路由，外部引擎不启动。可选传入 v1.1 快照或隔离库名称。"""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import MagicMock

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

import test_image_read as sample
import test_retrieval_service as service
from rag_service.image_access import ImageAccess
from rag_service.published import Postgres, Published, PublishedRows, SQL
from rag_service.request_context import AccessPolicy, Grant
from rag_service.retrieval_api import RetrievalAccess
from scripts.local_package import Package


def test_application(tmp_path: Path) -> None:
    subprocess.run([sys.executable, "-B", str(Path(__file__).resolve())], check=True, timeout=60,
                   cwd=ROOT, env={**os.environ, "WORKING_DIR": str(tmp_path)})


def test_read_only_parameters() -> None:
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = [{"texts": None, "images": None}]
    assert Postgres(lambda: connection)(frozenset({"guide"})) == PublishedRows((), ())
    assert cursor.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert cursor.execute.call_args_list[1].args == (SQL, ('["guide"]',))
    connection.close.assert_called_once()


def test_case_model(tmp_path: Path) -> None:
    package = Package(tmp_path, {
        "document": [dict(document_id="doc", doc_type="implemented_cases", redacted=True, status="pending", version=None)],
        "solution_case": [dict(case_id=i, document_id="doc", locator="案例 "+i, status="pending",
                               title="检查", redacted=True) for i in ("3", "30")],
        "product": [dict(model_search="xx-777", model_raw="XX-777", product_id="p")],
        "case_bom": [dict(case_id="30", line_no=2, match_status="matched", model_raw="XX-777",
                          variant_id="vv", bom_id="bb")]}, "local")
    assert package.query("案例 3 用过 XX-777 吗")["status"] == "no_match"
    assert package.query("案例 30 用过 XX-777 吗")["configuration"][0]["bom_id"] == "bb"


def fixture(root: Path) -> PublishedRows:
    buf = BytesIO()
    Image.new("RGB", (12, 8), "blue").save(buf, format="PNG")
    raw = buf.getvalue()
    (root / "fixture.png").write_bytes(raw)
    text = dict(chunk_id="part", document_id="guide", seq=1, title="相机安装手册", doc_type="manual",
                version="v1", body="相机安装位置示意见图 2，支架安装在左侧。", section_path="安装位置",
                page_from=2, brand_id=None, category_id=None, anchor="图 2", case_id=None)
    link = dict(chunk_id="part", purpose="illustration", asset_id="fixture", sha256=sha256(raw).hexdigest(),
                caption="图 2 相机安装位置", locator="第 2 页图 2", storage_key="fixture.png")
    return PublishedRows((text,), (link,))


def snapshot(path: Path) -> PublishedRows:
    views = json.loads(path.read_text("utf-8-sig"))
    records = []
    for c in views["v_chunks"]:
        src, = [s for s in views["v_chunk_sources"] if c["chunk_id"] == s["chunk_id"]]
        owners = [m for m in views["v_case_chunks"] if all(m[k] == c[k] for k in ("document_id", "chunk_id", "seq"))]
        if owners or c["doc_type"] == "manual":
            records.append(dict(c, **{"anchor": src["anchor"], "case_id": owners[0]["case_id"] if owners else None,
                                     "case_title": owners[0]["case_title"] if owners else None}))
    return PublishedRows(tuple(records), tuple(views["v_chunk_image_sources"]))


def psql(container: str, sql: str, scopes: frozenset[str]) -> Any:
    # 只在本机无端口临时库中使用只读角色。psql 的 :'var' 负责 SQL 字面量引用。
    args = ["docker", "exec", "-i", container, "psql", "-XqAt", "-U", "zp_reader", "-d", "postgres",
            "-v", "ON_ERROR_STOP=1", "-v", "allowed=" + json.dumps(sorted(scopes))]
    query = "BEGIN READ ONLY; " + sql.replace("%s", ":'allowed'") + "; ROLLBACK;"
    result = subprocess.run(args, input=query.encode(), capture_output=True, check=True, timeout=20)
    return json.loads(result.stdout)


def application(source: Published, scopes: frozenset[str]) -> Any:
    from rag_service.server import create_app

    def grant(actor: Any) -> Grant | None:
        if actor.user != "alice":
            return None
        by_chat = {"chat1": scopes - {"guide"}, "fixture": frozenset({"guide"})}
        return Grant(by_chat.get(actor.conversation, frozenset({"other"})), source.batch)

    policy = AccessPolicy("tools", lambda r: "tools" if r.headers.get("authorization") == "Bearer " + sample.PROOF
                          else None, lambda actor: Grant((scopes - {"guide"} if actor.conversation == "chat1" else frozenset({"guide"}) if actor.conversation == "fixture" else
                                                       frozenset({"other"})), source.batch) if actor.user == "alice" else None,
                          True)
    access = RetrievalAccess(policy=policy, service_key=lambda: sample.SECRET, dependencies=source.dependencies)
    return create_app(access, unified_query=True, images=ImageAccess(source))


async def ask(client: httpx.AsyncClient, question: str, chat: str = "chat1") -> dict[str, Any]:
    response = await client.post("/retrieve", headers=sample.headers(chat=chat), json={"question": question})
    data = response.json()
    print(question, response.status_code, data["status"], data.get("error_code"))
    assert response.status_code == 200 and data["parts"]
    result = data["parts"][0]["result"]
    print(result["answer"][:140], [(e["anchor"], e["page"]) for e in result["evidence"]], len(result["images"]))
    return result


async def check_file(client: httpx.AsyncClient, source: Published, current: list[PublishedRows]) -> None:
    question = "相机安装手册的安装位置配图"
    hit = await ask(client, question, "fixture")
    image, = hit["images"]
    ref, = image["resources"]
    body = {k: ref[k] for k in ("asset_id", "revision")}
    for chat, status in (("fixture", 200), ("chat2", 403), ("chat1", 403)):
        response = await client.post("/images/read", headers=sample.headers(chat=chat), json=body)
        print(chat, response.status_code)
        assert response.status_code == status
        if status == 200:
            digest = sha256(response.content).hexdigest()
            assert response.headers["content-type"] == "image/png" and digest == sha256((source.root / "fixture.png").read_bytes()).hexdigest()
            print("PNG", digest)
    stale = await client.post("/images/read", headers=sample.headers(chat="fixture"), json=dict(body, revision="0"*64))
    assert stale.status_code == 403
    original = current[0]
    current[0] = PublishedRows(original.texts, ())
    revoked = await client.post("/images/read", headers=sample.headers(chat="fixture"), json=body)
    assert revoked.status_code == 403
    current[0] = original
    (source.root / "fixture.png").write_bytes(b"changed")
    changed = await client.post("/images/read", headers=sample.headers(chat="fixture"), json=body)
    assert changed.status_code == 503
    print("stale/revoked/changed", stale.status_code, revoked.status_code, changed.status_code)


async def check_text(client: httpx.AsyncClient) -> None:
    for q, expected in (("手册中相机安装位置在哪里", "demo11_m"), ("案例 1 的控制器安装要检查什么", "demo11_a"),
                        ("案例 10 要核对什么接口", "demo11_b"), ("相机安装手册的安装位置配图", "demo11_m"),
                        ("案例 1 的控制器安装配图", "demo11_a"), ("案例 10 的相机接口配图", "demo11_b")):
        hit = await ask(client, q)
        assert [f["fragment_id"] for f in hit["fragments"]] == [expected] and not hit["images"]
        assert hit["status"] == ("partial" if "配图" in q else "ok")
        assert hit["evidence"][0]["quote"] == hit["fragments"][0]["excerpt"]
    for q in ("案例 1 用过 LC-DC48320-2T 吗", "案例 4 用过 LC-DC48320-2T 吗", "案例 100 的控制器安装要检查什么"):
        assert (await ask(client, q))["status"] == "no_match"
    assert not (await ask(client, "案例 10 要核对什么接口", "chat2"))["fragments"]


async def run(root: Path) -> None:
    service._engine()
    synth = fixture(root)
    current = [synth]
    scopes = frozenset({"guide", "demo11_case1", "demo11_case10", "demo11_manual"})

    def fetch(allowed: frozenset[str]) -> PublishedRows:
        if len(sys.argv) > 2:
            real = PublishedRows.parse(psql(sys.argv[2], SQL, allowed))
            return PublishedRows(real.texts + current[0].texts, real.images + current[0].images)
        return current[0]

    if len(sys.argv) > 2:
        sql_rows = PublishedRows.parse(psql(sys.argv[2], SQL, scopes))
        compare = snapshot(Path(sys.argv[1]))
        assert {(x["chunk_id"], x["seq"], x["body"], x["anchor"]) for x in sql_rows.texts} == {
            (x["chunk_id"], x["seq"], x["body"], x["anchor"]) for x in compare.texts}
        assert not sql_rows.images
    if len(sys.argv) == 2:
        sample_rows = snapshot(Path(sys.argv[1]))
        current[0] = PublishedRows(sample_rows.texts + synth.texts, sample_rows.images + synth.images)
    source = Published(fetch, root, "lab")
    app = application(source, scopes)
    async with service._client(app) as client:
        if len(sys.argv) > 1:
            await check_text(client)
        await check_file(client, source, current)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        os.environ["WORKING_DIR"] = tmp
        asyncio.run(run(Path(tmp)))
