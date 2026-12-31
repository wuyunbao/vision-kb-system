"""策略 E 的计算目标和属性值核验。输入限于已回查的原文。"""

import re
import unicodedata

from .knowledge_catalog import Entry
from .text_matching import _EXPRESSION, _FORMULA_REF, _has_calculation


def _plain(value: str) -> str:
    return re.sub(r"[\s*`]", "", unicodedata.normalize("NFKC", value).casefold())


# 标签来自规范标题。只匹配输出量，避免把右端变量视作公式目标。
_OUTPUTS = (
    "所需像素|像素数|像素需求", "帧率|帧频|每秒帧数|fps", "带宽|数据传输率",
    "焦距|焦长", "像素当量|每像素实际长度", "拖影|运动模糊", "景深|dof",
    "视野余量|视场余量", "能力比", "重复精度", "等效曝光", "峰值功率",
    "z精度|深度精度", "位置度|位置公差", "拼接误差", "算力", "节拍|处理时间",
)
_ALIASES = tuple(re.compile(p) for p in _OUTPUTS)
_METHOD = re.compile(
    r"(?:的|对应的?|这个|具体|该|要|是|应该|到底|一般|可以|如何|怎么|怎样|咋|用)*"
    r"(?:(?:计算)?(?:公式|表达式|算式|方法|步骤|过程)|计算式?|算法|推算|求解|用法|含义|原理|"
    r"算|求|写|是什么|什么|表示什么)"
    r"(?:内容|具体|的|是|写法|怎么|如何|怎样|咋|什么|样|写|计算|算|用|表示|推导|一下|给我|看看|"
    r"能|给出|讲讲|解释|列出|吗|呢|吧|啊|呀|可以|谢谢|[?!。,])*$"
)
_OTHER_FIELD = re.compile(
    r"安装|接口类型|型号|参数表|价格|编号是多少|故障|报警|报错|库存|质保|保修|证书|"
    r"电压|电流|序列号|版本号|代码|错误码|尺寸图|路径|厂家|品牌"
)
_VERB = re.compile(r"计算|求解|推算|反算|估算|换算|怎么算|如何算|怎样算|咋算|求(?!量)")
_OUTPUT_NAMES = {
    "n": "所需像素", "fps_req": "帧率", "b": "带宽", "f": "焦距", "d": "拖影",
    "dof": "普通镜头景深", "dof_tele": "远心镜头景深", "位置度": "位置度",
    "e": "像素当量", "e_cal": "标定法像素当量", "p_peak": "峰值功率",
    "fov_need": "视野余量", "σ_total": "拼接误差",
}


def _targets(text: str) -> set[str]:
    return {p.pattern for p in _ALIASES if p.search(text)}


def _method_request(question: str, code: str) -> bool:
    # 编号后的询问应直接指向公式本身。前置礼貌语不参与计算目标识别。
    before, _, after = question.partition(code)
    if after.strip("?。!"):
        return bool(_METHOD.match(after.lstrip(",，:")))
    return not before or bool(_METHOD.search(before) or re.search(r"给我|列出|给出|讲讲|解释|说明", before))


def _expression_names(body: str) -> set[str]:
    local = re.split(r"\n\s*\n", body, maxsplit=1)[0]
    names = set()
    for expr in _EXPRESSION.finditer("。".join(local.split("。", 2)[:2])):
        lhs = re.split("[=≈]", expr[0], maxsplit=1)[0].strip()
        if lhs in _OUTPUT_NAMES and _has_calculation(expr[0]):
            names.add(_OUTPUT_NAMES[lhs])
    return names


def formula_terms(query: set[str], entry: Entry) -> set[str]:
    """正式标题与算式同时证明峰值功率时，接受正文中的符号写法。"""
    required = query | {"计算"}
    f = entry.fragment
    if "峰值" in query and "功率" in query and "峰值功率" in f.section:
        body = unicodedata.normalize("NFKC", f.text).casefold()
        if "峰值功率" in _expression_names(_FORMULA_REF.split(body, 1)[0]):
            required.discard("功率")
    return required


