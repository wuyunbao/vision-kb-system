"""统一 batch 的受控目录。图片状态来自内存样本，不连接生产服务。"""
from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

import knowledge_samples as k
import test_case_retrieval as cases
from test_manual_targets import _circuits
import test_manual_images as manual
from rag_service import dispatcher
from rag_service.catalog import MemoryCatalog, QueryContext, Snapshot
from rag_service.composite import CompositeRequest, CompositeResult, retrieve_composite
from rag_service.contracts import RetrievalRequest as Q, RetrievalResult
from rag_service.dispatcher import RetrievalDependencies, retrieve
from rag_service.knowledge_catalog import Entry, Passage
from test_retrieval_dispatch import CTX, D, DATA, DOC_CTX, FAQ, FIGURE, REQ, RIG, TOKEN

LAMP = "JL-MAL-184-V1尺寸图"
SHUTTER = "卷帘快门如何产生几何失真"
PAIR = "请分别给我MV-ID3013PM和MV-ID3050PM的尺寸图。"
UNKNOWN = "JL-MAL-184-V2尺寸图"


def rebatch(row: Any) -> Any:
    return replace(row, batch=DOC_CTX.batch,
                   sources=tuple(replace(s, batch=DOC_CTX.batch) for s in row.sources))


SNAP = Snapshot(tuple(map(rebatch, DATA.products)), tuple(map(rebatch, DATA.variants)),
                tuple(replace(a, batch=DOC_CTX.batch) for a in DATA.assets), tuple(map(rebatch, DATA.links)))
DOCS = k.sample().documents + cases.DATA.documents[:2]
ROWS = k.sample().fragments + cases.DATA.fragments[:6] + manual.ONE.fragments
DEPS = replace(D, products=MemoryCatalog(SNAP), knowledge=k.memory(DOCS, ROWS))


def run(*texts: str, deps: RetrievalDependencies = DEPS) -> CompositeResult:
    q = Q(question=texts[0]) if len(texts) == 1 else CompositeRequest(queries=[Q(question=t) for t in texts])
    before = q.model_dump_json()
    result = retrieve_composite(q, DOC_CTX, deps)
    assert CompositeResult.model_validate_json(result.model_dump_json()) == result
    assert before == q.model_dump_json()
    return result


@pytest.mark.parametrize("question,intents", [
    ("给我JL-MAL-184-V1的尺寸图，并解释卷帘快门如何产生几何失真。", ["drawing", "knowledge"]),
    ("托盘上料架设图，相机掉线如何排查？", ["case", "knowledge"]),
    ("给我手册图1.4.3软件安装位置，并提供JL-MAL-184-V1的尺寸图。", ["manual", "drawing"]),
    ("JL-MAL-184-V1尺寸图；OPT-CO40尺寸图", ["drawing", "drawing"]),
])
def test_natural(question: str, intents: list[str]) -> None:
    result = run(question)
    assert result.status == "ok" and [p.result.intent for p in result.parts] == intents
    assert all(p.result.evidence for p in result.parts)
    assert result == run(question)


def test_structured() -> None:
    result = run(LAMP, FAQ, FIGURE)
    assert result.status == "ok"
    assert [p.result.question for p in result.parts] == [LAMP, FAQ, FIGURE]
    assert DEPS.products == MemoryCatalog(SNAP)


def test_reader() -> None:
    hit = run(PAIR)
    assert hit.status == "ok"
    refs = [s for s in hit.sources if s.kind == "resource"]
    assert len(refs) == 1 and refs[0].id == "readerA" and refs[0].parts == [1, 2]
    assert [p.result.products[0].product_id for p in hit.parts] == ["id13", "id50"]
    for p in hit.parts:
        product, image = p.result.products[0], p.result.images[0]
        assert image.resources[0].shared
        assert {a.target_id for a in image.associations} == {product.product_id}
        assert {a.variant_id for a in image.associations} == set(product.variant_ids)
    for kind in ("variant", "link", "evidence"):
        assert len([s for s in hit.sources if s.kind == kind]) == 7


