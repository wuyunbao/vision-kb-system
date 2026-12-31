"""选型推荐与文件一致性，仅使用已审核流程的合成目录夹具。"""
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from docx import Document
from pptx import Presentation
from test_selection_plan import Job, Stock, component, delivery, work
from test_selection_budget import Book, camera, ceiling, rate
import renderer
from selection_algorithms import recommend
from selection_plan import assess
from solution_models import SolutionPayload

import test_selection_budget as fixtures

stock = fixtures.stock
book = fixtures.book


@pytest.mark.parametrize("mode,expected", [
    ("area", "面阵采图"), ("line", "检查漏行"), ("rotary", "接缝去重"), ("3d", "过滤无效点"),
])
def test_capture(mode: str, expected: str) -> None:
    plan = work()
    checked = assess(plan)[0][-1]
    plan.views[0].mode = mode
    plan.shape = "cylinder_shaft" if mode == "rotary" else "flat_plate"
    steps = " ".join(recommend(plan, checked, "LAB").steps)
    assert expected in steps
    assert ("圆柱表面展开" in steps) == (mode == "rotary")


@pytest.mark.parametrize("kind,key,expected", [
    ("code", "module_mm", "解码"), ("ocr", "character_mm", "字符"),
    ("presence", "feature_mm", "模板对齐"), ("category", "feature_mm", "未知类"),
    ("polarity", "feature_mm", "极性标记"), ("measurement", "tolerance_mm", "亚像素"),
    ("localization", "accuracy_mm", "坐标转换"), ("positioning", "accuracy_mm", "坐标转换"),
])
def test_task_route(stock: Stock, kind: str, key: str, expected: str) -> None:
    plan = work()
    plan.workpiece = "复合基片"
    job = Job.model_validate(dict(kind=kind, name="校验甲", region="内侧", output="结果", datum="直边",
                                  criterion="指定标记", k=5) | {key: .6})
    plan.views[0].tasks = [job]
    response, payload = delivery.prepare(plan, Mock())
    assert payload, response
    rec = response["algorithm_recommendations"][0]
    assert rec["task"] == "校验甲" and not rec["inputs"]
    assert expected in str(rec["steps"]) and "圆拟合" not in rec["method"]
    if kind == "code":
        plan.views[0].mode = "reader"
        assert "selection_ref" not in delivery.prepare(plan, Mock())[0]
        assert "内置解码" in recommend(plan, assess(plan)[0][0], "LAB").method
    if kind == "measurement":
        assert any(f.formula_id == "F10" for f in payload.formula_results)


@pytest.mark.parametrize("kind,key,criterion", [("code", "module_mm", "QR"), ("ocr", "character_mm", "数字")])
@pytest.mark.parametrize("dependent", [True, False])
def test_flow(stock: Stock, kind: str, key: str, criterion: str, dependent: bool) -> None:
    plan = work()
    jobs = plan.views[0].tasks
    if not dependent:
        jobs[0].uses.clear()
    jobs.append(Job.model_validate(dict(kind=kind, name="读标", region="角部", output="编号",
                                        criterion=criterion) | {key: .5}))
    a, payload = delivery.prepare(plan, Mock())
    assert payload and len(payload.workflow_steps) == 5 and len(payload.algorithm_sections) == 3
    assert a["selection_ref"] == delivery.prepare(plan, Mock())[0]["selection_ref"]
    surface = next(x for x in payload.algorithm_recommendations if x.kind == "surface")
    assert bool(surface.inputs) == dependent
    if dependent:
        assert "XY偏移" in surface.inputs[0]
        assert payload.algorithm_recommendations[0].kind == "positioning"
    assert sum(x.quantity for x in payload.bom) == 4


def test_views(stock: Stock) -> None:
    plan = work()
    v = plan.views[0]
    v.tasks = [v.tasks[0]]
    v.tasks[0].uses.clear()
    v.share_controller = "同步组"
    back = v.model_copy(deep=True)
    back.station = "复检位"
    back.direction = back.tasks[0].region = "背面"
    for order in ([back, v], [v, back]):
        plan.views = order
        a, payload = delivery.prepare(plan, Mock())
        assert payload, a
        assert [(t.station, t.region) for t in payload.algorithm_recommendations] == [
            (u.station, u.tasks[0].region) for u in plan.views]
        assert sum(b.quantity for b in payload.bom) == 7


def test_limit_and_escaping(stock: Stock, tmp_path: Path) -> None:
    plan = work()
    view = plan.views[0]
    name = "<script>alert(1)</script>&" + "复核" * 280
    view.tasks = [view.tasks[1].model_copy(update={"name": name + str(i)}) for i in range(5)]
    a, payload = delivery.prepare(plan, Mock())
    assert payload and len(payload.workflow_steps) == 7, a
    html = renderer.render_html(payload, "now")
    assert "<script>" not in html and "&lt;script&gt;" in html and html.count("<article") == 5
    path = tmp_path / "long.pptx"
    renderer.render_pptx(payload, "now", path)
    deck = Presentation(path)
    pages = ["".join(s.text for s in slide.shapes if s.has_text_frame) for slide in deck.slides]
    tables = [s.table for slide in deck.slides for s in slide.shapes if s.has_table]
    assert [row.cells[6].text for row in list(tables[-1].rows)[1:]] == [b.price_tier for b in payload.bom]
    slides = [p for p in pages if "05 视觉算法推荐" in p]
    assert len(slides) > 5
    assert all("复核" * 30 + str(i) in "".join(slides) for i in range(5))


