"""G1-R1 完整型号、任务证据及手册核验顺序的离线对照。"""

from dataclasses import replace

import pytest

import knowledge_samples as k
import test_case_retrieval as cases
import test_manual_images as manual
from rag_service import dispatcher
from rag_service.case_catalog import MemoryCases
from rag_service.case_retrieval import lookup_cases
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.dispatcher import retrieve
from rag_service.original_catalog import MemoryOriginals
from rag_service.original_image import lookup_original_image
from rag_service.retrieval import lookup_drawing
from rag_service.retrieval_intent import decide
from test_original_image import RECORD, SINGLE, port
from test_retrieval_dispatch import BRANDS, C, CTX, D, DOC_CTX, M, PICTURES, PRODUCTS, check

ASK = ("LPViewer软件安装位置的操作配图", "手册软件安装位置图", "手册：软件安装位置的图",
       "给我手册里软件安装位置对应的图", "手册中软件安装位置如何设置？附上图", "手册软件安装位置带图")
TEXT = ("手册图1.4.3 软件安装位置，不要配图", "只要文字，解释手册图1.4.3 软件安装位置")


@pytest.mark.parametrize("model", [
    "MV-SC2004EM(Mini)", "MV-SC2016EM(Mini)", "MV-CU020-19GC (850nm带通)",
    "JL-PCO-60×60", "VLBHXA75D145R2X120°-24V", "VLBHXA30D96R4X--BY-24V",
    "T640", "F384", "Turing A640", "ME2P-1230-23U3M/C-HF8/ VF8", "*AH3600M/CU000",
    "MV-ID2013EM-05-xBy(-U/-S/-SU)", "OPT-CO40", "NANO ULTRA", "MER3-810-36G3M-P-UV F02",
])
@pytest.mark.parametrize("template", ["{}尺寸图", "给我{}的尺寸图", "请给我 {} 的尺寸图"])
def test_whole_model(model: str, template: str) -> None:
    q = RetrievalRequest(question=template.format(model))
    for req in (q, q.model_copy(update={"model": model})):
        route = decide(req, BRANDS)
        assert route.model == model and route.intent == "drawing" and not route.field


@pytest.mark.parametrize("text", ["F03", "图2.3.4", "2026-01-01", "V2.10", "USB3.0", "RS485",
                                  "100mm", "24 VDC", "GPIO", "1920×1080px", "10GigE"])
def test_not_model(text: str) -> None:
    r = retrieve(RetrievalRequest(question=f"给我{text}的尺寸图"), CTX, D)
    assert r.status == "clarify" and not r.products


def test_no_fallback() -> None:
    req = RetrievalRequest(question="给我JL-MAL-184-V1(Mini)的尺寸图")
    assert retrieve(req, CTX, D).status == "no_match"
    assert retrieve(req.model_copy(update={"model": "JL-MAL-184-V1"}), CTX, D).missing_fields == ["model"]
    assert retrieve(RetrievalRequest(question="MV-ID3013PM和T640的尺寸图"), CTX, D).missing_fields == ["model"]


@pytest.mark.parametrize("question,expected", [
    ("奥普特的MV-ID3013PM尺寸图", "no_match"), ("给我海康机器人MV-ID3013PM尺寸图", "clarify"),
    ("给我海康威视JL-MAL-184-V1尺寸图", "no_match"), ("海康威视MV-ID3013PM尺寸图", "ok"),
    ("给我 hikvision MV-ID3013PM 的尺寸图", "ok"), ("OPT-CO40尺寸图", "ok"),
    ("MV-ID3013PM尺寸图，品牌：奥普特", "no_match"), ("海康威视MV-ID3013PM尺寸图，品牌为奥普特", "clarify"),
])
def test_brand(question: str, expected: str) -> None:
    assert retrieve(RetrievalRequest(question=question), CTX, D).status == expected


def test_brand_conflict() -> None:
    req = RetrievalRequest(question="奥普特的MV-ID3013PM尺寸图", brand_filter=["hikvision"])
    assert retrieve(req, CTX, D).missing_fields == ["brand_filter"]
    req = RetrievalRequest(question="海康威视MV-ID3013PM尺寸图", brand_filter=["hikvision"])
    target = req.model_copy(update=dict(intent="drawing", model="MV-ID3013PM"))
    check(req, D, CTX, lookup_drawing(target, BRANDS, PRODUCTS, CTX))
    assert decide(RetrievalRequest(question="optical MV-ID3013PM尺寸图"), BRANDS).brand is None


@pytest.mark.parametrize("q,status", [("电芯上料解决方案如何检测漏液", "no_match"),
                                      ("电芯上料如何检测漏液", "no_match"),
                                      ("电芯上料能检测缺料和漏液吗", "partial"),
                                      ("电芯上料如何定位、检测并配图", "ok")])
