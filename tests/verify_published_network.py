"""仅在独立进程运行。复用一次性 PostgreSQL 和两个真实 Uvicorn 监听。"""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from uuid import uuid4
from typing import Any, Iterator

import httpx
import psycopg2
import uvicorn

from verify_published_postgres import database, seed, service
from scripts.smoke_mcp import _result, call_tool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp_server"))
Q = "LAB-TEST-77 有哪些接口"


@contextmanager
def listen(app: Any) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("监听未启动")
                time.sleep(0.02)
            yield "http://%s:%s" % sock.getsockname()
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()


def configure(root: Path, reader: dict[str, Any]) -> None:
    os.environ.pop("DATABASE_URL", None)
    for name in ("MCP_API_KEY", "VISION_MCP_IDENTITY_KEY", "VISION_RAG_TOKEN", "VISION_MCP_TOKEN", "LIGHTRAG_API_KEY"):
        os.environ[name] = secrets.token_hex(32)
    grants = root / "grants.json"
    grants.write_text(json.dumps([
        dict(user="alice", conversation="chat1", scopes=["fake_v", "fake_b", "fake_3v",
                                                        "demo11_manual", "demo11_case1"]),
        dict(user="alice", conversation="chat2", scopes=["other"]),
    ]), encoding="utf8")
    os.environ.update(VISION_GRANTS_FILE=str(grants), VISION_BATCH="lab", VISION_IMAGE_ROOT=str(root),
                      VISION_READ_DSN=psycopg2.extensions.make_dsn(**reader), FASTMCP_CHECK_FOR_UPDATES="off",
                      NO_PROXY="127.0.0.1,localhost")


def identity(chat: str, gateway: bool = False) -> dict[str, str]:
    token = os.environ["VISION_MCP_TOKEN" if gateway else "VISION_RAG_TOKEN"]
    fields = {"Authorization": "Bearer " + token, "X-Vision-User": "alice"}
    if chat:
        fields["X-Vision-Conversation"] = chat
    if gateway:
        fields.update({"X-Api-Key": os.environ["MCP_API_KEY"], "X-User-Email": "lab@example.invalid",
                       "X-Vision-Identity-Key": os.environ["VISION_MCP_IDENTITY_KEY"]})
    else:
        fields["X-Vision-Delegation"] = "v1." + uuid4().hex
        fields["X-API-Key"] = os.environ["LIGHTRAG_API_KEY"]
    return fields


def tool(client: httpx.Client, question: str, chat: str = "chat1", image: bool = False) -> dict[str, Any]:
    statuses = []

    def send(url: str, *, method: str, headers: dict[str, str], body: dict[str, Any],
             timeout: float = 15) -> tuple[int, dict[str, str], bytes]:
        res = client.request(method, url, headers=headers | identity(chat, True), json=body, timeout=timeout)
        statuses.append(res.status_code)
        if image and body["method"] == "tools/call":
            raw = _result(res.content, "tools/call", 2)
            manifest = json.loads(raw["content"][0]["text"].split("VISION_IMAGES:")[1])
            keys = ("asset_id", "revision")
            assert [[i[k] for k in keys] for i in manifest["images"]] == [
                [i[k] for k in keys] for i in raw["structuredContent"]["display"]]
        return res.status_code, dict(res.headers), res.content

    args = {"question": question}
    name = "search_vision_images" if image else "search_knowledge_graph"
    result = call_tool("/mcp", name, {"request": args} if image else args, send)
    assert statuses == [200, 202, 200]
    print(name, chat or "absent", result.get("retrieval_status", result["status"]),
          result.get("answer", "")[:110], len(result.get("references", [])), len(result.get("display", [])))
    return result


