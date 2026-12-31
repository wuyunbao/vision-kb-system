"""只拆分有独立目标的子句。完整的手册操作与案例任务仍由单路入口核验。"""
import re
from dataclasses import dataclass

from pydantic import Field

from .brands import BrandIndex
from .text_matching import subject
from .contracts import Contract, Intent, RetrievalRequest
from .dispatcher import _public
from .retrieval_intent import PARAMETER, UNSUPPORTED, _DRAWING, _TECHNICAL, _models, decide

LIMIT = 4
_UNSUPPORTED = re.compile(r"选型|预算|(?:生成|制定|设计|制作|输出|编写|做一份)[^，,；;]{0,24}方案"
                          r"|(?:根据|依据|基于)(?:上述|前者|结果|该|此|它|上面|查询|第一个|前一)|然后|之后再|再根据|先.+再"
                          r"|(?:根据|基于).{0,32}(?:结果|尺寸图)|用它|同上|上一项|上一步")
_PARAM = re.compile(r"功率|工作电压|价格|库存|报价|技术参数|规格参数|单价")
_CONCEPT = re.compile(r"含义|概念|定义|原理|什么意思|什么是|如何理解|怎么理解|指什么|有何区别|如何计算|怎么算")
_DELIM = re.compile(r"\s*(?:[，,；;]\s*(?:并且|并|另外|同时)?|并且|同时|另外|以及|并|和|及|与|、)\s*")
_ASK = re.compile(r"解释|为什么|如何|怎么|什么|原理|排查|故障|掉线|丢帧|失真|怎么办")
_PAIR = re.compile(r"^(?:请)?(?:分别)?(?:给我|提供|查询)?(?:分别)?(.+)尺寸图[。？?！!]?$")


class CompositeRequest(Contract):
    queries: list[RetrievalRequest] = Field(min_length=1, max_length=LIMIT)


@dataclass(frozen=True)
class Step:
    request: RetrievalRequest
    intent: Intent


class Clarify(Exception):
    def __init__(self, field: str = "intent", prompt: str = "请分别说明每项独立检索需求及适用条件。") -> None:
        self.field = field
        self.prompt = prompt


def _parts(req: RetrievalRequest, brands: BrandIndex) -> list[str]:
    text = req.question.strip()
    if match := _PAIR.fullmatch(text):
        body = match[1].strip().removesuffix("的").strip()
        names = [s.strip() for s in re.split(r"和|及|与|、|以及", body)]
        if len(names) > 1 and all(not _DRAWING.search(n) and _models(n) for n in names):
            if any("品牌" in n for n in names):
                raise Clarify("brand_filter", "请分别指定各型号的品牌。")
            return [n + "的尺寸图" for n in names]
    if "分别" in text and len(models := _models(text)) == 1:
        rest = text.replace(next(iter(models.values())), "", 1)
        rest = UNSUPPORTED.sub("", PARAMETER.sub("", rest))
        if re.fullmatch(r"(?:最大值?|最小值?|范围|上下限|上限|下限|方向|轴|[两二三23]个|请问|的|\s|[XYZxyz]|向|数据|镜头|电源|触发|螺纹|水平|垂直|"
                        r"和|及|以及|与|[、，,])+分别(?:是|为)?(?:多少|什么|哪些)[?？。]?", rest):
            return [text]
    pieces = _DELIM.split(text)
    if len(pieces) == 1:
        return [text]
    routes = [decide(RetrievalRequest(question=p), brands) if p else None for p in pieces]
    distinct = {r.intent for r in routes if r and not r.field}
    if distinct in ({"manual"}, {"case"}) and all(r and not r.field for r in routes):
        # 只有各子句都独立指明手册或案例主题时才分路，图号与接口并列留给 B1。
        if (distinct == {"case"} or all(re.search(r"手册|说明书", p) for p in pieces)
                or len(re.split("[；;]", text)) == len(pieces)):
            return pieces
    if distinct in ({"manual"}, {"case"}) or (
        len(distinct) == 1 and decide(req, brands).intent in {"manual", "case"}
        and not any(_TECHNICAL.search(p) for p in pieces)
    ):
        return [text]
    independent = [bool(r and not r.field and (r.intent != "knowledge" or _ASK.search(p)))
                   for p, r in zip(pieces, routes)]
    if all(independent):
        return pieces
    if len(_DRAWING.findall(text)) > 1 or sum(independent) >= 2 or re.search(
        r"其他|再查|另一|分别|别的|再给|顺便|还有|以及它|也要", text
    ):
        raise Clarify()
    if _DRAWING.search(text) and any(
        not _DRAWING.search(p) and not re.match(r"^(品牌|型号|只要|仅限|版本|规格|接口|颜色|波长|.*版$)", p)
        for p in pieces
    ):
        raise Clarify()
    return [text]


