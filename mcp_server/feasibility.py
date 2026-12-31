"""机器视觉需求门禁与选型物理可行性判定模块（纯函数，无数据库依赖）。

负责三大前置刚性门禁：
1. 无关问题 / 非光学视觉原理可达需求 -> 确定性拒答（out_of_scope）；
2. 核心选型参数缺失 -> 零默认假设，生成精准主动追问清单（missing_params）；
3. 违背光学/传感器/带宽/几何/3D成像物理规律的不合理需求 -> 定量推导并拒答选型（infeasible）。
"""

from __future__ import annotations

import math
from formula_core import capability, motion_pixels, required_pixels
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VerdictType = Literal["out_of_scope", "missing_params", "infeasible", "feasible_with_warnings", "feasible"]

MAX_AREA_SENSOR_SIDE_PX = 16384
MAX_AREA_SENSOR_TOTAL_MP = 152.0
VISIBLE_DIFFRACTION_LIMIT_MM = 0.0005
MAX_TELECENTRIC_FOV_MM = 350.0

INTERFACE_USABLE_BW_MBS: dict[str, float] = {
    "gige": 110.0,
    "1gige": 110.0,
    "千兆网": 110.0,
    "5gige": 500.0,
    "usb3": 350.0,
    "usb3.0": 350.0,
    "10gige": 1100.0,
    "万兆网": 1100.0,
    "cameralink": 850.0,
    "cxp": 600.0,
    "coaxpress": 600.0,
}

NON_VISION_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(写一首诗|讲个笑话|今天天气|股票推荐|炒股|彩票|星座运势|菜谱|怎么做红烧肉)", "属于日常闲聊/生活娱乐话题，不在工业机器视觉服务范围内"),
    (r"(医疗诊断|CT片诊断|癌症筛查|处方药|临床病理)", "属于医疗临床诊断领域，本系统仅服务于工业制造机器视觉检测与选型"),
    (r"(劳动仲裁|离婚诉讼|刑法量刑|法律援助|起诉状)", "属于法律咨询范畴，不在工业机器视觉技术支持范围内"),
    (r"(写贪吃蛇|写俄罗斯方块|Three\.js游戏|王者荣耀|原神攻略)", "属于通用游戏娱乐开发，不在工业机器视觉选型与方案范围内"),
)

NON_OPTICAL_PHYSICS_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"(实心铸铁|实心钢板|不透明金属|铝合金压铸件|焊缝内部).{0,14}(内部气孔|内部缩孔|深层裂纹|内部夹渣|内部探伤)",
        "可见光与近红外工业相机无法穿透不透明金属检测内部缺陷；此类需求在光学物理上不可行，应改用工业 X-Ray / CT 或超声无损探伤（NDT）",
    ),
    (
        r"(测量|识别|分析).{0,10}(化学成分|碳硫含量|合金元素比例|酸碱度|pH值|气味浓度)",
        "常规工业相机仅采集空间几何与光谱反射灰度信息，无法测定材料内部化学元素含量、pH 值或气味，应改用光谱仪/电化学传感器",
    ),
)

OUTSIDE_BRAND_KEYWORDS: tuple[str, ...] = (
    "康耐视", "cognex", "基恩士", "keyence", "东正光学", "dongzheng",
    "施耐德", "schneider", "普密斯", "pomeas", "computar", "锐视光电",
    "达尔萨", "teledyne", "dalsa", "菲力尔", "flir", "pointgrey",
    "allied vision", "西克", "欧姆龙", "omron", "茉丽特", "moritex",
    "凌云光", "luster", "度申", "do3think", "埃科光电", "ikap",
    "慕藤光", "mvotem", "浩蓝光电", "富士能", "fujinon", "小原光学", "kowa",
    "卡尔蔡司", "zeiss", "徕卡", "leica", "宾得", "pentax",
)
OUTSIDE_BRAND_SHORT_TOKENS: tuple[str, ...] = ("ids", "avt", "ccs", "vst", "sick")


