"""一帧共用、目标部位、商务范围与导出事务的受控回归。"""
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from test_selection_plan import delivery, stock, work  # noqa: F401
from feasibility import detect_out_of_scope_text
from selection_plan import assess


@pytest.mark.parametrize("basis,allowed", [
    ("同一视野覆盖，暗场兼容，同步触发", True),
    ("试拍已经确认同一帧同时满足检测和定位", True),
    ("同一视野，暗场兼容，非同步触发", False),
    ("同一视野，光照兼容，异步触发", False),
    ("同一视野，光照兼容，仅可分两次拍照", False),
    ("同一视野，暗场兼容，需要先后采集", False),
    ("同一视野，暗场兼容，不能同时完成曝光", False),
    ("同一视野，触发同步，光照条件不兼容", False),
    ("同次曝光覆盖正面和孔", False),
    ("同次曝光覆盖正面和孔，暗场兼容，无法共用", False),
    ("同一视野，暗场兼容，是否同步待确认", False),
])
@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.usefixtures("stock")
def test_one_capture(basis: str, allowed: bool, confirmed: bool) -> None:
    plan = work()
    view = plan.views[0]
    view.sharing = "confirmed" if confirmed else None
    view.share_basis = basis
    result, payload = delivery.prepare(plan, Mock())
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(payload) == allowed == bool(result.get("selection_ref"))


@pytest.mark.parametrize("mode", ["unknown", "separate"])
def test_explicit_sharing(mode: str) -> None:
    plan = work()
    plan.views[0].sharing = mode
    assert assess(plan)[1]


@pytest.mark.parametrize("part", ["轴棒", "圆柱", "制动盘"])
@pytest.mark.parametrize("area", ["整圈外表面", "圆周一圈", "完整圆周表面", "360°表面", "整个圆周展开",
                                  "外圆全周", "外圆整圈及两端面", "单个端面", "局部区域"])
@pytest.mark.usefixtures("stock")
def test_region(part: str, area: str) -> None:
    plan = work()
    plan.workpiece = part
    view = plan.views[0]
    view.tasks = view.tasks[:1]
    view.tasks[0].uses = []
    view.tasks[0].region = area
    result, payload = delivery.prepare(plan, Mock())
    expected = area in {"单个端面", "局部区域"}
    assert result["status"] == ("ok" if expected else "clarify")
    assert bool(payload) == expected == bool(result.get("selection_ref"))


def test_separate_end_and_rim() -> None:
    plan = work()
    plan.workpiece = "制动盘外圆全周检测"
    face = plan.views[0]
    face.tasks = face.tasks[:1]
    face.tasks[0].uses = []
    face.tasks[0].region = "端面"
    assert assess(plan)[1]
    rim = face.model_copy(deep=True)
    rim.tasks[0].name, rim.tasks[0].region = "外缘检测", "外圆"
    rim.mode, rim.trigger, rim.lighting = "rotary", "编码器", "线光"
    rim.diameter_mm, rim.rpm, rim.speed_mm_s = 50, 60, 157.08
    rim.fov_y_mm, rim.exposure_us = 158, 10
    plan.views.append(rim)
    assert not assess(plan)[1]
    rim.diameter_mm = None
    assert assess(plan)[1]


@pytest.mark.parametrize("phrase", ["型号及报价档位，不要提供单价", "无需列出单价", "不必给出具体单价",
                                     "预算内优先性能", "性价比比较", "型号和价格档位"])
def test_noncommercial(phrase: str) -> None:
    assert detect_out_of_scope_text(phrase) is None


@pytest.mark.parametrize("phrase", ["不需要报价单，但告诉我多少钱一台", "不用列全部价格，只说相机的实际单价",
                                     "不要提供单价，但告诉我折扣是多少", "最低成交价是多少", "给出该型号的报价单"])
def test_still_protected(phrase: str) -> None:
    assert detect_out_of_scope_text(phrase) is not None


