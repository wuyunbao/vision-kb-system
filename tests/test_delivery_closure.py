"""交付入口回归，使用合成事实和正式判定函数。"""
from unittest.mock import MagicMock

import pytest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
import chat_gateway
from chat_flow import Session, natural

from test_selection_plan import delivery, work
from chat_inputs import Draft, Extraction, Fact, checks, collected, decode
from feasibility import RequirementInput
from rag_service.text_matching import subject


@pytest.mark.parametrize("suffix,status", [
    ("无分时曝光", "ok"), ("不需要补拍，但另一个任务需要分帧", "clarify"),
    ("并非无需分时曝光", "clarify"), ("还未确认是否需要分时", "clarify"),
    ("没有触发冲突，精度不达标", "clarify"), ("分别触发", "clarify"),
])
def test_shared_capture(suffix: str, status: str) -> None:
    plan = work()
    plan.views[0].share_basis = "试拍确认同一帧覆盖整个视野，光照对两项任务均适合，" + suffix
    assert delivery.prepare(plan, None, True)[0]["status"] == status


@pytest.mark.parametrize("text,n,want", [
    ("每分钟30件", "30", 2), ("120 pcs/min", "120", .5), ("一秒钟一个", "1", 1),
    ("每件2秒", "2", 2), ("节拍为0.8s", "0.8", .8), ("3秒/件", "3", 3),
])
def test_cycle(text: str, n: str, want: float) -> None:
    assert decode(Fact(path="takt_s", quote=text, value=n), text) == want


@pytest.mark.parametrize("path,text,n,want", [
    ("shots", "每件拍两张", "2", 2), ("shots", "同步触发一次", "一", 1),
    ("lighting", "低角度条形暗场照明", "低角度条形暗场照明", "暗场"),
    ("lighting", "同轴明场", "同轴", "同轴"),
    ("tasks.0.kind", "正面毛刺检测", "表面缺陷检测", "surface"),
    ("tasks.0.kind", "孔径尺寸测量", "测量", "measurement"),
    ("tasks.0.kind", "二维码识别", "读码识别", "code"),
    ("tasks.0.kind", "OCR字符识别", "字符识别", "ocr"),
])
def test_grounded_terms(path: str, text: str, n: str, want: str | int) -> None:
    assert decode(Fact(path="views.0."+path, quote=text, value=n), text) == want


@pytest.mark.parametrize("path,text,n", [
    ("takt_s", "每分钟40件", "60"), ("views.0.shots", "先定位再补拍", "1"),
    ("views.0.shots", "拍一张再拍两张", "1"),
    ("views.0.tasks.0.kind", "孔定位", "检测"),
    ("views.0.lighting", "暗场或背光", "暗场"),
])
def test_no_inference(path: str, text: str, n: str) -> None:
    with pytest.raises(ValueError):
        decode(Fact(path=path, quote=text, value=n), text)


def test_independent_facts_do_not_clear_edits() -> None:
    assert RequirementInput().shots_per_part is None
    text = "静止，节拍3"
    facts = Extraction(intent="update", facts=[
        Fact(path="views.0.speed_mm_s", quote="静止", value="静止"),
        Fact(path="takt_s", quote="节拍3", value="3"),
    ])
    fields, missing = collected(Draft(), facts, text)
    assert fields == {"views.0.speed_mm_s": 0} and missing == ["takt_s"]
    assert checks(Draft(fields=fields, unresolved=missing))[0]
    with pytest.raises(ValueError):
        collected(Draft(fields=fields), facts, text)


@pytest.mark.parametrize("tail", ["？请附上原文和出处", "，请标明页码", "并提供来源", "，用表格列出"])
def test_preserve_constraints(tail: str) -> None:
    question = "镜头手册V2.5第3页图2-3如何调焦"
    assert subject(question+tail) == question
    for limit in ("，请附安装步骤", "，请提供相关图片", "，请给出图2-5"):
        assert subject(question+limit) == question+limit


def test_sampling_scope_and_first_name() -> None:
    data = Extraction(intent="restart", facts=[
        Fact(path="workpiece", value="端板", quote="工件是端板"),
        Fact(path="views.0.k", value="5", quote="采样系数5"),
    ])
    draft = Draft(fields={"views.0.shots": 2})
    text = "工件是端板，采样系数5"
    fields, missing = collected(draft, data, text)
    assert fields["views.0.tasks.0.k"] == 5 and not missing and data.intent == "update"
    draft.fields["views.0.tasks.1.kind"] = "code"
    with pytest.raises(ValueError):
        collected(draft, data, text)


@pytest.mark.parametrize("end", ["无分时曝光", "没有分别触发", "不进行分时曝光", "不需要额外补拍", "不采用异步采集"])
def test_negated_actions(end: str) -> None:
    plan = work()
    plan.views[0].share_basis = "同一帧覆盖孔和正面，照明兼容，" + end
    assert delivery.prepare(plan, None, True)[0]["status"] == "ok"
    plan.views[0].share_basis += "，但照明不适合划痕检测"
    assert delivery.prepare(plan, None, True)[0]["status"] == "clarify"


@pytest.mark.parametrize("finish,content,reason", [
    ("length", "", "截断"), ("stop", "不是JSON", "结构化需求"), ("stop", "", "未返回需求内容"),
])
def test_model_boundaries(monkeypatch: pytest.MonkeyPatch, finish: str, content: str, reason: str) -> None:
    for key, val in (("LLM_MODEL", "deepseek-flash"), ("LLM_BASE_URL", "https://mock.invalid"),
                     ("LLM_API_KEY", "synthetic")):
        monkeypatch.setenv(key, val)
    client = MagicMock()
    monkeypatch.setattr(chat_gateway.httpx, "Client", client)
    post = client.return_value.__enter__.return_value.post
    post.return_value.json.return_value = {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
    }
    with pytest.raises(chat_gateway.ExtractionError, match=reason):
        natural(Session(), "请为端盖做定位选型", [])
    payload = post.call_args.kwargs["json"]
    assert payload["thinking"]["type"] == "disabled"
    assert payload["response_format"]["type"] == "json_object"
    post.assert_called_once()


def test_fact_provenance_and_conflict() -> None:
    fact = Fact(path="views.0.wd_mm", value="120", quote="WD120mm")
    other = Fact(path=fact.path, value="135", quote="WD135mm")
    with pytest.raises(ValueError):
        decode(fact, "WD130mm")
    with pytest.raises(ValueError):
        collected(Draft(), Extraction(intent="update", facts=[fact, other]), "WD120mm，WD135mm")
