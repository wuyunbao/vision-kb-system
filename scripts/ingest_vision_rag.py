#!/usr/bin/env python3
"""从 PostgreSQL vision 视图批量、幂等、可断点续传导入 LightRAG 知识图谱脚本。

支持两种零冲突导入通道：
1. --mode kg-rules：将 vision.v_active_rules 与高置信度 vision.accessory_relation 通过 /kg/custom 零误差三元组入图（0 LLM Token 消耗）；
2. --mode chunks：将 vision.v_chunks（手册/FAQ/选型规则/落地案例）按 doc_type 分批注入 /documents/text，记录断点 checkpoint 文件避免重复消费 Token。

示例：
    python3 scripts/ingest_vision_rag.py --mode kg-rules
    python3 scripts/ingest_vision_rag.py --mode chunks --doc-types faq,selection_rules,implemented_cases --max-docs 10
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def rag_post(base_url: str, endpoint: str, api_key: str, payload: dict[str, Any], timeout: float = 180.0) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{endpoint}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ingest_kg_rules(db_url: str, rag_url: str, api_key: str, max_accessories: int) -> None:
    """零 LLM Token 注入兼容规则与高置信度设备配件关联三元组。"""
    engine = create_engine(db_url, pool_pre_ping=True)
    with engine.connect() as conn:
        rules = conn.execute(
            text("SELECT rule_id, rule_type, subject_type, object_type, description, missing_action FROM vision.v_active_rules")
        ).mappings().all()
        accs = conn.execute(
            text(
                "SELECT r.relation_id, sb.name_zh || '/' || sb.name_en AS src_brand, sp.model_raw AS src_model, "
                "r.relation_type, r.target_raw, COALESCE(tp.model_raw, '') AS tgt_model, r.evidence "
                "FROM vision.accessory_relation r "
                "JOIN vision.variant sv ON sv.variant_id = r.source_variant_id "
                "JOIN vision.product sp ON sp.product_id = sv.product_id "
                "JOIN vision.brand sb ON sb.brand_id = sp.brand_id "
                "LEFT JOIN vision.product tp ON tp.product_id = r.target_product_id "
                "WHERE r.match_status IN ('verified', 'exact', 'series') "
                "ORDER BY CASE r.match_status WHEN 'verified' THEN 0 WHEN 'exact' THEN 1 ELSE 2 END, r.relation_id "
                "LIMIT :lim"
            ),
            {"lim": max_accessories},
        ).mappings().all()

    chunks, entities, rels = [], [], []
    seen_ent: set[str] = set()

    def add_entity(name: str, etype: str, desc: str, sid: str) -> None:
        if name not in seen_ent:
            seen_ent.add(name)
            entities.append({"entity_name": name, "entity_type": etype, "description": desc, "source_id": sid, "file_path": "vision_db_rules.json"})

    for r in rules:
        sid = f"rule-{r['rule_id']}"
        src, tgt = str(r["subject_type"]), str(r["object_type"])
        desc = f"[{r['rule_type']}] {r['description']}（缺项处理：{r['missing_action']}）"
        chunks.append({"content": f"兼容互斥规则：{src} 与 {tgt} -> {desc}", "source_id": sid, "file_path": "vision_db_rules.json"})
        add_entity(src, "硬件品类", f"机器视觉硬件主体类别：{src}", sid)
        add_entity(tgt, "硬件品类", f"机器视觉配套客体类别：{tgt}", sid)
        rels.append({"src_id": src, "tgt_id": tgt, "description": desc, "keywords": f"兼容规则,{r['rule_type']}", "weight": 1.0, "source_id": sid, "file_path": "vision_db_rules.json"})

    for a in accs:
        sid = f"acc-{a['relation_id']}"
        src = f"{a['src_brand']} {a['src_model']}"
        tgt = str(a["tgt_model"] or a["target_raw"])[:80]
        desc = f"{src} 配件关系（{a['relation_type']}）：{a['target_raw']}（依据：{a['evidence']}）"
        chunks.append({"content": desc, "source_id": sid, "file_path": "vision_db_accessories.json"})
        add_entity(src, "硬件型号", f"参数库标准型号：{src}", sid)
        add_entity(tgt, "配套配件", f"配套目标：{a['target_raw']}", sid)
        rels.append({"src_id": src, "tgt_id": tgt, "description": desc, "keywords": f"配件关联,{a['relation_type']}", "weight": 1.0, "source_id": sid, "file_path": "vision_db_accessories.json"})

    res = rag_post(rag_url, "/kg/custom", api_key, {"chunks": chunks, "entities": entities, "relationships": rels})
    print(f"[kg-rules OK] rules={len(rules)}, accessories={len(accs)} -> {res}")


def ingest_chunks(db_url: str, rag_url: str, api_key: str, doc_types: list[str], max_docs: int, checkpoint: Path) -> None:
    """按文档分批聚合 vision.v_chunks 幂等灌入 LightRAG（断点续传）。"""
    done_ids: set[str] = set()
    if checkpoint.is_file():
        done_ids = set(json.loads(checkpoint.read_text(encoding="utf-8")))

    engine = create_engine(db_url, pool_pre_ping=True)
    with engine.connect() as conn:
        docs = conn.execute(
            text(
                "SELECT document_id, title, doc_type, COUNT(*) AS chunk_cnt "
                "FROM vision.v_chunks WHERE doc_type = ANY(:dtypes) "
                "GROUP BY document_id, title, doc_type ORDER BY chunk_cnt ASC"
            ),
            {"dtypes": doc_types},
        ).mappings().all()

        processed = 0
        for d in docs:
            doc_id = str(d["document_id"])
            if doc_id in done_ids:
                continue
            if processed >= max_docs:
                break
            rows = conn.execute(
                text(
                    "SELECT seq, section_path, page_from, body, question, answer "
                    "FROM vision.v_chunks WHERE document_id = :did ORDER BY seq"
                ),
                {"did": doc_id},
            ).mappings().all()
            sections = [f"# {d['title']} ({d['doc_type']})\n"]
            for row in rows:
                loc = f"[p.{row['page_from']}]" if row["page_from"] else ""
                sec = f"## {row['section_path']} {loc}".strip() if row["section_path"] else loc
                if row["question"] and row["answer"]:
                    sections.append(f"{sec}\n问：{row['question']}\n答：{row['answer']}")
                else:
                    sections.append(f"{sec}\n{row['body']}")
            full_text = "\n\n".join(sections)[:30000]
            file_source = f"{d['doc_type']}/{d['title']}"
            res = rag_post(rag_url, "/documents/text", api_key, {"text": full_text, "file_source": file_source})
            print(f"[chunks OK] {file_source} ({len(rows)} chunks, {len(full_text)} chars) -> {res}")
            done_ids.add(doc_id)
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            checkpoint.write_text(json.dumps(sorted(done_ids), ensure_ascii=False, indent=2), encoding="utf-8")
            processed += 1
    print(f"本次完成 {processed} 份文档入图，累计已完成 {len(done_ids)} 份（checkpoint={checkpoint}）")


def main() -> int:
    env = load_env(ROOT_DIR / ".env")
    default_db = os.getenv("DATABASE_URL") or (
        f"postgresql+psycopg2://{env.get('POSTGRES_USER', 'visionkb')}:{env.get('POSTGRES_PASSWORD', '')}"
        f"@127.0.0.1:{env.get('POSTGRES_PORT', '5432')}/{env.get('POSTGRES_DB', 'vision_kb')}"
    )
    parser = argparse.ArgumentParser(description="PostgreSQL vision 视图 -> LightRAG 批量入图工具")
    parser.add_argument("--mode", choices=("kg-rules", "chunks"), default="kg-rules")
    parser.add_argument("--doc-types", default="faq,selection_rules,implemented_cases,knowledge")
    parser.add_argument("--max-docs", type=int, default=5)
    parser.add_argument("--max-accessories", type=int, default=200)
    parser.add_argument(
        "--rag-url",
        default=os.getenv("LIGHTRAG_BASE_URL") or f"http://127.0.0.1:{env.get('LIGHTRAG_PORT', '9621')}",
    )
    parser.add_argument("--checkpoint", type=Path, default=ROOT_DIR / "volumes/lightrag/ingested_docs.json")
    args = parser.parse_args()

    api_key = os.getenv("LIGHTRAG_API_KEY") or env.get("LIGHTRAG_API_KEY", "")
    if args.mode == "kg-rules":
        ingest_kg_rules(default_db, args.rag_url, api_key, args.max_accessories)
    else:
        dtypes = [x.strip() for x in args.doc_types.split(",") if x.strip()]
        ingest_chunks(default_db, args.rag_url, api_key, dtypes, args.max_docs, args.checkpoint)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
