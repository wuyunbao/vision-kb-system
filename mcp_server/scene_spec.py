"""场景契约与工位推断，供所有导出格式共用。"""
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CN_COUNTS = {"一": 1, "二": 2, "两": 2, "双": 2, "三": 3, "四": 4, "五": 5, "六": 6}
MULTI_FACE_KEYWORDS = ("箱体", "壳体", "多面", "多相机")
MULTI_STATION_KEYWORDS = ("多工位", "双工位", "多相机")
FACE_NAMES = ("顶面外观检测", "左侧面检测", "右侧面检测", "背侧面检测", "端面检测", "斜向外观检测")


class StationSpec(BaseModel):
    """单个视觉工位的硬件与空间几何关系描述。"""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(default="工位 1", description="工位名称，如 工位1：端面定位与测量")
    camera_type: Literal["area_2d", "linescan", "structured_3d", "laser_3d", "codereader"] = "area_2d"
    camera_label: str = Field(default="工业相机", description="相机品牌与型号")
    lens_type: Literal["fa", "telecentric", "linescan", "none"] = "fa"
    lens_label: str = Field(default="", description="镜头型号")
    lighting: Literal[
        "brightfield_ring",
        "darkfield_strip",
        "coaxial",
        "backlight",
        "dome",
        "line_light",
        "laser_3d",
        "structured_3d",
        "none",
    ] = "brightfield_ring"
    light_label: str = Field(default="", description="光源型号或类型")
    mount: Literal["overhead_gantry", "eye_to_hand_robot", "rotary_axis", "side_angle"] = "overhead_gantry"
    workpiece: Literal["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"] = "flat_plate"
    workpiece_label: str = Field(default="待测工件", description="工件简称")
    wd_mm: float | None = Field(default=None, description="工作距离 WD (mm)")
    fov_text: str = Field(default="", description="视野尺寸标注，如 120×80 mm")
    interface: str = Field(default="GigE", description="相机通信接口，如 GigE/5GigE/USB3.0")


class SceneSpec(BaseModel):
    """完整视觉方案的实时 2.5D 渲染拓扑契约。"""

    model_config = ConfigDict(extra="ignore")

    title: str = "机器视觉系统布局与光路示意"
    physical_station_count: int | None = Field(None, ge=1, le=6, description="组合选型中实际工位数，stations 按视角展示")
    stations: list[StationSpec] = Field(default_factory=list, max_length=6)
    controller_label: str = "光源控制器（待确认/未收录）"
    ipc_label: str = "工控机 / 视觉软件"
    downstream_label: str = "PLC / 机器人 / 剔除机构"
    workflow_steps: list[str] = Field(default_factory=list, max_length=7)


def _infer_station_count(blob: str, layout: dict[str, Any]) -> int:
    """从“三相机/四工位/4 台”等描述或 layout.camera_count 推断工位数（0 表示未指定）。"""
    for numeral, count in CN_COUNTS.items():
        if numeral == "一":
            continue
        if f"{numeral}工位" in blob or f"{numeral}相机" in blob:
            return count
    match = re.search(r"([2-6])\s*(?:相机|工位|台)", blob)
    if match:
        return int(match.group(1))
    raw = layout.get("camera_count")
    if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 6:
        return raw
    return 0


def _infer_camera_type(blob: str) -> Literal["area_2d", "linescan", "structured_3d", "laser_3d", "codereader"]:
    if "结构光" in blob or ("3D" in blob and "线激光" not in blob):
        return "structured_3d"
    if "线激光" in blob or "轮廓" in blob:
        return "laser_3d"
    if "线扫" in blob or "线阵" in blob or "卷材" in blob or "薄膜" in blob:
        return "linescan"
    if "读码" in blob:
        return "codereader"
    return "area_2d"


def _infer_lighting(camera_type: str, blob: str, light_label: str) -> str:
    if camera_type == "structured_3d":
        return "structured_3d"
    if camera_type == "laser_3d":
        return "laser_3d"
    if "背光" in blob or "背光" in light_label:
        return "backlight"
    if "同轴" in blob or "同轴" in light_label:
        return "coaxial"
    if "暗场" in blob or "条形" in blob or "划痕" in blob:
        return "darkfield_strip"
    if "圆顶" in blob or "穹顶" in blob:
        return "dome"
    if "线光" in blob or camera_type == "linescan":
        return "line_light"
    return "brightfield_ring"


def _infer_workpiece(blob: str) -> Literal["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"]:
    if "纸箱" in blob or "托盘" in blob or "麻袋" in blob or "拆垛" in blob:
        return "box_pallet"
    if "深筐" in blob or "料框" in blob or "散乱" in blob:
        return "bin_parts"
    if "轴" in blob or "圆柱" in blob:
        return "cylinder_shaft"
    if "刹车盘" in blob or "垫片" in blob or "圆盘" in blob or "盘环" in blob or "圆环" in blob:
        return "disc_ring"
    if "薄膜" in blob or "卷材" in blob:
        return "film_web"
    return "flat_plate"


def _collect_hardware_labels(hw_list: list[Any]) -> tuple[str, str, str, str]:
    cam_label, lens_label, light_label, ctrl_label = "工业相机", "", "", "光源控制器（参数库未收录）"
    for item in hw_list:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "")
        desc = f"{item.get('brand') or ''} {item.get('model') or ''}".strip()
        if "相机" in cat or "读码" in cat:
            cam_label = desc or cam_label
        elif "镜头" in cat:
            lens_label = desc
        elif "光源" in cat and "控制" not in cat:
            light_label = desc
        elif "控制" in cat:
            ctrl_label = desc
    return cam_label, lens_label, light_label, ctrl_label