def test_price_choice(stock: Stock, book: Book) -> None:
    plan = work()
    camera(stock)
    before, _ = delivery.prepare(plan, Mock())
    book.rates["cam"] = [rate("cam", 2)]
    plan.budget = ceiling(rate("cam").unit_price * 4)
    a, payload = delivery.prepare(plan, Mock(), email="a@example.invalid")
    assert payload and a["bom"][0]["variant_id"] == "other"
    assert a["algorithm_recommendations"][0]["camera"] != before["algorithm_recommendations"][0]["camera"]
    assert all(t.camera == payload.bom[0].model for t in payload.algorithm_recommendations)
    assert "private_" not in str(a)


@pytest.mark.parametrize("template", ["missing", "previous", "custom"])
def test_word(stock: Stock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, template: str) -> None:
    _, payload = delivery.prepare(work(), Mock())
    monkeypatch.setattr(renderer, "TEMPLATE_DIR", tmp_path)
    master = tmp_path / "solution_template.docx"
    if template != "missing":
        doc = Document()
        doc.add_paragraph("定制页眉")
        if template == "previous":
            for title in ("02 系统架构与光学验证", "03 硬件选型配置与兼容校核",
                          "04 视觉工作流程与算法逻辑", "05 风险评估、兜底方案与验收要点"):
                doc.add_heading(title, level=1)
            doc.add_paragraph("{{ notes_text }}")
        doc.save(master)
        prior = master.read_bytes()
    out = renderer.render_docx(payload, "now", tmp_path / "out.docx")
    with ZipFile(out) as archive:
        text = archive.read("word/document.xml").decode()
    assert text.count("05 视觉算法推荐") == text.count("06 系统配置清单") == 1
    assert "连通域" in text and "XY偏移" in text
    if template != "missing":
        assert master.read_bytes() == prior and "定制页眉" in text


def test_legacy_input() -> None:
    old = SolutionPayload.model_validate({"title": "历史", "algorithm_recommendations": ["不可信算法"]})
    text = renderer.render_html(old, "now")
    assert "算法待确认" in text and "不可信算法" not in text


@pytest.mark.parametrize("mode", ["reader", "3d"])
def test_integrated_gate(stock: Stock, mode: str) -> None:
    plan = work()
    v = plan.views[0]
    v.mode = mode
    if mode == "reader":
        v.tasks = [Job(kind="code", name="读标", region="右侧", module_mm=.5, criterion="QR", output="编号")]
        stock.parts["scanner"] = component(
            "scanner", "reader", "codereader", symbologies=["QR"], wd_min_mm=100, wd_max_mm=400,
            move_mm_s=50, reads_per_s=5, width_px=2000, height_px=1500, near_width_mm=100,
            near_height_mm=75, far_width_mm=120, far_height_mm=90)
    else:
        v.tasks = [v.tasks[1]]
        stock.parts["scanner"] = component(
            "scanner", "camera3d", "camera3d", center_distance_mm=250, range_min_mm=100,
            range_max_mm=400, mid_width_mm=100, mid_height_mm=75, x_resolution_mm=.05, y_resolution_mm=.05)
    checks, questions = assess(plan)
    assert not questions
    advice = recommend(plan, checks[0], "LAB-scanner")
    assert ("内置解码" if mode == "reader" else "三维几何配准") in advice.method
    reply, payload = delivery.prepare(plan, Mock())
    assert not payload and "selection_ref" not in reply
    assert "整机" in reply["message"], reply


@pytest.mark.parametrize("kind", ["positioning", "localization"])
@pytest.mark.parametrize("datum,region,method", [
    ("圆形定位孔的中心", "右安装面", "圆拟合"),
    ("外圆轮廓中心", "底座", "圆拟合"),
    ("孔中心", "基准圆孔", "圆拟合"),
    ("孔中心", "圆孔旁刻度", "几何关系"),
    ("孔位", "装配区", "几何关系"),
    ("两条直边交点", "圆环边缘", "交点计算"),
    ("两条直边交点", "左安装面", "交点计算"),
    ("基准直线", "右安装面", "直线拟合"),
    ("方形孔的中心", "安装面", "矩形边线"),
    ("矩形窗口中心", "外框", "对边中线"),
    ("椭圆形轮廓中心", "右安装面", "椭圆参数"),
    ("长孔中心", "右安装面", "长轴轮廓"),
    ("腰型槽中心", "装配区", "长轴轮廓"),
    ("长圆孔轮廓中心", "安装面", "长轴轮廓"),
    ("圆孔中心", "方孔", "几何关系"),
    ("非圆孔轮廓", "外框", "几何关系"),
    ("窗口四角", "外框", "角点提取"),
])
def test_datum_evidence(stock: Stock, kind: str, datum: str, region: str, method: str) -> None:
    plan = work()
    plan.workpiece = "夹具过渡座"
    job = Job.model_validate(dict(name="找正参考点", region=region, kind=kind, datum=datum,
                                  output="XY", accuracy_mm=.25, feature_mm=.5))
    plan.views[0].tasks = [job]
    result, payload = delivery.prepare(plan, Mock())
    assert payload, result
    rec = payload.algorithm_recommendations[0]
    assert method in rec.method and rec.method in rec.steps
    assert ("圆拟合" in str(rec.lines())) == (method == "圆拟合")
    assert datum in rec.basis and "定位特征" in rec.basis
    assert "位置精度" in rec.decision and "坐标转换并检查残差" in rec.steps
    if method == "几何关系":
        assert "确认基准轮廓" in rec.validation


