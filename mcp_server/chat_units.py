"""统一会话中可由原话确定性换算的量和任务枚举。"""
from decimal import Decimal
import re

NUMBER = r"\d+(?:\.\d+)?"
_DIGITS = {c: str(i) for i, c in enumerate("零一二三四五六七八九")}
_DIGITS["两"] = "2"
_COUNT = rf"(?:{NUMBER}|[零一二两三四五六七八九十百]+)"
_PART = r"(?:每|单|一)(?:个工件|工件|件|个)"
_RATE = rf"每分钟(?:生产|检测|处理|加工)?({_COUNT})(?:件|个)(?:工件)?|({_COUNT})(?:pcs/min|件/分(?:钟)?)"
_DURATION = rf"(?:{_PART}(?:需要?|要|耗时|用时|为)?)?({_COUNT})(?:s(?:/pc)?|秒钟?)(?:/件|一[件个])?"
_SHOT = rf"({_COUNT})\s*(?:张|拍|次|帧)"
_ACTION = r"拍摄?|采集|(?:内|外|软件|硬件)?触发|曝光"
_UNCERTAIN = re.compile(
    rf"最多|至少|至多|不超过|不低于|上限|下限|可能|暂定|考虑|备选|二选|或|待定|未定|尚未|待确认|不确定|是否|"
    rf"不用|不采用|不需要|取消|不要|不使用|不合适|不选|不拍|不再|不要用|未决定|也许|大约|约为|左右|[?？]|"
    rf"{_COUNT}(?:次|帧|张|秒)?(?:到|至|[-~～—]){_COUNT}"
)


def _decimal(token: str) -> Decimal:
    if not re.fullmatch(NUMBER, token):
        match = re.fullmatch(r"([一二两三四五六七八九]?)百", token)
        if match:
            return Decimal(_DIGITS.get(match[1], "1")) * 100
        if not re.fullmatch(r"[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九]", token):
            raise ValueError
        if "十" in token:
            a, b = token.split("十")
            return Decimal(_DIGITS.get(a, "1") + _DIGITS.get(b, "0"))
    return Decimal(_DIGITS.get(token, token))


_LIGHT = r"暗场|明场|背光|同轴|环形|线光|照明|光照|光源|光路"
_REVOKE = r"不(?:允许|适合|适用|采用|再|用|要|能|行|可|需要|使用)|禁止|禁用|取消|撤回|废弃|放弃|作废|不合适"
_FAILURE = r"(?:看|拍|辨|识别|检测|分辨)不(?:清|到|见|出)|不可见|不清晰|不达标|未达标|未通过|不满足|未满足|无法|失败|模糊|漏检|不合格"
_CHANGE = r"改|(?<!不)变|更换|换用|调高|调低|缩短|延长|加快|降低|重新|待定|待确认|未确定|不确定"
_CYCLE = rf"{_PART}|单件|节拍|生产周期|产能|生产效率"
_PIECES = rf"{_COUNT}(?:件|个(?:工件)?|pcs)"
_LIMIT = r"以内|以外|以上|以下|之内|起步|不多于|不少于|超过|预计|预估|范围|候选|任选|约需|未确认|[<>≤≥]"
_BREAK = r"[，,。；;\n]|但是?|改用|改为|换成|转用"


_ACQUIRE = rf"(?:{_ACTION})"
_MULTIPLE = r"(?:[二两三四五六七八九十百多]|[2-9]|[1-9]\d+)"
# 按任务分配的次数不是整件总次数，独立时序也不能借用同帧试拍依据。
SEPARATE_CAPTURE = (r"分开|分时(?:曝光|采集)?|分次|分帧|先后|错时|异步|补拍|换光源?|切换光源|光源切换|"
          rf"(?:再|另|额外|分别|单独|独立|重新|各自?|逐一|逐项)(?:任务|次|行|外|多|需|要|进行|一次){{0,4}}"
          rf"(?:{_ACQUIRE}|[一1](?:张|帧))|第{_MULTIPLE}次{_ACQUIRE}|"
          rf"{_ACQUIRE}次数(?:为|是|[:：])?{_MULTIPLE}(?:次|(?=$|[，,。；;]))|"
          rf"{_ACQUIRE}[，,；;]?{_PART}(?:需|需要)?{_MULTIPLE}次|"
          rf"(?:各自?|分别)(?:用|占用)[一1]次{_ACQUIRE}|"
          rf"(?:分|拍摄?|采集)?{_MULTIPLE}(?:帧|张)|{_ACQUIRE}{_MULTIPLE}次|{_MULTIPLE}次{_ACQUIRE}")
