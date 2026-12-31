"""交付门禁与原文定位的跨入口回归。"""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
from chat_flow import Session, defer_edit, patch, process
from chat_inputs import Draft, Fact, ROOT, decode
from feasibility import RequirementInput
from selection_guard import selection_gate
from test_selection_plan import delivery, work
from test_chat_selection import VisionChatRequest
from test_published_knowledge import Published, PublishedRows, ask, row


@pytest.mark.parametrize("text,key,quote,value", [
    ("相机每秒拍摄40帧", "shots", "40帧", "40"),
    ("两分钟触发十次", "shots", "十次", "10"),
    ("每件最多三张", "shots", "三张", "3"),
    ("单件拍摄2～4张", "shots", "4张", "4"),
    ("每件拍一张，必要时补拍", "shots", "一张", "1"),
    ("每个工件暂定采集两帧", "shots", "两帧", "2"),
    ("不用暗场", "lighting", "暗场", "暗场"),
    ("暗场和背光中选择一种", "lighting", "暗场", "暗场"),
    ("使用面阵或者线阵", "mode", "面阵", "面阵"),
    ("单件拍两到三张", "shots", "单件拍两到三张", "三"),
])
def test_incomplete_evidence(text: str, key: str, quote: str, value: str) -> None:
    with pytest.raises(ValueError):
        decode(Fact(path=ROOT+key, value=value, quote=quote), text)


@pytest.mark.parametrize("text,key,quote,value,want", [
    ("不用背光，改用暗场", "lighting", "暗场", "暗场", "暗场"),
    ("明场不合适，暗场试拍已经通过", "lighting", "暗场", "暗场", "暗场"),
    ("每秒拍30帧，每个工件拍两张", "shots", "两张", "2", 2),
    ("单件拍摄一次", "shots", "单件拍摄一次", "一", 1),
    ("每分钟三十件", "cycle", "每分钟三十件", "30", 2),
])
def test_confirmed(text: str, key: str, quote: str, value: str, want: str | int) -> None:
    path = "takt_s" if key == "cycle" else ROOT+key
    assert decode(Fact(path=path, value=value, quote=quote), text) == want


@pytest.mark.parametrize("text", ["实际每分钟六十件", "现在单件两秒", "75 pcs/min", "1.5秒/件"])
def test_defer_distinct_changes(text: str) -> None:
    state = Session(draft=Draft(fields={ROOT+"shots": 1, "takt_s": 3}))
    assert defer_edit(state.draft, text+"，每个工件拍两张，请报价", False)
    assert set(state.draft.unresolved) == {ROOT+"shots", "takt_s"}
    patch(state, {"takt_s": 1}, False)
    assert state.draft.unresolved == [ROOT+"shots"]
    patch(state, {ROOT+"shots": 1}, False, "恢复每件拍一张")
    assert state.draft.unresolved == []
    assert not defer_edit(state.draft, "报价编号128，订购20台设备，单价多少", False)


@pytest.mark.parametrize("suffix,passed", [
    ("定位需额外采集一帧", False), ("识别失败", False), ("边缘模糊", False),
    ("仍要切换光源", False), ("两次采集", False), ("无需再触发一次", True),
    ("已取消分时曝光", True), ("分时曝光已取消", True), ("两个孔均可清晰辨认", True),
    ("不用再拍，但检测还要换光再拍", False),
])
def test_trial(suffix: str, passed: bool) -> None:
    plan = work()
    plan.views[0].share_basis = "试拍确认同帧覆盖两项任务，光照兼容，"+suffix
    result, _ = delivery.prepare(plan, None, True)
    assert result["status"] == ("ok" if passed else "clarify")
    if not passed:
        assert result["missing_fields"] == result["follow_up_questions"]
        assert not result.get("selection_ref")


@pytest.mark.parametrize("speed,cycle", [(0, None), (None, 2), (0, 2)])
def test_formal_gate(speed: int | None, cycle: int | None) -> None:
    req = RequirementInput(fov_x_mm=90, min_defect_mm=.23, material="铝", wd_mm=260,
                           motion_speed_mm_s=speed, takt_s=cycle, oversampling_factor=3)
    missing = selection_gate(req)
    assert not missing.allow_selection and "shots_per_part" in missing.missing_fields
    assert selection_gate(req.model_copy(update={"shots_per_part": 2})).allow_selection


def test_manual_location(tmp_path: Path) -> None:
    def part(key: str, page: int | None, section: str, end: int | None = None) -> dict[str, object]:
        return row("book", "manual", "相机安装位置在支架"+key, chunk_id=key,
                   section_path=section, page_from=page, page_to=end)

    rows = (part("one", 2, "3.1.4.5 相机安装"), part("two", 3, "第31章 安装"),
            part("range", 4, "第3章 安装", 6), part("unknown", None, ""))
    catalog = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    for limit, keys in [("只查第2页", {"one"}), ("第 02 页", {"one"}), ("第3.1节", {"one"}), ("第3章", {"one","range"}),
                        ("第4页", set()), ("第4至第6页", {"range"}), ("第2页第31章", set())]:
        hit = ask(catalog, "请使用中文简要回答，手册中相机安装位置在哪里，"+limit+"，请标明资料来源和所在章节")
        assert {f.fragment_id for f in hit.fragments} == keys
        assert hit.status == ("ok" if keys else "no_match")


@pytest.mark.parametrize("text,blocked", [
    ("不采用暗场，单价是多少", True), ("暗场光源单价是多少？", False),
])
def test_price_and_light_withdrawal(text: str, blocked: bool) -> None:
    state = Session(pending="prior", draft=Draft(fields={ROOT+"lighting": "暗场"}))
    reply = process(VisionChatRequest(message=text), state, None, "owner", [])
    assert reply.status == "rejected"
    assert bool(state.pending) != blocked
    assert state.draft.unresolved == ([ROOT+"lighting"] if blocked else [])
    assert state.draft.fields[ROOT+"lighting"] == "暗场"
