"""统一入口的限定保留。仅使用受控内存数据。"""
from dataclasses import replace

import pytest

import knowledge_samples as k
import test_case_retrieval as cases
from rag_service import dispatcher
from rag_service.case_catalog import MemoryCases, MemoryPictures
from rag_service.case_retrieval import lookup_cases
from rag_service.contracts import Intent, RetrievalRequest, RetrievalResult
from rag_service.dispatcher import retrieve
from rag_service.manual_catalog import MemoryManualCatalog
from test_manual_pairs import _operations
from test_manual_targets import _circuits
from test_retrieval_dispatch import BRANDS, C, CTX, D, DOC_CTX, M, check


def forbidden(*args: object, **kwargs: object) -> None:
    pytest.fail("不应读取业务目录")


@pytest.mark.parametrize("question", [
    "MV-SC2004EM的尺寸图（Mini）", "MV-SC2004EM尺寸图，Mini版",
    "MV-SC2004EM尺寸图，版本：Mini", "尺寸图：MV-SC2004EM，版本：Mini",
    "MV-SC2016EM的尺寸图（Mini）", "MV-CU020-19GC的尺寸图（850nm带通）",
    "MV-CU020-19GC尺寸图，版本：850nm带通",
])
@pytest.mark.parametrize("model", [None, "MV-SC2004EM"])
def test_suffix(monkeypatch: pytest.MonkeyPatch, question: str, model: str | None) -> None:
    monkeypatch.setattr(dispatcher, "_dispatch", forbidden)
    hit = retrieve(RetrievalRequest(question=question, model=model), CTX, D)
    assert hit.status == "clarify" and hit.missing_fields == ["model"]


@pytest.mark.parametrize("question", [
    "给我尺寸图，品牌：奥普特，型号：MV-ID3013PM", "给我MV-ID3013PM尺寸图（品牌：奥普特）",
    "MV-ID3013PM的尺寸图，只要奥普特的", "奥普特的MV-ID3013PM尺寸图",
])
def test_brands(question: str) -> None:
    assert retrieve(RetrievalRequest(question=question), CTX, D).status == "no_match"
    conflict = RetrievalRequest(question=question, brand_filter=["hikvision"])
    assert retrieve(conflict, CTX, D).missing_fields == ["brand_filter"]
    valid = RetrievalRequest(question=question.replace("奥普特", "海康威视"))
    assert retrieve(valid, CTX, D).products


@pytest.mark.parametrize("title,text,tail,status", [
    ("电芯顶盖测量", "顶盖平整度检测", "如何检测漏液", "no_match"),
    ("电芯顶盖测量", "顶盖平整度检测", "能检测平整度和漏液吗", "partial"),
    ("电芯顶盖测量", "顶盖平整度检测及极柱高度测量", "的图片", "ok"),
    ("座椅滑轨外观检测", "滑轨划伤检测", "能检测裂纹吗", "no_match"),
    ("座椅滑轨外观检测", "滑轨划伤检测", "能检测划伤和裂纹吗", "partial"),
])
def test_case_evidence(title: str, text: str, tail: str, status: str) -> None:
    doc = replace(cases.DOC, title=title)
    cat = MemoryCases((replace(cases.A, title=title, task_tags=("检测", "测量"), scenarios=()),))
    row = k.fragment(doc, "row1", "第1行", "检测需求", text)
    data = k.memory((doc,), (row,))
    pics = MemoryPictures(cases.picture(row, "pic"))
    req = RetrievalRequest(question=title + tail)
    expected = lookup_cases(req.model_copy(update={"intent": "case"}), BRANDS, data, DOC_CTX, cat, pics)
    result = check(req, replace(C, knowledge=data, cases=cat, case_pictures=pics), DOC_CTX, expected)
    assert result.status == status
    if tail == "的图片":
        assert result.images


@pytest.mark.parametrize("question", [
    "检测和定位有什么区别", "图像识别如何提高精度", "定位识别算法的原理",
    "检测图像有噪点怎么办", "识别算法的原理，请配图",
])
def test_general(question: str) -> None:
    assert retrieve(RetrievalRequest(question=question), DOC_CTX, C).intent == "knowledge"


@pytest.mark.parametrize("intent", ["manual", "auto"])
@pytest.mark.parametrize("limit", [1, 3, 8])
@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("topic,ids", [
    ("如何关闭系统防火墙，只要文字", "2"), ("TTL输出电路图，只要文字", ""),
    ("TTL输入电路图，只要文字", "5"), ("GPIO输出电路图，只要文字", "6"),
    ("GPIO输出与光耦输入电路图，只要文字", "26"), ("GPIO输出与TTL输出电路图，只要文字", "6"),
    ("图1.4.3 软件安装位置，不要图", "a"), ("图1.4.3 软件安装位置，无需配图", "a"),
    ("图1.4.3 软件安装位置，只需要文字", "a"),
])
def test_text(monkeypatch: pytest.MonkeyPatch, intent: Intent, limit: int, available: bool,
              topic: str, ids: str) -> None:
    monkeypatch.setattr(MemoryManualCatalog, "read", forbidden)
    data = M.knowledge if ids == "a" else (_operations() if "防火墙" in topic else _circuits())[0]
    deps = replace(M, knowledge=data, manual_images=M.manual_images if available else None)
    hit = retrieve(RetrievalRequest(intent=intent, question="手册" + topic, top_k=limit), DOC_CTX, deps)
    assert hit.intent == "manual" and not hit.images
    assert {f.fragment_id for f in hit.fragments} == set(ids[:limit])
    assert RetrievalResult.model_validate_json(hit.model_dump_json()) == hit
    if "与TTL" in topic or len(ids) > limit:
        assert hit.status == "partial" and hit.warnings
    else:
        assert hit.status == ("ok" if ids else "no_match")


@pytest.mark.parametrize("join", ["，", "；", "及"])
@pytest.mark.parametrize("first,second", [
    ("给我JL-MAL-184-V1的尺寸图", "解释卷帘快门如何产生几何失真"),
    ("给我JL-MAL-184-V1的尺寸图", "技术参数"), ("托盘上料架设图", "相机掉线如何排查"),
])
def test_compound(monkeypatch: pytest.MonkeyPatch, join: str, first: str, second: str) -> None:
    monkeypatch.setattr(dispatcher, "_dispatch", forbidden)
    hit = retrieve(RetrievalRequest(question=first + join + second), CTX, D)
    assert hit.status == "clarify" and hit.missing_fields == ["intent"]
