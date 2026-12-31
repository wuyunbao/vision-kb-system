"""仅生成候选和内部词项次序，不产生向量分或事实引用。"""

import re
import unicodedata
from typing import Protocol

from .knowledge_catalog import Entry

# 只消解完整的表达要求，保留型号、指定页章、图号及配图意图。
_CITE = r"(?:手册(?:中的位置|原文)|原文(?:出处)?|出处|(?:数据|资料|文档)?来源|依据|证明|参考资料|引用|页码|章节号?)"
_REQUEST = r"(?:给出|附上?|提供|说明|标明|标注|注明|列出|给我|告诉我|有|显示|引用)"
_STYLE = re.compile(
    rf"(?:请|麻烦|能否|帮我|再|并|同时|另外|也|还|顺便|且|希望|你)*"
    rf"(?:{_REQUEST}?(?:相关|具体|所在)?{_CITE}"
    rf"(?:(?:以及|和|与|及|、|或|并){_REQUEST}?(?:所在)?{_CITE})*(?:吗|是怎么说的)?"
    r"|(?:使用|用|以|按)?(?:中文|表格|分点|简短|简洁|简要|步骤|形式)+(?:回答|列出|说明|回复|给出)(?:并注明文档来源)?"
    r"|只引用该页内容|不要遗漏参数|给我中文说明)"
)


def subject(question: str) -> str:
    """独立分句或紧随主题的请求。没有识别到修饰语时原样保留。"""
    parts = re.split(r"([，,。；;?？!！\n]+)", question)
    kept: list[str] = []
    changed = manual = False
    for part in parts:
        compact = re.sub(r"\s+", "", part)
        prefix = re.match(r"(?:请|麻烦)(?:使用|用|以|按)?(?:中文|表格|分点|简短|简洁|简要|形式)+(?:回答|说明)[：: ]*", part)
        if prefix and part[prefix.end():]:
            changed = True
            part = part[prefix.end():]
        if _STYLE.fullmatch(compact):
            changed = True
            manual |= "手册" in compact
            continue
        suffix = re.search(r"(?:并|请|麻烦|同时|另外|顺便|且|还)(?:请)?(?:附|提供|标|给|列|注明|告诉|简|使用|用|按|分点).*", part)
        if suffix and _STYLE.fullmatch(re.sub(r"\s+", "", suffix[0])):
            changed = True
            manual |= "手册" in suffix[0]
            part = part[:suffix.start()]
        kept.append(part)
    if not changed:
        return question
    body = "".join(kept).strip(" ，,。；;?？!！\n")
    if manual and body and not re.search("手册|说明书", body):
        return "手册中" + body
    return body


_TOKEN = re.compile(r"[a-z0-9μ]+(?:[._/-][a-z0-9μ]+)*|[\u3400-\u9fff]+")
_FILLER = re.compile(r"怎么解决|怎么办|怎么|如何|为什么|什么|请问|应该|原因|区别|排查|解决|参数|调整|"
                     r"图像|相机|工件|一直|总是|问题|是否|支持|[的了吗呢有与和是]")