def _split(req: RetrievalRequest, brands: BrandIndex) -> list[RetrievalRequest]:
    if req.attachment_id or not req.question.strip():
        return [req]
    body = subject(req.question)
    if not body:
        raise Clarify("question", "请补充要查阅的具体问题或资料。")
    parts = _parts(req.model_copy(update={"question": body}), brands)
    if len(parts) == 1:
        return [req]
    if req.intent != "auto":
        raise Clarify()
    if (req.model or req.variant_id) and sum(bool(_DRAWING.search(p)) for p in parts) != 1:
        raise Clarify("model", "请分别指明型号及规格所属的子查询。")
    return [req.model_copy(update={"question": p, "model": req.model if _DRAWING.search(p) else None,
                                   "variant_id": req.variant_id if _DRAWING.search(p) else None}, deep=True)
            for p in parts]


def _validate(req: RetrievalRequest) -> None:
    if req.attachment_id and req.intent not in ("auto", "upload"):
        raise ValueError
    if req.model and not _public(req.model, None):
        raise ValueError
    if any(not _public(value, None) for value in req.brand_filter):
        raise ValueError
    if req.question.strip() and not req.attachment_id and not _public(req.question, None):
        raise ValueError


def _step(req: RetrievalRequest, brands: BrandIndex) -> Step:
    q = req.question
    if req.attachment_id and q.strip():
        target = decide(RetrievalRequest(question=q), brands)
        if (target.intent in {"case", "manual", "drawing"} or _DELIM.search(q)
                or _TECHNICAL.search(q) or re.search("再查|解释|顺便|后查看|后提供", q)):
            raise Clarify("intent", "请将附件反查与其他查询分开提交。")
    if req.intent == "drawing" and (_TECHNICAL.search(q) or _CONCEPT.search(q)
                                    or (_ASK.search(q) and not _DRAWING.search(q))):
        raise Clarify("intent", "请确认需要产品尺寸图还是技术解答。")
    route = decide(req, brands)
    if route.field:
        raise Clarify(route.field, route.prompt)
    if req.intent not in {"auto", "upload"}:
        inferred = decide(req.model_copy(update={"intent": "auto"}), brands)
        if inferred.intent in {"drawing", "case", "manual"} and inferred.intent != req.intent:
            raise Clarify()
    if route.intent not in {"drawing", "upload"} and (req.model or req.variant_id) and not route.model:
        raise Clarify("model", "请确认型号与子查询的对应关系。")
    if any(not brands.resolve(b).brand_id for b in req.brand_filter):
        raise Clarify("brand_filter", "请确认品牌限定。")
    return Step(req, route.intent)


def plan(request: RetrievalRequest | CompositeRequest, brands: BrandIndex) -> list[Step]:
    if type(request) is CompositeRequest:
        if set(vars(request)) != {"queries"}:
            raise ValueError
        queries = request.queries
        if type(queries) is not list or not 1 <= len(queries) <= LIMIT:
            raise ValueError
    elif type(request) is RetrievalRequest:
        queries = [request]
    else:
        raise ValueError
    if any(type(q) is not RetrievalRequest for q in queries):
        raise ValueError
    checked = [RetrievalRequest.model_validate(vars(q)) for q in queries]
    for q in checked:
        _validate(q)
    for q in checked:
        if "光路图" in q.question and (decide(q, brands).intent != "manual" or _DRAWING.search(q.question)
                                  or re.search(r"生成|绘制|画|设计|制作|输出|规划", q.question)):
            raise Clarify("intent", "仅能查阅手册已有光路图，请明确资料范围。")
        if _UNSUPPORTED.search(q.question) or any(
            _PARAM.search(p) and (not _CONCEPT.search(p) or re.search(r"多少钱|具体功率|价格是多少|报价多少", p))
            for p in _DELIM.split(q.question)
        ):
            raise Clarify("intent", "请分开提交独立检索，当前不能代办参数查询、生成或依赖任务。")
    if len(checked) > 1 and any(q.attachment_id for q in checked):
        raise Clarify("intent", "附件反查需单独提交。")
    if isinstance(request, CompositeRequest):
        if any(len(_split(q, brands)) != 1 for q in checked):
            raise Clarify()
        steps = checked
    else:
        steps = _split(checked[0], brands)
    if len(steps) > LIMIT:
        raise Clarify("intent", f"请每次最多提交 {LIMIT} 项独立查询。")
    return [_step(q, brands) for q in steps]