def test_process(q: str, status: str) -> None:
    doc = replace(cases.DOC, title="电芯上料")
    cat = MemoryCases((replace(cases.A, title=doc.title),))
    data = k.memory((doc,), cases.ROWS[:3])
    req = RetrievalRequest(question=q)
    expected = lookup_cases(req.model_copy(update={"intent": "case"}), BRANDS, data, DOC_CTX, cat, PICTURES)
    r = check(req, replace(C, cases=cat, knowledge=data), DOC_CTX, expected)
    assert r.status == status
    if status == "partial":
        assert "漏液" in "".join(r.warnings)


@pytest.mark.parametrize("q", ["检测和定位有什么区别", "图像识别如何提高精度", "定位识别算法的原理",
                               "检测图像有噪点怎么办", "识别算法的原理，请配图"])
def test_general(q: str) -> None:
    assert decide(RetrievalRequest(question=q)).intent == "knowledge"


def test_solution() -> None:
    assert decide(RetrievalRequest(question="轮胎视觉解决方案的图片")).intent == "case"


@pytest.mark.parametrize("q", ASK+TEXT)
@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("pictures", [True, False])
def test_manual_request(q: str, automatic: bool, pictures: bool) -> None:
    req = RetrievalRequest(question=q, intent="auto" if automatic else "manual")
    r = retrieve(req, DOC_CTX, M if pictures else replace(M, manual_images=None))
    assert r.intent == "manual" and r.fragments
    assert bool(r.images) == (pictures and q in ASK)
    assert r.status == ("partial" if q in ASK and not pictures else "ok")


@pytest.mark.parametrize("q", [
    "给我JL-MAL-184-V1的尺寸图，并解释卷帘快门如何产生几何失真", "托盘上料架设图及相机掉线排查",
    "给我JL-MAL-184-V1的尺寸图和光路图", "给我JL-MAL-184-V1尺寸图，再说明它的工作电压",
])
def test_compound(q: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object) -> RetrievalResult:
        pytest.fail("复合请求不能读取任一目录")

    monkeypatch.setattr(dispatcher, "_dispatch", forbidden)
    r = retrieve(RetrievalRequest(question=q), CTX, D)
    assert r.status == "clarify" and r.missing_fields == ["intent"]


def test_attachment_conflict() -> None:
    req = RetrievalRequest(question="图中型号是OPT-CO40", model="MV-ID3013PM", attachment_id="file")
    assert retrieve(req, CTX, D).missing_fields == ["model"]


@pytest.mark.parametrize("duplicate", [True, False])
def test_verify_before_versions(duplicate: bool) -> None:
    docs = tuple(replace(manual.MANUAL, revision=v) for v in ("V2.9", "V2.10"))
    data = k.memory(docs, tuple(replace(manual.A, revision=d.revision, fragment_id=f"row{i}",
                                       evidence_id="dup" if duplicate else None) for i, d in enumerate(docs)))
    if not duplicate:
        old, new = data.originals
        data = replace(data, originals=(old, replace(new, passage=replace(new.passage, text="不一致"))))
    r = retrieve(RetrievalRequest(question="手册软件安装位置"), DOC_CTX, replace(M, knowledge=data))
    if duplicate:
        assert r.status == "no_match" and not r.evidence
    else:
        assert r.status == "partial" and r.warnings and [d.revision for d in r.documents] == ["V2.9"]


@pytest.mark.parametrize("change", [dict(anchor=""), dict(page=0), dict(fragment_id="bad.id"),
                                    dict(evidence_id="bad.id")])
def test_irrelevant(change: dict[str, object]) -> None:
    other = replace(manual.MANUAL, document_id="other")
    f = replace(manual.A, document_id="other", fragment_id="other", text="无关", section="其他")
    data = k.memory((other, manual.MANUAL), (manual.A, replace(f, **change)))
    req = RetrievalRequest(question="手册软件安装位置")
    check(req, replace(M, knowledge=data), DOC_CTX, retrieve(req, DOC_CTX, M))


@pytest.mark.parametrize("key", ["1", "ok", "upload", "ref_123"])
def test_protocol_literals(key: str) -> None:
    req = RetrievalRequest(intent="upload", attachment_id=key)
    reader = port(record=replace(RECORD, attachment_id=key))
    originals = MemoryOriginals(SINGLE)
    r = check(req, replace(D, attachments=reader, originals=originals), CTX,
              lookup_original_image(req, BRANDS, originals, CTX, reader))
    assert r.status == "ok"


@pytest.mark.parametrize("field", ["answer", "warnings", "missing_fields"])
def test_dynamic_fields(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    req = RetrievalRequest(intent="upload", attachment_id="ok")
    result = RetrievalResult(request_id=CTX.request_id, question="", intent="upload", status="clarify",
                             answer="请确认", missing_fields=["model"])
    value = "附件（ok）"
    changed = result.model_copy(update={field: value if field == "answer" else [value]})
    monkeypatch.setattr(dispatcher, "_dispatch", lambda *args: changed)
    assert retrieve(req, CTX, D).error_code == "unavailable"
