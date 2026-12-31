"""把用户的具体任务和配图限定绑定到案例内原文，不从可用图片反推需求。"""

import re
import unicodedata
from dataclasses import dataclass

from .case_catalog import Case
from .knowledge_catalog import Entry

_PART = re.compile("电芯|极片|极耳|顶盖|座椅|滑轨|手机|模组|托盘|轮胎|电机|壳体|连接器")
_ACTION = re.compile("检测|识别|定位|点检|测量|ocr|缺陷")
_SPLIT = re.compile(r"如何|怎么|请问|给出|中的|是否|有没有|有哪些|哪些|相关|需要|[的。?!；;并给请\s]")
_JOIN = re.compile(r"以及|[和与及、,]")
_IMAGE = re.compile(r"(?:示意图|图片|配图|图)$")
_MODAL = re.compile(r"^(?:可以|能够|能否|能不能|可否|可不可以|能|可|支持)(?=检测|识别|定位|测量|点检)")
_IGNORE = {"视觉", "侧面", "上方", "进行", "外观", "行业", "方案", "相机", "技术", "自动", "在线"}


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _alias(text: str) -> str:
    return norm(text).replace("划伤", "划痕").replace("ocr", "识别")


def parts_supported(question: str, corpus: set[str]) -> bool:
    return set(_PART.findall(question)) <= corpus


@dataclass(frozen=True, slots=True)
class Target:
    obj: str
    action: str

    @property
    def label(self) -> str:
        return self.obj + ("OCR" if self.action == "ocr" else self.action)

    def matches(self, text: str) -> bool:
        action = _alias(self.action)
        if action == "缺陷":
            action = "检测"
        for clause in re.split("[。；;\\n]", _alias(text)):
            if _alias(self.obj) not in clause:
                continue
            if re.search(r"(?:不支持|无法|不能|不具备|不含|未提供).{0,8}" + re.escape(_alias(self.obj)), clause):
                continue
            if action in clause or (action == "检测" and re.search("检查|点检|缺陷", clause)):
                return True
        return False


def _object(prefix: str, title: str) -> str:
    # 短标题查询可能省略完整案例名，只剥离明确重复的工件前缀。
    for size in range(min(len(prefix) - 2, len(title)), 1, -1):
        if title.startswith(prefix[:size]):
            prefix = prefix[size:]
            break
    return prefix if len(prefix) >= 2 and prefix not in _IGNORE else ""


def _group(parts: list[str], title: str, pictures: bool) -> list[Target]:
    """只有明确并列且动作唯一时共享动作，独立的短图名不继承相邻动作。"""
    result = []
    actions = [a for part in parts for a in _ACTION.findall(part)]
    shared = actions[0] if len(actions) == 1 else ""
    for part in parts:
        image = _IMAGE.search(part)
        stem = _IMAGE.sub("", part)
        match = _ACTION.search(stem)
        if match:
            prefix = stem[:match.start()]
            if not prefix and match[0] in ("检测", "识别", "定位"):
                suffix = stem[match.end():]
                if not _ACTION.search(suffix) and suffix not in {"案例", "相机", "内容", "任务", "方法", "功能"}:
                    prefix = suffix
            obj = _object(prefix, title)
            if obj and not obj.endswith(("上料", "下料", "焊接", "分切")):
                result.append(Target(obj, match[0]))
        elif image:
            if pictures and (obj := _object(stem, title)) and obj not in {"案例", "整案", "全部"}:
                result.append(Target(obj, ""))
        elif shared and 2 <= len(stem) <= 4 and stem not in _IGNORE:
            result.append(Target(stem, shared))
    return result


def _parse(question: str, case: Case, pictures: bool) -> tuple[Target, ...]:
    title = norm(case.title).removesuffix("视觉解决方案").removesuffix("解决方案")
    text = norm(question).replace(title, " ", 1)
    if case.industry:
        text = text.replace(norm(case.industry), " ")
    text = re.sub("检测示意图|检测需求|架设示意图|架设图|方案描述|方案架构|方案优势", " ", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"\s*([、,和与及])\s*", r"\1", text)
    result = []
    for clause in filter(None, _SPLIT.split(text)):
        parts = [_MODAL.sub("", part.rstrip("吗呢吧呀啊")) for part in _JOIN.split(clause.strip())]
        result.extend(_group(parts, title, pictures))
    return tuple(dict.fromkeys(result))


def targets(question: str, case: Case) -> tuple[Target, ...]:
    return _parse(question, case, False)


def picture_targets(question: str, case: Case, chapters: tuple[str, ...]) -> tuple[Target, ...]:
    if chapters:
        return tuple(Target(s, "") for s in chapters)
    if "图" not in question or re.search("图中|图里", question):
        return ()
    return _parse(question, case, True)


def supports_picture(target: Target, section: str) -> bool:
    if not target.action:
        return _alias(target.obj) in _alias(section)
    return target.matches(section)


def evidence(wanted: tuple[Target, ...], bodies: tuple[Entry, ...]) -> dict[Target, Entry]:
    result = {}
    for target in wanted:
        for e in bodies:
            if target.matches(e.fragment.text):
                result[target] = e
                break
    return result
