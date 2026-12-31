"""单路意图判断。不访问目录，型号候选仍由产品目录精确核验。"""

import re
import unicodedata
from dataclasses import dataclass

from .brands import BrandIndex
from .case_catalog import public
from .contracts import Intent, RetrievalRequest
from .manual_targets import numbers
from .retrieval import _model_key
from .text_matching import _TECH

UNSUPPORTED = re.compile(r"重量|防护等级|信噪比|快门|景深|畸变|带宽|电流|波长|温度|功耗|视野|视场范围")
PARAMETER = re.compile(r"接口|分辨率|行频|帧率|焦距|光圈|工作距离|放大倍率|靶面|像元尺寸|像元大小")
_AXIS = r"[XYZ]\s*(?:方向|向|轴)?"
AXES = re.compile(rf"{_AXIS}(?:\s*(?:以及|[、,，和及与])\s*{_AXIS})*"
                  r"\s*(?:[两二三23]个方向)?\s*的?\s*分辨率", re.I)
_DRAWING = re.compile(r"尺寸\s*(?:图|示意图|图纸)|外形图|尺寸图纸|机械图纸")
_MANUAL = re.compile(r"手册|说明书|操作步骤|安装步骤|使用步骤|操作指南|操作流程|部件图|结构图|安装图|光路图|电路图|接线(?:示意)?图|如何操作|怎么操作")
_CASE = re.compile(r"案例|架设(?:示意)?图|行业应用|应用实例|解决方案")
_PROCESS = re.compile(r"上料|下料|分切|焊接|装配|分拣|码垛|灌装|贴标|搬运|产线|工位|流水线")
_TASK = re.compile(r"抓取|检测|定位|识别|测量|点检|读码")
_PICTURE = re.compile(r"配图|插图|附图|图片|图示|示意图|截图|电路图|接线(?:示意)?图|架设图|图解|图文|流程图|原图|看图|图例|图号|图纸|架构图|部件图|安装图|结构图|光路图")
_TECHNICAL = re.compile(r"排查|工作原理|故障|掉线|丢帧|如何计算|怎么算|为什么|怎么解决")
_VAGUE = re.compile(r"(?:请|帮我|给我|我想|看看|找|查|询|一下|搜索|看|要|这|那|个|张|的|图|片|资料|信息|配图|相关|[?!。，,\s])+")
_TOKEN = re.compile(r"\*?[a-zA-Z0-9](?:[a-zA-Z0-9_./*×° -]|\([^()\n]*\))*")
_REQUEST = re.compile(r"^(?:请|帮我|给我|提供|查询|查找|查|看|找|一下|一张|发我|我要|想要|显示|下载|型号|产品|品牌|为|是|[:，,\s])+")
_JOIN = re.compile(r"[,;、]|同时|另外|以及|还要|并|再帮|再查|及|和|与")
_EXTRA = re.compile(r"光路图|工作电压|技术参数|规格参数|价格|库存|功率|选型|预算|"
                    rf"(?:{_JOIN.pattern}|再)\s*(?:请)?(?:解释|说明|分析|介绍|计算)")
_BRAND_LABEL = re.compile(r"(?:^|[,;(\s])\s*(?:品牌\s*(?:限定|为|是|[:=])?|只要|仅限)\s*([^,;()。?!]+)\)?")
_QUALIFIER = re.compile(r"(?:版本|规格|后缀|变体|接口|颜色|波长)\s*[:=]?|[^,;]+版(?:本)?(?:$|[,;。?!])")


@dataclass(frozen=True, slots=True)
class Route:
    intent: Intent
    model: str | None = None
    pictures: bool = False
    field: str = ""
    prompt: str = ""
    brand: str | None = None


CASE_NUMBER = re.compile(r"案例\s*(\d+?)(?=[23][Dd](?![a-zA-Z0-9])|\D|$)")


