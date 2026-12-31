"""把对话中确认的成像组映射到现有需求事实，按组保留每项任务的独立门禁。"""
import re
from collections import Counter
from dataclasses import dataclass
from graphlib import TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from chat_units import SEPARATE_CAPTURE, active_conditions, imaging_failed, light_paths
from selection_budget import Budget
from feasibility import RequirementInput
from selection_conflicts import Fact, Owner
from selection_contracts import Dependency, Region, Solution, Task, Version, Workpiece
from selection_facts import Basis, Requirement, meaningful
from selection_history import Turn, merge_requirements
from selection_questions import Decision, LABEL
from selection_guard import check_requirement

Size = Annotated[float, Field(gt=0)]
Light = Literal["暗场", "环形", "同轴", "背光", "线光"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Job(Input):
    name: str = Field(min_length=1, description="唯一业务目标，如孔定位、划痕，勿填设备编号")
    kind: Literal["surface", "presence", "measurement", "positioning", "localization",
                  "code", "ocr", "category", "polarity"]
    region: str = ""
    output: str = ""
    uses: list[str] = Field(default_factory=list, description="实际使用其输出的上游任务名称，无则空")
    datum: str = ""
    accuracy_mm: Size | None = None
    angle_deg: Size | None = None
    defect_mm: Size | None = None
    tolerance_mm: Size | None = Field(None, description="测量公差带全宽")
    module_mm: Size | None = None
    character_mm: Size | None = None
    feature_mm: Size | None = None
    criterion: str = Field("", description="判据、极性标记、类别集合、码制或字符集")
    k: Literal[3, 5, 10] | None = None


class View(Input):
    station: str = ""
    direction: str = ""
    tasks: list[Job] = Field(min_length=1)
    mode: Literal["area", "line", "rotary", "reader", "3d"] | None = None
    fov_x_mm: Size | None = None
    fov_y_mm: Size | None = None
    wd_mm: Size | None = None
    speed_mm_s: Annotated[float, Field(ge=0)] | None = None
    shots: PositiveInt | None = None
    exposure_us: Size | None = None
    trigger: str = Field("", description="用户确认的触发方式原词，如外触发、编码器，不加补充说明")
    interface: str = ""
    mount: str = ""
    lighting: Light | None = None
    color: str = ""
    diameter_mm: Size | None = None
    full_circle: bool = Field(False, description="该视角负责全周展开检测")
    rpm: Size | None = None
    share_controller: str = Field("", description="明确允许共用控制器时各视角填相同分组名")
    brand: str = Field("", description="相机品牌限制")
    sharing: Literal["confirmed", "unknown", "separate"] | None = Field(
        None, description="仅用户确认同视野、共光照且同步采集才填 confirmed，不能共用填 separate")
    share_basis: str = Field("", description="多任务同视角、同触发、共光照并且视野同时覆盖的依据")

    @property
    def line(self) -> bool:
        return self.mode in ("line", "rotary")


class Plan(Input):
    budget: Budget | None = None
    shape: Literal["flat_plate", "disc_ring", "cylinder_shaft", "box_pallet", "bin_parts", "film_web"] | None = None
    workpiece: str = ""
    material: str = ""
    surface: str = ""
    takt_s: Size | None = None
    single_camera_only: bool = False
    k: Literal[3, 5, 10] | None = Field(None, description="用户确认的共用采样系数，任务可单独指定")
    views: list[View] = Field(min_length=1, description="每个视角一组，按实际光路分组，不按任务数推断台数")


BRANCH = {"surface": ("detection", "surface"), "measurement": ("detection", "dimension"),
          "presence": ("detection", "presence"), "positioning": ("localization", "plane"),
          "localization": ("localization", "plane")}
SCALE = {"surface": "defect_mm", "measurement": "tolerance_mm", "positioning": "accuracy_mm",
         "localization": "accuracy_mm", "code": "module_mm", "ocr": "character_mm"}
METHOD = {
    "surface": "平场校正→提取异常轮廓→按缺陷阈值判定",
    "measurement": "标定→亚像素边缘拟合→按公差带判定",
    "presence": "模板对齐→检查目标区域→按有无判定",
    "positioning": "标定→基准特征拟合→换算坐标并检查残差",
    "code": "码区定位→透视校正→解码与码制校验",
    "ocr": "字符分割→识别→按字符集复核",
    "category": "区域归一化→类别判别→拒绝未知类",
    "polarity": "提取极性标记→比较方向→异常分流",
}
METHOD["localization"] = METHOD["positioning"]


@dataclass(frozen=True)
class Check:
    group: int
    job: Job
    req: RequirementInput
    nx: int
    ny: int | None
    warnings: list[str]


def _facts(plan: Plan, v: View, j: Job, owner: Owner, basis: Basis) -> list[Fact]:
    area = f"{v.fov_x_mm} mm" if v.fov_x_mm else None
    values = {"speed": v.speed_mm_s, "cycle": plan.takt_s, "distance": v.wd_mm,
              "coverage": area, "search": area, "code_area": area, "defect": j.name,
              "measure": j.name, "datum": j.datum, "accuracy": j.accuracy_mm,
              "min_defect": j.defect_mm, "tolerance": j.tolerance_mm, "feature_size": j.feature_mm,
              "module_size": j.module_mm, "char_size": j.character_mm, "characters": j.criterion,
              "polarity_feature": j.criterion, "symbology": j.criterion, "classes": j.criterion,
              "criterion": j.criterion}
    result = []
    for field, value in values.items():
        if value is None or value == "":
            continue
        dim, unit = {"speed": ("speed", "mm/s"), "cycle": ("time", "s")}.get(field, ("length", "mm"))
        if isinstance(value, str):
            dim, unit = "text", None
        req = Requirement(field_id=field, name=LABEL[field], dimension=dim, value=value, unit=unit,
                          condition="采集", basis=basis, state="confirmed")
        result.append(Fact(owner=owner, requirement=req))
    return result


def _review(plan: Plan, jobs: dict[str, Job]) -> list[str]:
    ids = {name: f"t{i}" for i, name in enumerate(jobs)}
    tasks, regions, facts = [], [], []
    version = Version(solution_id="draft", revision="goal")
    targets = {name: [] for name in jobs}
    counts = Counter(j.name for v in plan.views for j in v.tasks)
    remaining = counts.copy()
    for i, view in enumerate(plan.views):
        for j in view.tasks:
            tid = ids[j.name]
            basis = Basis(source="user", original=j.name)
            kind, branch = BRANCH.get(j.kind, ("recognition", j.kind))
            if meaningful(j.region):
                region = f"{tid}_v{i}"
                regions.append(Region(region_id=region, description=j.region, workpiece_id="part"))
                targets[j.name].append(region)
            for fact in _facts(plan, view, j, Owner(workpiece_id="part", task_id=tid), basis):
                if meaningful(j.region) and counts[j.name] > 1:
                    req = fact.requirement.model_copy(update={"region_id": region})
                    fact = fact.model_copy(update={"requirement": req})
                facts.append(fact)
            remaining[j.name] -= 1
            if remaining[j.name]:
                continue
            dependencies = tuple(Dependency(upstream_task_id=ids[n], output=jobs[n].output, basis=basis)
                                 for n in j.uses if meaningful(jobs[n].output))
            tasks.append(Task(version=version, task_id=tid, task_type=kind, subtype=branch,
                              workpiece_id="part", region_ids=tuple(targets[j.name]),
                              outputs=(j.output,) if meaningful(j.output) else (), dependencies=dependencies))
    part = Workpiece(workpiece_id="part", name=plan.workpiece, material=plan.material or None,
                     surface=plan.surface or None)
    draft = Solution(version=version, workpieces=(part,), regions=tuple(regions), tasks=tuple(tasks))
    turn = Turn(base=version, version=Version(solution_id="draft", revision="imaging"), additions=tuple(facts))
    report = merge_requirements(draft, turn, Decision(stage="hardware")).report
    names = {tid: name for name, tid in ids.items()}
    shared = {"region", "distance", "material", "surface", "coverage", "motion", "search", "cycle", "min_defect", "tolerance",
              "accuracy", "module_size", "char_size", "feature_size"}
    return ["、".join(names[i] for i in q.task_ids) + " " + q.text for q in report.questions
            if q.kind != "missing" or q.field not in shared]


_LIGHT = r"(?:光照|照明|暗场|明场|背光|同轴光?|环形光|光源|对比度)"


def _capture_conflict(text: str) -> str:
    if re.search(r"(?:精度|误差|偏差)(?:实测|仍然|仍|还|已)?(?:不(?!超过)|未|超|过大|偏大)|"
                 r"超标|超差|超限|不达标|未达标|不够|不合格", text):
        return "请核对各任务的精度与试拍达标情况"
    if re.search(rf"(?:{_LIGHT}|成像|效果)(?:条件|效果|质量)?(?:仍|很|较)?(?:不(?!必|需要|用)|差|欠佳|过低)", text):
        return "请确认各任务所需照明是否兼容"
    if imaging_failed(text) or re.search(r"辨认不清|未满足|仅一项|只有一项|误检", text):
        return "请核对各任务成像清晰度与试拍结果，失败任务需重新验证"
    allocated = re.search(r"(?:各自?|分别)(?:用|占用)[一1]次", text)
    per_task = re.findall(r"(定位|检测|测量|识别|读码)(?:用|占用)?[一1]次", text)
    if re.search(SEPARATE_CAPTURE, text) or ("触发" in text and (allocated or len(set(per_task)) > 1)):
        return "请核对各任务采集次数、触发用途及有效拍数，确认是否共用同一帧，分帧或补拍需分别说明采集条件"
    if re.search(r"不清晰|不达|互斥|冲突|相反|非同步|禁止|严禁|不允许|无法|未能|不(?:可|能|同|兼容|重叠|一致|覆盖|足|支持|共用|满足|适|宜|合适)|"
                 r"(?:只|仅)(?:能|可)?(?:覆盖|满足|部分)|部分(?:任务|满足|达标)|需分别|分离触发|不适用|不合用|分两批|另拍|漏检|不匹配|不通过|不符合|不得(?:同步|共用|共享|复用|合用)", text):
        return "共用条件冲突，请拆分视角或重新确认同步采集与光照覆盖"
    return ""


def _trial_passed(text: str, tasks: list[Job]) -> bool:
    # 任务必须在同一个试拍结论中明确达标，不能从其他分句借用任务名。
    labels = {"localization": "定位", "detection": "检测"}
    groups = [labels.get(BRANCH.get(j.kind, ("", ""))[0], "识别") for j in tasks]
    for clause in re.split(r"[，。；,;]|但是?|不过|然而|实际", text):
        if not (re.search(r"试拍(?:已经|已)?(?:确认|验证|证明)", clause)
                and re.search(r"同一?帧|一次采集|同一?次曝光", clause)):
            continue
        passed = re.search(r"(?:满足|达标|通过)", clause)
        if not passed:
            continue
        subject = clause[passed.end():] if passed[0] == "满足" else clause[:passed.start()]
        if re.search(r"(?:各项|全部|所有)任务", subject):
            return True
        kinds = re.sub("二维码识别|OCR识别|读码|OCR", "识别", subject, flags=re.I)
        if all(j.name in subject or (groups.count(g) == 1 and g in kinds)
               for j, g in zip(tasks, groups)):
            return True
    return False


def _sharing(view: View) -> str:
    if len(view.tasks) == 1:
        return ""
    evidence, trigger = (active_conditions(re.sub(r"\s+", "", s)) for s in (view.share_basis, view.trigger))
    conditions = evidence + "，" + trigger
    if view.sharing == "separate":
        return "请拆分视角，明确各任务独立采集的条件"
    if view.lighting and light_paths(evidence) - {view.lighting}:
        return "试拍光路与当前照明不一致，请重新确认当前照明下的共用试拍依据"
    if view.shots and view.shots > 1 and re.search("同一?帧|一次采集|同一?次曝光|每件一张", conditions):
        return "请核对单件拍数与单帧共用依据"
    if reason := _capture_conflict(conditions):
        return reason
    unknown = "请确认多任务同视野、共光照与同步采集的试拍依据"
    if (view.sharing == "unknown" or not meaningful(evidence)
            or re.search(r"并非|不是|尚不|待|未|假设|可能|需确认|不确定|未知|存疑|是否|能否|[？?]|没有|无需同步|不用同步|不必同步|不需要同步|尚需|有待|不一定", conditions)):
        return unknown
    coverage = re.search(r"覆盖|同一?(?:视场|视野|画面|帧|张图)|共视", evidence)
    # 设备共用描述只说明配置，照明仍须有适用结论。
    lighting = re.search(_LIGHT + r"(?:条件|效果|成像)?(?:均|都|已|可)?"
                         r"(?:兼容|适合|合适|满足|足够|可用|通过|良好|达标|合格|好)", evidence)
    sync = re.search(r"同步|同一?(?:次|帧|拍|触发|张图|曝光)|共用一张图|一次采集", evidence)
    if coverage and sync and re.search(r"试拍(?:已)?(?:确认|验证|证明|通过)", evidence):
        count = "两|二|2" if len(view.tasks) == 2 else str(len(view.tasks))
        lighting = lighting or re.search(
            rf"{_LIGHT}(?:效果)?(?:对)?(?:所有|各|全部|{count})项?任务(?:都|均|同时)?(?:满足|适合|达标|通过)", evidence)
    passed = (coverage and lighting and sync) or _trial_passed(evidence, view.tasks)
    return "" if passed else unknown


def workpiece_shape(plan: Plan) -> str | None:
    if plan.shape:
        return plan.shape
    if re.search("刹车盘|制动盘|圆盘|盘环|圆环", plan.workpiece):
        return "disc_ring"
    if re.search("轴棒|圆轴|圆棒|圆柱", plan.workpiece):
        return "cylinder_shaft"
    return None


_CIRCLE = re.compile(r"全周|整周|360\s*(?:°|度)|(?:整|一)圈|(?:整个|完整|全)(?:外)?圆周|圆周(?:展开|全部)")
_RIM = re.compile(r"外圆|外缘|圆周|外表面|侧壁|侧面|周面")
_BOTH = re.compile(r"(?:两(?:个|侧)?|双)端面|正反面|上下面|前后(?:两个)?面|双面")
_FRONT = re.compile("正面|前面|上端面|顶面|上面|A面", re.I)
_BACK = re.compile("反面|后面|背面|下端面|底面|下面|B面", re.I)


def _scope(text: str) -> str:
    # 否定检测目标只移除对应部位。翻面、旋转等动作不能代替目标部位。
    region = rf"(?:{_BOTH.pattern}|{_FRONT.pattern}|{_BACK.pattern}|端面|{_RIM.pattern})(?:全周|整圈)?"
    skip = r"(?:无需|不用|不必|不需要|不含|排除|不)"
    action = r"(?:检测|检查|拍摄|覆盖)"
    excluded = rf"{skip}{action}?(?:工件的?)?{region}|{region}{skip}{action}"
    clauses = re.split(r"[，,；;。]|但是?", text)
    kept = []
    for clause in clauses:
        if re.search(r"(?:只|仅)(?:需)?检测", clause):
            clause = re.split(r"(?:只|仅)(?:需)?检测", clause)[-1]
        if re.search(r"结构|具有|设有", clause) and "检测" not in clause:
            continue
        kept.append(re.sub(excluded, "", clause, flags=re.I))
    return " ".join(kept)


def _both(text: str) -> bool:
    return bool(_BOTH.search(text) or (_FRONT.search(text) and _BACK.search(text)))


def _coverage_questions(plan: Plan) -> list[str]:
    # 工件级范围按实际视角核验，单个视角承担的任务不能借用其他任务的旋转条件。
    questions = []
    disc = workpiece_shape(plan) == "disc_ring"
    part = _scope(plan.workpiece)
    directions = [_scope(v.direction) for v in plan.views]
    if _both(part):
        front = {i for i, s in enumerate(directions) if _FRONT.search(s)}
        back = {i for i, s in enumerate(directions) if _BACK.search(s)}
        if not front or not back or len(front | back) < 2:
            questions.append("请分别确认两个端面的拍摄方向及覆盖方式")
    rotary_rim = False
    for i, view in enumerate(plan.views, 1):
        regions = " ".join(_scope(j.name) + " " + _scope(j.region) for j in view.tasks)
        target = directions[i - 1] + " " + regions
        if _both(target) or (disc and _RIM.search(regions) and re.search("端面|正面|反面", regions)):
            questions.append(f"视角{i} 请分别说明各端面或外圆的拍摄方向与覆盖方式")
        if view.mode == "rotary":
            rotary_rim |= bool(view.full_circle or _RIM.search(target) or _CIRCLE.search(target))
        elif view.full_circle or _CIRCLE.search(target):
            questions.append(f"视角{i} 请确认全周覆盖依据，旋转线扫需直径、转速、展开长度及编码器同步")
    if _CIRCLE.search(part) and not rotary_rim and not questions:
        questions.append("请说明由哪个视角完成全周覆盖，以及工件运动与同步采集方式")
    return questions


def _missing(plan: Plan, view: View) -> list[str]:
    fields = ["工位与拍摄方向" if not all(map(meaningful, (view.station, view.direction))) else "",
              "成像方式" if not view.mode else "", "视野宽、高（mm）" if not view.fov_x_mm or not view.fov_y_mm else "",
              "采集速度（静止填0）" if view.speed_mm_s is None else "",
              "触发方式" if not meaningful(view.trigger) else "",
              "照明方式" if not view.lighting and view.mode not in ("reader", "3d") else "",
              "单件拍数" if not view.line and not view.shots else "",
              "运动曝光时间（μs）" if view.speed_mm_s and not view.exposure_us else "",
              _sharing(view)]
    if view.mode == "rotary" and not workpiece_shape(plan):
        fields.append("请确认旋转工件形态（盘环或轴棒）")
    if not view.wd_mm:
        fields.append("工作距离（mm）")
    if view.mode == "rotary" and not (view.diameter_mm and view.rpm):
        fields.append("旋转直径与转速")
    for j in view.tasks:
        if not meaningful(j.region):
            fields.append(j.name + " 目标部位")
        if not (j.k or plan.k):
            fields.append(j.name + " 采样系数 k")
        if not getattr(j, SCALE.get(j.kind, "feature_mm")):
            scale = SCALE.get(j.kind, "feature_mm")
            fields.append(j.name + " " + {"defect_mm":"最小缺陷", "accuracy_mm":"位置精度",
                          "tolerance_mm":"公差全宽", "module_mm":"码元尺寸", "character_mm":"最小字符尺寸",
                          "feature_mm":"最小特征"}[scale] + "（mm）")
        if any(word in j.output.lower() for word in ("角度", "θ", "旋转角", "姿态")) and not j.angle_deg:
            fields.append(j.name + " 角度精度")
    return [x for x in fields if x]


def assess(plan: Plan) -> tuple[list[Check], list[str]]:
    pairs = [(i, j) for i, v in enumerate(plan.views) for j in v.tasks]
    jobs = {j.name: j for _, j in pairs}
    if any(len({j.name for j in v.tasks}) != len(v.tasks) for v in plan.views):
        return [], ["同一视角的任务请分别命名"]
    if any(j.model_dump(exclude={"region"}) != jobs[j.name].model_dump(exclude={"region"}) for _, j in pairs):
        return [], ["跨视角同名任务的要求不一致，请核对或分别命名"]
    if any(n not in jobs for j in jobs.values() for n in j.uses):
        return [], ["各部位的任务请分别命名，并明确依赖哪一项已有任务的输出。"]
    if plan.single_camera_only and len(plan.views) > 1:
        return [], ["单相机限制与多个独立采集视角冲突，请确认能否分时拍摄或放宽限制。"]
    if not meaningful(plan.workpiece):
        return [], ["请说明工件名称"]
    order = tuple(TopologicalSorter({j.name: j.uses for j in jobs.values()}).static_order())
    questions = _review(plan, jobs) + _coverage_questions(plan)
    for key, value in (("材质", plan.material), ("表面状态", plan.surface), ("单件节拍（秒）", plan.takt_s)):
        if not value or isinstance(value, str) and not meaningful(value):
            questions.append(key)
    questions.extend(f"视角{i} {x}" for i, v in enumerate(plan.views, 1) for x in _missing(plan, v))
    if questions:
        return [], list(dict.fromkeys(questions))
    checks = []
    for i, j in sorted(pairs, key=lambda p: order.index(p[1].name)):
        v = plan.views[i]
        scale = getattr(j, SCALE.get(j.kind, "feature_mm"))
        task = BRANCH.get(j.kind, ("recognition", ""))[0]
        kind = "measurement" if j.kind == "measurement" else "positioning" if task == "localization" else task
        req = RequirementInput(task_type=kind, raw_question=f"{plan.workpiece} {j.name} {j.output}",
                               scene_mode="linescan" if v.line else {"reader":"code_reading", "3d":"3d_profile"}.get(v.mode,"2d_area"),
                               fov_x_mm=v.fov_x_mm, fov_y_mm=None if v.line else v.fov_y_mm, wd_mm=v.wd_mm,
                               material=plan.material + plan.surface, motion_speed_mm_s=v.speed_mm_s, takt_s=plan.takt_s,
                               exposure_us=v.exposure_us, locked_interface=v.interface, oversampling_factor=j.k or plan.k,
                               min_defect_mm=None if kind == "measurement" else scale,
                               tolerance_mm=scale if kind == "measurement" else None)
        verdict = check_requirement(req)
        if verdict["status"] != "ok":
            questions.append(j.name + " " + verdict["message"])
            continue
        m = verdict["computed_metrics"]
        notes = verdict["reasons"] if verdict["verdict"] == "feasible_with_warnings" else []
        checks.append(Check(i, j, req, int(m["required_pixels_x"]), m.get("required_pixels_y"), notes))
    return checks, questions
