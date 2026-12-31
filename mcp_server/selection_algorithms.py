"""用已核验视角及最终采集设备生成逐任务建议，流程顺序沿用 assess。"""
import re

from pydantic import BaseModel
from selection_plan import BRANCH, METHOD, SCALE, Check, Job, Plan, View, workpiece_shape

NAMES = {"area": "面阵", "line": "线扫", "rotary": "旋转线扫", "reader": "读码器", "3d": "三维"}
LABELS = {"accuracy_mm": "位置精度", "module_mm": "码元", "character_mm": "字符",
          "defect_mm": "最小缺陷", "tolerance_mm": "公差全宽", "feature_mm": "最小特征"}


class AlgorithmRecommendation(BaseModel):
    view: int
    station: str
    direction: str
    region: str
    task: str
    kind: str
    mode: str
    camera: str
    method: str
    basis: str
    steps: list[str]
    inputs: list[str]
    decision: str
    output: str
    validation: str

    def lines(self) -> list[str]:
        heading = f"视角{self.view} · {self.station} / {self.direction} · {self.region} · {self.task}"
        lines = [heading, f"推荐：{NAMES[self.mode]} · {self.camera} · {self.method}", "依据：" + self.basis]
        if self.inputs:
            lines.append("使用上游结果：" + "；".join(self.inputs))
        return lines + ["处理：" + " → ".join(self.steps), f"判定：{self.decision}，输出 {self.output}",
                        "验证：" + self.validation]


def _capture(view: View, shape: str | None) -> list[str]:
    if view.mode == "rotary":
        unwrap = "盘件外圆展开" if shape == "disc_ring" else "圆柱表面展开"
        return ["编码器同步旋转线扫采集", "校正行间亮度和角度间隔", unwrap, "检查周向覆盖与接缝连续性"]
    if view.mode == "line":
        return ["按行触发采集", "行间亮度校正", "按运动距离拼接并检查漏行"]
    if view.mode == "3d":
        return ["核实深度图或点云及标定可用性", "过滤无效点", "分离基准面与目标点集"]
    if view.mode == "reader":
        return ["核实读码器支持目标码制及触发", "触发采集并限定读码区域"]
    return ["面阵采图与畸变校正", "提取目标区域"]


# 只接受完整的几何对象，避免把复合轮廓的词尾或邻近物体当成定位依据。
_PROFILE = re.compile(
    r"(?:以|基准|安装|定位|参考|目标|取|的)*"
    r"(?P<shape>椭圆|长圆|腰|矩|方|正方|长方|长|非圆|异|内圆|外圆|正圆|圆)"
    r"(?:形|型)?(?:定位|安装)?(?:孔位?|窗口|槽|环)?(?:的?(?:边缘|轮廓))?"
    r"(?:的)?(?:中心点?|圆心|中心线|轴线)?(?:定位|为基准)?"
)
_GENERIC = "基准轮廓提取与几何关系计算"


def _geometry(job: Job) -> str:
    datum = re.sub(r"\s+", "", job.datum)
    region = re.sub(r"\s+", "", job.region)
    if re.search(r"直线|直边|边线", datum):
        return "直线拟合与交点计算" if "交点" in datum else "直线拟合与基准对齐"
    if re.search(r"角点|顶点|四角", datum):
        return "角点提取与几何匹配"

    primary = _PROFILE.fullmatch(datum)
    target = _PROFILE.fullmatch(region)
    circles = {"内圆", "外圆", "正圆", "圆"}
    if primary and target and (primary["shape"] in circles) != (target["shape"] in circles):
        return _GENERIC
    if datum == "圆心":
        return "圆拟合与圆心提取" if not target or target["shape"] in circles else _GENERIC
    # 只有描述同一目标时，才从部位补充轮廓，不能从周围背景推断。
    hole = re.fullmatch(r"(?:定位|基准|安装)?孔位?(?:的?中心点?)?", datum)
    if not primary and target and hole and "孔" in region:
        primary = target
    if not primary:
        return _GENERIC
    shape = primary["shape"]
    if shape in circles:
        return "圆拟合与圆心提取"
    if shape in {"矩", "方", "正方", "长方"}:
        return "矩形边线拟合与对边中线求交"
    if shape == "椭圆":
        return "椭圆参数估计与中心提取"
    if shape in {"长", "长圆", "腰"}:
        return "长轴轮廓定位与对称中心估计"
    return _GENERIC


def _decision(job: Job) -> str:
    if job.kind in ("surface", "presence"):
        fallback = ("按缺陷等级和异常区域判定，需确认缺陷验收标准" if job.kind == "surface"
                    else "按目标存在状态判定，需确认装配要求")
        return job.criterion or fallback
    if job.kind == "measurement":
        rule = "按尺寸公差带判定，需核对名义尺寸及上下限"
    elif job.kind in BRANCH and BRANCH[job.kind][0] == "localization":
        rule = "按位置精度复核坐标偏差与拟合残差"
    else:
        meaning, rule = {
            "code": ("码制", "核验解码状态和内容有效性"),
            "ocr": ("字符集", "校验识别结果并复核不确定字符"),
            "category": ("允许类别", "按类别归属判别，未知类拒识"),
            "polarity": ("极性标记", "与参考方向比较并分流异常"),
        }[job.kind]
        return f"{meaning}：{job.criterion or '待确认'}，{rule}"
    return rule + ("；" + job.criterion if job.criterion else "")