@pytest.mark.parametrize("kind,metric,criterion,label,decision", [
    ("surface", "defect_mm", "", "最小缺陷", "缺陷验收标准"),
    ("surface", "defect_mm", "涂层破损需分流", "最小缺陷", "涂层破损需分流"),
    ("measurement", "tolerance_mm", "", "公差全宽", "上下限"),
    ("measurement", "tolerance_mm", "按图纸复核厚度", "公差全宽", "按图纸复核厚度"),
    ("presence", "feature_mm", "垫片在位", "最小特征", "垫片在位"),
    ("code", "module_mm", "DataMatrix", "码元", "内容有效性"),
    ("ocr", "character_mm", "大写英文字母", "字符", "字符集"),
    ("category", "feature_mm", "甲类、乙类", "最小特征", "未知类"),
    ("polarity", "feature_mm", "箭头指向", "最小特征", "参考方向"),
])
def test_metric_ownership(stock: Stock, kind: str, metric: str, criterion: str,
                          label: str, decision: str) -> None:
    plan = work()
    fields = dict(kind=kind, name="独立复核", region="凸台", output="检查结果", criterion=criterion, k=5)
    fields[metric] = .6
    if kind == "measurement":
        fields["datum"] = "圆孔中心"
    view = plan.views[0]
    view.tasks = [Job.model_validate(fields)]
    _, original = delivery.prepare(plan, Mock())
    assert original
    extra = {"accuracy_mm": .35, "feature_mm": .8, "tolerance_mm": .7}
    mixed = extra | fields
    view.tasks = [Job.model_validate(dict(reversed(list(mixed.items()))))]
    result, payload = delivery.prepare(plan, Mock())
    assert payload and payload.algorithm_recommendations == original.algorithm_recommendations, result
    rec = payload.algorithm_recommendations[0]
    assert label in rec.basis and decision in rec.decision and criterion in rec.decision
    assert "定位特征" not in rec.basis and "位置精度" not in rec.decision
    assert view.tasks[0].accuracy_mm == .35
    if kind == "measurement":
        assert "公差带" in rec.decision and "F10" in rec.validation and "±" not in rec.decision


@pytest.mark.parametrize("linked", [True, False])
def test_downstream_judgement(stock: Stock, linked: bool) -> None:
    plan = work()
    view = plan.views[0]
    defect, origin = view.tasks
    origin.datum = "圆形轮廓中心"
    defect.accuracy_mm = .15
    if not linked:
        defect.uses.clear()
    view.tasks.append(Job(kind="ocr", name="读取标识", region="铭牌", output="批号",
                          criterion="数字", character_mm=.6, tolerance_mm=.8))
    result, payload = delivery.prepare(plan, Mock())
    assert payload, result
    recs = {item.kind: item for item in payload.algorithm_recommendations}
    assert "圆拟合" in recs["positioning"].method and "残差" in recs["positioning"].decision
    surface = recs["surface"]
    assert bool(surface.inputs) == linked and ("对齐区域" in str(surface.steps)) == linked
    assert "缺陷" in surface.decision and "残差" not in surface.decision
    assert not recs["ocr"].inputs and "字符集" in recs["ocr"].decision
    assert "公差" not in recs["ocr"].basis


def test_repeated_task_ownership(stock: Stock) -> None:
    plan = work()
    front = plan.views[0]
    front.tasks = [front.tasks[0]]
    front.tasks[0].uses.clear()
    front.tasks[0].accuracy_mm = .35
    front.tasks[0].criterion = "破损分流"
    rear = front.model_copy(deep=True)
    rear.direction = rear.tasks[0].region = "背面"
    for order in ([front, rear], [rear, front]):
        plan.views = order
        result, payload = delivery.prepare(plan, Mock())
        assert payload, result
        for i, rec in enumerate(payload.algorithm_recommendations):
            assert rec.view == i + 1 and rec.region == order[i].direction
            assert rec.decision == "破损分流" and not rec.inputs
            assert "最小缺陷" in rec.basis and "位置精度" not in rec.basis
        assert result["selection_ref"] == delivery.prepare(plan, Mock())[0]["selection_ref"]
