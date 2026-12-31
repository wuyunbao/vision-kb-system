"""组合选型合同。所有产品均为合成规格，禁止依赖外部业务库。"""
from dataclasses import replace
from math import pi
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp_server"))
import selection_delivery as delivery
from selection_match import Part, Stock
from selection_plan import Job, Plan, View
from scene_layout import render_25d_layout_svg
from scene_spec import infer_scene_spec_from_payload
from selector import HardwareCandidate


def component(key: str, family: str, category: str, **specs: object) -> Part:
    item = HardwareCandidate("巴斯勒/Basler", "LAB-" + key, family, None, None, None, None,
                             None, "GigE", "C", "参数库未收录", None, None, None, "p_"+key, key)
    return Part(item, family, category, specs)


@pytest.fixture
def stock(monkeypatch: pytest.MonkeyPatch) -> Stock:
    cam = component("cam", "camera", "normalcamera", width_px=2000, height_px=1500, sensor_width_mm=10,
                    sensor_height_mm=7.5, trigger_mode="外触发", bit_depth=8, bandwidth_mbps=1000,
                    exposure_min_us=1, exposure_max_us=500, shutter="global", fps=30)
    lens = component("lens", "lens", "normallens", focal_min_mm=25, focal_max_mm=25,
                     wd_min_mm=100, wd_max_mm=400, image_circle_mm=13, resolution_mp=5)
    light = component("lamp", "light", "striplight", optical_path="暗场", channels=1, voltage_v=24, power_w=5)
    ctrl = component("ctrl", "controller", "lightcontroller", external_trigger=True, channels=2,
                     output_v=24, total_output_w=15, channel_output_w=7)
    catalog = Stock({p.key:p for p in (cam, lens, light, ctrl)},
                    {("cam","lens"):"a", ("cam","lamp"):"b", ("lamp","ctrl"):"c"}, set(), {}, [])
    monkeypatch.setattr(delivery, "load_stock", lambda engine: catalog)
    return catalog


def work() -> Plan:
    hole = Job(kind="positioning", name="孔定位", output="XY偏移", region="孔", accuracy_mm=.2, datum="孔中心")
    scratch = Job(kind="surface", name="划痕", region="正面", defect_mm=.2, output="OK/NG", uses=["孔定位"])
    view = View(station="上料", direction="正面", tasks=[scratch,hole], mode="area", fov_x_mm=100,
                fov_y_mm=75, wd_mm=250, speed_mm_s=0, shots=1, trigger="外触发", lighting="暗场",
                share_basis="同次曝光覆盖孔和正面，暗场兼容", interface="GigE")
    return Plan(workpiece="铝件", material="铝", surface="哑光", takt_s=1, k=3, views=[view])


def test_same_frame_and_correction(stock: Stock) -> None:
    p = work()
    result, payload = delivery.prepare(p, Mock())
    assert result["status"] == "ok" and payload
    assert payload.layout.camera_count == 1 and len(payload.bom) == 4
    assert "孔定位" in payload.workflow_steps[1] and "划痕" in payload.workflow_steps[2]
    assert sum(x.formula_id=="F01" for x in payload.formula_results) == 2
    p.views[0].wd_mm = 300
    changed, _ = delivery.prepare(p, Mock())
    assert changed["selection_ref"] != result["selection_ref"]
    p.views[0].interface = "USB3"
    assert delivery.prepare(p, Mock())[0]["status"] == "no_match"


@pytest.mark.parametrize("job,field", [
    (Job(kind="surface",name="毛刺"), "缺陷"), (Job(kind="localization",name="定位"), "精度"),
    (Job(kind="code",name="二维码"), "码元"), (Job(kind="ocr",name="批号"), "字符"),
    (Job(kind="measurement",name="直径"), "公差")])
def test_ask_only_relevant(job: Job, field: str) -> None:
    p = work()
    p.views[0].tasks = [job]
    hit, _ = delivery.prepare(p,None,True)
    assert hit["status"] == "clarify" and field in str(hit["missing_fields"])