class RequirementInput(BaseModel):
    """需求完备性与选型物理可行性评估输入契约。"""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    oversampling_factor: Literal[3, 5, 10] | None = None
    raw_question: str = Field(default="", description="用户原始自然语言需求描述")
    scene_mode: Literal["2d_area", "linescan", "3d_profile", "code_reading", "multi_station"] = Field(
        default="2d_area",
        description="场景形态：2d_area 面阵 / linescan 线阵 / 3d_profile 3D轮廓定位 / code_reading 读码识别 / multi_station 多工位",
    )
    task_type: Literal["detection", "measurement", "positioning", "recognition"] = Field(
        default="detection",
        description="核心任务：detection 缺陷检出 / measurement 尺寸公差测量 / positioning 定位引导 / recognition 读码OCR",
    )
    fov_x_mm: float | None = Field(default=None, gt=0, description="单相机目标视野宽度 FOV_X (mm)")
    fov_y_mm: float | None = Field(default=None, gt=0, description="单相机目标视野高度 FOV_Y (mm)，可选")
    min_defect_mm: float | None = Field(default=None, gt=0, description="最小缺陷或最小特征尺寸 (mm)")
    tolerance_mm: float | None = Field(default=None, gt=0, description="尺寸测量公差带全宽 T (mm)，如 ±0.05mm 则填 0.10")
    wd_mm: float | None = Field(default=None, gt=0, description="目标工作距离 WD (mm)")
    min_clearance_mm: float | None = Field(default=None, ge=0, description="现场最小避让距离 (mm)")
    max_wd_mm: float | None = Field(default=None, gt=0, description="现场最大允许工作距离 (mm)")
    motion_speed_mm_s: float | None = Field(default=None, ge=0, description="拍摄时工件运动速度 (mm/s)，静止填 0")
    takt_s: float | None = Field(default=None, gt=0, description="单件生产节拍 (秒/件)")
    shots_per_part: int | None = Field(default=None, ge=1, description="单件拍摄次数")
    material: str = Field(default="", description="工件材质与表面状态（如漫反射金属、镜面金属、透明玻璃等）")
    single_camera_only: bool = Field(default=True, description="客户是否限定单台相机一次拍全该 FOV")
    require_telecentric: bool = Field(default=False, description="客户是否强制要求双远心镜头")
    locked_resolution_w: int | None = Field(default=None, gt=0, description="客户锁定的相机水平像素数（如有）")
    locked_resolution_h: int | None = Field(default=None, gt=0, description="客户锁定的相机垂直像素数（如有）")
    locked_interface: str = Field(default="", description="客户锁定的数据接口（如 GigE / USB3 / 10GigE）")
    locked_fps: float | None = Field(default=None, gt=0, description="客户要求的工作帧率 (fps)")
    bit_depth: Literal[8, 10, 12, 16] = Field(default=8, description="图像位深 (8/10/12/16)")
    exposure_us: float | None = Field(default=None, gt=0, description="客户锁定的曝光时间 (μs)")
    shutter_type: Literal["", "global", "rolling"] = Field(default="", description="快门类型约束")
    structured_light_static_3d: bool = Field(default=False, description="是否强制指定多帧静态 3D 结构光")


class FeasibilityVerdict(BaseModel):
    """需求门禁与可行性判定输出契约。"""

    verdict: VerdictType
    allow_selection: bool
    title: str
    reasons: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    computed_metrics: dict[str, float | int | str] = Field(default_factory=dict)