def _route(job: Job, view: View) -> tuple[str, str, str]:
    kind = job.kind
    if view.mode == "3d":
        if kind in ("positioning", "localization"):
            return "三维几何配准", "拟合基准特征→坐标转换→检查配准残差", "用标定件验证坐标变换与重复性"
        if kind == "measurement":
            return "三维轮廓测量", "拟合测量基准→计算几何量→公差判定", "复核量程、标定误差和测量能力"
        if kind in ("presence", "surface"):
            return "高度差分析", "计算相对高度→分割异常区域→按几何特征判定", "试测遮挡、盲区及深度分辨能力"
        return "配准后识别", "先确认有可配准的强度图→" + METHOD[kind], "无对应纹理数据时需另行验证识别条件"
    if view.mode == "reader":
        if kind != "code":
            return "专项能力待核验", "确认整机是否支持目标任务及结果接口", "读码能力不能代替其他任务的验证"
        return "内置解码与码制校验", "读取解码状态→校验码制与内容→未读分流", "用不同姿态和低对比度码验证漏读和误读"
    if kind == "surface":
        return ("局部对比度分割与连通域分析",
                "平场校正→增强局部对比度→分割异常区域→提取连通域形态与尺寸",
                "用良品和边界缺陷试拍复核误检与漏检。复杂纹理下若规则不稳，可评估深度学习分割，需标注样本并验证部署环境与节拍")
    if kind in ("positioning", "localization"):
        fit = _geometry(job)
        trial = "用标定件验证坐标误差及重复性"
        if fit == _GENERIC:
            trial = "先用实际样件确认基准轮廓及定位关系，再" + trial
        return fit, f"标定→提取基准边缘→{fit}→坐标转换并检查残差", trial
    if kind == "measurement":
        return "亚像素轮廓测量", "标定→亚像素边缘拟合→计算几何量→按公差带判定", "复核 F10 能力比及量具比对结果"
    method, trial = {
        "presence": ("模板对齐与区域占用分析", "用缺件、错装及合格件验证判据"),
        "code": ("码区检测与解码", "试拍验证码元对比度和拒读分流"),
        "ocr": ("字符行校正与 OCR", "用易混字符样本验证误读及低置信拒识"),
        "category": ("归一化特征分类", "按类别和未知样本验证混淆率。类内变化大时可用标注样本评估深度学习分类，需验证部署条件"),
        "polarity": ("标记与参考方向比对", "用正反向及标记缺损样本验证"),
    }[kind]
    return method, METHOD[kind], trial


def recommend(plan: Plan, check: Check, camera: str) -> AlgorithmRecommendation:
    job = check.job
    view = plan.views[check.group]
    method, logic, trial = _route(job, view)
    steps = _capture(view, workpiece_shape(plan))
    inputs = []
    for name in job.uses:
        sources = [(i, t) for i, v in enumerate(plan.views, 1) for t in v.tasks if t.name == name]
        inputs.extend(f"视角{i} {name}（{t.region}）→ {t.output}" for i, t in sources)
        if len(sources) > 1:
            trial += "；同名上游的分视角结果需确认融合方式"
        if any(t.kind in ("positioning", "localization") for _, t in sources):
            steps.append("核对坐标系并按上游定位结果对齐区域")
        else:
            steps.append(f"校验并使用{name}的输出")
    steps.extend(logic.split("→"))
    if view.mode == "rotary":
        steps.append("接缝去重并映射至周向角度和轴向位置")
    key = SCALE.get(job.kind, "feature_mm")
    metric = f"{LABELS[key]} {getattr(job, key)} mm"
    if key == "accuracy_mm" and job.feature_mm:
        metric += f"，定位特征 {job.feature_mm} mm"
    basis = f"{plan.material}，{plan.surface}，{view.lighting or '照明待核验'}，{metric}"
    if job.kind == "surface" and view.mode != "3d":
        emphasis = {"暗场": "突出散射亮斑", "背光": "检查轮廓缺口，另核表面可见性",
                    "同轴": "区分反射异常", "环形": "检查局部灰度差", "线光": "校验沿线对比度"}
        if view.lighting in emphasis:
            basis += "，" + emphasis[view.lighting]
    if job.datum and (key in ("accuracy_mm", "tolerance_mm") or job.kind == "polarity"):
        basis += "，基准 " + job.datum
    return AlgorithmRecommendation(
        view=check.group + 1, station=view.station, direction=view.direction, region=job.region,
        task=job.name, kind=job.kind, mode=view.mode, camera=camera, method=method, basis=basis,
        inputs=inputs, steps=steps, output=job.output, validation=trial,
        decision=_decision(job),
    )