def _models(text: str) -> dict[str, str]:
    candidates = {}
    text = CASE_NUMBER.sub(" ", text)
    # 单独空格后缀也可能属于型号，保留完整候选交给授权目录优先核对。
    text = re.sub(r"(?<=\s)(?![XYZ]\s+分辨率)" + AXES.pattern, "分辨率", text, flags=re.I)
    for match in _TOKEN.finditer(text):
        token = match[0].strip()
        key = _model_key(token)
        if not re.search("[a-z]", key) or len(key) < 4:
            continue
        compact = key.replace(" ", "")
        if _TECH.fullmatch(compact) or re.fullmatch(r"(?:v|ver|fig|rev)\d+(?:[.-]\d+)*", compact):
            continue
        if re.fullmatch(r"rs-?\d+|ttl|gpio\d*|ip\d+|f\d{1,2}|usb|gige|lvds|hdmi|ethernet|"
                        r"\d+(?:[.×x*]\d+)*(?:mm|cm|px|fps|vdc|vac|hz|khz|mhz|mp)", compact):
            continue
        if not re.search("[0-9]", key) and not (token.isupper() or "-" in key):
            continue
        if token.endswith(("_", "/", "*")) or text[match.end():match.end()+1] in {"(", ")", "+", "#"}:
            continue
        candidates[key] = token
    return candidates


def _brand(text: str, brands: BrandIndex | None) -> tuple[str, str | None]:
    """只在请求前缀中识别独立品牌，不拆开 OPT-… 等完整型号。"""
    text = _REQUEST.sub("", text)
    if not brands:
        return text, None
    terms = {name for b in brands.config.brands
             for name in (b.canonical, *b.canonical.split("/"), *b.approved_aliases)}
    for term in sorted(terms, key=len, reverse=True):
        if not text.casefold().startswith(term.casefold()):
            continue
        tail = text[len(term):]
        if not tail or (term[-1].isascii() and re.match(r"[\w./-]", tail, re.ASCII)):
            continue
        return _REQUEST.sub("", tail.lstrip(" 的:")), term
    return text, None


def _drawing(req: RetrievalRequest, text: str, brands: BrandIndex | None) -> Route:
    labels = [m[1].strip().removesuffix("的").strip() for m in _BRAND_LABEL.finditer(text)]
    text, brand = _brand(_BRAND_LABEL.sub(" ", text).strip(), brands)
    for label in labels:
        declared = brands.resolve(label) if brands else None
        if not declared or not declared.brand_id or (brand and brands and brands.resolve(brand).brand_id != declared.brand_id):
            return Route("drawing", field="brand_filter", prompt="请确认尺寸图对应的产品品牌。")
        brand = declared.canonical
    if brand and brands and req.brand_filter:
        supplied = {brands.resolve(b).brand_id for b in req.brand_filter}
        if supplied != {brands.resolve(brand).brand_id}:
            return Route("drawing", field="brand_filter", prompt="问题与筛选条件的品牌不一致，请确认品牌。")
    # 尺寸图之后独立出现的限定词不能据此推造厂商型号的括号、空格或后缀。
    suffix = _DRAWING.split(text, maxsplit=1)[-1].strip() if _DRAWING.search(text) else ""
    if suffix.startswith("(") or _QUALIFIER.search(suffix) or re.search(r"[,;]\s*\(", suffix):
        return Route("drawing", field="model", prompt="请提供包含版本或规格限定的完整产品型号。")
    candidates = _models(text)
    if len(candidates) > 1 or (req.model and candidates and _model_key(req.model) not in candidates):
        return Route("drawing", field="model", prompt="型号不一致或包含多个型号，请确认本次要查的完整型号。")
    model = req.model or next(iter(candidates.values()), None)
    if not model:
        return Route("drawing", field="model", prompt="请提供要查尺寸图的完整产品型号。")
    if candidates:
        prefix, _, tail = text.partition(next(iter(candidates.values())))
        if prefix.strip(" 的:") and not _DRAWING.search(prefix):
            return Route("drawing", field="brand_filter", prompt="请确认产品品牌和完整型号。")
        if _DRAWING.search(tail) and not re.match(r"^\s*(?:的)?(?:安装|外形|机械|产品)?(?:尺寸|外形图|机械图纸)", tail):
            return Route("drawing", field="model", prompt="请确认包含版本及限定词的完整型号。")
    elif req.model and re.search(r"[()#*+]", text):
        return Route("drawing", field="model", prompt="请确认完整型号及版本。")
    elif req.model and _DRAWING.search(text):
        prefix = _DRAWING.split(text, maxsplit=1)[0].strip(" 的:")
        if prefix not in {"", "安装", "外形", "机械"}:
            return Route("drawing", field="brand_filter", prompt="请确认品牌及型号限定。")
    return Route("drawing", model=model, brand=brand)


