"""仅从模拟发布视图生成本机静态验收页。"""
import argparse
import asyncio
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from secrets import token_hex
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from rag_service.image_access import ImageAccess, ImageKey, MemoryImages, Permission, Version
from rag_service.image_read_api import create_image_router
from rag_service.request_context import AccessPolicy, Grant
from rag_service.retrieval_api import RetrievalAccess

Row = dict[str, Any]


@dataclass(frozen=True)
class Target:
    ident: str
    question: str
    title: str
    answer: str
    source: str
    links: list[Row]


@dataclass
class Demo:
    views: dict[str, list[Row]]

    def rows(self, view: str, **keys: Any) -> list[Row]:
        return [r for r in self.views["v_" + view] if all(r[k] == v for k, v in keys.items())]

    def product(self, model: str) -> Target:
        product, = self.rows("catalog", model_search=model.casefold())
        vid = product["variant_id"]
        ports = {r["kind"]: r["interface_code"] for r in self.rows("interfaces", variant_id=vid)}
        links = self.rows("dimensions", variant_id=vid)
        return Target(vid, f"{model} 有哪些接口？查看尺寸图", product["model_raw"],
                      f"镜头接口 {ports['mount']}　·　数据接口 {ports['data']}",
                      f"产品规格　{vid}　/　{product['name_zh']}", links)

    def text(self, ident: str, case: bool) -> Target:
        if case:
            row, = self.rows("cases", case_id=ident)
            mapping, = self.rows("case_chunks", case_id=ident)
            chunk, = self.rows("chunks", chunk_id=mapping["chunk_id"], document_id=mapping["document_id"],
                               seq=mapping["seq"], version=mapping["version"])
            links = self.rows("case_image_sources", case_id=ident)
            title = row["title"]
            question = f"{title}，需要核对什么？"
        else:
            chunk, = self.rows("chunks", doc_type="manual", chunk_id=ident)
            links = self.rows("chunk_image_sources", chunk_id=ident)
            title = chunk["title"].replace("【模拟】", "")
            question = f"查看{title}第 {chunk['page_from']} 页的插图"
        src, = self.rows("chunk_sources", **{k: chunk[k] for k in (
            "chunk_id", "document_id", "version", "seq", "page_from")})
        source = f"{src['document_id']}　/　{src['version']}　/　第 {src['page_from']} 页　/　{src['anchor']}"
        return Target(ident, question, title, chunk["body"].removeprefix("【测试】"),
                      source + "　/　" + chunk["chunk_id"], links)

    def targets(self, model: str) -> list[Target]:
        return [self.product(model), *(self.text(c["chunk_id"], False) for c in self.rows("chunks", doc_type="manual")),
                *(self.text(c["case_id"], True) for c in self.rows("cases"))]

    def storage(self, root: Path, target: Target) -> MemoryImages:
        rights, files = {}, {}
        for link in target.links:
            info, = self.rows("image_info", asset_id=link["asset_id"])
            if any(info[k] != link[k] for k in info.keys() & link.keys()):
                raise ValueError("图片关联元数据冲突")
            if info["format"] != "PNG" or info["purpose"] != "dimension":
                raise ValueError("非演示尺寸图")
            relative = Path(info["storage_key"])
            if relative.anchor or ".." in relative.parts or ":" in str(relative):
                raise ValueError("图片路径异常")
            path = (root / relative).resolve(strict=True)
            if not path.is_relative_to(root.resolve()):
                raise ValueError("图片超出联调包")
            key = image_key(info)
            version = Version(**key.model_dump(), digest=info["sha256"], kind=info["purpose"],
                              media_type="image/png", availability="ready", quality="normal",
                              shared=link.get("is_shared", False))
            rights[key] = (Permission(resource=version, scope=target.ident, batch="demo11", user="viewer",
                                      conversation="preview", active=True, link_id=link.get("link_id", target.ident),
                                      evidence_id=target.ident, verification="verified", displayable=True),)
            files["demo11", key] = path.read_bytes()
        return MemoryImages(rights, files)


def image_key(info: Row) -> ImageKey:
    return ImageKey(asset_id=info["asset_id"], revision=info["sha256"])