def detect_out_of_scope_text(raw_text: str) -> FeasibilityVerdict | None:
    """闸门 1：纯文本级无关话题、非光学物理需求、库外品牌强绑与单价直询拦截。"""
    text = raw_text.strip()
    if not text:
        return None
    for pattern, reason in NON_VISION_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return FeasibilityVerdict(
                verdict="out_of_scope",
                allow_selection=False,
                title="非工业机器视觉问题（拒答）",
                reasons=[reason],
            )
    for pattern, reason in NON_OPTICAL_PHYSICS_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return FeasibilityVerdict(
                verdict="infeasible",
                allow_selection=False,
                title="违背光学成像物理边界（拒答选型）",
                reasons=[reason],
                alternatives=["工业 X-Ray / CT 射线探伤", "超声相控阵无损检测", "光谱/电化学专用分析仪器"],
            )
    # 否定只作用于相邻的商务对象，后续转折、独立请求仍单独核验。
    negation = r"(?:不需要|不要|无需|不必|不用|请勿|不要求)"
    action = r"(?:提供|给出|展示|列出|显示|询问|告诉我|给我|报出|说)"
    item = (r"(?:任何|所有|全部|各项)?(?:相机|镜头|光源|设备|产品)?的?(?:具体|实际|正式)?"
            r"(?:单价|报价单|报价|价格|折扣|金额|成交价|交货期|交期|底价)(?:信息)?")
    # 并列宾语共享同一动作；新的请求动词或疑问谓语终止否定范围。
    objects = rf"{item}(?:(?:以及|和|及|与|或|、){item})*"
    inquiry = re.sub(r"\s+", "", text)
    inquiry = re.sub(r"(?:报价|价格)档位", "", inquiry)
    inquiry = re.sub(rf"{objects}(?:都|均)?{negation}{action}?|{negation}{action}?{objects}(?!是?多少|多久)", "", inquiry)
    if re.search(r"多少钱|(?:价格|报价|金额)(?:是|为)?(?:多少|几元)|型号(?:和|及|与|、)报价|单价|折扣|成交价|报价单|底价|"
                 r"(?:实际|具体|正式)(?:报价|价格|交期)|交期多久|打几折|最低几折|交货期几天|"
                 rf"{action}(?:相机|镜头|光源|设备|产品)?的?(?:价格|报价|交期)(?!范围|优先)", inquiry):
        return FeasibilityVerdict(
            verdict="out_of_scope",
            allow_selection=False,
            title="商务单价/折扣/交期直询（拒答）",
            reasons=["知识库仅输出价格档位（经济/主流/高端），不提供具体金额单价、折扣或交期，请联系商务获取正式报价单"],
        )
    lowered = text.lower()
    hit_brands = [b for b in OUTSIDE_BRAND_KEYWORDS if b in lowered]
    for tok in OUTSIDE_BRAND_SHORT_TOKENS:
        if re.search(rf"(?<![a-z0-9_-]){re.escape(tok)}(?![a-z0-9_-])", lowered):
            hit_brands.append(tok.upper())
    if hit_brands and re.search(r"(推荐|选型|参数|规格|型号|对比|相机|镜头|光源|读码)", text):
        return FeasibilityVerdict(
            verdict="out_of_scope",
            allow_selection=False,
            title="库外品牌型号/参数直询（拒答）",
            reasons=[
                f"命中参数库未收录品牌（{', '.join(hit_brands[:3])}），严禁凭经验编造其系列或规格；如需评估请提供该品牌官方规格书，或改用库内 14 个标准品牌"
            ],
        )
    return None


def _check_missing_params(req: RequirementInput) -> FeasibilityVerdict | None:
    """闸门 2：核心选型参数完整性核对，严禁默认补值。"""
    missing: list[str] = []
    questions: list[str] = []

    if req.fov_x_mm is None:
        missing.append("fov_x_mm")
        questions.append("检测视野或被测工件的长×宽尺寸（mm）是多少？")

    if req.task_type == "measurement":
        if req.tolerance_mm is None:
            missing.append("tolerance_mm")
            questions.append("图纸要求的尺寸公差带（如 ±0.05mm，即总公差 T=0.10mm）是多少？")
    elif req.min_defect_mm is None:
        missing.append("min_defect_mm")
        label = "最小条码模块宽度（mil/mm）" if req.scene_mode == "code_reading" else "需要稳定检出的最小缺陷/特征尺寸（mm）"
        questions.append(f"{label}是多少？")

    if req.motion_speed_mm_s is None and req.takt_s is None and req.locked_fps is None:
        missing.append("motion_speed_or_takt")
        questions.append("拍摄时工件是静止停拍还是运动飞拍？请提供运动速度（mm/s 或 m/s）或生产节拍（秒/件）。")

    if req.locked_resolution_h and req.fov_y_mm is None and req.scene_mode == "2d_area":
        missing.append("fov_y_mm")
        questions.append("锁定垂直像素时请提供垂直视野（mm）")
    if req.scene_mode == "3d_profile" and req.wd_mm is None and req.max_wd_mm is None:
        missing.append("wd_mm")
        questions.append("3D 相机的现场安装工作距离范围（mm）及工件高度变化范围是多少？")

    if not req.material.strip() and req.scene_mode != "code_reading":
        missing.append("material")
        questions.append("被测工件是什么材质与表面状态（如漫反射金属、高反光镜面、透明玻璃、塑料薄膜）？")

    if not missing:
        return None
    return FeasibilityVerdict(
        verdict="missing_params",
        allow_selection=False,
        title="核心选型参数不足（需先向客户追问，禁止假定默认值）",
        reasons=["缺少决定相机分辨率、焦距、帧率或打光方案的关键输入参数，严禁直接输出具体型号或 BOM"],
        missing_fields=missing,
        follow_up_questions=questions,
    )


