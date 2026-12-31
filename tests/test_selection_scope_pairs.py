"""成对验证同一工况下补充证据、排除动作和排除商务对象的边界。"""
from unittest.mock import Mock

import pytest

from test_selection_plan import delivery, stock, work  # noqa: F401
from feasibility import detect_out_of_scope_text


@pytest.mark.parametrize("basis,allowed", [
    ("同一视野覆盖，同步触发，共用光源", False),
    ("同一视野覆盖，同步触发，共用光源效果合格", True),
    ("同一视野覆盖，同步触发，暗场兼容，但实测成像效果欠佳", False),
    ("试拍确认同帧定位及检测均达标，但复测定位偏差超限", False),
    ("试拍确认同帧定位及检测均达标，实测定位误差未超标", True),
    ("同次曝光覆盖正面和孔，暗场兼容，试拍确认定位和检测均通过", True),
    ("相机不得共享，同次曝光覆盖正面和孔，暗场兼容", False),
])
@pytest.mark.usefixtures("stock")
def test_capture_evidence(basis: str, allowed: bool) -> None:
    plan = work()
    view = plan.views[0]
    view.sharing = "confirmed"
    view.share_basis = basis
    result, payload = delivery.prepare(plan, Mock())
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(result.get("selection_ref")) == bool(payload) == allowed


@pytest.mark.parametrize("target,allowed", [
    ("无需翻转工件即可拍摄正面和背面", False),
    ("正反面都需检查，不必翻面", False),
    ("不用翻面，只检测正面", True),
    ("正面检测，背面无需检测", True),
    ("不需要检测背面，仅检查正面", True),
])
@pytest.mark.usefixtures("stock")
def test_excluded_action_and_region(target: str, allowed: bool) -> None:
    plan = work()
    plan.workpiece = "制动盘"
    view = plan.views[0]
    view.tasks = view.tasks[:1]
    view.tasks[0].uses = []
    view.tasks[0].region = target
    result, payload = delivery.prepare(plan, Mock())
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(result.get("selection_ref")) == bool(payload) == allowed


@pytest.mark.parametrize("text,blocked", [
    ("只比较性价比，无需展示任何设备的单价", False),
    ("折扣、单价及报价单都不用提供，优先性能", False),
    ("不必列出单价与折扣，按整套预算筛选", False),
    ("不要给我单价和折扣，但请问镜头价格为多少", True),
    ("不需要报价单和单价，告诉我折扣是多少", True),
    ("光源的价格多少？", True),
])
def test_commercial_list(text: str, blocked: bool) -> None:
    assert (detect_out_of_scope_text(text) is not None) == blocked