@pytest.mark.parametrize("name", ["MV-CU020-19GC (850nm带通)", "MV-SC2004EM(Mini)", "ABC 60°-1"])
def test_full_name(name: str) -> None:
    result = run(f"请分别给我{name}和AX7C10M/CK250的尺寸图")
    assert [p.result.question for p in result.parts] == [name+"的尺寸图", "AX7C10M/CK250的尺寸图"]


@pytest.mark.parametrize("left,right,state,second", [
    (LAMP, "JL-COX2-150X120尺寸图", "partial", "partial"),
    (LAMP, UNKNOWN, "partial", "no_match"),
    (FAQ, "托盘上料如何检测漏液", "partial", "no_match"),
    (UNKNOWN, "托盘上料如何检测漏液", "no_match", "no_match"),
    (UNKNOWN, "MC2501A尺寸图", "clarify", "clarify"),
    (LAMP, "MC2501A尺寸图", "partial", "clarify"),
])
def test_status(left: str, right: str, state: str, second: str) -> None:
    result = run(left, right)
    assert result.status == state and result.parts[1].result.status == second
    assert "第2项" in result.warnings[-1]
    if second == "clarify":
        assert result.missing_fields == ["category_ids"]


def test_missing_directory() -> None:
    result = run(LAMP, FIGURE, deps=replace(DEPS, manual_images=None))
    assert result.status == "partial"
    assert result.parts[1].result.fragments and not result.parts[1].result.images


class Timeout:
    def read(self, ctx: QueryContext) -> Snapshot:
        raise TimeoutError("D:/secret/password=hidden")


def test_timeout() -> None:
    deps = replace(DEPS, products=Timeout())
    result = run(FAQ, LAMP, deps=deps)
    assert result.status == "partial" and result.parts[1].result.status == "error"
    assert "hidden" not in result.model_dump_json()
    failed = run(LAMP, UNKNOWN, deps=deps)
    assert failed.status == "error" and not failed.parts and not failed.sources


def never(*args: object, **kwargs: object) -> None:
    pytest.fail("未通过预检不得进入单路检索")


@pytest.mark.parametrize("req", [
    Q(question=LAMP, model="OPT-CO40"),
    Q(question="奥普特MV-ID3013PM尺寸图", brand_filter=["hikvision"]),
    Q(question="给我JL-MAL-184-V1尺寸图和光路图"),
    Q(question="给我OPT-CO40尺寸图并告诉我它的具体功率"),
    Q(question=LAMP+"和另一款的尺寸图"), Q(question=LAMP+"和其他资料"),
    Q(question="先查案例再根据结果选型"), Q(question="生成方案"),
    Q(question="反查这张图片并解释卷帘快门", attachment_id=TOKEN),
    CompositeRequest(queries=[Q(question=FAQ), REQ]),
    CompositeRequest(queries=[Q(question=FAQ), Q(question=LAMP, model="OPT-CO40")]),
    Q(question="；".join([LAMP]*5)),
])
def test_preflight(monkeypatch: pytest.MonkeyPatch, req: Q | CompositeRequest) -> None:
    monkeypatch.setattr(dispatcher, "retrieve", never)
    result = retrieve_composite(req, DOC_CTX, DEPS)
    assert result.status == "clarify" and result.missing_fields and not result.parts


def test_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatcher, "retrieve", never)
    malformed = Q(question=LAMP).model_copy(update={"top_k": 0})
    for req, ctx in [(Q(question=LAMP), None), (Q(question="D:/private/a.csv"), DOC_CTX),
                     (CompositeRequest(queries=[Q(question=FAQ), malformed]), DOC_CTX)]:
        assert retrieve_composite(req, ctx, DEPS).status == "error"
    with pytest.raises(ValidationError):
        CompositeRequest(queries=[REQ]*5)


def test_upload() -> None:
    result = retrieve_composite(REQ, CTX, D)
    assert result.parts[0].result == retrieve(REQ, CTX, D)
    assert TOKEN not in result.model_dump_json()