def _check_optical_and_sensor_limits(
    req: RequirementInput,
    reasons: list[str],
    warnings: list[str],
    alternatives: list[str],
    metrics: dict[str, float | int | str],
) -> None:
    fov_x = float(req.fov_x_mm or 0.0)
    fov_y = req.fov_y_mm
    feature = min(v for v in (req.min_defect_mm, req.tolerance_mm) if v is not None)

    if fov_x <= 0 or feature <= 0:
        reasons.append("E-102【参数越界】视场尺寸 FOV 与最小缺陷/公差尺寸必须大于 0 mm")
        return
    if feature >= fov_x:
        reasons.append(f"E-102【逻辑矛盾】最小缺陷/公差 ({feature} mm) 大于或等于检测视场 ({fov_x} mm)，请核对单位是否误把 μm 写成 mm")
        return
    if feature < VISIBLE_DIFFRACTION_LIMIT_MM:
        reasons.append(
            f"E-104【违背光学衍射极限】目标特征 {feature * 1000:.3f} μm (< 0.5 μm) 已逼近/低于可见光波长阿贝衍射极限，常规工业相机与几何光学镜头在物理上无法分辨"
        )
        alternatives.append("改用白光干涉仪、激光共聚焦显微镜或电子显微镜（不在常规工业相机选型库范围内）")
        return

    # 未确认 k 时只用任务最低要求排除物理不可行的情形，不放行正式选型。
    k = req.oversampling_factor or (5 if req.task_type == "measurement" else 3)
    if req.task_type == "measurement" and k < 5:
        reasons.append("E-204 测量任务过采样系数至少为 5")
    _, nx = required_pixels(fov_x, k, feature)
    ny = required_pixels(fov_y, k, feature)[1] if fov_y else None
    metrics.update(required_pixels_x=nx, pixel_scale_mm_px=fov_x / (req.locked_resolution_w or nx))
    if ny is not None:
        metrics.update(required_pixels_y=ny, required_megapixels=nx * ny / 1e6)
    for axis, locked, needed in (("水平", req.locked_resolution_w, nx), ("垂直", req.locked_resolution_h, ny)):
        if locked and needed and locked < needed:
            reasons.append(f"E-104 锁定{axis}分辨率 {locked} px 低于需求 {needed} px")
    if req.single_camera_only and req.scene_mode == "2d_area" and (
        max(nx, ny or 0) > MAX_AREA_SENSOR_SIDE_PX or nx * (ny or 0) > MAX_AREA_SENSOR_TOTAL_MP * 1e6
    ):
        reasons.append(f"E-104 单台面阵相机所需像素超出单芯片上限，水平 {nx} px，垂直 {ny or '未提供'}")
        alternatives.extend(["改用多台相机分视场拍摄", "评估线阵相机与运动扫描"])
    if req.tolerance_mm and req.locked_resolution_w:
        ratio = capability(req.tolerance_mm, fov_x, req.locked_resolution_w)
        metrics["capability_ratio_R"] = float(ratio)
        if ratio < 5:
            reasons.append(f"E-205 测量能力比 R = {ratio.normalize()} < 5，无法用于尺寸合格判定")
        elif ratio < 10:
            warnings.append(f"W-203 测量能力比 R = {ratio.normalize()}，需现场标定验证 GRR")