@pytest.mark.parametrize("station", ["上料", "复检"])
def test_distances_and_shared_controller(stock: Stock, station: str) -> None:
    p = work()
    first = p.views[0]
    first.share_controller = "共用"
    second = first.model_copy(deep=True)
    second.station = station
    second.direction = "侧面"
    second.wd_mm, second.fov_x_mm, second.fov_y_mm = 300, 150, 110
    second.tasks = [Job(kind="surface", name="侧面凹坑", region="侧面", defect_mm=.3, output="OK/NG")]
    second.lighting = "背光"
    lens = component("lens2","lens","normallens",focal_min_mm=20,focal_max_mm=20,
                     wd_min_mm=300,wd_max_mm=350,image_circle_mm=16)
    lamp = component("back","light","backlight",channels=1,power_w=4,voltage_v=24)
    stock.parts.update(lens2=lens,back=lamp)
    stock.links.update({("cam","lens2"):"d",("cam","back"):"e",("back","ctrl"):"f"})
    p.views.append(second)
    result, payload = delivery.prepare(p,Mock())
    assert payload and [x.wd_mm for x in payload.scene_spec.stations] == [250,300]
    assert {x["variant_id"]:x["quantity"] for x in result["bom"]} == {
        "cam":2,"lens":1,"lamp":1,"ctrl":1,"lens2":1,"back":1}
    stock.parts["ctrl"].specs["channels"] = 1
    assert delivery.prepare(p,Mock())[1] is None
    p.single_camera_only = True
    assert delivery.prepare(p,Mock())[1] is None


def test_battery_no_fabricated_dependency(stock: Stock) -> None:
    p = work()
    p.workpiece = "电芯"
    tasks = p.views[0].tasks
    tasks[0] = Job(kind="presence", name="缺料", criterion="料槽满", feature_mm=1, output="报警", region="料槽")
    tasks[1].name = "抓取定位"
    tasks.append(Job(kind="polarity",name="极性",criterion="正极刻印",feature_mm=.3,region="上盖",output="朝向"))
    result, payload = delivery.prepare(p,Mock())
    assert payload and len(result["tasks"]) == 3 and all("使用" not in x for x in result["tasks"])


def test_second_target_and_cycle(stock: Stock) -> None:
    p = work()
    a,b = p.views[0].tasks
    a.name,b.name,a.uses = "毛刺检测","极片定位",["极片定位"]
    result, payload = delivery.prepare(p,Mock())
    assert payload and "使用极片定位" in result["tasks"][1]
    a.defect_mm = .0001
    assert delivery.prepare(p,Mock())[0]["status"] == "rejected"
    b.uses = [a.name]
    assert delivery.prepare(p,Mock())[1] is None


def test_ambiguous_and_excluded(stock: Stock) -> None:
    p = work()
    cam = stock.parts["cam"]
    stock.parts["second"] = replace(cam,item=replace(cam.item,variant_id="second",lens_mount="F"))
    lens = stock.parts["lens"]
    stock.parts["second_lens"] = replace(lens,item=replace(lens.item,variant_id="second_lens",lens_mount="F"))
    stock.links.update({("second","second_lens"):"d",("second","lamp"):"e"})
    assert delivery.prepare(p,Mock())[0]["status"] == "clarify"
    p.views[0].mount = "C"
    assert delivery.prepare(p,Mock())[1]
    stock.blocked.add(frozenset(("cam","lamp")))
    assert delivery.prepare(p,Mock())[1] is None
    stock.blocked.clear()
    stock.parts["lamp"].specs.pop("power_w")
    assert delivery.prepare(p,Mock())[1] is None
    with pytest.raises(ValidationError):
        Plan.model_validate(p.model_dump() | {"bom":[]})