def _base_station(
    *, camera_type: str, camera_label: str, lens_type: str, lens_label: str, lighting: str,
    light_label: str, mount: str, workpiece: str, wd_mm: float | None, fov_text: str, name: str,
) -> StationSpec:
    return StationSpec(
        name=name, camera_type=camera_type, camera_label=camera_label, lens_type=lens_type,
        lens_label=lens_label, lighting=lighting, light_label=light_label or lighting,
        mount=mount, workpiece=workpiece, wd_mm=wd_mm, fov_text=fov_text,
    )


def _build_stations(
    blob: str, layout: dict[str, Any], camera_type: str, cam_label: str, lens_label: str,
    lens_type: str, lighting: str, light_label: str, workpiece: str, wd_mm: float | None, fov_text: str,
) -> list[StationSpec]:
    """按标题关键词组装单工位、刹车盘双工位、多面箱体或多相机并排工位。"""
    robot = "拆垛" in blob or "眼在手外" in blob or "抓取" in blob
    rotary = not robot and (("轴" in blob or "圆柱" in blob or "旋转" in blob) and camera_type == "linescan")
    base = _base_station(
        camera_type=camera_type, camera_label=cam_label, lens_type=lens_type, lens_label=lens_label,
        lighting=lighting, light_label=light_label,
        mount="eye_to_hand_robot" if robot else ("rotary_axis" if rotary else "overhead_gantry"),
        workpiece=workpiece, wd_mm=wd_mm, fov_text=fov_text, name="工位 1（主检测/定位工位）",
    )
    disc_pair = "刹车盘" in blob or ("盘" in blob and "圆周" in blob)
    if disc_pair and ("多工位" in blob or "双工位" in blob or "刹车盘" in blob):
        base.name = "工位 1：端面面阵检测/定位"
        base.lighting, base.light_label = "brightfield_ring", light_label or "环形明场"
        second = _base_station(
            camera_type="linescan", camera_label="线阵相机（待选/库内匹配）", lens_type="linescan",
            lens_label="线扫定焦镜头", lighting="line_light", light_label="高亮度线光源",
            mount="rotary_axis", workpiece="cylinder_shaft", wd_mm=wd_mm,
            fov_text="圆周展开视场", name="工位 2：圆周旋转线扫检测",
        )
        return [base, second]
    if any(keyword in blob for keyword in MULTI_FACE_KEYWORDS):
        count = min(max(_infer_station_count(blob, layout) or 3, 2), 6)
        stations: list[StationSpec] = []
        for index in range(count):
            top_face = index == 0
            stations.append(_base_station(
                camera_type="area_2d", camera_label=cam_label, lens_type=lens_type or "fa", lens_label=lens_label,
                lighting="brightfield_ring" if top_face else "darkfield_strip",
                light_label=light_label or ("环形明场" if top_face else "低角度暗场"),
                mount="overhead_gantry" if top_face else "side_angle", workpiece=workpiece,
                wd_mm=wd_mm, fov_text=fov_text, name=f"工位 {index + 1}：{FACE_NAMES[index]}",
            ))
        return stations
    count = _infer_station_count(blob, layout)
    if count >= 2 and any(keyword in blob for keyword in MULTI_STATION_KEYWORDS + (f"{count}工位",)):
        stations = []
        for index in range(min(count, 6)):
            stations.append(_base_station(
                camera_type=camera_type, camera_label=cam_label, lens_type=lens_type, lens_label=lens_label,
                lighting=lighting, light_label=light_label, mount=base.mount, workpiece=workpiece,
                wd_mm=wd_mm, fov_text=fov_text, name=f"工位 {index + 1}：第 {index + 1} 检测工位",
            ))
        return stations
    return [base]


def infer_scene_spec_from_payload(payload_dict: dict[str, Any]) -> SceneSpec:
    """当未显式传入 scene_spec 时，根据方案标题、硬件与光学布局自动推导实时拓扑。"""
    raw_spec = payload_dict.get("scene_spec")
    if isinstance(raw_spec, dict) and raw_spec.get("stations"):
        return SceneSpec.model_validate(raw_spec)

    title = str(payload_dict.get("title") or "机器视觉方案")
    layout = payload_dict.get("layout") if isinstance(payload_dict.get("layout"), dict) else {}
    hw_list = payload_dict.get("selected_hardware") or payload_dict.get("bom") or []
    blob = title + " " + str(payload_dict.get("summary") or "") + " " + str(layout.get("notes") or "")

    cam_label, lens_label, light_label, ctrl_label = _collect_hardware_labels(hw_list)
    camera_type = _infer_camera_type(blob)
    lighting = _infer_lighting(camera_type, blob, light_label)
    workpiece = _infer_workpiece(blob)
    fov = layout.get("fov_mm")
    fov_text = f"{fov} mm" if fov is not None else "见参数表"
    lens_type = "telecentric" if ("远心" in blob or "远心" in lens_label) else (
        "none" if camera_type in ("structured_3d", "laser_3d") else ("linescan" if camera_type == "linescan" else "fa")
    )
    stations = _build_stations(
        blob, layout, camera_type, cam_label, lens_label, lens_type, lighting, light_label,
        workpiece, layout.get("working_distance_mm"), fov_text,
    )
    return SceneSpec(title=title, stations=stations, controller_label=ctrl_label)