def _check_geometry_motion_and_3d(
    req: RequirementInput,
    reasons: list[str],
    warnings: list[str],
    alternatives: list[str],
    metrics: dict[str, float | int | str],
) -> None:
    fov_x = float(req.fov_x_mm or 0.0)
    if req.min_clearance_mm is not None and req.max_wd_mm is not None and req.max_wd_mm < req.min_clearance_mm:
        reasons.append(
            f"E-104【安装空间几何无解】最大允许安装距离 ({req.max_wd_mm} mm) 小于最小避让距离 ({req.min_clearance_mm} mm)，现场空间自相矛盾"
        )
        alternatives.append("加装 45° 工业光学折转反射镜改变光路方向，或调整机构避让高度")

    eff_wd = req.wd_mm or req.max_wd_mm
    if eff_wd is not None and eff_wd > 0 and fov_x > 0:
        half_angle_deg = round(math.degrees(math.atan((fov_x / 2.0) / eff_wd)), 1)
        metrics["half_fov_angle_deg"] = half_angle_deg
        if half_angle_deg > 68.0 and (req.task_type == "measurement" or req.require_telecentric):
            reasons.append(
                f"E-104【光学视场角超限】WD={eff_wd} mm 拍摄 FOV={fov_x} mm 视场全角达 {half_angle_deg * 2:.1f}°（鱼眼超广角区间），伴随极严重桶形畸变与边缘分辨率塌陷，无法进行精密测量或使用远心镜头"
            )
            alternatives.append("拉大工作距离 WD 或拆分多工位/多相机拼接减小单机视场角（测量建议全角 ≤ 35°）")

    if req.require_telecentric and fov_x > MAX_TELECENTRIC_FOV_MM:
        reasons.append(
            f"E-104【超出双远心物理口径】双远心镜头前组透镜直径须大于视场对角线，单视野 {fov_x} mm 超出常规工业远心镜头口径上限（≤ {MAX_TELECENTRIC_FOV_MM} mm），参数库无此规格且体积成本极端不合理"
        )
        alternatives.append("改用双相机分拍两侧边缘测量（如左右各配小口径远心镜头配合基准标定板），或改用超低畸变定焦镜头+软件畸变标定")

    speed = float(req.motion_speed_mm_s or 0.0)
    if speed > 500.0 and req.shutter_type == "rolling":
        reasons.append(
            f"E-209【快门选型不可行】运动速度 {speed} mm/s 属高速飞拍工况，强制使用卷帘快门（Rolling Shutter）会产生严重果冻几何畸变，不可用于检测与测量"
        )
        alternatives.append("必须改用全局快门（Global Shutter）面阵相机 + 高亮频闪光源，或改用线阵相机")

    px_scale = float(metrics.get("pixel_scale_mm_px") or 0.0)
    if speed > 0 and req.exposure_us is not None and px_scale > 0:
        blur_mm = speed * (req.exposure_us / 1e6)
        blur_px = motion_pixels(speed, req.exposure_us, fov_x, int(req.locked_resolution_w or metrics["required_pixels_x"]))
        metrics["motion_blur_px"] = float(blur_px)
        if blur_px > 3.0:
            reasons.append(
                f"E-209【严重运动拖影】速度 {speed} mm/s、曝光 {req.exposure_us} μs 下运动拖影达 {blur_mm:.4f} mm（{blur_px} px > 3 px 阻断阈值），图像严重模糊不可用"
            )
            max_exp_us = round((px_scale / speed) * 1e6, 1)
            alternatives.append(f"将有效曝光/频闪脉宽缩短至 ≤ {max_exp_us} μs（配合高亮频闪控制器），或改用停拍/降低产线速度")
        elif blur_px > 1.0:
            warnings.append(f"W-211【运动拖影偏大】当前曝光拖影约 {blur_px} px（建议精密测量控制在 ≤ 1 px）")

    if req.locked_interface and req.locked_resolution_w and req.locked_resolution_h and req.locked_fps:
        key = req.locked_interface.strip().lower()
        limit_mbs = INTERFACE_USABLE_BW_MBS.get(key)
        if limit_mbs is not None:
            need_mbs = round(
                (req.locked_resolution_w * req.locked_resolution_h * req.locked_fps * req.bit_depth / 8.0 * 1.15) / 1e6,
                1,
            )
            metrics["required_bandwidth_mbs"] = need_mbs
            if need_mbs > limit_mbs:
                reasons.append(
                    f"E-214【接口物理带宽超限】{req.locked_resolution_w}×{req.locked_resolution_h}@{req.locked_fps}fps ({req.bit_depth}bit) 需带宽 {need_mbs} MB/s，超出 {req.locked_interface} 实测上限 {limit_mbs} MB/s"
                )
                alternatives.append("升级至 5GigE / 10GigE / CoaXPress 高速接口，或缩小 ROI / 降低工作帧率")

    if req.scene_mode == "3d_profile" or req.structured_light_static_3d:
        if req.structured_light_static_3d and speed > 50.0:
            reasons.append(
                f"E-104【3D 成像原理冲突】工件以 {speed} mm/s 连续运动，多帧条纹投影静态 3D 结构光需要目标静止多次投影合成，运动中会产生严重帧间点云撕裂失效"
            )
            alternatives.append("运动产线必须改用 3D 线激光轮廓仪（配合编码器触发），或机构暂停稳停后再触发 3D 结构光")
        if eff_wd is not None and eff_wd > 2500.0 and (req.min_defect_mm or req.tolerance_mm or 1.0) <= 0.01:
            reasons.append(
                f"E-208【3D 距离-精度超限】工作距离 {eff_wd} mm (>2.5m) 属于远距大视野拆码垛区间，要求 ≤ 0.01 mm 微米级精度违背三角测距误差随距离平方增长（Δz ∝ d²）的物理限制"
            )
            alternatives.append("缩短 3D 相机安装距离至近距精密量程（如 65~300 mm 线激光），或按实际拆垛精度（±0.5~3 mm）重新定义指标")