@pytest.mark.parametrize("q", ["电芯上料如何定位、检测并配图", "电芯上料能检测缺料和漏液吗",
                                "GPIO输出与光耦输入电路图", "手册图1.4.3和图1.4.4的操作说明"])
def test_keep(q: str) -> None:
    deps = DEPS
    if "GPIO" in q:
        deps = replace(DEPS, knowledge=_circuits()[0], manual_images=None)
    if "电芯" in q:
        doc = replace(cases.DOC, title="电芯上料")
        cat = cases.MemoryCases((replace(cases.A, title=doc.title),))
        deps = replace(DEPS, cases=cat, knowledge=k.memory((doc,), cases.ROWS[:3]))
    result = run(q, deps=deps)
    assert len(result.parts) == 1 and result.parts[0].result == retrieve(Q(question=q), DOC_CTX, deps)
    assert result.parts[0].result.intent in {"case", "manual"}


def test_versions() -> None:
    docs = tuple(replace(manual.MANUAL, revision=v) for v in ("V2.9", "V2.10"))
    rows = tuple(replace(manual.A, revision=d.revision, fragment_id=i) for d, i in zip(docs, ("old", "new")))
    result = run("手册软件安装位置 V2.9，只要文字", "手册软件安装位置，只要文字",
                 deps=replace(DEPS, knowledge=k.memory(docs, rows)))
    assert [s.revision for s in result.sources if s.kind == "document"] == ["V2.9", "V2.10"]


def test_local_references_and_repeat() -> None:
    result = run(RIG, FAQ, FAQ)
    assert all("[1]" in p.result.answer for p in result.parts)
    assert result.parts[1] == result.parts[2]
    assert result.parts[0].result.evidence[0] != result.parts[1].result.evidence[0]
    assert next(s.parts for s in result.sources if s.id == "Q002" and s.kind == "evidence") == [2, 3]


def test_same_text() -> None:
    f = ROWS[0]
    data = k.memory((k.FAQ,), (f, replace(f, fragment_id="copy", anchor="另一段")))
    result = run(FAQ, FAQ, deps=replace(DEPS, knowledge=data))
    assert {s.id for s in result.sources if s.kind == "evidence"} == {"Q002", "copy"}


def test_scope_batch() -> None:
    for ctx in (replace(DOC_CTX, scopes=frozenset({"other"})), replace(DOC_CTX, batch="old")):
        result = retrieve_composite(Q(question=PAIR), ctx, DEPS)
        assert result.status == "no_match" and not result.sources
    result = run(LAMP, FAQ, deps=D)
    assert result.status == "partial" and not result.parts[0].result.products


def test_single_entry() -> None:
    text = RIG + "，" + FAQ
    assert retrieve(Q(question=text), DOC_CTX, DEPS).status == "clarify"
    assert run(text).status == "ok"