_COMMON = frozenset({"采集", "连接", "运动", "整体", "先调", "拍出", "出来", "可以", "调整", "使用"})
_LIGHT = r"(?:光源亮度|照明亮度|亮度|照明|光照|曝光(?:时间)?)"
_EXPOSURE = re.compile(
    rf"(?P<low>欠曝光?|(?:[偏过太较很]|画面|图像|图片|整体)暗(?!场)|不够亮|{_LIGHT}(?:不足|不够|[太偏过很]?低))"
    rf"|(?<!通)过曝|(?:[偏过太较很]|画面|图像|图片|整体)亮(?!度)|一片白|{_LIGHT}(?:过度|[太偏过很]?高)"
)
_OUTPUT = r"(?:光源亮度|照明亮度|亮度|照明强度|光照强度)"
_ACTION = re.compile(
    rf"(?P<low>(?:提高|增加|增强|提升|调高|增大|加大){_OUTPUT}|{_OUTPUT}(?:调高|提高|增加)|加光|补光|调亮)"
    rf"|(?:降低?|减少|减小|调低|调小){_OUTPUT}|{_OUTPUT}(?:调低|降低|减小)|减光|调暗"
)
_NEGATION = re.compile(r"(?:并非|没有|没|不是|排除|并不|不|非|不要|无需)(?:图像|画面|整体|曝光|亮度)*$")
_FAULTS = {"掉线", "丢帧", "失真", "拖影"}
# 人工核定的章节标签，只用于语义候选复核，不给词项通道扩词或评分。
_FAULT_LABELS = {"掉线": "断连", "拖影": "运动模糊"}
_FORMULAS = {f"f{i:02}" for i in range(1, 17)}
_FORMULA_REF = re.compile(r"(?<![a-z0-9_])f(?:0[1-9]|1[0-6])(?![a-z0-9_])")
_EXPRESSION = re.compile(r"[a-zα-ω\u3400-\u9fff_][\w]*(?:\(\w+\))?\s*[=≈]\s*([^`，,。；;：:\n=≈]+)")
_VARIABLE = r"[a-zα-ω\u3400-\u9fff_]"
_OPERATOR = r"[×÷*+]"
_DETAILS = {"电压", "电流", "功率", "日志", "目录", "路径", "文件", "价格", "尺寸图"}
_MODEL = re.compile(r"[a-z0-9μ]+(?:[._/-][a-z0-9μ]+)*")
_UNIT = r"(?:[μunmk]?m|[μunm]?s|px|fps|hz|khz|mhz|v|w|ma|a|bit|[kmg]?b|[kmg]?bit|mp)"
_TECH = re.compile(
    rf"f(?:0[1-9]|1[0-6])|[23]d|(?:2\.5|5|10|25|40|100)?gige|usb[23](?:\.\d+)?|cxp-?(?:3|6|12)"
    rf"|\d+(?:\.\d+)?{_UNIT}(?:/{_UNIT})?"
)


def _direction(text: str, pattern: re.Pattern[str]) -> set[str]:
    result = set()
    for match in pattern.finditer(text):
        if not _NEGATION.search(text[:match.start()].rstrip()):
            result.add("偏暗" if match.lastgroup == "low" else "过曝")
    return result


def permitted_terms(question: str) -> set[str] | None:
    """None 表示业务边界拒绝，空集仅表示没有可用词项。"""
    normalized = unicodedata.normalize("NFKC", question).casefold()
    for token in _MODEL.findall(normalized):
        if re.search("[a-zμ]", token) and re.search("[0-9]", token) and not _TECH.fullmatch(token):
            return None
    directions = _direction(normalized, _EXPOSURE) | _direction(normalized, _ACTION)
    if (_EXPOSURE.search(normalized) or _ACTION.search(normalized)) and len(directions) != 1:
        return None
    # 双字切分会跨越“通过/曝光”的词界，方向只能由上面的语义检查产生。
    features = terms(_ACTION.sub(" ", _EXPOSURE.sub(" ", normalized))) - {"偏暗", "过曝"}
    if features & _FORMULAS and re.search(r"怎么算|如何算|表达式|算式", normalized):
        features.add("计算")
    return features | directions | {item for item in _DETAILS if item in normalized}


def query_terms(question: str) -> set[str]:
    return permitted_terms(question) or set()