_FAULT = r"(?:运动)?模糊|漏检|误检|(?:定位|检测|识别|读码|测量|成像|试拍)?失败|超标|超差|超限"


def active_conditions(text: str) -> str:
    # 否定只消解直接支配的冲突，保留后续任务与转折。
    negated = r"(?<!不是)(?<!并非)(?<!不)(?:无需|不用|不必|不需要|禁止|没有|无|不进行|不采用|已取消|已明确取消)"
    absent = r"(?<!不是)(?<!并非)(?<!不)(?:没有|无|不存在|并无|未|不再|不)"
    text = re.sub(rf"{absent}(?:发生|产生|出现|任何|触发|时序|光照)?(?:冲突|互斥|问题|{_FAULT})", "", text)
    text = re.sub(rf"(?:{_FAULT})(?:问题)?已(?:经)?(?:消除|解决)", "", text)
    text = re.sub(rf"(?:{SEPARATE_CAPTURE})(?:要求)?已(?:明确)?取消", "", text)
    return re.sub(rf"{negated}(?:再|额外|单独)?(?:{SEPARATE_CAPTURE})(?:(?:或|和|及|、)(?:{SEPARATE_CAPTURE}))*", "", text)


def imaging_failed(text: str) -> bool:
    return bool(re.search(_FAILURE, text))


def restate(paths: list[str]) -> str:
    labels = {"share_basis": "当前照明下同视野、同步采集且光照兼容的多任务共用试拍依据",
              "lighting": "照明和试拍效果", "mode": "成像方式", "shots": "单件拍数",
              "speed_mm_s": "运动速度", "trigger": "触发方式", "wd_mm": "工作距离",
              "takt_s": "生产节拍", "defect_mm": "最小缺陷", "accuracy_mm": "定位精度",
              "tolerance_mm": "尺寸公差", "fov_x_mm": "水平视野", "fov_y_mm": "垂直视野"}
    if "*" in paths:
        return "修改无法明确归属，请重新开始或提交完整方案。"
    names = dict.fromkeys(labels.get(p.split(".")[-1], "其他变更条件") for p in paths)
    return "上次修改未落实，请单独重述" + "、".join(names) + "及所属任务。"


def _lighting_conflict(text: str, previous: object) -> bool:
    # 询价对象不等于工位采用的光路，明确陈述才与当前值比对。
    if not previous or re.search(r"是否|能否|可否|还是|或|备选|考虑|比较|对比|如果|假如|吗|怎么样|如何|适合|适用", text):
        return False
    if not re.search(r"用(?=.{0,8}(?:" + _LIGHT + r"))|(?:光路|光照|照明|光源)(?:方式)?(?:为|是|[:：])", text):
        return False
    try:
        return illumination(text, text) != previous
    except ValueError:
        return False