@pytest.mark.parametrize("damage", ["evidence", "target", "variant", "dangling", "path", "denied", "identity"])
def test_corruption(monkeypatch: pytest.MonkeyPatch, damage: str) -> None:
    def changed(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        hit = retrieve(q, ctx, deps)
        if q.top_k == 1:
            return hit
        link = hit.images[0].associations[0]
        if damage == "evidence":
            hit.evidence[0].anchor = "不同出处"
        elif damage == "target":
            link.target_id = "missing"
        elif damage == "variant":
            link.variant_id = "id50_8"
        elif damage == "dangling":
            hit.products[0].evidence_ids = ["absent"]
        elif damage == "path":
            hit.answer = "D:/private/file.csv"
        elif damage == "identity":
            hit.products[0].model = "other"
        else:
            return RetrievalResult.failure(ctx.request_id, hit.intent, "access_denied")
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", changed)
    req = CompositeRequest(queries=[Q(model="MV-ID3013PM", top_k=k) for k in (1, 3)])
    result = retrieve_composite(req, DOC_CTX, DEPS)
    assert result.status == "error" and not result.parts and not result.sources
    assert "private" not in result.model_dump_json()
    if damage in {"evidence", "identity"}:
        assert "冲突" in result.message


def test_resource_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    def changed(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        hit = retrieve(q, ctx, deps)
        if "3050" in q.question:
            hit.images[0].resources[0].revision = "other"
            for link in hit.images[0].associations:
                link.revision = "other"
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", changed)
    result = run(PAIR)
    assert [(s.id, s.revision) for s in result.sources if s.kind == "resource"] == [
        ("readerA", "sample"), ("readerA", "other")]


@pytest.mark.parametrize("failure", ["change", "permission", "final"])
def test_revoked(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    revoked = False

    class Changing:
        def read(self, ctx: QueryContext) -> Snapshot:
            nonlocal revoked
            if not revoked:
                return SNAP
            revoked = False
            if failure == "permission":
                raise PermissionError("private")
            return replace(SNAP, products=())

    def observe(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        nonlocal revoked
        hit = retrieve(q, ctx, deps)
        if q.question == LAMP:
            revoked = True
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", observe)
    result = run(LAMP, FAQ if failure == "final" else UNKNOWN, deps=replace(DEPS, products=Changing()))
    assert result.status == "error" and result.error_code == "access_denied"
    assert not result.parts and not result.sources


def test_constraints(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Q] = []

    def observe(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        assert ctx == DOC_CTX
        seen.append(q)
        return retrieve(q, ctx, deps)

    monkeypatch.setattr(dispatcher, "retrieve", observe)
    req = Q(question=PAIR, category_ids=["codereader"], brand_filter=["hikvision"],
            top_k=1, min_score=1.0, mode="local")
    result = retrieve_composite(req, DOC_CTX, DEPS)
    assert result.status == "ok" and len(seen) == 2
    assert all(q == req.model_copy(update={"question": q.question}) for q in seen)
    assert all(p.top_k == 1 and p.min_score == 1 and p.mode == "local" for p in result.parts)
    queries = [Q(model="MV-ID3013PM", variant_id="id13_6", brand_filter=["hikvision"]), Q(question=FAQ)]
    seen.clear()
    assert retrieve_composite(CompositeRequest(queries=queries), DOC_CTX, DEPS).status == "ok"
    assert seen == queries


@pytest.mark.parametrize("field", ["sources", "status", "request_id", "unsafe"])
def test_revalidate(field: str) -> None:
    data = run(PAIR).model_dump()
    if field == "sources":
        data["sources"][0]["parts"] = [2, 3]
    elif field == "unsafe":
        data["parts"][0]["result"]["answer"] = "D:/private/test.csv"
    else:
        data[field] = "partial" if field == "status" else "different"
    with pytest.raises(ValidationError):
        CompositeResult.model_validate(data)


def test_local_model() -> None:
    question = LAMP + "，" + FAQ
    query = Q(question=question, model="JL-MAL-184-V1")
    hit = retrieve_composite(query, DOC_CTX, DEPS)
    assert hit.status == "ok" and hit.parts[1].result.fragments
    conflict = Q(question=question, model="OPT-CO40")
    assert retrieve_composite(conflict, DOC_CTX, DEPS).missing_fields == ["model"]


def test_original_revoked(monkeypatch: pytest.MonkeyPatch) -> None:
    revoked = False

    class Source:
        def read(self, ctx: QueryContext) -> tuple[Entry, ...]:
            return DEPS.knowledge.read(ctx)

        def original(self, ctx: QueryContext, entry: Entry) -> Passage | None:
            return None if revoked else DEPS.knowledge.original(ctx, entry)

    def observe(q: Q, ctx: QueryContext, deps: RetrievalDependencies) -> RetrievalResult:
        nonlocal revoked
        hit = retrieve(q, ctx, deps)
        assert hit.status == "ok"
        if q.question == LAMP:
            revoked = True
        return hit

    monkeypatch.setattr(dispatcher, "retrieve", observe)
    hit = run(FAQ, LAMP, deps=replace(DEPS, knowledge=Source()))
    assert hit.status == "error" and not hit.sources