def terms(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    result = set()
    for token in _TOKEN.findall(_FILLER.sub(" ", normalized)):
        if token.isascii() or "μ" in token:
            result.add(token)
        else:
            result.update(token[i:i+2] for i in range(len(token) - 1))
    return result - _COMMON


def _has_calculation(context: str) -> bool:
    # 规范中的右端包含参与运算的变量。数值、范围、带单位的结果不能单独证明算法。
    # 支持说明句之后的公式，不延伸到后续段落或远处的无关算式。
    local = re.split(r"\n\s*\n", context, maxsplit=1)[0]
    for match in _EXPRESSION.finditer("。".join(local.split("。", 2)[:2])):
        rhs = match[1].strip()
        if not re.search(_OPERATOR, rhs) and not re.match(rf"{_VARIABLE}\w*\s*/", rhs):
            continue
        if re.search(rf"(?:^|{_OPERATOR})\s*[√(⌈|]*{_VARIABLE}", rhs):
            return True
    return False


def _formula_supported(query: set[str], section: str, text: str) -> bool:
    targets = query & _FORMULAS
    if not targets:
        return True
    headings = terms(section) & _FORMULAS
    if headings and headings != targets:
        return False
    if not query & {"计算", "公式"}:
        return (headings or (terms(text) & _FORMULAS)) == targets
    # FAQ 的计算式可以紧随说明句，遇到下一编号则终止上一编号的归属。
    normalized = unicodedata.normalize("NFKC", text).casefold()
    owner = next(iter(headings), None)
    start = 0
    supported: set[str] = set()
    for ref in _FORMULA_REF.finditer(normalized):
        if owner in targets and _has_calculation(normalized[start:ref.start()]):
            supported.add(owner)
        owner, start = ref[0], ref.end()
    if owner in targets and _has_calculation(normalized[start:]):
        supported.add(owner)
    return targets <= supported


def supports(query: set[str], entry: Entry, *, semantic: bool = False) -> bool:
    f = entry.fragment
    # 问答标题前半句通常描述现象，后半句可能包含多种相反的调节建议。
    subject = re.split(r"[，,？?]", f.section, maxsplit=1)[0]
    heading_direction = _direction(subject, _EXPOSURE) | _direction(subject, _ACTION)
    recommendation = _direction(f.text, _ACTION)
    direction = query & {"偏暗", "过曝"}
    details = query & _DETAILS
    faults = query & _FAULTS
    # 症状优先于设备背景；具体字段必须在原文中有依据。
    if direction != (heading_direction | recommendation):
        return False
    if "计算" in query and not re.search(r"计算|公式|[=＝≈]", f.text):
        return False
    if not _formula_supported(query, f.section, f.text) or not all(word in f.text for word in details):
        return False
    missing = faults - (terms(f.section) | terms(f.text))
    return not missing or (semantic and all(
        fault in _FAULT_LABELS and _FAULT_LABELS[fault] in subject for fault in missing
    ))


def relevance(query: set[str], entry: Entry) -> tuple[int, int, int, int]:
    if not supports(query, entry):
        return (0, 0, 0, 0)
    f = entry.fragment
    subject = re.split(r"[，,？?]", f.section, maxsplit=1)[0]
    heading_direction = _direction(subject, _EXPOSURE) | _direction(subject, _ACTION)
    topic = query & (terms(subject) | heading_direction)
    focus = query & (terms(f.section) | heading_direction)
    overlap = query & (terms(f.text) | _direction(f.text, _ACTION))
    direction = query & {"偏暗", "过曝"}
    faults = query & _FAULTS
    matched = focus | overlap
    exact = query & _FORMULAS
    if not (direction or faults or exact) and (not matched or len(matched) * 3 < len(query)):
        return (0, 0, 0, 0)
    # 单个短词只在它本身就是查询目标时成立，不能用“全局”解释任意全局设置。
    if not (direction or faults or exact) and len(matched) == 1 and (len(query) > 1 or matched == {"全局"}):
        return (0, 0, 0, 0)
    extra = terms(" ".join((entry.document.title, *f.keywords)))
    return len(focus | overlap), len(topic), len(overlap), len(extra & query)


class Recall(Protocol):
    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]: ...


class LocalTerms:
    def candidates(self, question: str, allowed: tuple[Entry, ...]) -> tuple[Entry, ...]:
        query = query_terms(question)
        return tuple(e for e in allowed if any(relevance(query, e)))
