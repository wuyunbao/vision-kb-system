"""各类导出共用的结构化方案模型。"""
import re
from typing import Any, Self
from unicodedata import normalize

from pydantic import ModelWrapValidatorHandler, PrivateAttr, BaseModel, ConfigDict, Field, field_validator, model_validator

from brand_catalog import ALLOWED_BRANDS, canonical_brand
from scene_spec import SceneSpec, StationSpec, infer_scene_spec_from_payload
from selector import ALLOWED_PRICE_TIERS

BRAND_HINT = "标准品牌名（必须为 14 个标准品牌之一；参数库未收录的品类填 '参数库未收录' 或留空 ''）：" + "、".join(ALLOWED_BRANDS)
PRICE_TIER_HINT = "价格档位（仅允许：经济 / 主流 / 高端，未知留空 ''，严禁填具体金额）"
ATTRS_HINT = "可选：兼容互斥校验用硬件属性（如 lens_mount/sensor_diagonal_mm/lighting/power_w），字段缺失时规则跳过不猜值"


def _normalize_brand(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    # 未收录品类按业务红线显式标注“参数库未收录”，品牌归一化为空，不视为非法品牌
    if cleaned == "参数库未收录":
        return ""
    standard = canonical_brand(cleaned)
    if standard:
        return standard
    raise ValueError("品牌必须使用参数库内 14 个标准品牌（中文名/英文名）")


def _normalize_price_tier(value: str) -> str:
    cleaned = value.strip().removesuffix("型")
    if cleaned == "参数库未收录":
        return cleaned
    if not cleaned:
        return ""
    if cleaned in ALLOWED_PRICE_TIERS:
        return cleaned
    raise ValueError("价格仅允许档位：经济/主流/高端")


class FormulaSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    formula_id: str = Field(description="公式编号，如 F01、B04")
    name: str = Field(default="", description="公式名称，如 所需单边像素")
    result: float | None = Field(default=None, description="计算结果数值（按公式内部精度）")
    unit: str = Field(default="", description="结果单位，如 pixel、mm")
    message: str = Field(default="", description="简要推导说明或结论")
    recommended_pixels: int | None = None
    formatted: str = Field(default="", description="按口径格式化的展示串（如 14.40 mm、0.040850 mm/px），空则回退 result+unit")

    @model_validator(mode="after")
    def format_pixels(self) -> "FormulaSummary":
        if self.formula_id == "F01" and self.recommended_pixels is not None:
            self.formatted = f"{self.recommended_pixels} px"
        return self


class SelectedHardware(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str = Field(default="", description="硬件类别，如 工业相机、工业镜头、光源")
    brand: str = Field(default="", description=BRAND_HINT)
    model: str = Field(description="具体硬件型号（严禁编造，未收录则填 参数库未收录）")
    reason: str = Field(default="", description="选型依据与匹配说明")
    price_tier: str = Field(default="", description=PRICE_TIER_HINT)
    drawing_path: str | None = Field(default=None, description="尺寸图相对路径，无则 null")
    attrs: dict[str, Any] = Field(default_factory=dict, description=ATTRS_HINT)

    @field_validator("brand")
    @classmethod
    def check_brand(cls, value: str) -> str:
        return _normalize_brand(value)

    @field_validator("price_tier")
    @classmethod
    def check_tier(cls, value: str) -> str:
        return _normalize_price_tier(value)


class BomItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str = Field(default="未分类", description="硬件类别，如 工业相机、工业镜头、光源、视觉控制器")
    brand: str = Field(default="", description=BRAND_HINT)
    model: str = Field(description="具体型号名称")
    quantity: int = Field(default=1, ge=1, description="数量（正整数）")
    key_params: str = Field(default="", description="关键规格参数摘要")
    price_tier: str = Field(default="", description=PRICE_TIER_HINT)
    drawing_path: str | None = Field(default=None, description="尺寸图相对路径，无则 null")
    note: str = Field(default="", description="备注说明")
    attrs: dict[str, Any] = Field(default_factory=dict, description=ATTRS_HINT)

    @field_validator("brand")
    @classmethod
    def check_brand(cls, value: str) -> str:
        return _normalize_brand(value)

    @field_validator("price_tier")
    @classmethod
    def check_tier(cls, value: str) -> str:
        return _normalize_price_tier(value)


class StationLayout(BaseModel):
    """单个工位的布局描述，供 2.5D 整体布局图与线扫图使用。"""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(default="工位 1 检测", description="工位名称，如 工位1 正面外观检测")
    camera_type: str = Field(default="area", description="相机类型：area 面阵 / linescan 线扫 / laser 3D 线激光")
    note: str = Field(default="", description="工位检测内容备注（短文本）")


class OpticalLayout(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fov_mm: float | None = Field(default=None, description="视野宽度 FOV（mm）")
    working_distance_mm: float | None = Field(default=None, description="工作距离 WD（mm）")
    min_defect_mm: float | None = Field(default=None, description="最小检测缺陷或特征尺寸（mm）")
    oversampling_factor: float | None = Field(default=None, description="过采样系数（仅 3、5、10）")
    notes: str = Field(default="", description="光学布局与打光说明")
    lighting_method: str = Field(default="", description="照明方式（环形明场/低角度暗场/同轴/背光/3D线激光），用于自动匹配光路图")
    diagram: str = Field(
        default="",
        description="显式指定图示类型（simple_lightpath/brightfield_ring/darkfield_low_angle/coaxial/backlight/3d_laser_triangulation/shaft_rotary_linescan），空则按 lighting_method 自动匹配",
    )
    camera_count: int | None = Field(default=None, ge=1, le=6, description="相机/工位数量（未提供 stations 时按此生成默认工位）")
    stations: list[StationLayout] = Field(default_factory=list, max_length=6, description="多工位布局明细（最多 6 个）")


def _camera_category(category: str) -> bool:
    label = "".join(normalize("NFKC", category).casefold().split())
    label = re.sub(r"\((?:面阵|线阵|线扫|2d|3d)\)$", "", label)
    return label.endswith(("相机", "camera", "camera3d"))


class SolutionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, description="方案书标题，如 2D 金属电源外壳表面划痕检测视觉方案")
    customer: str = Field(default="", description="客户或产线名称")
    summary: str = Field(default="", description="方案核心概述（2~4 句话）")
    requirements: list[str] = Field(
        default_factory=list,
        description="检测需求条目列表（字符串数组，禁止嵌套对象）",
    )
    formula_results: list[FormulaSummary] = Field(
        default_factory=list,
        description="光学/几何公式计算结果列表",
    )
    selected_hardware: list[SelectedHardware] = Field(
        default_factory=list,
        description="推荐硬件选型明细列表",
    )
    bom: list[BomItem] = Field(
        default_factory=list,
        description="硬件 BOM 清单列表",
    )
    layout: OpticalLayout = Field(
        default_factory=OpticalLayout,
        description="光学参数与工作距离布局信息",
    )
    workflow_steps: list[str] = Field(max_length=7,
        default_factory=list,
        description="标准工作流程步骤（可选，最多 7 步；不填则使用默认六步流程）",
    )
    scene_spec: SceneSpec | None = Field(
        default=None,
        description="可选：非标多工位 2.5D 布局图、硬件连接拓扑与工作流程图结构化描述（未填时自动从硬件与布局推导）",
    )
    notes: list[str] = Field(
        default_factory=list,
        description="注意事项、风险提示或参数库未收录说明列表（字符串数组）",
    )

    _combination: bool = PrivateAttr(default=False)

    @model_validator(mode="wrap")
    @classmethod
    def keep_provenance(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # 旧契约会忽略组合专用字段，必须在反序列化时保留其来源标志。
        result = handler(data)
        if isinstance(data, dict):
            result._combination = "selection_ref" in data or any(
                isinstance(row, dict) and ("slots" in row or "adoption" in row)
                for row in data.get("bom", []))
        return result

    @property
    def algorithm_sections(self) -> list[list[str]]:
        return [["算法待确认", "缺少逐任务核验依据，请确认任务、部位、成像条件和判据后再确定算法。"]]

    def legacy_conflict(self) -> str | None:
        if self._combination or self.scene_spec and self.scene_spec.physical_station_count is not None:
            return "组合选型请仅传服务端返回的 selection_ref，不能采用手填方案"
        cameras = [row for row in self.bom if _camera_category(row.category)]
        if cameras and sum(c.quantity for c in cameras) != self.layout.camera_count:
            return "相机实物数量与布局不一致，请重新核对设备清单"
        return None

    @model_validator(mode="after")
    def unify_scene(self) -> "SolutionPayload":
        scene = self.scene_spec or SceneSpec(title=self.title)
        layout = self.layout
        types = {"area": "area_2d", "laser": "laser_3d", "linescan": "linescan",
                 "structured_3d": "structured_3d", "codereader": "codereader"}
        reverse = {v: k for k, v in types.items()}
        if scene.workflow_steps and self.workflow_steps and scene.workflow_steps != self.workflow_steps:
            raise ValueError("流程步骤不一致")
        self.workflow_steps = scene.workflow_steps = self.workflow_steps or scene.workflow_steps or [
            "上料触发到位", "同步频闪采图", "图像/点云预处理", "核心定位/检测算法", "公差/良率判定", "通信输出与追溯"
        ]
        if layout.stations:
            if any(st.camera_type not in types for st in layout.stations):
                raise ValueError("不支持的工位相机类型")
            stations = [StationSpec(name=st.name, camera_type=types[st.camera_type],
                                    wd_mm=layout.working_distance_mm) for st in layout.stations]
            if scene.stations and [(s.name, s.camera_type) for s in scene.stations] != [
                (s.name, s.camera_type) for s in stations
            ]:
                raise ValueError("工位名称或相机类型不一致")
            scene.stations = scene.stations or stations
        if not scene.stations:
            inferred = infer_scene_spec_from_payload(self.model_dump())
            scene.stations = inferred.stations
            if layout.camera_count:
                scene.stations = [inferred.stations[0].model_copy(update={"name": f"工位 {i + 1}"})
                                  for i in range(layout.camera_count)]
            if self.scene_spec is None:
                scene.controller_label = inferred.controller_label
        if layout.camera_count and layout.camera_count != len(scene.stations):
            raise ValueError("相机数和工位数不一致")
        layout.stations = layout.stations or [
            StationLayout(name=st.name, camera_type=reverse[st.camera_type]) for st in scene.stations
        ]
        layout.camera_count = len(layout.stations)
        self.scene_spec = scene
        return self