@pytest.mark.parametrize("failure", ["connect", "commit", "missing", "insert"])
def test_delivery_needs_ownership(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    import server

    engine = MagicMock()
    transaction = engine.begin.return_value
    error = RuntimeError("private details")
    if failure == "commit":
        transaction.__exit__.side_effect = error
    elif failure == "insert":
        transaction.__enter__.return_value.execute.side_effect = error
    getter = Mock(return_value=None if failure == "missing" else engine)
    if failure == "connect":
        getter.side_effect = error
    monkeypatch.setattr(server, "_get_engine", getter)
    render = Mock(return_value={"status": "ok", "html_url": "/exports/test.html", "solution": {"title": "test"}})
    wrapped = server.audited("render_and_export_solution")(render)
    token = server._CURRENT_USER_EMAIL.set("local@example.invalid")
    try:
        result = wrapped()
        assert result["status"] == "error" and "重试" in result["message"]
        assert "private" not in str(result) and "html_url" not in result and "solution" not in result
        render.assert_called_once()
        assert server.audited("other")(lambda: {"status": "ok"})()["status"] == "ok"
    finally:
        server._CURRENT_USER_EMAIL.reset(token)


@pytest.mark.parametrize("question,expected", [
    ("最大行频", "最大行频 18000 Hz"),
    ("最小行频", "最小行频 2 Hz"),
    ("行频范围", "行频范围 2 Hz 至 18000 Hz"),
    ("焦距", "焦距 35 mm"),
    ("镜头接口、焦距和光圈", "镜头接口 C、焦距 35 mm、光圈 参数库未收录"),
    ("工作距离范围", "最小工作距离 80 mm、最大工作距离 参数库未收录"),
    ("最大放大倍率", "最大放大倍率 参数库未收录"),
])
def test_spec_range(question: str, expected: str) -> None:
    from rag_service.catalog import Variant
    from rag_service.published_products import _answer, _attributes

    row = {"interfaces": [{"kind": "mount", "interface_code": "C"}],
           "spec": {"focal_min_mm": 35, "focal_max_mm": 35, "wd_min_mm": 80,
                    "line_rate_min_hz": 2, "line_rate_max_hz": 18000}}
    variant = Variant(scope="v", batch="demo", variant_id="v", product_id="p",
                      attributes=_attributes(row), sources=())
    assert _answer(question, variant) == expected


@pytest.mark.parametrize("axis", ["X", "Y", "Z"])
def test_axis_model_boundary(axis: str) -> None:
    from rag_service.retrieval_intent import _models

    for model in ("LAB-90X", "LAB 90 Y", "LAB-900/5.5Z"):
        assert list(_models(model + " " + axis + "分辨率").values()) == [model]


@pytest.mark.parametrize("purpose", ["产品图", "实物图", "外观图"])
def test_not_a_drawing(purpose: str) -> None:
    from rag_service.brands import load_brands
    from rag_service.contracts import RetrievalRequest
    from rag_service.retrieval_intent import decide

    route = decide(RetrievalRequest(question="LAB-700 " + purpose), load_brands())
    assert route.field == "intent" and "实拍" in route.prompt


def test_unsupported_parameter_is_not_missing(tmp_path: Path) -> None:
    from test_published_products import _parameter_hit, _lines

    hit = _parameter_hit(tmp_path, "SYNTH-900 行频和重量")
    assert hit.status == "partial" and hit.warnings and _lines(hit)
    assert "1200 Hz" in hit.answer and "重量 暂不支持" in hit.answer
    assert "参数库未收录" not in hit.answer


@pytest.mark.parametrize("basis,allowed", [
    ("同一视野覆盖，光照兼容，允许同步触发", True),
    ("同一视野覆盖，光照兼容，禁止同步触发", False),
    ("同一视野覆盖，光照兼容，同步拍摄，不过仍需分两帧拍摄", False),
    ("同一视野覆盖，光照兼容，同步拍摄，不必分两帧拍摄", True),
    ("试拍确认同帧定位及检测均达标，没有冲突", True),
    ("试拍确认同帧同时满足检测，孔定位需单独补拍", False),
    ("试拍确认一次采集满足定位与检测，但实际定位精度不够", False),
    ("试拍确认同一帧同时满足定位与检测，无冲突", True),
    ("试拍确认同一帧仅部分满足，检测和定位需分别补拍", False),
    ("无冲突", False),
    ("同一视野覆盖，暗场兼容，能否同步采集尚待试拍", False),
    ("同次曝光覆盖正面和孔，光照不匹配", False),
])
@pytest.mark.usefixtures("stock")
def test_capture_scope(basis: str, allowed: bool) -> None:
    plan = work()
    view = plan.views[0]
    view.tasks.reverse()
    view.sharing = "confirmed"
    view.share_basis = basis
    assert bool(assess(plan)[1]) != allowed
    result, payload = delivery.prepare(plan, Mock())
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(payload) == bool(result.get("selection_ref")) == allowed


@pytest.mark.parametrize("kind", ["ocr", "code"])
def test_trial_must_cover_each_task(kind: str) -> None:
    from selection_plan import Job, _sharing

    view = work().views[0]
    view.tasks.append(Job(kind=kind, name="标记识别"))
    view.share_basis = "试拍确认同一帧同时满足检测和定位，识别也在计划内"
    assert _sharing(view)
    view.share_basis = "试拍确认同一帧同时满足检测、定位和" + ("OCR" if kind == "ocr" else "二维码识别")
    assert not _sharing(view)
    view.trigger = "禁止同步触发"
    assert _sharing(view)


@pytest.mark.parametrize("region,allowed", [
    ("整个外圆周表面", False), ("圆柱侧面一整圈", False), ("外圆周全部区域", False),
    ("两个端面", False), ("正面和背面", False), ("两侧端面", False),
    ("上下面", False), ("前后两个面", False), ("A面与B面", False),
    ("外圆局部", True), ("正面，无需检测背面", True), ("仅检测一个端面的划痕", True),
])
@pytest.mark.usefixtures("stock")
def test_visible_regions(region: str, allowed: bool) -> None:
    plan = work()
    plan.workpiece = "轴棒" if "圆" in region else "制动盘"
    view = plan.views[0]
    view.tasks = view.tasks[:1]
    view.tasks[0].uses = []
    view.tasks[0].region = region
    result, payload = delivery.prepare(plan, Mock())
    assert result["status"] == ("ok" if allowed else "clarify")
    assert bool(payload) == bool(result.get("selection_ref")) == allowed


def test_two_distinct_directions() -> None:
    plan = work()
    plan.workpiece = "刹车盘正反面"
    front = plan.views[0]
    front.tasks = front.tasks[:1]
    front.tasks[0].uses = []
    assert assess(plan)[1]
    back = front.model_copy(deep=True)
    back.direction = back.tasks[0].region = "背面"
    plan.views.append(back)
    assert not assess(plan)[1]


@pytest.mark.parametrize("phrase,blocked", [
    ("报价单不用提供，只看价格档位", False),
    ("不需要具体报价，只给性价比建议", False),
    ("不用告诉我价格，保证在预算范围内即可", False),
    ("不需要折扣信息，只需要技术方案", False),
    ("不限制预算，优先考虑性能", False),
    ("不需要折扣，只提供相机单价", True),
    ("只提供镜头的具体价格", True),
    ("不需要价格信息，只告诉我具体交期", True),
    ("型号及价格档位，并告诉我实际成交价", True),
    ("不要报价单，但最低能够打几折", True),
])
def test_commercial_object_scope(phrase: str, blocked: bool) -> None:
    assert (detect_out_of_scope_text(phrase) is not None) == blocked


@pytest.mark.parametrize("suffix,axes", [
    ("的Y轴分辨率是多少？", "Y"), ("的Z轴分辨率", "Z"), (" X 分辨率", "X"),
    (" x 轴分辨率", "X"), (" z方向分辨率", "Z"), (" X轴和Y轴分辨率", "XY"),
    (" X、Y、Z三个方向的分辨率", "XYZ"), (" Y向及Z向分辨率", "YZ"),
])
def test_scope_exact_axes(tmp_path: Path, suffix: str, axes: str) -> None:
    from test_published_products import _parameter_hit

    hit = _parameter_hit(tmp_path, "SYNTH-900" + suffix)
    fields = {"X": "0.016 mm", "Y": "0.041 mm", "Z": "参数库未收录"}
    assert hit.answer == "、".join(f"{axis}向分辨率 {fields[axis]}" for axis in axes)
    assert hit.status == ("partial" if "Z" in axes else "ok")
    assert hit.products[0].variant_ids == ["var"] and hit.evidence


@pytest.mark.parametrize("phrase", [
    "行频下限和上限", "行频上限和下限", "最小和最大行频", "行频的最大值与最小值", "行频上下限",
])
def test_pair_bounds(phrase: str) -> None:
    from rag_service.catalog import Variant
    from rag_service.published_products import _answer

    variant = Variant(scope="v", batch="d", variant_id="v", product_id="p", sources=(),
                      attributes=(("最小行频", "2 Hz"), ("最大行频", "18000 Hz"), ("最小焦距", "5 mm")))
    assert set(_answer(phrase, variant).split("、")) == {"最小行频 2 Hz", "最大行频 18000 Hz"}


def test_bound_missing_and_separate_fields() -> None:
    from rag_service.catalog import Variant
    from rag_service.published_products import _answer

    v = Variant(scope="v", batch="d", variant_id="v", product_id="p", sources=(),
                attributes=(("最大工作距离", "150 mm"), ("最小焦距", "5 mm")))
    assert _answer("工作距离的上限", v) == "工作距离上限 150 mm"
    assert _answer("最大工作距离和最小焦距", v) == "最大工作距离 150 mm、最小焦距 5 mm"
    assert _answer("焦距上下限", v) == "最大焦距 参数库未收录、最小焦距 5 mm"
    assert "需结合成像条件核算" in _answer("最小焦距和视野", v)


def test_unsupported_parallel_goal(tmp_path: Path) -> None:
    from test_published_products import _parameter_hit

    hit = _parameter_hit(tmp_path, "SYNTH-900 行频和功耗")
    assert hit.status == "partial" and hit.warnings
    assert "1200 Hz" in hit.answer and "功耗 暂不支持" in hit.answer
