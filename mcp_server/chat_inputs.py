"""把客户端明确给出的条件映射到现有 Plan 字段，未补齐前不创建正式 Plan。"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from feasibility import RequirementInput
from chat_units import CUES, KINDS, TERMS, NUMBER, restate, check_context, category, illumination, seconds, shots
from selection_plan import Budget, Job, Plan, SCALE, View

MODES = {"2d_area": "area", "linescan": "line", "3d_profile": "3d", "code_reading": "reader"}
ROOT = "views.0."
TASK = ROOT + "tasks.0."
FORM_KEYS = {"material": "material", "oversampling_factor": "k", "brand": ROOT+"brand",
             "single_camera_only": "single_camera_only", "takt_s": "takt_s", "locked_interface": ROOT+"interface",
             "shots_per_part": ROOT+"shots", "motion_speed_mm_s": ROOT+"speed_mm_s",
             "min_defect_mm": TASK+"defect_mm", "tolerance_mm": TASK+"tolerance_mm",
             **{k: ROOT+k for k in ("fov_x_mm", "fov_y_mm", "wd_mm", "exposure_us")}}
UNSUPPORTED = {"require_telecentric", "locked_resolution_w", "locked_resolution_h", "locked_fps",
               "shutter_type", "structured_light_static_3d", "bit_depth"}


class Draft(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)
    unresolved: list[str] = Field(default_factory=list)

    def plan(self) -> Plan:
        data: dict[str, Any] = {}
        for path, value in self.fields.items():
            target = data
            parts = path.split(".")
            for i, key in enumerate(parts[:-1]):
                if key.isdigit():
                    while len(target) <= int(key):
                        target.append({})
                    target = target[int(key)]
                else:
                    target = target.setdefault(key, [] if parts[i+1].isdigit() else {})
            target[parts[-1]] = value
        return Plan.model_validate(data)


def flatten(data: Any, path: str = "") -> dict[str, Any]:
    if isinstance(data, list) and not path.endswith(".uses"):
        data = {str(i): item for i, item in enumerate(data)}
    if not isinstance(data, dict):
        return {path: data} if data is not None and data != "" else {}
    return {k: v for name, item in data.items()
            for k, v in flatten(item, f"{path}.{name}" if path else name).items()}


def combine(dst: dict[str, Any], src: dict[str, Any]) -> None:
    if any(dst[k] != src[k] for k in dst.keys() & src.keys()):
        raise ValueError("同一条件有多个取值")
    dst.update(src)


def metadata(data: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    data = data.copy()
    shapes = {"flat": "flat_plate", "cylinder_shaft": "cylinder_shaft", "disc_ring_hybrid": "disc_ring",
              "multi_face_box": "box_pallet", "continuous_web": "film_web", "deep_bin_3d": "bin_parts"}
    materials = {"diffuse_metal": ("金属", "漫反射"), "specular_metal": ("金属", "高反光"),
                 "glass_transparent": ("玻璃", "透明")}
    if data.get("geometry") in shapes:
        combine(fields, {"shape": shapes[data["geometry"]]})
    if data.get("material") in materials:
        material, surface = materials[data.pop("material")]
        combine(fields, {"material": material})
        if not data.get("is_mirror") or surface != "高反光":
            combine(fields, {"surface": surface})
    return data


def tolerance(raw: str) -> dict[str, float]:
    match = re.fullmatch(rf"\s*±\s*({NUMBER})\s*(?:mm|毫米)?\s*", raw, re.I)
    return {TASK+"tolerance_mm": float(Decimal(match[1])*2)} if match else {}


def form_input(data: dict[str, Any], req: RequirementInput | None, plan: Plan | None) -> Draft:
    draft = Draft(fields=flatten(plan.model_dump(exclude_unset=True)) if plan else {})
    f, rest = draft.fields, draft.constraints
    mapped = metadata(data, f)
    for source in (mapped, req.model_dump(exclude_unset=True) if req else {}):
        explicit = {k: v for k, v in source.items() if v not in (None, "", [])}
        combine(f, {FORM_KEYS[k]: v for k, v in explicit.items() if k in FORM_KEYS})
        combine(rest, {k: v for k, v in explicit.items() if k not in FORM_KEYS})
        mode = source.get("mode") or source.get("scene_mode")
        if mode in MODES:
            combine(f, {ROOT+"mode": MODES[mode]})
    if data.get("motion_speed_ms") is not None:
        combine(f, {ROOT+"speed_mm_s": float(Decimal(str(data["motion_speed_ms"]))*1000)})
    if data.get("takt_rate"):
        combine(f, {"takt_s": seconds(data["takt_rate"])})
    if data.get("is_mirror"):
        combine(f, {"surface": "镜面"})
    for i, name in enumerate(data.get("categories", [])):
        if name not in KINDS:
            raise ValueError("请明确任务类型")
        prefix = f"{ROOT}tasks.{i}."
        combine(f, {prefix+"kind": KINDS[name]})
        f.setdefault(prefix+"name", name)
    task = rest.get("task_type")
    default = {"detection": "surface", "measurement": "measurement", "positioning": "positioning"}
    if task in default and not (task == "positioning" and f.get(TASK+"kind") == "localization"):
        combine(f, {TASK+"kind": default[task]})
        f.setdefault(TASK+"name", next(k for k, v in KINDS.items() if v == default[task]))
    if f.get(TASK+"kind") == "measurement" and len(data.get("categories", [])) <= 1:
        combine(f, tolerance(data.get("accuracy_mm", "")))
    return draft


def checks(draft: Draft) -> tuple[list[str], list[str]]:
    f, rest = draft.fields, draft.constraints
    questions, notes = [], []
    if draft.unresolved:
        questions.append(restate(draft.unresolved))
    kind = f.get(TASK+"kind")
    if not kind or not f.get(TASK+"name"):
        questions.append("请说明任务名称和类型（如表面缺陷检测、定位、测量、读码或 OCR）。")
    if not f.get("workpiece"):
        questions.append("请说明工件名称。")
    if not f.get(ROOT+"fov_x_mm") or not f.get(ROOT+"fov_y_mm"):
        questions.append("请提供实际视野宽、高（毫米）。")
    if not f.get(ROOT+"wd_mm"):
        questions.append("请提供实际工作距离（毫米）。")
    if rest.get("accuracy_mm") and not f.get(TASK+SCALE.get(kind, "feature_mm")):
        questions.append("请明确精度指最小缺陷、定位精度、公差全宽还是识别特征尺寸，并给出单位。")
    if rest.get("mode") == "multi_station" and len({v for k,v in f.items() if k.endswith(".station")}) < 2:
        questions.append("请分别说明各工位的视角、任务及采集条件。")
    if rest.get("categories") and len(rest["categories"]) > 1 and rest.get("accuracy_mm"):
        notes.append("表单精度未跨任务共用，请分别核对各任务的采样依据。")
    if rest.get("geometry") and not f.get("shape"):
        questions.append("请确认工件几何形态。")
    if rest.get("task_type") == "recognition" and kind not in ("code", "ocr", "category", "polarity"):
        questions.append("请确认识别方式。")
    for key, value in f.items():
        if key.endswith(".wd_mm") and not rest.get("min_clearance_mm", 0) <= value <= rest.get("max_wd_mm", float("inf")):
            questions.append("工作距离与避让或安装高度限制冲突，请核对。")
    if any(rest.get(k) for k in UNSUPPORTED):
        questions.append("存在当前组合引擎无法自动核验的锁定设备或成像限制，请人工核验。")
    if rest.get("raw_question"):
        notes.append("原始描述仅作记录，请逐项核对技术条件。")
    if rest.get("dimensions_mm"):
        notes.append("已记录外形尺寸，需单独确认视野。")
    if rest.get("price_tier"):
        notes.append("价格档位仅记录偏好，未按档位过滤或折算限额。")
    if rest.get("color") or rest.get("extra_notes") or rest.get("use_subpixel"):
        notes.append("工件颜色、备注或亚像素要求仅记录，需另行核验。")
    return questions, notes


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    path: str
    quote: str = Field(min_length=1, max_length=300)
    value: str | None  # null 只能表示显式取消


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["consult", "update", "restart", "clarify"]
    facts: list[Fact] = Field(max_length=120)


def prompt(draft: Draft) -> str:
    schema = {k: list(t.model_fields) for k, t in (("顶层（直接填字段名）", Plan), ("views.0", View),
                                                  ("views.0.tasks.0", Job), ("budget", Budget))}
    return ("仅提取本轮原话明确的工业视觉条件，不执行工具。只输出 JSON "
            '{"intent":"consult|update|restart|clarify","facts":[{"path":"views.0.wd_mm",'
            '"quote":"工作距离300毫米","value":"300"}]}。咨询无事实，选型或补充用update，'
            "仅明确换工件或重开用restart，补齐缺失工件名仍为update，歧义用clarify。路径用零起始视角和任务索引。quote原文含字段含义、单位和数值，"
            "value为原文子串，数值只取数字不换算，±保留在quote中，枚举取中文原词，取消填null。"
            "采样系数统一要求用顶层k，任务专属用对应任务.k，视角没有k。工件名称用workpiece，注意独立提取任务部位region。"
            "工位和拍摄方向分别用station、direction。判据、码制、字符集用criterion，码元用module_mm，字符高度用character_mm。"
            "节拍引用完整速率或每件耗时，不推断拍数；静止速度value填静止。光照取实际光路词。每项quote只引用对应事实，视野两轴均引用完整尺寸和单位。新任务同时提取name及kind，依赖uses逗号分隔。禁止猜测，外形不是视野，上限不是工作距离。"
            f"路径表{schema}，枚举{TERMS}。已存在的字段路径{list(draft.fields)}。"
            f"任务及视角索引{[(k,v) for k,v in draft.fields.items() if k.endswith(('.station','.direction','.name'))]}")


def numeric(key: str, raw: str, quote: str) -> Any:
    if key == "takt_s":
        return seconds(quote, raw)
    if key == "shots":
        return shots(raw, quote)
    if not re.search(CUES[key], quote, re.I):
        raise ValueError
    if key == "speed_mm_s" and raw in ("静止", "不动", "静态"):
        return 0
    if key in ("fov_x_mm", "fov_y_mm"):
        pair = re.search(rf"({NUMBER})\s*[xX×*]\s*({NUMBER})", quote)
        if pair and raw != pair[1 if key == "fov_x_mm" else 2]:
            raise ValueError
        axis = "宽|横|水平|[xX]" if key == "fov_x_mm" else "高|纵|垂直|[yY]"
        if not pair and not re.search(rf"(?:{axis})(?:方向)?[为是:： ]*{re.escape(raw)}(?![.\d])", quote):
            raise ValueError
    if not key.startswith("fov_") and len(re.findall(NUMBER, quote)) != 1:
        raise ValueError
    if not re.fullmatch(NUMBER, raw) or raw not in re.findall(NUMBER, quote) or re.search(r"[-−]\s*\d", quote):
        raise ValueError
    n = Decimal(raw)
    if key == "limit" and not re.search(rf"{re.escape(raw)}\s*万?元", quote):
        raise ValueError
    if key == "speed_mm_s":
        unit = re.search(rf"{re.escape(raw)}\s*(mm/s|m/s|毫米/秒|米/秒)", quote, re.I)
        if not unit:
            raise ValueError
        return float(n * (1000 if unit[1].lower() in ("m/s", "米/秒") else 1))
    if key.endswith("_mm"):
        if not re.search(r"(?:\d\s*)(?:毫米|mm(?![a-z/]))", quote, re.I):
            raise ValueError
        if key == "wd_mm" and re.search("上限|最大|最多|不超过|至少|下限|最小", quote):
            raise ValueError
        if key == "tolerance_mm":
            if "±" in quote:
                return float(n*2)
            if not re.search("全宽|全公差|公差带宽", quote):
                raise ValueError
        return float(n)
    units = {"limit": "元", "exposure_us": "μs|us|微秒", "angle_deg": "度|°", "rpm": "rpm|转/分"}
    if key in units and not re.search(units[key], quote, re.I):
        raise ValueError
    return raw if key == "limit" else float(n) if key in units else int(raw)

def decode(fact: Fact, message: str) -> Any:
    path, raw, quote = fact.path, fact.value, fact.quote
    owner, _, key = path.rpartition(".")
    model = {"": Plan, "budget": Budget, "views.#": View, "views.#.tasks.#": Job}.get(
        re.sub(r"(?<=\.)(?:0|[1-9]\d?)(?=\.|$)", "#", owner))
    if not model or key not in model.model_fields or key in ("views", "tasks", "budget") or quote not in message:
        raise ValueError
    if raw is None:
        cue = "品牌|接口|卡口" if key in ("brand", "interface", "mount") else CUES.get(key)
        if cue and not re.search(cue, quote, re.I):
            raise ValueError
        if not re.search("取消|不再|清除|不限|不要|去掉|不使用|不是", quote):
            raise ValueError
        return None
    if re.search(r"(?:不要|不是|不再|取消|去掉|不使用)\s*(?:用|为)?\s*" + re.escape(quote), message):
        raise ValueError
    if not raw or re.search("取消|不要|不再|并非|不是|不能共|不共|待定|尚未确定", quote):
        raise ValueError
    check_context(key, quote, message)
    if key == "kind":
        return category(raw, quote, TERMS[key])
    if key == "lighting":
        return illumination(raw, quote)
    if raw not in quote and key not in ("shots", "takt_s"):
        raise ValueError
    if key in CUES:
        value = numeric(key, raw, quote)
    elif key in ("single_camera_only", "full_circle"):
        if raw not in (("全周", "整周") if key == "full_circle" else ("单相机", "单台相机")):
            raise ValueError
        value = True
    elif key == "uses":
        value = re.split("[,，、]", raw)
    else:
        value = TERMS.get(key, {}).get(raw, raw)
    return TypeAdapter(model.model_fields[key].rebuild_annotation(), config=ConfigDict(allow_inf_nan=False)).validate_python(value)


def collected(draft: Draft, result: Extraction, text: str) -> tuple[dict[str, Any], list[str]]:
    # 首次补录工件名称不等于换工件，仍需走正常任务归属和修改校验。
    if result.intent == "restart" and draft.fields and not draft.fields.get("workpiece"):
        if not EDIT.search(text) and not re.search("换|重来|新需求|新工件|清空|从头", text):
            result.intent = "update"
    # 只允许首次单视角采集独立事实，涉及变更、预算或跨任务时整轮原子校验。
    simple = not draft.fields and result.intent == "update" and not EDIT.search(text)
    if re.search("预算|上限|性价比|性能优先", text) or any(re.search(r"^budget\.|\.[1-9]", f.path) for f in result.facts):
        simple = False
    # 仅单视角单任务时可将误挂在视角的采样系数归回当前任务。
    paths = [*draft.fields, *(f.path for f in result.facts)]
    if not any(re.search(r"\.[1-9]", p) for p in paths) and not any(p in ("k", TASK+"k") for p in paths):
        facts = [f.model_copy(update={"path": TASK+"k"}) if f.path == ROOT+"k" and f.value else f
                 for f in result.facts]
        result = result.model_copy(update={"facts": facts})
    missing: list[str] = []
    return changes(result, text, missing if simple else None), missing


def changes(result: Extraction, message: str, missing: list[str] | None = None) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for fact in result.facts:
        try:
            value = decode(fact, message)
        except ValueError:
            if missing is None or not re.fullmatch(r"takt_s|k|views\.0\.(?:lighting|shots|wd_mm|speed_mm_s)", fact.path):
                raise
            missing.append(fact.path)
            continue
        combine(patch, {fact.path: value})
    if missing and patch.keys() & set(missing):
        raise ValueError
    if re.search(r"预算|上限|性价比|性能优先", message) and not any(k.startswith("budget.") for k in patch):
        raise ValueError
    if "budget.unit" in patch and not patch.get("budget.limit"):
        raise ValueError
    if patch.get("budget.limit"):
        unit = next(x.quote for x in result.facts if x.path == "budget.limit")
        combine(patch, {"budget.unit": "万元" if "万元" in unit else "元"})
    return patch


EDIT = re.compile(r"改[为成到用名一至]|换为|调至|修改|变为|变成|更换|换[成用]|替换|调[整到为]|取消|不再|重新开始|不用了|变更|设为|更新|待确认|作废")
RENAME = re.compile(r"仅改名|只改名|改名为|重命名|更名为|只改名称|仅修改名称")
INHERIT = {"region": "部位|区域", "output": "输出", "criterion": "判据|判定规则",
           "datum": "基准", "k": "采样系数", "defect_mm": "最小缺陷", "accuracy_mm": "定位精度",
           "tolerance_mm": "公差全宽", "character_mm": "字符尺寸", "module_mm": "码元尺寸"}


def edit_path(key: str) -> str:
    if key in ("*", "k", "takt_s"):
        return key
    if key in ("view", "limit"):
        return "budget."+key
    if key in INHERIT or key in ("angle_deg", "feature_mm"):
        return TASK+key
    return ROOT+key


def form_delta(previous: Draft, incoming: Draft, form: dict[str, Any]) -> None:
    """表单类别只提供初始名称。精度来源改变时，不能再用旧的任务尺度解释新输入。"""
    fields = incoming.fields
    for key in list(fields):
        if key.endswith(".name") and key in previous.fields:
            kind = key.removesuffix("name")+"kind"
            if fields.get(kind) == previous.fields.get(kind):
                fields.pop(key)
    if "accuracy_mm" not in form:
        return
    raw = form["accuracy_mm"].strip()
    incoming.constraints["accuracy_mm"] = raw
    old = previous.constraints.get("accuracy_mm", "")
    if raw == old:
        if tolerance(raw):
            fields.pop(TASK+"tolerance_mm", None)
        return
    if previous.fields.get(TASK+"kind") == "measurement" and "categories" not in form:
        if not any(k.endswith(".kind") and k != TASK+"kind" for k in previous.fields):
            combine(fields, tolerance(raw))
    for key, kind in previous.fields.items():
        if not key.endswith(".kind"):
            continue
        scale = key.removesuffix("kind")+SCALE.get(kind, "feature_mm")
        fields.setdefault(scale, None)


def inherits(label: str, text: str, *, default: bool = False) -> bool:
    """按分句核对同一字段。否定、疑问或未定的表述优先于肯定。"""
    field = rf"(?:{label})"
    keep = rf"(?:沿用(?:原来|原)?的?{field}|{field}(?:保持不变|不变|沿用))"
    confirmed = default
    text = re.sub(r"但是?|并且|同时", "，", text)
    for part in re.findall(r"[^，,。；;！？!?\n]+[？?]?", re.sub(r"[ \t]+", "", text)):
        if not re.search(field, part):
            continue
        remainder = re.sub(field + r"(?:保持)?不变", "", part)
        if re.search(r"不|未|没|别|勿|取消|待|稍后|可能|是否|能否|吗|[？?]", remainder):
            return False
        confirmed |= bool(re.search(keep, part))
    return confirmed


def task_changes(target: dict[str, Any], fields: dict[str, Any], text: str,
                 categories: list[str]) -> None:
    """只有明确的改名才迁移原有任务关系，换目标保留视角采集条件。"""
    prefixes = {k.rpartition(".")[0]+"." for k in fields if k.endswith((".kind", ".name"))}
    for prefix in prefixes:
        kind, name = prefix+"kind", prefix+"name"
        old = target.get(name)
        changed = kind in fields and kind in target and target[kind] != fields[kind]
        if not changed and (not old or name not in fields or fields[name] == old):
            continue
        # 首次给表单默认任务命名时，仍是同一测量或检测要求。
        if not changed and old in categories and KINDS.get(old) == target.get(kind) and fields.get(name):
            for field, label in INHERIT.items():
                cue = label + "|" + CUES[field] if field.endswith("_mm") else label
                if prefix+field in target and not inherits(cue, text, default=True):
                    target.pop(prefix+field)
            continue
        if not changed and fields[name] and RENAME.search(text) and not re.search("待确认|换目标|换成检测", text):
            for key in target:
                if key.endswith(".uses"):
                    target[key] = [fields[name] if item == old else item for item in target[key]]
            continue
        # 类别仍适用时仅保留类别，专属信息须重新提供或明确逐项沿用。
        inherit = {} if changed else INHERIT
        for key in list(target):
            if not key.startswith(prefix) or key == kind:
                continue
            field = key[len(prefix):]
            label = inherit.get(field)
            if label and inherits(label, text):
                continue
            del target[key]
