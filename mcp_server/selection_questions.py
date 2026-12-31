"""结构化分支由调用方指定，不从自由文本推断任务或设备。"""
from typing import Literal

if __package__:
    from .selection_contracts import Task
    from .selection_facts import Contract, Id, Text, meaningful
else:
    from selection_contracts import Task
    from selection_facts import Contract, Id, Text, meaningful

STRUCTURE = {"branch", "region", "outputs", "coordinates"}
Stage = Literal["goal", "imaging", "hardware"]
Obstacle = Literal["not_recorded", "formula_unavailable", "not_connected", "service_error",
                   "brand_empty", "brand_unknown", "brand_ambiguous"]
Feature = Literal["shaft", "disc", "multi_face", "stitch", "compound", "angular", "pose",
                  "read_quality", "reuse", "environment", "installation", "moving"]


class Target(Contract):
    task_id: Id
    branch: Id
    features: tuple[Feature, ...] = ()
    station_id: Id | None = None
    imaging_id: Id | None = None
    condition: Text | None = None


class Decision(Contract):
    stage: Stage
    targets: tuple[Target, ...] = ()
    obstacles: tuple[Obstacle, ...] = ()


# 各分支依次为目标确认、成像分析、硬件准备所增加的条件。
RULES = {
    "detection": {
        "surface": ("defect", "coverage surface material", "min_defect"),
        "dimension": ("measure", "coverage datum", "tolerance"),
        "position": ("measure", "coverage datum", "tolerance"),
        "presence": ("criterion", "coverage", ""),
        "assembly": ("criterion", "coverage", "feature_size"),
        "height": ("measure", "coverage datum height_range", "tolerance"),
        "continuous": ("defect", "coverage surface speed", "min_defect sync"),
    },
    "localization": {
        "plane": ("", "search datum", "accuracy"),
        "hole": ("", "search datum", "accuracy feature_size"),
        "angle": ("", "search datum", "angle_accuracy"),
        "robot": ("", "search datum height_change occlusion", "accuracy frame calibration"),
        "spatial": ("", "search datum height_range occlusion", "accuracy depth_accuracy frame calibration"),
    },
    "recognition": {
        "ocr": ("", "coverage characters", "char_size"),
        "code": ("symbology", "code_area", "module_size"),
        "category": ("classes", "coverage", "criterion"),
        "polarity": ("", "coverage polarity_feature", ""),
    },
}
SPECIAL = {
    "shaft": ("diameter length axial circumference rotation", "sync installation"),
    "disc": ("faces circumference rotation fixture", "position_requirement localization_output cycle"),
    "multi_face": ("faces direction flip sequential", ""),
    "stitch": ("total_fov", "single_fov overlap"),
    "compound": ("localization_output dependency", ""),
    "angular": ("", "angle_accuracy"),
    "pose": ("pose", "angle_accuracy"),
    "read_quality": ("", "read_rate misread"),
    "reuse": ("existing", ""),
    "environment": ("environment", ""),
    "installation": ("installation", ""),
    "moving": ("speed", ""),
}
COMMON = set(("motion speed cycle distance material surface installation existing environment diameter length "
              "rotation sync fixture flip sequential faces direction localization_output rpm").split())