def _case_query(text: str, pictures: bool, manual: bool) -> bool:
    if _CASE.search(text):
        return True
    if manual:
        return False
    if _PROCESS.search(text) and (_TASK.search(text) or pictures):
        return True
    # 工件与任务组成的主题后接能力追问或求图，交给案例入口逐项核验证据。
    topic = re.match(r"^(?:请问|给我|请给我)?([^,;?]{2,32}?)(检测|测量|定位|识别|点检|读码)", text)
    if not topic or re.search(r"原理|算法|技术|方法|图像|区别|精度|噪点", topic[1]):
        return False
    tail = text[topic.end():].strip()
    return bool(re.match(r"^(?:中|时|的)?(?:如何|怎么|是否|能否|能不能|可以|能|支持|可否)", tail)
                or (pictures and re.match(r"^(?:的|对应的|相关的|[,;、])?\s*(?:图片|配图|示意图|图示|检测图)", tail)))


def decide(request: RetrievalRequest, brands: BrandIndex | None = None) -> Route:
    """附件只交给反查入口。明确的多路需求在读取任何目录前澄清。"""
    intent = request.intent
    text = unicodedata.normalize("NFKC", request.question).strip()
    if intent == "upload" or (intent == "auto" and request.attachment_id):
        if request.model and public(text) and (models := _models(text)) and set(models) != {_model_key(request.model)}:
            return Route("upload", field="model", prompt="附件筛选型号与问题中的型号不一致，请确认型号。")
        return Route("upload", model=request.model)
    drawing = bool(_DRAWING.search(text))
    figure = bool(numbers(text))
    pictures = figure or bool(_PICTURE.search(text) or re.search(r"附上图|带图|位置图|的图(?:$|[?。，!])", text))
    if re.search(r"(?:不(?:要|需要|用)|无需)(?:配图|图片|附图|图)|只(?:需要|要)文字|纯文字", text):
        pictures = False
    manual = figure or bool(_MANUAL.search(text) or re.search(r"操作配图|软件(?:安装|配置|设置)", text))
    case = _case_query(text, pictures, manual)
    if intent in {"auto", "drawing"} and not (manual or case) and _models(text):
        if re.search("产品图|实物图|外观图", text):
            return Route("drawing", field="intent", prompt="请确认需要尺寸图还是产品实拍图？当前产品目录仅支持核验尺寸图。")
    tech = bool(_TECHNICAL.search(text))
    if drawing and (extra := _EXTRA.search(text)):
        topic = extra[0] if extra[0] in {"光路图", "工作电压", "价格", "库存", "功率", "选型", "预算"} else "技术说明"
        return Route(intent, field="intent", prompt=f"请确认先查询尺寸图，还是先了解{topic}？")
    if case and tech and _JOIN.search(text):
        return Route(intent, field="intent", prompt="请确认先查案例资料，还是先解答技术问题？")
    if ((drawing and (manual or case or tech)) or (manual and case)
            or (manual and tech and _JOIN.search(text))):
        return Route(intent, field="intent", prompt="涉及多类资料，请先选择尺寸图、手册、案例或技术问答中的一项。")
    if (intent in {"auto", "knowledge"} and request.variant_id and not (manual or case or drawing or tech)
            and PARAMETER.search(text)):
        models = _models(text)
        if len(models) != 1 or (request.model and _model_key(request.model) not in models):
            return Route(intent, field="model", prompt="请在参数问题中明确唯一且一致的完整型号。")
        return Route("knowledge", model=next(iter(models.values())))
    if intent == "auto":
        if not drawing and request.model and (models := _models(text)) and (set(models) != {_model_key(request.model)}):
            return Route(intent, field="model", prompt="问题和筛选条件中的型号不一致，请确认型号。")
        if drawing or ((not text or _VAGUE.fullmatch(text)) and (request.model or request.variant_id)):
            intent = "drawing"
        elif manual:
            intent = "manual"
        elif case:
            intent = "case"
        elif _VAGUE.fullmatch(text) or (_TOKEN.fullmatch(text) and _models(text)):
            return Route(intent, field="intent", prompt="您想查产品尺寸图、手册、行业案例，还是咨询技术问题？")
        elif request.model or request.variant_id:
            if request.variant_id and not request.model and not tech:
                return Route("drawing", field="model", prompt="请补充该规格对应的完整型号。")
            return Route(intent, field="intent", prompt="是否按指定型号查尺寸图？技术问答不能直接使用型号或规格筛选。")
        else:
            intent = "knowledge"
    if intent == "drawing":
        return _drawing(request, text, brands)
    if not text:
        return Route(intent, field="question", prompt="请补充要查询的具体问题。")
    return Route(intent, pictures=intent == "manual" and pictures)