def answers(client: httpx.Client) -> None:
    for question, state, values in [
        (Q, "ok", ["GigE", "M42"]),
        ("LAB-TEST-77 数据和镜头接口", "ok", ["GigE", "M42"]),
        ("LAB-TEST-77数据和镜头接口", "ok", ["GigE", "M42"]),
        ("LAB-TEST-77数据和电源接口", "partial", ["GigE", "电源接口 参数库未收录"]),
        ("SYNTH-900 X 向和 Y 向分辨率", "ok", ["0.016 mm", "0.041 mm"]),
        ("SYNTH-900的X向以及Y向分辨率", "ok", ["0.016 mm", "0.041 mm"]),
        ("SYNTH-900 X向和Y向分辨率分别是多少？", "ok", ["0.016 mm", "0.041 mm"]),
        ("LAB-TEST-77 数据和电源接口分别是什么？", "partial", ["GigE", "电源接口 参数库未收录"]),
        ("LAB-TEST-77 行频和帧率", "partial", ["1200 Hz", "帧率 参数库未收录"]),
        ("手册中相机安装位置在哪里", "ok", ["安装"]),
        ("案例 1 的控制器安装要检查什么", "ok", ["控制器"]),
        ("SYNTH-900的X向和Y向分辨率", "ok", ["0.016 mm", "0.041 mm"]),
        ("SYNTH-900 的X、Y、Z向分辨率", "partial", ["0.016 mm", "0.041 mm", "Z向分辨率 参数库未收录"]),
        ("LAB-TEST-77 数据和电源接口", "partial", ["GigE", "电源接口 参数库未收录"]),
    ]:
        reply = tool(client, question)
        assert reply["retrieval_status"] == state and reply["references"]
        assert all(v in reply["answer"] for v in values)
        if "电源" in question:
            assert "M42" not in reply["answer"]
    assert tool(client, Q, "chat2")["retrieval_status"] == "no_match"
    assert tool(client, Q, "")["error_code"] == "access_denied"


def images(client: httpx.Client, rag: httpx.Client, cursor: Any, digest: str) -> None:
    question = "LAB-TEST-77 尺寸图"
    item, = tool(client, question, image=True)["display"]
    assert not tool(client, question, "chat2", True)["display"]
    body = {k: item[k] for k in ("asset_id", "revision")}
    for chat, expected in (("chat1", 200), ("chat2", 403), ("", 403)):
        response = rag.post("/images/read", json=body, headers=identity(chat))
        assert response.status_code == expected
        if expected == 200:
            assert sha256(response.content).hexdigest() == digest
            print("PNG", digest)
    cursor.execute("UPDATE vision.variant_asset SET status='retired' WHERE asset_id=%s", (item["asset_id"],))
    assert rag.post("/images/read", json=body, headers=identity("chat1")).status_code == 403
    print("image 200/403/403/revoked 403")


def selection(client: httpx.Client, rag: httpx.Client, cursor: Any) -> None:
    cursor.execute("INSERT INTO variant VALUES ('fake_b','fake_p','camera','lab2','{}','approved',true,'demo11_batch')")
    result = tool(client, Q)
    assert result["status"] == "clarify" and "variant_id" in result["missing_fields"]
    choice = result["answer"].split("（数据接口 GigE")[0].split("；")[-1].split("：")[-1]
    assert choice == "fake_v"
    selected = tool(client, Q + "【规格ID=" + choice + "】")
    assert selected["retrieval_status"] == "ok" and "GigE" in selected["answer"]
    assert {r["anchor"] for r in selected["references"]} == {"product_id=fake_p", "variant_id=" + choice}
    for extra, expected in [({}, "ok"), (dict(model="LAB-TEST-77"), "ok"),
                            (dict(model="SYNTH-900"), "clarify"), (dict(variant_id="fake_3v"), "no_match")]:
        reply = rag.post("/retrieve", json=dict(question=Q, variant_id=choice) | extra, headers=identity("chat1"))
        data = reply.json()
        assert reply.status_code == 200 and data["status"] == expected, (reply.status_code, data["status"])
        if expected == "ok":
            assert data["parts"][0]["result"]["products"][0]["variant_ids"] == [choice]
        else:
            assert "GigE" not in reply.text
    other = tool(client, Q + "【规格ID=fake_b】")
    assert other["retrieval_status"] == "partial" and "GigE" not in other["answer"]
    assert tool(client, Q + "【规格ID=fake_3v】")["retrieval_status"] == "no_match"
    assert tool(client, Q + "【规格ID=fake_v】【规格ID=fake_b】")["error_code"] == "invalid_request"
    assert tool(client, Q + "【规格ID=fake_v】", "chat2")["retrieval_status"] == "no_match"


def run(root: Path, pack: Path) -> None:
    service._engine()
    from rag_service.published_start import create
    with database(pack) as config, closing(psycopg2.connect(**config["admin"])) as admin:
        admin.autocommit = True
        configure(root, config["reader"])
        with admin.cursor() as cursor:
            digest = seed(cursor, root)
            with listen(create()) as base, httpx.Client(base_url=base, trust_env=False) as rag:
                os.environ["LIGHTRAG_BASE_URL"] = base
                import server
                with listen(server.published_app()) as url, httpx.Client(base_url=url, trust_env=False) as client:
                    answers(client)
                    images(client, rag, cursor, digest)
                    selection(client, rag, cursor)
    print("network OK")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(Path(temp), Path(sys.argv[1]))
