"""LightRAG 1.5.8 离线实验。仅执行 python -I -B scripts/probe_lightrag.py。"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from typing import Any

MODES = ("local", "global", "hybrid", "naive", "mix")
DOCS = ("Alpha calibration MARK_A amber.", "Beta calibration MARK_B blue.",
        "Restricted calibration MARK_C cyan.", "Other MARK_D apple.")
CALLS: list[list[str]] = []


def emit(tag: str, value: object) -> None:
    print(json.dumps([tag, value], default=scalar, ensure_ascii=True), flush=True)


def scalar(value: Any) -> Any:
    return value.item() if type(value).__module__ == "numpy" else str(value)


def guard(event: str, args: tuple[Any, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen", "os.system"}:
        raise PermissionError(event)


class Characters:
    def encode(self, content: str, **kwargs: Any) -> list[int]:
        return list(map(ord, content))

    def decode(self, tokens: list[int]) -> str:
        return "".join(map(chr, tokens))


async def embed(texts: list[str], **kwargs: Any) -> Any:
    import numpy as np
    vectors = {"MARK_A": [0.6, 0.8, 0], "MARK_B": [0.8, 0.6, 0],
               "MARK_D": [0, 1, 0], "ABSENT": [0, 0, 1]}
    return np.array([next((v for k, v in vectors.items() if k in t), [1, 0, 0])
                     for t in texts], dtype=np.float32)


def markers(text: str) -> list[str]:
    return [k for k in ("MARK_A", "MARK_B", "MARK_C", "MARK_D") if k in text]


async def llm(prompt: str, system_prompt: str | None = None, **kwargs: Any) -> str:
    system = system_prompt or ""
    if "<|#|>" in system + prompt:
        return "entity<|#|>Fixture<|#|>Task<|#|>Synthetic calibration\n<|COMPLETE|>"
    if kwargs.get("keyword_extraction") or "high_level_keywords" in system + prompt:
        return json.dumps(dict(high_level_keywords=["calibration"], low_level_keywords=["Fixture"]))
    CALLS.append(markers(system + prompt))
    return "CONTROLLED_REPLY"


def engine(space: str, threshold: float = 0.2) -> Any:
    from lightrag import LightRAG
    from lightrag.utils import EmbeddingFunc, Tokenizer
    return LightRAG(working_dir=str(Path.cwd() / "storage"), workspace=space,
                    tokenizer=Tokenizer("characters", Characters()),
                    embedding_func=EmbeddingFunc(embedding_dim=3, max_token_size=8192, func=embed,
                                                 model_name="synthetic"),
                    llm_model_func=llm, llm_model_name="synthetic", enable_llm_cache=False,
                    entity_extract_max_gleaning=0, chunk_token_size=700, chunk_overlap_token_size=100,
                    addon_params={"language": "Chinese"}, cosine_better_than_threshold=threshold)


def signatures(rag: Any) -> None:
    from lightrag import LightRAG, QueryParam
    from lightrag.utils import EmbeddingFunc
    emit("versions", {k: version(k) for k in ("lightrag-hku", "pydantic", "networkx",
                                              "nano-vectordb", "numpy", "tiktoken")})
    for item in (LightRAG, QueryParam, EmbeddingFunc):
        emit(item.__name__, str(inspect.signature(item)))
    for name in ("initialize_storages", "finalize_storages", "ainsert", "ainsert_custom_kg",
                 "aquery", "aquery_data", "aquery_llm", "get_entity_info", "get_relation_info",
                 "aget_docs_by_ids", "aget_docs_by_track_id", "get_knowledge_graph"):
        emit(name, str(inspect.signature(getattr(rag, name))))
    for name in ("ids", "document_ids", "chunk_ids", "brand_filter", "metadata_filter", "min_score",
                 "cosine_better_than_threshold", "workspace"):
        try:
            QueryParam(**{name: ["A"]})
            emit("accepted", name)
        except TypeError:
            emit("rejected", name)


def params(mode: str, k: int = 1, refs: bool = True, absent: bool = False) -> Any:
    from lightrag import QueryParam
    return QueryParam(mode=mode, top_k=k, chunk_top_k=k, include_references=refs,
                      hl_keywords=["ABSENT" if absent else "calibration"],
                      ll_keywords=["ABSENT" if absent else "Fixture"],
                      user_prompt="Only authorized brand Alpha", enable_rerank=False)


async def write_text(rag: Any) -> None:
    for name, content, file in zip(("A1", "B1", "C1", "D1", "A2", "copy", "A1"),
                                   (*DOCS, DOCS[0] + " revision2", DOCS[0], DOCS[0]),
                                   ("same.txt", "same.txt", "c.txt", "d.txt", "rev.txt", "copy.txt", "same.txt")):
        track = await rag.ainsert(content, ids=[name], file_paths=[file])
        status = await rag.aget_docs_by_track_id(track)
        emit("insert", [name, track, status])
    emit("docs", await rag.aget_docs_by_ids(["A1", "B1", "C1", "D1", "A2", "copy"]))


async def inspect_chunks(rag: Any) -> None:
    rows = await rag.chunks_vdb.query("calibration", top_k=12)
    emit("vector", rows)
    for row in rows:
        emit("chunk", await rag.text_chunks.get_by_id(row["id"]))


NODES = {"Plan": "Solution", "Locate": "Task", "Inspect": "Task", "Desk": "Station",
         "Left": "EquipmentSlot", "Right": "EquipmentSlot", "Lens": "EquipmentSlot",
         "Alpha": "Model", "Beta": "Model", "Photo": "Image", "Proof": "Evidence", "Guide": "Document"}
EDGES = ("Plan HAS_TASK Inspect", "Plan HAS_STATION Desk", "Desk EXECUTES Inspect",
         "Desk USES_SLOT Left", "Left CONTRIBUTES_TO Locate", "Left CONTRIBUTES_TO Inspect",
         "Left SELECTS Alpha", "Right SELECTS Alpha", "Left PAIRED_WITH Lens",
         "Inspect DEPENDS_ON Locate", "Alpha CANDIDATE_WITH Beta",
         "Photo DEPICTS Alpha", "Proof EXTRACTED_FROM Guide")


async def inject(rag: Any, alias: str, lines: tuple[str, ...], text: str, nodes: bool = False) -> None:
    meta = dict(source_id=alias, file_path=alias + ".txt")
    entities = [dict(entity_name=n, entity_type=t, description=n + " calibration", **meta)
                for n, t in NODES.items()] if nodes else []
    relations = []
    for line in lines:
        src, predicate, tgt = line.split()
        edge = dict(src_id=src, tgt_id=tgt, keywords=predicate, description=line + " " + alias,
                    weight=1.0, **meta)
        if predicate == "CONTRIBUTES_TO":
            edge.update(station_id="Desk", region_ids=["Front"], role="Capture", trigger_condition="Pulse")
        relations.append(edge)
    await rag.ainsert_custom_kg(dict(chunks=[dict(content=text, **meta)], entities=entities,
                                    relationships=relations), full_doc_id="doc-" + alias)


async def snapshot(rag: Any, stage: str) -> None:
    emit(stage, await rag.chunk_entity_relation_graph.get_all_edges())
    emit("labels", await rag.get_graph_labels())
    subgraph = await rag.get_knowledge_graph("Left", max_depth=1, max_nodes=20)
    emit("subgraph", [len(subgraph.nodes), len(subgraph.edges)])
    emit("node", await rag.get_entity_info("Left"))
    for pair in ("Inspect Locate", "Locate Inspect", "Alpha Beta", "Left Inspect"):
        emit(pair, await rag.get_relation_info(*pair.split()))


async def graph(rag: Any) -> None:
    await inject(rag, "g1", EDGES, "MARK_A fixture facts.", True)
    await snapshot(rag, "before")
    await inject(rag, "g1", EDGES, "MARK_A fixture facts.", True)
    await snapshot(rag, "duplicate")
    await inject(rag, "g2", ("Left SELECTS Alpha", "Locate DEPENDS_ON Inspect",
                              "Alpha EXCLUDES Beta"), "MARK_B inverse facts.")
    await snapshot(rag, "changed")
    await inject(rag, "g3", ("Right SELECTS Alpha",), "MARK_A fixture facts.")
    await inject(rag, "g4", ("Right SELECTS Beta",), "MARK_B revised assignment.")
    await snapshot(rag, "new_version")


async def matrix(rag: Any) -> None:
    from lightrag import QueryParam
    for mode in MODES:
        for k, refs, absent in [(1, True, False), (4, True, False), (4, False, False), (1, True, True)]:
            q = "ABSENT" if absent else "calibration"
            p = params(mode, k, refs, absent)
            first = await rag.aquery_data(q, p)
            repeat = await rag.aquery_data(q, p)
            CALLS.clear()
            answer = await rag.aquery(q, p)
            emit("matrix", [mode, k, refs, absent, first == repeat, answer, CALLS, first])
        p = QueryParam(mode=mode, top_k=1, include_references=True, user_prompt="Only authorized brand Alpha")
        CALLS.clear()
        full = await rag.aquery_llm("calibration", p)
        emit("full", [mode, CALLS, full])
        p.only_need_context = True
        emit("context", [mode, await rag.aquery("calibration", p)])


async def access(rag: Any) -> None:
    for mode in MODES:
        CALLS.clear()
        p = params(mode)
        data = await rag.aquery_data("calibration", p)
        answer = await rag.aquery("calibration", p)
        emit("access", [mode, markers(json.dumps(data)), CALLS, answer])
        emit("access_records", [mode, data])
    emit("unrelated", await rag.chunks_vdb.query("MARK_D", top_k=10))


async def run(space: str, phase: str, threshold: float) -> None:
    sys.addaudithook(guard)
    import logging
    rag = engine(space, threshold)
    logging.disable(logging.WARNING)
    await rag.initialize_storages()
    try:
        if phase == "seed":
            signatures(rag)
            await write_text(rag)
            await rag.ainsert(DOCS[1], ids=["B2"], file_paths=["b.txt"])
            await access(rag)
            await inspect_chunks(rag)
            await graph(rag)
            await matrix(rag)
        elif phase == "restart":
            await snapshot(rag, "reloaded")
        elif phase == "only":
            await rag.ainsert(DOCS[0], ids=["A1"], file_paths=["same.txt"])
            await access(rag)
        await inspect_chunks(rag)
        emit("data", await rag.aquery_data("calibration", params("naive", 8)))
        emit("text_status", await rag.aget_docs_by_ids(["A1", "A2", "B2", "C1", "D1"]))
        if phase == "only":
            track = await rag.ainsert("Beta MARK_B example.", file_paths=["demo.txt"])
            emit("default_insert", await rag.aget_docs_by_track_id(track))
            revision = await rag.ainsert(DOCS[0] + " updated", ids=["A1"], file_paths=["updated.txt"])
            emit("reuse_id", await rag.aget_docs_by_track_id(revision))
            emit("after_update", await rag.aget_docs_by_ids(["A1"]))
        if phase == "seed":
            for mode in MODES:
                for refs in (False, True):
                    p = params(mode, 4, refs)
                    emit("ref_switch", [mode, refs, await rag.aquery_llm("calibration", p)])
        if phase == "strict":
            for mode in MODES:
                emit("strict", [mode, await rag.aquery_data("calibration", params(mode, 4))])
        if phase == "zero":
            emit("threshold_zero", await rag.chunks_vdb.query("calibration", top_k=20))
    finally:
        await rag.finalize_storages()


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    if Path(tempfile.gettempdir()).resolve().is_relative_to(repo):
        raise RuntimeError("系统临时目录须位于仓库外")
    with tempfile.TemporaryDirectory(prefix="lightrag-probe-") as temp:
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC") if k in os.environ}
        env.update(HOME=temp, USERPROFILE=temp, TEMP=temp, TMP=temp, HF_HUB_OFFLINE="1")
        for space, phase, threshold in [("pool", "seed", 0.2), ("pool", "restart", 0.2),
                                        ("pool", "strict", 0.9), ("pool", "zero", 0.0),
                                        ("alpha", "only", 0.2)]:
            emit("phase", [space, phase, threshold])
            subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), temp,
                            space, phase, str(threshold)], cwd=temp, env=env, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    else:
        if Path.cwd() != Path(sys.argv[1]) or not Path.cwd().name.startswith("lightrag-probe-"):
            raise RuntimeError("temporary directory required")

        asyncio.run(run(sys.argv[2], sys.argv[3], float(sys.argv[4])))
