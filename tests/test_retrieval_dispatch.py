"""G1 离线集成。直接比较四个核心入口的完整业务返回。"""

from dataclasses import replace

import pytest

import knowledge_samples as k
import test_case_retrieval as cases
import test_knowledge_reranking as ranking
import test_manual_images as manual
from rag_service import dispatcher
from rag_service.case_catalog import MemoryCases, MemoryPictures
from rag_service.case_retrieval import lookup_cases
from rag_service.catalog import MemoryCatalog, QueryContext
from rag_service.contracts import Intent, RetrievalRequest, RetrievalResult
from rag_service.dispatcher import RetrievalDependencies, retrieve
from rag_service.knowledge_catalog import Entry
from rag_service.knowledge_retrieval import lookup_knowledge
from rag_service.manual_catalog import ManualSnapshot, MemoryManualCatalog
from rag_service.original_catalog import MemoryOriginals
from rag_service.original_image import ImageLimits, lookup_original_image
from rag_service.reranking import CosineReranker
from rag_service.retrieval import lookup_drawing
from rag_service.retrieval_intent import decide
from rag_service.retrieval_policy import RetrievalPolicy
from test_original_image import BRANDS, CTX, DATA, DOC_CTX, MULTI, REQ, TOKEN, port

PRODUCTS = MemoryCatalog(DATA)
ORIGINALS = MemoryOriginals(MULTI)
MANUAL = MemoryManualCatalog(manual.BASE)
PICTURES = MemoryPictures(cases.ALL)
D = RetrievalDependencies(brands=BRANDS, products=PRODUCTS, knowledge=k.sample(), manual_images=MANUAL,
                          cases=cases.CASES, case_pictures=PICTURES, originals=ORIGINALS, attachments=port())
M = replace(D, knowledge=manual.ONE)
C = replace(D, knowledge=cases.DATA)
FIGURE = "手册图1.4.3 软件安装位置"
RIG = "托盘上料架设图"
FAQ = "相机掉线如何排查"


def check(req: RetrievalRequest, deps: RetrievalDependencies, ctx: QueryContext,
          expected: RetrievalResult) -> RetrievalResult:
    before = req.model_copy(deep=True)
    actual = retrieve(req, ctx, deps)
    assert req == before
    assert actual == expected
    assert RetrievalResult.model_validate_json(actual.model_dump_json()) == actual
    return actual


@pytest.mark.parametrize("intent", ["auto", "drawing"])
@pytest.mark.parametrize("model,question", [
    ("JL-MAL-184-V1", "给我JL-MAL-184-V1的尺寸图"), ("MV-ID3013PM", "MV-ID3013PM尺寸图"),
    ("OPT-CO40", "OPT-CO40外形尺寸图"), ("raL2048-48gm", "raL2048-48gm尺寸图"),
    ("MC2501A", "MC2501A安装尺寸图"), ("JL-MAL-184-V2", "JL-MAL-184-V2尺寸图"),
    ("AX7C10M/CK250", "AX7C10M/CK250尺寸图"), ("JL-MAL-184-V1", ""),
])
def test_drawing(intent: Intent, model: str, question: str) -> None:
    req = RetrievalRequest(intent=intent, model=None if question else model, question=question, top_k=1)
    target = req.model_copy(update={"intent": "drawing", "model": model})
    r = check(req, D, CTX, lookup_drawing(target, BRANDS, PRODUCTS, CTX))
    if model == "MC2501A":
        assert r.missing_fields == ["category_ids"] and len(r.products) == 2
    if model.endswith("V2"):
        assert r.status == "no_match"


@pytest.mark.parametrize("filters", [
    dict(variant_id="id13_6"), dict(brand_filter=["hikvision"]), dict(brand_filter=["unknown"]),
    dict(category_ids=["codereader"]), dict(category_ids=["arealight"]), dict(min_score=1.0),
])
def test_filters(filters: dict[str, object]) -> None:
    req = RetrievalRequest.model_validate({"model": "MV-ID3013PM", **filters})
    direct = lookup_drawing(req.model_copy(update={"intent": "drawing"}), BRANDS, PRODUCTS, CTX)
    r = check(req, D, CTX, direct)
    assert all(i.score is None for i in r.images)


