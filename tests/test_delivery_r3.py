"""交付前复核光路、单帧共用与原文页码。"""
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
from chat_flow import Reply, Session, patch, process
from chat_inputs import Draft, ROOT
from test_chat_selection import VisionChatRequest
from test_selection_plan import Stock, delivery, work, stock
from test_published_knowledge import Published, PublishedRows, ask, row


@pytest.mark.parametrize("old,note,changed", [
    ("背光", "目前采用同轴照明", True), ("同轴", "光路为背光", True),
    ("暗场", "使用环形暗场光源", False), ("背光", "暗场光源", False),
    ("暗场", "是否可以用同轴", False), ("同轴", "考虑用线光或背光", False),
])
def test_light_declaration(old: str, note: str, changed: bool) -> None:
    key = ROOT+"lighting"
    state = Session(draft=Draft(fields={key: old}), pending="active")
    answer = process(VisionChatRequest(message=note+"，单价是多少"), state, None, "owner", [])
    assert answer.status == "rejected" and state.draft.fields[key] == old
    assert state.draft.unresolved == ([key] if changed else [])
    assert bool(state.pending) != changed


def test_delivery_cache_and_partial_restatement() -> None:
    key = ROOT+"lighting"
    state = Session(draft=Draft(fields={key: "背光", "takt_s": 1}),
                    delivered=Reply(status="generated", reply_markdown="历史方案", solution_id=1))
    message = "每件耗时三秒，照明使用同轴，单价多少"
    assert process(VisionChatRequest(message=message), state, None, "owner", []).status == "rejected"
    assert not state.delivered and set(state.draft.unresolved) == {key, "takt_s"}
    patch(state, {"takt_s": 3}, False)
    reply = process(VisionChatRequest(message="确认生成方案"), state, None, "owner", [])
    assert reply.status == "clarify" and not reply.files and not reply.solution_id
    assert state.draft.unresolved == [key]
    patch(state, {key: "同轴"}, False, "使用同轴")
    assert not state.draft.unresolved and state.draft.fields[key] == "同轴"


@pytest.mark.parametrize("detail,valid", [
    ("外触发，每件两次", False), ("定位一次，检测一次", False),
    ("每件三次硬件触发", False), ("每件多次外触发", False), ("外触发，触发次数为3", False),
    ("定位和检测各自软件触发一次", False), ("两任务共用一次外触发", True),
    ("两个目标一次曝光", True), ("无需再次外触发", True), ("两次内触发要求已取消", True),
])
def test_capture_mode_and_count(detail: str, valid: bool, stock: Stock) -> None:
    plan = work()
    plan.views[0].share_basis = "试拍确认同帧覆盖正面，暗场兼容，"+detail
    answer = delivery.prepare(plan, Mock())[0]
    assert answer["status"] == ("ok" if valid else "clarify")
    assert bool(answer.get("selection_ref")) == valid


@pytest.mark.parametrize("limit,expected", [
    ("仅参考第六页", True), ("只查６页", True), ("页码是06", True),
    ("请附原文及页码", True), ("共30页", True), ("页码为十", False),
    ("页码限定为未知", False), ("只查第X页", False), ("页码：6.2", False),
])
def test_page_scope(limit: str, expected: bool, tmp_path: Path) -> None:
    entry = row("book", "manual", "相机安装位置在平台后侧。", page_from=6, page_to=6)
    catalog = Published(lambda _: PublishedRows((entry,), ()), tmp_path, "demo")
    answer = ask(catalog, "手册中相机安装位置在哪里，"+limit)
    assert bool(answer.fragments) == expected
    assert ("平台后侧" in answer.answer) == expected