OPTIONAL = ("brand", "price_tier", "existing", "environment", "installation")
LABEL = {
    "workpiece": "工件名称", "region": "需要观察的目标部位", "task": "业务目的（检测、定位或识别）",
    "branch": "具体业务子类型", "outputs": "期望的输出内容", "coordinates": "定位坐标或角度的输出形式",
    "defect": "需要检出的缺陷类型", "coverage": "目标覆盖范围或工件尺寸", "surface": "表面状态及反光情况",
    "material": "工件材质", "min_defect": "最小缺陷宽度或长度", "measure": "被测尺寸或轮廓指标",
    "datum": "测量或定位基准", "tolerance": "允许的测量公差", "criterion": "正常与异常的判定标准",
    "feature_size": "最小可见特征尺寸", "height_range": "高度或深度范围", "speed": "运动速度",
    "sync": "同步触发条件", "search": "定位搜索范围", "accuracy": "允许的位置误差",
    "angle_accuracy": "允许的角度误差", "height_change": "工件高度变化情况", "occlusion": "堆叠及遮挡情况",
    "frame": "输出坐标系", "calibration": "标定条件", "depth_accuracy": "深度精度", "pose": "所需位姿分量",
    "characters": "字符范围", "char_size": "最小字符尺寸", "symbology": "码制", "code_area": "码区尺寸及位置",
    "module_size": "最小码元尺寸", "classes": "类别划分", "polarity_feature": "正反或极性的判别特征",
    "diameter": "直径", "length": "工件长度", "axial": "轴向检测范围", "circumference": "圆周覆盖范围",
    "rotation": "是否具备旋转条件", "rpm": "旋转速度或允许节拍", "installation": "安装空间及限制",
    "faces": "需要检查的面及区域", "fixture": "装夹条件", "position_requirement": "位置度要求是否适用及其口径",
    "localization_output": "是否需要独立定位输出", "dependency": "检测是否依赖定位结果",
    "cycle": "允许节拍或运动速度", "direction": "允许的拍摄方向", "flip": "能否翻转或旋转",
    "sequential": "是否允许分时采集", "total_fov": "拼接总有效视场", "single_fov": "单机视场",
    "overlap": "重叠比例的定义", "read_rate": "读取成功率要求", "misread": "误读限制",
    "existing": "利旧设备及限制", "environment": "特殊环境限制", "motion": "拍照时的运动状态",
    "distance": "工作距离", "brand": "品牌名称", "price_tier": "价格档位偏好",
}
LENGTH = set(("min_defect feature_size char_size module_size accuracy depth_accuracy distance diameter "
              "length single_fov total_fov").split())
DIMENSIONS = {k: ("length",) for k in LENGTH}
DIMENSIONS.update(speed=("speed",), cycle=("time",), angle_accuracy=("angle",),
                  read_rate=("percentage",), misread=("percentage",), rpm=("rotation_rate",),
                  tolerance=("length", "area", "angle"), height_range=("length",),
                  coverage=("length", "text"), search=("length", "text"), code_area=("length", "text"))
IMPACT = {"goal": "明确任务目标", "imaging": "判断成像方向", "hardware": "准备硬件选型"}


def fields_for(task: Task, target: Target, stage: Stage) -> tuple[str, ...]:
    rule = RULES[task.task_type].get(target.branch)
    result = [] if task.region_ids else ["region"]
    if not any(map(meaningful, task.outputs)):
        result.append("coordinates" if task.task_type == "localization" else "outputs")
    if not rule:
        return (*result, "branch")
    depth = ("goal", "imaging", "hardware").index(stage)
    for group in rule[:depth + 1]:
        result.extend(group.split())
    if depth:
        result.append("motion")
        for flag in target.features:
            if flag == "compound" and task.task_type != "detection":
                continue
            for group in SPECIAL[flag][:depth]:
                result.extend(group.split())
    if "stitch" in target.features and "coverage" in result:
        result.remove("coverage")
    if depth == 2:
        result.extend(("distance", "rpm" if "shaft" in target.features else "cycle"))
    return tuple(dict.fromkeys(result))


def wording(key: str, stage: Stage, name: str, area: str, code: str = "") -> str:
    label = LABEL[key]
    if key == "module_size" and code:
        label = f"{code}的{label}"
    if key == "min_defect" and code:
        label = f"需要检出的最小{code}宽度或长度"
    impact = "判断成像分辨率" if key in ("module_size", "min_defect", "char_size") else IMPACT[stage]
    return f"{name}{area}：请确认{label}，以便{impact}。"

def distinguish(text: str, tasks: tuple[Task, ...], station: str | None, imaging: str | None,
                region: str | None) -> str:
    names = {"detection": "检测", "localization": "定位", "recognition": "识别"}
    labels = [f"{names[t.task_type]}任务 {t.task_id}" for t in tasks]
    if region:
        labels.insert(0, region)
    if station:
        labels.append(f"工位 {station}")
    if imaging:
        labels.append(f"成像范围 {imaging}")
    return f"【{'、'.join(labels)}】{text}"