@pytest.mark.parametrize("intent", ["auto", "upload"])
@pytest.mark.parametrize("filters", [{}, dict(model="MV-ID3013PM"), dict(variant_id="id13_6"),
                                     dict(brand_filter=["jiali"]), dict(category_ids=["codereader"])])
def test_attachment(intent: Intent, filters: dict[str, object]) -> None:
    req = REQ.model_copy(update={"intent": intent, "top_k": 1, "min_score": 1.0, **filters})
    expected = lookup_original_image(req.model_copy(update={"intent": "upload"}), BRANDS, ORIGINALS, CTX, port())
    r = check(req, D, CTX, expected)
    assert TOKEN not in r.model_dump_json() and r.images[0].score is None
    if not filters:
        assert len(r.products) == 3 and len(r.images[0].resources) == 2 and r.status == "clarify"


@pytest.mark.parametrize("intent", ["auto", "manual"])
@pytest.mark.parametrize("available", [True, False])
def test_manual(intent: Intent, available: bool) -> None:
    req = RetrievalRequest(intent=intent, question=FIGURE)
    expected = lookup_knowledge(req.model_copy(update={"intent": "manual"}), BRANDS, manual.ONE, DOC_CTX,
                                manual_images=MANUAL if available else MemoryManualCatalog(ManualSnapshot()))
    r = check(req, M if available else replace(M, manual_images=None), DOC_CTX, expected)
    assert r.fragments and len(r.images) == int(available)
    assert r.status == ("ok" if available else "partial")


def test_manual_text() -> None:
    req = RetrievalRequest(intent="manual", question=manual.QUESTION)
    r = check(req, M, DOC_CTX, lookup_knowledge(req, BRANDS, manual.ONE, DOC_CTX))
    assert r.status == "ok" and not r.images


@pytest.mark.parametrize("intent", ["auto", "case"])
@pytest.mark.parametrize("available", [True, False])
def test_case(intent: Intent, available: bool) -> None:
    req = RetrievalRequest(intent=intent, question=RIG)
    pics = PICTURES if available else None
    expected = lookup_cases(req.model_copy(update={"intent": "case"}), BRANDS, cases.DATA, DOC_CTX, cases.CASES, pics)
    r = check(req, replace(C, case_pictures=pics), DOC_CTX, expected)
    assert r.fragments and len(r.images) == (2 if available else 0)
    assert r.status == ("ok" if available else "partial")


def test_cell() -> None:
    # 复用受控锂电任务片段，元数据与图位为内存样本。
    doc = replace(cases.DOC, title="电芯上料")
    cat = MemoryCases((replace(cases.A, title=doc.title),))
    data = k.memory((doc,), cases.ROWS[:3])
    req = RetrievalRequest(question="电芯上料如何定位、检测并配图")
    expected = lookup_cases(req.model_copy(update={"intent": "case"}), BRANDS, data, DOC_CTX, cat, PICTURES)
    r = check(req, replace(C, cases=cat, knowledge=data), DOC_CTX, expected)
    assert r.cases and r.fragments and r.images


@pytest.mark.parametrize("intent", ["auto", "knowledge"])
@pytest.mark.parametrize("text", [FAQ, "卷帘快门如何产生几何失真", "暗场光源的工作原理是什么", "检测和定位有什么区别"])
def test_knowledge(intent: Intent, text: str) -> None:
    req = RetrievalRequest(intent=intent, question=text)
    expected = lookup_knowledge(req.model_copy(update={"intent": "knowledge"}), BRANDS, k.sample(), DOC_CTX)
    r = check(req, D, DOC_CTX, expected)
    if text == FAQ:
        assert r.status == "ok" and r.fragments


def test_scored() -> None:
    data = ranking.corpus()
    scorer = CosineReranker(ranking.Fake({ranking.Q: (1, 0), ranking.TEXT: (0, 4)}))
    req = RetrievalRequest(question=ranking.Q, intent="knowledge", min_score=0.0)
    vector = ranking.Vector()
    graph = ranking.channel(data, ranking.response(ranking.TEXT))
    policy = RetrievalPolicy(semantic_floor=0.4)
    deps = replace(D, knowledge=data, vector=vector, graph=graph, scorer=scorer, policy=policy)
    expected = lookup_knowledge(req, BRANDS, data, DOC_CTX, vector=vector, graph=graph, scorer=scorer, policy=policy)
    assert check(req, deps, DOC_CTX, expected).fragments[0].score == 0.5


