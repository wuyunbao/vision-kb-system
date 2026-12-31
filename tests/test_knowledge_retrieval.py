import pytest
from pydantic import ValidationError

from knowledge_samples import search
from rag_service.contracts import RetrievalRequest, RetrievalResult


@pytest.mark.parametrize("question,fid", [
    ("工件运动时出现拖影怎么处理？", "Q006"),
    ("运动工件有拖影怎么办？", "Q006"),
    ("全局快门和卷帘快门有什么区别？", "shutter"),
    ("暗场为什么能够突出表面划痕？", "dark"),
    ("图像过曝一片白，先调什么？", "Q005"),
    ("图像整体偏暗怎么办？", "Q004"),
    ("相机连接后总是掉线怎么排查？", "Q002"),
    ("采集时一直丢帧是什么原因？", "Q003"),
    ("Ｆ０６", "Q006"), ("global shutter", "shutter"), ("划痕", "dark"),
])
def test_sample_sources(question: str, fid: str) -> None:
    hit = search(question, top_k=1, intent="knowledge")
    assert hit.status == "ok" and [f.fragment_id for f in hit.fragments] == [fid]
    f, e, d = hit.fragments[0], hit.evidence[0], hit.documents[0]
    assert f.score is f.score_kind is e.page is None and f.match == "text"
    assert f.excerpt == e.quote == e.claim and e.quote in hit.answer and "[1]" in hit.answer
    assert f.evidence_ids == [e.evidence_id] and e.document_id == f.document_id == d.document_id
    assert e.revision == d.revision == f.revision and "词项" in hit.warnings[0]
    assert RetrievalResult.model_validate(hit.model_dump()) == RetrievalResult.model_validate_json(hit.model_dump_json())


def test_opposite_directions_and_manual() -> None:
    assert "先加光" not in search("图像过曝").answer
    assert "先降光源" not in search("图像偏暗").answer
    assert search("图像偏暗", intent="manual").status == "no_match"
    assert search("卷帘快门", intent="manual").documents[0].document_id == "manual"


@pytest.mark.parametrize("question,expected", [
    ("图像偏暗怎么调曝光", "Q004"), ("图像偏暗怎么调光源亮度", "Q004"),
    ("过曝怎么调整曝光", "Q005"), ("掉线带宽", "Q002"), ("相机丢帧带宽", "Q003"),
])
def test_focus_over_common_controls(question: str, expected: str) -> None:
    assert [f.fragment_id for f in search(question).fragments] == [expected]


@pytest.mark.parametrize("question", ["相机图像如何调整？", "图像如何进行天文星轨校准？", "相机", "如何设置火星导航？"])
def test_absent(question: str) -> None:
    hit = search(question)
    assert hit.status == "no_match" and hit.answer == "知识库未收录" and not hit.evidence


@pytest.mark.parametrize("fields", [
    {"intent": "case"}, {"intent": "drawing"}, {"variant_id": "v"}, {"model": "AX7C10M/CK250"},
    {"intent": "upload", "attachment_id": "a"}, {"attachment_id": "a"},
    {"min_score": 0.0}, {"min_score": 0.8},
])
def test_unsupported(fields: dict[str, object]) -> None:
    hit = search("图像过曝", **fields)
    assert hit.status == "error" and not hit.fragments
    assert hit.error_code == ("unavailable" if "min_score" in fields else "invalid_request")


def test_empty_or_self_authorized() -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest(question="  ")
    with pytest.raises(ValidationError):
        RetrievalRequest(question="图像偏暗", scopes=["admin"])
    assert search("", model="X").status == "error"