def capture_fields(text: str, current: dict[str, object] | None = None) -> set[str]:
    """拒答只识别失效风险，不要求能解析为确定值，也不采纳新条件。"""
    text = re.sub(r"\s+", "", text)
    text = active_conditions(text)
    fields: set[str] = set()
    risk = imaging_failed(text) or re.search(rf"{_REVOKE}|{_CHANGE}|{_LIMIT}|欠佳|太差|无法|无效", text)
    if current and _lighting_conflict(text, current.get("views.0.lighting")):
        fields.add("lighting")
    if risk:
        for field, terms in (("lighting", _LIGHT), ("mode", "|".join(TERMS["mode"]) + "|相机|成像"),
                             ("speed_mm_s", "速度|线速"), ("trigger", "触发"),
                             ("wd_mm", "工作距离|WD"), ("shots", "拍数|拍摄次数")):
            if re.search(terms, text, re.I):
                fields.add(field)
    if re.search(SEPARATE_CAPTURE, text) and re.search(_ACTION + "|张|补拍|帧", text):
        fields.add("shots")
    if risk and not (fields and imaging_failed(text)):
        fields.update(k for k, cue in CUES.items() if k.endswith("_mm") and re.search(cue, text, re.I))
    if imaging_failed(text) and not fields:
        fields.add("*")
    duration = re.search(_DURATION, text, re.I)
    throughput = re.search(r"分(?:钟)?|小时|/min", text, re.I) and re.search(_PIECES, text, re.I)
    if throughput or "节拍" in text or (duration or risk) and re.search(_CYCLE, text):
        fields.add("takt_s")
    elif duration and re.search(r"/件|/pc|秒一[件个]", text, re.I):
        fields.add("takt_s")
    counted = re.findall(_SHOT, text)
    if (counted and re.search(_PART + "|" + _ACTION, text)) or re.search("拍数|拍摄次数|补拍|再拍", text):
        fields.add("shots")
    # 仅当明确回指旧方案且数量确实相等，才视为无修改询价。
    if current and not risk and re.search("原来|原先|之前|原方案|不变|仍然|保持", text):
        try:
            if len(counted) == 1 and _decimal(counted[0]) == current.get("views.0.shots"):
                fields.discard("shots")
            if "takt_s" in fields and (match := re.search(_RATE + "|" + _DURATION, text, re.I)):
                if seconds(match[0]) == current.get("takt_s"):
                    fields.discard("takt_s")
        except ValueError:
            pass
    return fields


def _context(key: str, quote: str, message: str) -> str:
    # 有歧义的重复摘录不能选择对候选最有利的一处。
    if not quote or quote not in message or message.find(quote) != message.rfind(quote):
        raise ValueError
    left, right = message.split(quote, 1)
    clause = re.split(_BREAK, left)[-1] + quote + re.split(_BREAK, right)[0]
    clause = re.sub(r"\s+", "", clause)
    following = right.lstrip(" ，,、；;")
    if re.search(r"(?:或(?:者)?|还是|也可)[，,、\s]*$", left) or re.match("或者?|还是|也可|备选", following):
        raise ValueError
    if _UNCERTAIN.search(clause) or re.search(rf"{_LIMIT}|{_REVOKE}|中选择|选一种|尚不", clause):
        raise ValueError
    if imaging_failed(active_conditions(clause)) or re.match(rf"(?:但|实际|试拍|效果)*(?:{_FAILURE}|{_REVOKE})", following):
        raise ValueError
    if key in ("lighting", "mode", "shots") and re.match(r"(?:现在|现已|目前|但)?(?:改用|换成|改为|转用)", following):
        raise ValueError
    return clause


def check_context(key: str, quote: str, message: str) -> None:
    if key not in {"shots", "takt_s", "lighting", "mode"} and not (key in CUES and key != "limit"):
        return
    clause = _context(key, quote, message)
    if key == "takt_s" and re.search("曝光|延时|快门|响应时间|触发间隔", clause):
        raise ValueError
    if key == "shots":
        if re.search(SEPARATE_CAPTURE, active_conditions(re.sub(_SHOT, "一次", clause))):
            raise ValueError
        capture = re.sub(_RATE + "|" + _DURATION + r"(?=每|单)", "", clause, flags=re.I)
        if re.search(r"每秒|每分|每小时|分钟|秒钟?|帧率|行频|fps|Hz|/s|/min|补拍|分时|再拍|另拍", capture, re.I):
            raise ValueError
        if re.search(r"补拍|(?:再|另|额外|随后|各自?)(?:次|多)?(?:拍|触发|曝光|采集)|[、,，]\s*" + _SHOT,
                     active_conditions(message)):
            raise ValueError
        if len(re.findall(_SHOT, capture)) != 1 or not re.search(_PART + "|" + _ACTION + "|确定|拍数", capture):
            raise ValueError
    if key == "lighting" and illumination(quote, clause) != illumination(quote, quote):
        raise ValueError
    if key == "mode" and len(set(re.findall("面阵|线扫|线阵|3D|读码器", clause))) > 1:
        raise ValueError