@pytest.mark.parametrize("intent,q", [("knowledge", FAQ), ("manual", FIGURE), ("case", RIG)])
def test_threshold(intent: Intent, q: str) -> None:
    req = RetrievalRequest(intent=intent, question=q, min_score=0.0)
    assert retrieve(req, DOC_CTX, D).error_code == "unavailable"


@pytest.mark.parametrize("text,intent", [
    ("分切机毛刺检测的架设示意图", "case"), ("托盘上料案例的架设图", "case"),
    ("电芯上料如何定位、检测并配图", "case"), ("图2-4 GPIO输入电路图", "manual"),
    ("软件操作步骤", "manual"), ("相机说明书", "manual"), ("图像识别如何提高精度", "knowledge"),
    ("MV-ID3013PM如何排查掉线", "knowledge"), ("定位识别算法的原理", "knowledge"),
    ("检测图像有噪点", "knowledge"),
])
def test_routes(text: str, intent: Intent) -> None:
    assert decide(RetrievalRequest(question=text)).intent == intent


@pytest.mark.parametrize("text", ["给我尺寸图", "V2.10尺寸图", "USB3.0尺寸图", "2026-10-12尺寸图",
                                  "图2.3.5尺寸图", "查询一下", "看看图片", "给我尺寸图和手册",
                                  "手册和应用案例", "MV-ID3013PM和MC2501A尺寸图", "F03尺寸图"])
def test_clarify(text: str) -> None:
    r = retrieve(RetrievalRequest(question=text), CTX, RetrievalDependencies(brands=BRANDS))
    assert r.status == "clarify" and r.missing_fields


def test_conflicting_model() -> None:
    req = RetrievalRequest(question="给我OPT-CO40的尺寸图", model="MV-ID3013PM")
    assert retrieve(req, CTX, D).missing_fields == ["model"]
    assert retrieve(RetrievalRequest(question="查图", variant_id="id13_6"), CTX, D).missing_fields == ["model"]


@pytest.mark.parametrize("intent", ["drawing", "knowledge", "manual", "case"])
def test_explicit_attachment(intent: Intent) -> None:
    req = REQ.model_copy(update={"intent": intent, "model": "MC2501A"})
    assert retrieve(req, CTX, D).error_code == "invalid_request"


@pytest.mark.parametrize("field", ["model", "variant_id"])
@pytest.mark.parametrize("intent", ["knowledge", "manual", "case"])
def test_unsupported_filter(field: str, intent: Intent) -> None:
    req = RetrievalRequest.model_validate({"intent": intent, "question": FAQ, field: "id13_6"})
    assert retrieve(req, DOC_CTX, D).error_code == "invalid_request"


@pytest.mark.parametrize("req", [REQ, RetrievalRequest(model="MC2501A"), RetrievalRequest(question=FAQ),
                                 RetrievalRequest(question=RIG), RetrievalRequest(question=FIGURE)])
def test_missing(req: RetrievalRequest) -> None:
    assert retrieve(req, CTX, RetrievalDependencies(brands=BRANDS)).error_code == "unavailable"


def test_reject_forged() -> None:
    for change in (dict(scopes=["private"]), dict(batch="old"), dict(top_k=0), dict(subject="alice")):
        assert retrieve(REQ.model_copy(update=change), CTX, D).error_code == "invalid_request"
    assert retrieve(REQ, CTX, replace(D, limits=ImageLimits(max_bytes=1))).error_code == "invalid_request"
    assert retrieve(REQ, CTX, replace(D, attachments=replace(port(), records=()))).error_code == "access_denied"


@pytest.mark.parametrize("exception", [TimeoutError, RuntimeError])
def test_backend(exception: type[Exception]) -> None:
    class Broken:
        def read(self, context: QueryContext) -> tuple[Entry, ...]:
            raise exception("D:/private/key.csv " + TOKEN)

    r = retrieve(RetrievalRequest(question=FAQ), DOC_CTX, replace(D, knowledge=Broken()))
    assert r.error_code == ("timeout" if exception is TimeoutError else "unavailable")
    assert TOKEN not in r.model_dump_json() and "private" not in r.model_dump_json()