@pytest.mark.parametrize("question,expected", [
    ("光源亮度不足怎么办？", "Q004"), ("图像欠曝，如何调曝光？", "Q004"),
    ("光源亮度不够怎么调", "Q004"), ("光源亮度太低", "Q004"),
    ("怎么设置全局参数", None), ("相机掉线后如何读取配置文件", None),
    ("图像过曝，不是偏暗，怎么调？", "Q005"), ("不是过曝，是曝光不足", "Q004"),
    ("图像并非偏暗，而是过曝", "Q005"), ("图像不是过曝", None),
    ("一半偏暗，一半过曝", None), ("暗场光源工作电压是多少？", None),
    ("如何保存全局变量？", None), ("相机掉线的日志文件存在哪个目录？", None),
    ("拖影达标为什么仍有几何失真？", "shutter"),
    ("卷帘快门相机采集时一直丢帧，帧率上不去？", "Q003"),
    ("LAB-CC1-C060-GR1-00 是全局快门吗？", None),
    ("请问MV-ID3013PM是否为卷帘快门？", None), ("F06", "Q006"),
])
def test_requested_fact_and_direction(question: str, expected: str | None) -> None:
    for hit in (search(question, top_k=1), search(question)):
        if expected is None:
            assert hit.status == "no_match" and not hit.evidence and not hit.fragments
        else:
            assert hit.status == "ok" and [f.fragment_id for f in hit.fragments] == [expected]
            assert all(e.evidence_id == expected for e in hit.evidence)


@pytest.mark.parametrize("question,expected", [
    ("光源亮度低怎么办？", "Q004"), ("如何增加光源亮度？", "Q004"),
    ("图像没过曝，怎么调整？", None), ("图像没有过曝", None),
    ("图像很暗，如何通过曝光调整？", "Q004"), ("画面暗，光源亮度怎么调？", "Q004"),
    ("如何通过曝光时间计算帧率？", None), ("如何通过曝光提高亮度？", "Q004"),
    ("光源亮度高怎么办", "Q005"), ("怎么降低光源亮度", "Q005"),
    ("光源亮度", None), ("通过曝光", None),
])
def test_direction_required(question: str, expected: str | None) -> None:
    for h in (search(question, top_k=1), search(question)):
        assert [f.fragment_id for f in h.fragments] == ([expected] if expected else [])
        assert h.status == ("ok" if expected else "no_match")


@pytest.mark.parametrize("model", ["F384", "Turing F1024", "Turing F1280", "F17", "F00"])
def test_model_not_formula(model: str) -> None:
    for limit in (1, 8):
        h = search(model + " 是卷帘快门吗？", top_k=limit)
        assert h.status == "no_match" and not h.evidence


def test_technical_tokens() -> None:
    from rag_service.text_matching import query_terms

    for n in range(1, 17):
        assert query_terms(f"F{n:02}") == {f"f{n:02}"}
    for token in ("2D", "3D", "GigE", "10GigE", "USB3", "USB3.0", "3ns/px", "300mm/s", "0.5mm", "25fps", "5μm"):
        assert token.casefold() in query_terms(token)


@pytest.mark.parametrize("subject", ["3D 点云空洞", "ROI 3ns/px", "GigE、USB3、CXP、10GigE"])
def test_technical_question(subject: str) -> None:
    # 人工样本只验证技术标识能参与检索。
    from knowledge_samples import FAQ, fragment, memory

    f = fragment(FAQ, "demo", "测试章节", subject, "人工技术样本 " + subject)
    assert search(subject, memory((FAQ,), (f,)), top_k=1).fragments[0].fragment_id == "demo"


def test_body_action_requires_direction() -> None:
    from knowledge_samples import FAQ, fragment, memory

    # 两段人工文字标题一致，只有正文能区分操作方向。
    rows = tuple(fragment(FAQ, fid, fid, "光源亮度", action)
                 for fid, action in (("up", "增加光源亮度"), ("down", "降低光源亮度")))
    data = memory((FAQ,), rows)
    assert search("光源亮度", data).status == "no_match"
    for question, expected in (("光源亮度低", "up"), ("图像过曝", "down")):
        assert [f.fragment_id for f in search(question, data).fragments] == [expected]