def test_shaft_disc_and_single_position(stock: Stock) -> None:
    p = work()
    p.workpiece = "刹车盘"
    area = p.views[0]
    area.tasks = [area.tasks[1]]
    assert delivery.prepare(p,Mock())[1].layout.camera_count == 1
    cam = stock.parts["cam"]
    stock.parts["line"] = replace(cam,item=replace(cam.item,variant_id="line",product_id="p_line",model="LAB-LINE"),
                                  category="linescancamera",specs=cam.specs | dict(height_px=1,trigger_mode="编码器",line_rate_hz=30000))
    stock.parts["strip"] = component("strip","light","linescanlight",channels=1,power_w=5,voltage_v=24)
    stock.links.update({("line","lens"):"f",("line","strip"):"g",("strip","ctrl"):"h"})
    rotary = area.model_copy(deep=True)
    rotary.tasks = [Job(kind="surface",name="外圆划痕",region="外圆",output="异常位置",defect_mm=.25)]
    rotary.mode, rotary.lighting, rotary.trigger = "rotary", "线光", "编码器"
    rotary.rpm, rotary.diameter_mm, rotary.speed_mm_s = 60, 50, 50*pi
    rotary.exposure_us, rotary.fov_y_mm = 10, 50*pi
    p.views.append(rotary)
    _, payload = delivery.prepare(p,Mock())
    assert payload and [s.camera_type for s in payload.scene_spec.stations] == ["area_2d","linescan"]
    p.workpiece, p.views = "轴棒", [rotary]
    _, payload = delivery.prepare(p,Mock())
    assert payload and any(x.formula_id=="B04" for x in payload.formula_results)
    rotary.trigger = "外触发"
    assert not delivery.prepare(p,Mock())[1]


def test_one_goal_two_faces(stock: Stock) -> None:
    p = work()
    front = p.views[0]
    front.tasks = [front.tasks[0]]
    front.tasks[0].uses.clear()
    back = front.model_copy(deep=True)
    back.direction = back.tasks[0].region = "背面"
    back.wd_mm = 290
    p.views.append(back)
    result, payload = delivery.prepare(p, Mock())
    assert payload and "1 个工位" in payload.summary, result
    assert payload.layout.camera_count == 2
    scene = infer_scene_spec_from_payload(payload.model_dump())
    assert scene.physical_station_count == 1
    assert "共 2 组采集设备" in render_25d_layout_svg(scene)
    assert [s.workpiece_label for s in payload.scene_spec.stations] == ["正面", "背面"]
    assert all(item.quantity == 2 for item in payload.bom)


@pytest.mark.parametrize("kind,attribute,criterion", [
    ("code", "module_mm", "QR"), ("ocr", "character_mm", "纯数字"),
    ("category", "feature_mm", "长件、短件"), ("measurement", "tolerance_mm", "公差带内")])
def test_task_outputs(stock: Stock, kind: str, attribute: str, criterion: str) -> None:
    p = work()
    job = Job.model_validate(dict(kind=kind, name="目标", region="端面", output="结果", criterion=criterion)
                             | {attribute: .6})
    p.views[0].tasks = [job]
    if kind == "measurement":
        assert "基准" in str(delivery.prepare(p, Mock())[0]["missing_fields"])
        job.datum = "端面中心"
        assert "E-204" in str(delivery.prepare(p, Mock())[0]["missing_fields"])
        job.k = 5
    result, payload = delivery.prepare(p, Mock())
    assert payload and criterion in result["tasks"][0], result
    if kind == "measurement":
        assert any(x.formula_id == "F10" for x in payload.formula_results)


def test_incomplete_validations(stock: Stock) -> None:
    p = work()
    stock.required["cam"] = {"cable"}
    assert "配件" in delivery.prepare(p, Mock())[0]["message"]
    stock.required.clear()
    p.views[0].tasks[1].angle_deg = .1
    assert delivery.prepare(p, Mock())[0]["status"] == "partial"
    p.views[0].share_basis = "尚未确认光照"
    assert delivery.prepare(p, Mock())[0]["status"] == "clarify"


def test_render_boundary(stock: Stock) -> None:
    p = work()
    v = p.views[0]
    v.tasks = [v.tasks[1].model_copy(update={"name": str(i)+"定位"}) for i in range(6)]
    result, payload = delivery.prepare(p, Mock())
    assert result["status"] == "partial" and not payload and len(result["tasks"]) == 6
    assert len(result["bom"]) == 4 and "selection_ref" not in result
