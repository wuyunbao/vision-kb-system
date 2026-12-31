"""独立对照采集变更、否定作用域、引用上下文和章节路径。"""
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
from chat_flow import Session, patch, process
from chat_inputs import Draft, Fact, ROOT, decode
from test_chat_selection import VisionChatRequest
from test_selection_plan import Stock, delivery, work, stock
from test_published_knowledge import Published, PublishedRows, ask, row


@pytest.mark.parametrize("note,key", [
    ("每分钟加工四十件", "takt_s"), ("单件耗时三秒", "takt_s"),
    ("生产速度加快", ROOT+"speed_mm_s"), ("原光路试拍失败", ROOT+"lighting"),
    ("相机拍不到工件", ROOT+"mode"), ("原来每件一张的方案", ""),
    ("订货三十台", ""), ("使用的相机型号为Z420", ""),
])
def test_rejected_evidence(note: str, key: str) -> None:
    fields = {ROOT+"shots": 1, ROOT+"lighting": "暗场", "takt_s": 1}
    state = Session(draft=Draft(fields=fields), pending="selected")
    reply = process(VisionChatRequest(message=note+"，单价是多少"), state, None, "owner", [])
    assert reply.status == "rejected" and bool(state.pending) == (not key)
    assert state.draft.fields == fields
    assert state.draft.unresolved == ([key] if key else [])


def test_recovery_requires_independent_evidence() -> None:
    state = Session(draft=Draft(fields={ROOT+"wd_mm": 320, ROOT+"lighting": "暗场", "takt_s": 1}))
    message = "工作距离改成380毫米，单件需要两秒，原光照拍不到划痕，单价多少"
    assert process(VisionChatRequest(message=message), state, None, "owner", []).status == "rejected"
    assert set(state.draft.unresolved) == {ROOT+"lighting", ROOT+"wd_mm", "takt_s"}
    patch(state, {"takt_s": 2, ROOT+"wd_mm": 380}, False)
    assert state.draft.unresolved == [ROOT+"lighting"]
    patch(state, {ROOT+"lighting": "背光"}, False, "改用背光")
    assert not state.draft.unresolved


@pytest.mark.parametrize("tail,allowed", [
    ("两任务各自采集一帧", False), ("各任务需单独拍摄", False), ("另需曝光一次", False), ("需第二次触发", False),
    ("无运动模糊，但读码失败", False), ("定位正常但缺陷不可见", False),
    ("未产生漏检，无需再次触发", True), ("没有检测失败", True),
    ("两个定位孔均清晰，未出现运动模糊", True), ("补拍要求已取消", True),
])
def test_shared_actions(tail: str, allowed: bool, stock: Stock) -> None:
    plan = work()
    plan.views[0].share_basis = "试拍确认同帧覆盖整个正面，暗场兼容，"+tail
    result = delivery.prepare(plan, Mock())[0]
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(result.get("selection_ref")) == allowed


@pytest.mark.parametrize("message,quote", [
    ("单件采集三帧以下", "三帧"), ("每件预计三帧", "三帧"), ("每件拍三帧、或四帧", "三帧"),
    ("每件拍三帧，另外补拍", "三帧"), ("每秒三帧", "三帧"),
    ("原用背光，现在改用暗场", "背光"), ("现场禁止背光", "背光"),
    ("背光试拍不合格", "背光"), ("不选背光，背光作为备选", "背光"),
    ("每件拍两张，工作距离200到300毫米", "工作距离200"),
])
def test_excerpt(message: str, quote: str) -> None:
    path, value = ("shots", "3") if "帧" in quote else ("lighting", "背光")
    if "距离" in quote:
        path, value = "wd_mm", "200"
    with pytest.raises(ValueError):
        decode(Fact(path=ROOT+path, quote=quote, value=value), message)


def test_independent_range() -> None:
    fact = Fact(path=ROOT+"shots", quote="三帧", value="3")
    assert decode(fact, "单件恰好拍三帧，工作距离200到300毫米") == 3


def test_paths_and_ranges(tmp_path: Path) -> None:
    rows = tuple(row("book", "manual", "相机安装位置在支架"+key, chunk_id=key,
                     section_path=section, page_from=start, page_to=end)
                 for key, section, start, end in [
                     ("front", "第九章 支架 / 第四节 安装", 102, None),
                     ("back", "4.9.1.2 安装", 12, 14),
                 ])
    catalog = Published(lambda _: PublishedRows(rows, ()), tmp_path, "demo")
    for query, key in [("第四章", "back"), ("第四节", "front"), ("第一百零二页", "front"),
                       ("第９章第４节", "front"), ("第4.9节", "back"), ("第9章第9节", ""),
                       ("第十二页至第十四页", "back"), ("第12页", ""), ("第014页到第102页", "front")]:
        answer = ask(catalog, "手册中相机安装位置在哪里，"+query+"，请简要说明并注明文档来源")
        assert {f.fragment_id for f in answer.fragments} == ({key} if key else set())
        if query == "第９章第４节":
            assert "第9章第4节" in answer.answer