_KIND = {
    "surface": "划痕|毛刺|缺陷|划伤|裂纹|凹坑|外观检测",
    "measurement": "测量|测尺寸|测孔径",
    "positioning": "定位",
    "presence": "有无|缺料|漏装",
    "code": "读码|条码|二维码|一维码",
    "ocr": "OCR|字符识别",
    "category": "分类",
    "polarity": "极性",
}


KINDS = {"表面缺陷检测": "surface", "尺寸测量": "measurement", "定位引导": "positioning",
         "有无判断": "presence", "读码识别": "code", "字符识别": "ocr", "分类": "category", "极性": "polarity"}
TERMS = {
    "kind": {**KINDS, "检测": "surface", "定位": "positioning", "测量": "measurement",
             "读码": "code", "OCR": "ocr", "有无": "presence"},
    "mode": {"面阵": "area", "线扫": "line", "线阵": "line", "旋转线扫": "rotary", "3D": "3d", "读码器": "reader"},
    "metric": {"帧率": "fps", "行频": "line_rate_hz", "水平像素": "width_px"},
    "preference": {"性能优先": "performance", "性价比": "value", "成本优先": "cost", "预算上限": "limit"},
    "shape": {"板": "flat_plate", "盘": "disc_ring", "轴": "cylinder_shaft", "箱": "box_pallet",
              "散料": "bin_parts", "薄膜": "film_web"},
    "sharing": {"共用": "confirmed", "共享": "confirmed", "独立": "separate", "分开": "separate"},
}
CUES = {"accuracy_mm": "定位|位置", "tolerance_mm": "公差", "defect_mm": "缺陷|划痕|毛刺|划伤|裂纹|凹坑",
        "module_mm": "码元|模块", "character_mm": "字符|字高", "feature_mm": "特征",
        "fov_x_mm": "视野|视场|FOV|水平方向", "fov_y_mm": "视野|视场|FOV|垂直方向", "wd_mm": "工作距离|WD",
        "diameter_mm": "直径", "limit": "预算|限额|上限", "k": "采样|系数|k",
        "shots": "拍|张|次", "angle_deg": "角度|角精度", "view": "视角", "rpm": "转速|rpm",
        "exposure_us": "曝光", "speed_mm_s": "静止|速度|静态|不动", "takt_s": "节拍|pcs/min|件/分"}


def seconds(raw: str, value: str | None = None) -> float:
    text = re.sub(r"\s+", "", raw)
    text = re.sub(r"^(?:生产)?节拍(?:为|是|[:：])?", "", text)
    rate = re.fullmatch(_RATE, text, re.I)
    duration = re.fullmatch(_DURATION, text, re.I)
    match = rate or duration
    if not match:
        raise ValueError("请明确节拍单位")
    token = next(v for v in match.groups() if v)
    n = _decimal(token)
    if n <= 0 or value not in (None, token, str(n)):
        raise ValueError("节拍与原话不符")
    return float(60 / n if rate else n)


def shots(raw: str, quote: str) -> int:
    found = re.findall(_SHOT, quote)
    if len(found) != 1 or re.search("补拍|分时|另拍|[-−]", quote):
        raise ValueError
    n = str(_decimal(found[0]))
    if raw not in (n, found[0]) or not n.isdigit():
        raise ValueError
    return int(n)


def category(raw: str, quote: str, terms: dict[str, str]) -> str:
    kinds = {k for k, v in _KIND.items() if re.search(v, quote, re.I)}
    if len(kinds) > 1:
        raise ValueError("请分项说明任务")
    if kinds:
        kind = kinds.pop()
        if terms.get(raw, raw) == kind or raw in quote and re.search(_KIND[kind], raw, re.I):
            return kind
        raise ValueError
    if raw not in quote or raw not in terms:
        raise ValueError
    return terms[raw]


def light_paths(quote: str) -> set[str]:
    # 先提取光路。环形仅是形状，不能覆盖明确的暗场或明场光路。
    paths = set(re.findall(r"同轴|暗场|背光|线光", quote))
    if not paths and "环形" in quote:
        paths.add("环形")
    return paths


def illumination(raw: str, quote: str) -> str:
    paths = light_paths(quote)
    if len(paths) != 1 or not paths.intersection(re.findall("同轴|暗场|背光|线光|环形", raw)):
        raise ValueError
    return paths.pop()