@pytest.mark.parametrize("text", ["D:/private/question.csv", "https://private.invalid/data", "bearer secret"])
def test_unsafe(text: str) -> None:
    r = retrieve(RetrievalRequest(question=text), CTX, D)
    assert r.error_code == "invalid_request" and text not in r.model_dump_json()


def test_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def forbidden(*args: object, **kwargs: object) -> RetrievalResult:
        calls.append("other")
        raise AssertionError

    for name in ("lookup_knowledge", "lookup_cases", "lookup_original_image"):
        monkeypatch.setattr(dispatcher, name, forbidden)
    for model in ("MC2501A", "NOT-123", "JL-MAL-184-V1"):
        assert retrieve(RetrievalRequest(model=model), CTX, D).intent == "drawing"
    monkeypatch.setattr(dispatcher, "lookup_drawing", forbidden)
    for req in (REQ, RetrievalRequest(question=FAQ), RetrievalRequest(question=RIG), RetrievalRequest(model="MC2501A")):
        assert retrieve(req, None, D).error_code == "access_denied"
    assert not calls


@pytest.mark.parametrize("intent,question", [
    ("knowledge", "手册图1.4.3 软件安装位置"), ("case", "相机掉线如何排查"),
    ("manual", "托盘上料架设图"), ("drawing", "托盘上料架设图"),
])
def test_explicit_wins(intent: Intent, question: str) -> None:
    assert decide(RetrievalRequest(intent=intent, question=question)).intent == intent


@pytest.mark.parametrize("intent", ["drawing", "manual", "case", "knowledge", "upload"])
def test_only_selected_port(intent: Intent) -> None:
    calls = []

    class Trap:
        def read(self, *args: object) -> None:
            calls.append("unexpected")
            raise AssertionError

    trap = Trap()
    text = intent in {"manual", "case", "knowledge"}
    deps = {"manual": M, "case": C}.get(intent, D)
    deps = replace(deps, products=PRODUCTS if intent == "drawing" else trap,
                   knowledge=deps.knowledge if text else trap,
                   manual_images=MANUAL if intent == "manual" else trap,
                   cases=cases.CASES if intent == "case" else trap,
                   case_pictures=PICTURES if intent == "case" else trap,
                   originals=ORIGINALS if intent == "upload" else trap,
                   attachments=port() if intent == "upload" else trap)
    question = {"drawing": "JL-MAL-184-V1尺寸图", "knowledge": FAQ, "manual": FIGURE, "case": RIG}
    req = REQ if intent == "upload" else RetrievalRequest(question=question[intent])
    result = retrieve(req, DOC_CTX if text else CTX, deps)
    assert not calls and result.intent == intent and result.status in {"ok", "clarify"}


@pytest.mark.parametrize("change", [dict(request_id="different"), dict(intent="manual"),
                                    dict(evidence=[]), dict(answer="D:/private/file.csv"),
                                    dict(warnings=["bearer secret"])])
def test_protect_output(change: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> None:
    req = RetrievalRequest(question=FAQ, intent="knowledge")
    valid = lookup_knowledge(req, BRANDS, k.sample(), DOC_CTX)
    monkeypatch.setattr(dispatcher, "lookup_knowledge", lambda *args, **kwargs: valid.model_copy(update=change))
    assert retrieve(req, DOC_CTX, D) == RetrievalResult.failure(DOC_CTX.request_id, "knowledge", "unavailable")


@pytest.mark.parametrize("version", ["", "V2.9"])
def test_manual_text_versions(version: str) -> None:
    docs = tuple(replace(manual.MANUAL, revision=v) for v in ("V2.9", "V2.10"))
    data = k.memory(docs, tuple(replace(manual.A, revision=d.revision, fragment_id=f"row{i}")
                                for i, d in enumerate(docs)))
    req = RetrievalRequest(question=f"手册 {version} 软件安装位置")
    result = retrieve(req, DOC_CTX, replace(M, knowledge=data))
    assert result.question == req.question and not result.images
    assert [doc.revision for doc in result.documents] == [version or "V2.10"]