def _local_outputs(text: str, code: str) -> str:
    # 保留空格、反引号与段落边界，避免相邻示例赋值借用另一条算式的运算符。
    normalized = unicodedata.normalize("NFKC", text).casefold()
    parts = re.split(f"({_FORMULA_REF.pattern})", normalized)
    outputs = set()
    for owner, body in zip(parts[1::2], parts[2::2]):
        if owner != code:
            continue
        outputs.update(_expression_names(body))
    return " ".join(sorted(outputs))


def formula_match(question: str, code: str, entry: Entry) -> bool | None:
    """True 为支持，False 为明确冲突，None 为依据不足。"""
    f = entry.fragment
    request = _plain(question).replace(code, "")
    if _OTHER_FIELD.search(request):
        return None
    # 已知输入可以包含其他公式的输出量，例如按帧率计算接口带宽。
    verb = _VERB.search(request)
    if verb and _targets(request[verb.end():]):
        request = request[verb.end():]
    asked = _targets(request)
    if not asked:
        if _method_request(_plain(question), code):
            return True
        return None
    title = _plain(f.section)
    if code not in title:
        title = _local_outputs(f.text, code)
    owned = _targets(title)
    if not owned:
        return None
    if not asked <= owned:
        return False
    if "景深" in request or "dof" in request:
        if ("远心" in request and "远心" not in title) or ("普通" in request and "远心" in title):
            return False
    if "标定" in request and "标定" not in title:
        return False
    return True


_INTEGER = r"(?:\d+|[零一二两三四五六七八九十百]+)"
_NUMBER = r"\d+(?:\.\d+)?"
_VALUE = r"(?:的)?(?:默认|最多|连续|共|具体|为|是|设为|:|=)*"
_EVENT = re.compile(r"闪烁?|重试|重连|尝试|复位|鸣叫|响铃|蜂鸣|报警|触发")
_OBJECT = re.compile(r"网口|电源|状态|运行|故障|信号|红灯|绿灯|相机|客户端|服务器")
_FIELDS = {
    "报警代码|报警码|错误码|故障码|错误代码|故障代码|告警码|告警代码": r"[a-z_-]*\d+[a-z0-9_-]*",
    "库存|队列长度|晶体管数量|端口号|通道数量|针脚数量|引脚数量": _NUMBER,
    "质保期?|保修期?": _NUMBER + r"(?:年|个月|月|天)",
    "序列号|工单号|证书编号|规程编号": r"[a-z_-]*\d+[a-z0-9_-]*",
    "重试间隔|超时时间|闪烁周期|响应时间": _NUMBER + r"(?:ms|s|秒|毫秒)",
    "闪烁频率": _NUMBER + r"(?:hz|赫兹)",
    "指示灯颜色|灯色": r"[红绿黄橙蓝白紫]",
}


def _count_supported(clause: str, text: str) -> bool:
    events = list(_EVENT.finditer(clause))
    if not events:
        return False
    event = events[-1]
    context = re.split("掉线后?|断连后?|故障后|之后", clause[:event.start()])[-1]
    objects = _OBJECT.findall(context)
    subject = re.escape(objects[-1]) if objects else ""
    if "指示灯" in clause and not subject:
        subject = "指示灯"
    action = "闪烁?" if event[0].startswith("闪") else event[0]
    prefix = subject + r"(?:的|指示灯|灯|led|自动|默认|连续|最多)*"
    count = rf"(?:次数{_VALUE}{_INTEGER}(?![\d.年月])|{_VALUE}{_INTEGER}(?:次|下|回))"
    return bool(re.search(prefix + action + count, text))


def sufficient(question: str, entry: Entry) -> bool:
    text = _plain(entry.fragment.text)
    for clause in re.split(r"[,;。?!]", _plain(question)):
        for field, value in _FIELDS.items():
            attr = re.search(field, clause)
            if attr and not re.search(attr[0] + _VALUE + value, text):
                return False
        if re.search(r"次数|(?:几|多少)(?:次|下|回)", clause) and not _count_supported(clause, text):
            return False
    return True
