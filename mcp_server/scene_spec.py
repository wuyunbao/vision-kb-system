"""场景契约与工位推断，供所有导出格式共用。"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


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


def infer_scene_spec_from_payload(payload_dict: dict[str, Any]) -> SceneSpec:
    """当未显式传入 scene_spec 时，根据方案标题、硬件与光学布局自动推导实时拓扑。"""
    raw_spec = payload_dict.get("scene_spec")
    if isinstance(raw_spec, dict) and raw_spec.get("stations"):
        return SceneSpec.model_validate(raw_spec)

    title = str(payload_dict.get("title") or "机器视觉方案")
    layout = payload_dict.get("layout") if isinstance(payload_dict.get("layout"), dict) else {}
    hw_list = payload_dict.get("selected_hardware") or payload_dict.get("bom") or []
    blob = title + " " + str(payload_dict.get("summary") or "") + " " + str(layout.get("notes") or "")

    cam_label = "工业相机"
    lens_label = ""
    light_label = ""
    ctrl_label = "光源控制器（参数库未收录）"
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

    camera_type: Literal["area_2d", "linescan", "structured_3d", "laser_3d", "codereader"] = "area_2d"
    if "结构光" in blob or ("3D" in blob and "线激光" not in blob):
        camera_type = "structured_3d"
    elif "线激光" in blob or "轮廓" in blob:
        camera_type = "laser_3d"
    elif "线扫" in blob or "线阵" in blob:
        camera_type = "linescan"
    elif "读码" in blob:
        camera_type = "codereader"

    lighting: Literal[
        "brightfield_ring", "darkfield_strip", "coaxial", "backlight", "dome", "line_light", "laser_3d", "structured_3d", "none"
    ] = "brightfield_ring"
    if camera_type == "structured_3d":
        lighting = "structured_3d"
    elif camera_type == "laser_3d":
        lighting = "laser_3d"
    elif "背光" in blob or "背光" in light_label:
        lighting = "backlight"
    elif "同轴" in blob or "同轴" in light_label:
        lighting = "coaxial"
    elif "暗场" in blob or "条形" in blob or "划痕" in blob:
        lighting = "darkfield_strip"
    elif "圆顶" in blob or "穹顶" in blob:
        lighting = "dome"
    elif "线光" in blob or camera_type == "linescan":
        lighting = "line_light"

    workpiece: Literal["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"] = "flat_plate"
    if "纸箱" in blob or "托盘" in blob or "麻袋" in blob or "拆垛" in blob:
        workpiece = "box_pallet"
    elif "深筐" in blob or "料框" in blob or "散乱" in blob:
        workpiece = "bin_parts"
    elif "轴" in blob or "圆柱" in blob:
        workpiece = "cylinder_shaft"
    elif "刹车盘" in blob or "垫片" in blob or "圆盘" in blob or "盘环" in blob or "圆环" in blob:
        workpiece = "disc_ring"
    elif "薄膜" in blob or "卷材" in blob:
        workpiece = "film_web"

    fov = layout.get("fov_mm")
    fov_text = f"{fov} mm" if fov is not None else "见参数表"
    lens_type: Literal["fa", "telecentric", "linescan", "none"] = (
        "telecentric" if ("远心" in blob or "远心" in lens_label) else ("none" if camera_type in ("structured_3d", "laser_3d") else "fa")
    )

    stations = [
        StationSpec(
            name="工位 1（主检测/定位工位）",
            camera_type=camera_type,
            camera_label=cam_label,
            lens_type=lens_type,
            lens_label=lens_label,
            lighting=lighting,
            light_label=light_label or lighting,
            mount="eye_to_hand_robot" if ("拆垛" in blob or "眼在手外" in blob or "抓取" in blob) else "overhead_gantry",
            workpiece=workpiece,
            wd_mm=layout.get("working_distance_mm"),
            fov_text=fov_text,
        )
    ]
    if "多工位" in blob or "刹车盘" in blob or "双工位" in blob:
        stations[0].name = "工位 1：端面面阵检测/定位"
        stations.append(
            StationSpec(
                name="工位 2：圆周旋转线扫检测",
                camera_type="linescan",
                camera_label="线阵相机（待选/库内匹配）",
                lens_type="linescan",
                lens_label="线扫定焦镜头",
                lighting="line_light",
                light_label="高亮度线光源",
                mount="rotary_axis",
                workpiece="cylinder_shaft",
                wd_mm=layout.get("working_distance_mm"),
                fov_text="圆周展开视场",
            )
        )

    return SceneSpec(
        title=title,
        stations=stations,
        controller_label=ctrl_label,
    )