def evaluate_feasibility(req: RequirementInput) -> FeasibilityVerdict:
    """综合执行三大门禁校核：无关拒答 -> 缺参追问 -> 物理/工程可行性硬判定。"""
    out_of_scope = detect_out_of_scope_text(req.raw_question)
    if out_of_scope is not None:
        return out_of_scope

    missing = _check_missing_params(req)
    if missing is not None:
        return missing

    reasons: list[str] = []
    warnings: list[str] = []
    alternatives: list[str] = []
    metrics: dict[str, float | int | str] = {}

    _check_optical_and_sensor_limits(req, reasons, warnings, alternatives, metrics)
    if not reasons or req.fov_x_mm:
        _check_geometry_motion_and_3d(req, reasons, warnings, alternatives, metrics)

    if reasons:
        return FeasibilityVerdict(
            verdict="infeasible",
            allow_selection=False,
            title="需求违背物理或工程约束（不可行，拒绝按原条件出具选型方案）",
            reasons=reasons,
            alternatives=alternatives,
            computed_metrics=metrics,
        )
    if req.oversampling_factor is None:
        return FeasibilityVerdict(
            verdict="missing_params", allow_selection=False, title="需确认过采样系数",
            reasons=["请根据检测任务确认 k，禁止直接选型"],
            missing_fields=["oversampling_factor"], follow_up_questions=["过采样系数为 3、5 还是 10？"],
        )
    if warnings:
        return FeasibilityVerdict(
            verdict="feasible_with_warnings",
            allow_selection=True,
            title="需求物理可行，但存在工程临界风险需注意",
            reasons=warnings,
            computed_metrics=metrics,
        )
    return FeasibilityVerdict(
        verdict="feasible",
        allow_selection=True,
        title="需求参数齐备且物理可行，允许进入硬件选型与方案生成",
        reasons=["关键光学分辨率、视场几何、运动拖影与带宽约束均在工业视觉可行区间内"],
        computed_metrics=metrics,
    )