async def authorized(demo: Demo, target: Target, store: MemoryImages) -> dict[str, bytes]:
    secret, proof = token_hex(), token_hex()
    policy = AccessPolicy("demo", lambda r: "demo" if r.headers.get("authorization") == "Bearer " + proof else None,
                          lambda actor: Grant(frozenset({target.ident}), "demo11"), True)
    access = RetrievalAccess(service_key=lambda: secret, policy=policy, audit=lambda event: None)
    app = FastAPI()
    app.include_router(create_image_router(access, ImageAccess(store)))
    images = {}
    allowed = {link["asset_id"] for link in target.links}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://asgi.invalid") as client:
        for info in demo.rows("image_info"):
            for chat in ("preview", "other"):
                headers = {"X-API-Key": secret, "Authorization": "Bearer " + proof, "X-Vision-User": "viewer",
                           "X-Vision-Conversation": chat, "X-Vision-Delegation": "v1." + uuid4().hex}
                response = await client.post("/images/read", headers=headers, json=image_key(info).model_dump())
                expected = chat == "preview" and info["asset_id"] in allowed
                print(target.ident, info["asset_id"], chat, response.status_code)
                if response.status_code != (200 if expected else 403):
                    raise RuntimeError("授权读取状态异常")
                if expected:
                    if response.headers["content-type"] != "image/png" or sha256(response.content).hexdigest() != info["sha256"]:
                        raise ValueError("返回内容核验失败")
                    images[info["asset_id"]] = response.content
    return images


def card(index: int, target: Target, images: dict[str, bytes]) -> str:
    figures = []
    for link in target.links:
        aid = link["asset_id"]
        data = b64encode(images[aid]).decode("ascii")
        label = link.get("notice") or link.get("caption") or "尺寸图"
        figures.append(f'<figure><img alt="{escape(label)}" src="data:image/png;base64,{data}"></figure>'
                       f'<p>{escape(link.get("locator", ""))}　{escape(label)}</p>'
                       f'<details><summary>图片来源与校验值</summary>{escape(aid)} · dimension<br>'
                       f'SHA-256　{sha256(images[aid]).hexdigest()}</details>')
    media = "".join(figures) or '<figure class="empty">当前案例没有获准展示的图片</figure><p>仅展示本案例的文字依据。</p>'
    state = "图片已核验" if figures else "仅原文"
    return f"""<article><header><b>0{index}</b> {escape(target.question)}<span>{state}</span></header>
    <h2>{escape(target.title)}</h2><strong>{escape(target.answer)}</strong>{media}
    <footer>{escape(target.source)}</footer></article>"""


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f1f5f8;color:#152c41;font:15px/1.55 "Microsoft YaHei",sans-serif}
main{max-width:1380px;margin:auto;padding:32px 4%}h1{margin:0;font-size:29px}small{color:#086961;letter-spacing:2px}
aside{margin:10px 0 20px;color:#805013}section{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}
article{display:flex;flex-direction:column;background:white;border:1px solid #dce5eb;border-radius:14px;padding:20px}
header,footer,details{color:#51657a;font-size:13px}b{color:#08786b;margin-right:8px}span{float:right;color:#006758;
background:#e2f6ef;border-radius:6px;padding:2px 8px}h2{font-size:21px;margin:14px 0 4px}
figure{margin:14px 0 0;height:215px;display:grid;place-items:center;border:1px solid #e0e8ee;border-radius:8px}
img{width:100%;height:210px;object-fit:contain}.empty{background:#f7f9fb;color:#627586;border-style:dashed}
p{margin:8px 0;font-size:14px}details{overflow-wrap:anywhere;margin-bottom:8px}summary{cursor:pointer}
footer{margin-top:auto;border-top:1px solid #e7edf1;padding-top:10px;overflow-wrap:anywhere}
@media(max-width:850px){section{grid-template-columns:1fr}span{float:none;display:inline-block}}
"""


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("model")
    args = parser.parse_args()
    folder = args.folder.resolve()
    root = folder / "ZP-W2-02-v1.1"
    demo = Demo(json.loads((folder / "v1.1-验收快照/demo-views.json").read_text("utf-8-sig")))
    cards = []
    for index, target in enumerate(demo.targets(args.model), 1):
        images = await authorized(demo, target, demo.storage(root, target))
        cards.append(card(index, target, images))
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src data:;style-src 'unsafe-inline'">
    <title>机器视觉 · 图文检索验收</title><style>{STYLE}</style><main>
    <small>机器视觉知识库　/　V1.1</small><h1>图文检索验收</h1>
    <aside>仅模拟展示，手册及案例使用尺寸图替身。仅限本机核查，禁止采购。生成时已鉴权，打开时不再验证身份。</aside>
    <section>{''.join(cards)}</section></main></html>"""
    (folder / "v1.1-图文验收.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
