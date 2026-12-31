"""手册检索的显式限定。图号、版本与技术对象分别识别。"""

import re
import unicodedata
from collections import defaultdict

from .candidates import SourceKey
from .catalog import QueryContext, safe_label
from .knowledge_catalog import Entry
from .manual_catalog import FigureProof
from .text_matching import _TECH

_PREFIX = r"(?:图|(?<![a-z])fig(?:ure)?\.?)(?!号)\s*"
_NUMBER = r"\d+(?:[.-]\d+)*"
_FIGURE = re.compile(_PREFIX + f"({_NUMBER})")
_NEXT = re.compile(r"\s*(?:、|,|和|及|与|或|以及|&|and)\s*(" + _PREFIX + r")?(" + _NUMBER + ")")
_VERSION = re.compile(r"(?<![a-z0-9_./-])v(\d+(?:\.\d+)+)(?![a-z0-9_./-])")
_STORED_VERSION = re.compile(r"v?(\d+(?:\.\d+)+)")
_SERIES = re.compile(r"(?<![a-z0-9])([a-z][a-z0-9]*(?:[-_.][a-z0-9]+)*)(?![a-z0-9])")
_PURPOSE = re.compile(r"(接线|光路|结构|部件|安装|流程)(?:示意|标识)?图")
_INTERFACE = re.compile(r"(?<![a-z0-9_])(?:gpio|ttl|lvds|rs485|rs232|usb|gige)(?![a-z0-9_])|光耦")
_DIRECTION = re.compile("输入|输出")
_VIEW = re.compile("全屏窗口|预览窗口|双画面|四画面|示范图|矫正角度|视图")
_DOMAIN = re.compile("倾斜矫正|电路图")
_TECH_VALUE = re.compile(r"\s*(?:(?:mm|cm|m|mv|v|ma|a|hz|fps|ms|s|px|w)(?![a-z])|[%°℃]|章|节|版|年|月|日|至|~|范围)")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().translate(str.maketrans("–—‑‐−", "-----"))
    return re.sub(r"(?<=\d)\s*([.-])\s*(?=\d)", r"\1", text)


def numbers(text: str) -> set[str]:
    text = normalize(text)
    found = set()
    for start in _FIGURE.finditer(text):
        first = start[1]
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", first):
            continue
        found.add(first)
        pos = start.end()
        while follow := _NEXT.match(text, pos):
            number = follow[2]
            if not follow[1]:
                # 省略“图”时仅延续同层同前缀，避免吸收后随数值和章节引用。
                if first.isdigit() and not follow[0].lstrip().startswith("、"):
                    break
                if re.split("[.-]", number)[:-1] != re.split("[.-]", first)[:-1]:
                    break
                if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", number):
                    break
                if _TECH_VALUE.match(text[follow.end():]):
                    break
            found.add(number)
            pos = follow.end()
    return found


_NUM = r"(?:\d+|[〇零一二两三四五六七八九十百千]+)"
_JOIN = r"(?:、|,|和|及|或|与)"
_PAGE_FIELD = r"页码\s*(?:限定|指定|限制)?\s*(?:为|是|[:=])?\s*"
_PAGE_VALUES = rf"{_NUM}(?:\s*(?:{_JOIN}|至|到|[-~])\s*第?\s*{_NUM})*"
_PAGE_LABEL = re.compile(rf"{_PAGE_FIELD}第?\s*({_PAGE_VALUES})\s*页?(?![\d.年月版章节a-z至到~\-]|、\s*\d)")
_PAGE_CONTEXT = r"只查|仅查|只看|仅看|仅限|只参考|仅参考|手册|说明书"
_BARE_PAGE = re.compile(rf"({_PAGE_CONTEXT})\s*({_PAGE_VALUES})\s*页")
_UNPARSED = re.compile(
    rf"页码\s*(?:限定|指定|限制|为|是(?!多少|几)|[:=]|第|{_NUM})|第[\da-z〇零一二两三四五六七八九十百千\s.至到、?~-]+页"
    rf"|(?:{_PAGE_CONTEXT})\s*第?[\da-z.〇零一二两三四五六七八九十百千至到、~?-]+\s*页"
)
_PAGE = re.compile(rf"第\s*({_NUM}(?:\s*{_JOIN}\s*{_NUM})*)\s*(?:页?\s*(?:至|到|[-~])\s*第?\s*({_NUM})\s*)?页")
_SECTION = re.compile(rf"第\s*({_NUM}(?:\.{_NUM})*)\s*([章节])")
_HEADING = re.compile(r"(?:^|[>/›、;|])\s*(\d+(?:\.\d+)*)(?=[章节\s、:>/|]|$)")
_DOTTED = re.compile(r"(?:^|手册|说明书|章节|[,;])\s*(\d+(?:\.\d+)+)(?=\s+[\u4e00-\u9fff])")
_DIGITS = dict(zip("零一二三四五六七八九〇两", "012345678902"))


def _ordinal(value: str) -> int:
    value = value.strip()
    if value.isdigit():
        return int(value)
    digits = "".join(_DIGITS.get(c, c) for c in value)
    if digits.isdigit():
        return int(digits)
    if not re.fullmatch(r"(?:[1-9]千)?(?:[1-9]百)?0?(?:[1-9]?十)?[1-9]?", digits):
        raise ValueError
    total = 0
    for unit, scale in (("千", 1000), ("百", 100), ("十", 10)):
        if unit in digits:
            count, digits = digits.split(unit)
            total += int(count or 1) * scale
            digits = digits.lstrip("0")
    return total + int(digits or 0)


def _path(section: str) -> tuple[int | None, ...]:
    # 路径中的单独节号只绑定第二级；完整编号须与祖先前缀相容。
    levels: list[int | None] = []
    for part in re.split(r"[>/›、;|]", normalize(section)):
        labels = _SECTION.findall(part)
        if not labels and (heading := _HEADING.match(part)):
            labels = [(heading[1], "章")]
        for number, kind in labels:
            ids = [_ordinal(n) for n in number.split(".")]
            offset = int(kind == "节" and len(ids) == 1)
            for i, n in enumerate(ids, offset):
                while len(levels) <= i:
                    levels.append(None)
                if levels[i] not in (None, n):
                    raise ValueError
                levels[i] = n
    return tuple(levels)


def _location_text(question: str) -> str:
    text = normalize(question)
    # 将显式页码统一交给既有页段解析；不把总页数或要求标注出处当成筛选。
    text = _PAGE_LABEL.sub(r"第\1页", text)
    text = _BARE_PAGE.sub(r"\1第\2页", text)
    text = _DOTTED.sub(lambda m: m[0][:m.start(1)-m.start()] + "第" + m[1] + "节", text)
    return re.sub(r"(?:只查|仅查|只看|仅看|仅限|只参考|仅参考|在)(?=第\s*" + _NUM + ")", "", text)


def location_query(question: str) -> str:
    text = _location_text(question)
    if not (_PAGE.search(text) or _SECTION.search(text)):
        return question
    text = re.sub(r"(?<=[页章节])(?:和|及|或|与|、)(?=第)", "", text)
    return _SECTION.sub("", _PAGE.sub("", text)).strip(" ，,")


def within_location(question: str, entry: Entry) -> bool:
    """片段须完整落在一个指定区间内；章号和节号不能跨层借用。"""
    f = entry.fragment
    text = _location_text(question)
    try:
        pages = _PAGE.findall(text)
        if pages:
            spans = [(_ordinal(n), _ordinal(end or n)) for start, end in pages for n in re.split(_JOIN, start)]
            if not f.page or not any(lo <= f.page <= (f.page_to or f.page) <= hi for lo, hi in spans):
                return False
        rest = _PAGE.sub("", text)
        if _UNPARSED.search(rest):
            return False
        if _SECTION.search(rest):
            actual = _path(f.section)
            wanted = _path("".join(m[0] for m in _SECTION.finditer(rest)))
            return len(actual) >= len(wanted) and all(n is None or n == actual[i] for i, n in enumerate(wanted))
        return True
    except ValueError:
        return False


def section_label(question: str, group: list[Entry]) -> str:
    """仅展示同文证据共同具备的数字层级，不回显问题或未经展示核验的标题。"""
    if not _SECTION.search(_location_text(question)):
        return ""
    paths = [_path(e.fragment.section) for e in group]
    common = []
    for level in zip(*paths):
        if None in level or len(set(level)) != 1:
            break
        common.append(str(level[0]))
    if not common:
        return ""
    section = f"第{common[1]}节" if len(common) == 2 else ""
    path = ".".join(common) if len(common) > 2 else f"第{common[0]}章{section}"
    return f"，原文目录路径：{path}（章节、页码和图号独立编号）"


def version_query(question: str) -> str:
    question = question.replace("接线示意图", "接线图")
    text = normalize(question)
    if _VERSION.search(text):
        return _VERSION.sub("", text).strip()
    return text if numbers(text) else question


def manual_titles(question: str, titles: set[str]) -> frozenset[str]:
    """仅用已核验的手册名消歧。独立系列限定不能因目标手册无图而失效。"""
    text = _VERSION.sub(" ", normalize(question))
    labels = {t: _VERSION.sub("", normalize(t)).strip() for t in titles}
    names = {t for t, name in labels.items() if len(name) > 2 and name in text}
    longest = max((len(labels[t]) for t in names), default=0)
    selected = {t for t in names if len(labels[t]) == longest} or set(titles)
    for m in _SERIES.finditer(text):
        word = m[1]
        if (_INTERFACE.fullmatch(word) or _TECH.fullmatch(word)
                or word in {"pnp", "npn", "io", "led", "sdk", "fps", "mm", "px", "pdf"}):
            continue
        token = re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")
        matching = {t for t, name in labels.items() if token.search(name)}
        suffix = re.match(r"\s*(?:系列|(?:相机|镜头)?\s*(?:的\s*)?(?:手册|说明书)|图\s*\d)", text[m.end():])
        prefix = re.search(r"(?:手册|说明书)\s*(?:里|中)?\s*的?\s*$", text[:m.start()])
        if matching or ((suffix or prefix) and len(word) >= 3):
            selected.intersection_update(matching)
    return frozenset(selected)


def purposes(text: str) -> set[str]:
    return set(_PURPOSE.findall(normalize(text)))


def versions(entries: dict[SourceKey, Entry], question: str) -> dict[SourceKey, Entry]:
    requested = {tuple(map(int, v.split("."))) for v in _VERSION.findall(normalize(question))}
    groups = defaultdict(set)
    for s, e in entries.items():
        d = e.document
        groups[d.document_id, d.brand_ids, d.category_ids].add(d.revision)
    result = {}
    for s, e in entries.items():
        d = e.document
        revisions = groups[d.document_id, d.brand_ids, d.category_ids]
        parsed = {v: _STORED_VERSION.fullmatch(normalize(v).strip()) for v in revisions}
        ranks = {v: tuple(map(int, m[1].split("."))) for v, m in parsed.items() if m}
        if requested and ranks.get(d.revision) not in requested:
            continue
        if not requested and len(ranks) == len(revisions) and ranks[d.revision] != max(ranks.values()):
            continue
        result[s] = e
    return result


_NOTICE = r"(?:的)?(?:所有|全部)?(?:的)?通知"
_STEP = re.compile(rf"打开|开启|关闭|关掉|(?:系统)?防火墙(?:{_NOTICE})?|系统{_NOTICE}")
_JOIN = re.compile(r"(?:隔离)?\s*(?:和|与|以及|及|、|,|&)\s*")
_FLOW = re.compile("完整流程|全部步骤|所有步骤|完整步骤|全过程|多个步骤")


def _circuits(text: str) -> set[str]:
    """仅在并列接口后有单一明确方向时向前共享。"""
    matches = list(_INTERFACE.finditer(text))
    pairs = set()
    pending = set()
    for i, obj in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        tail = text[obj.end():end]
        name = obj[0].upper()
        if _JOIN.fullmatch(tail):
            pending.add(name)
            continue
        directions = set(_DIRECTION.findall(tail))
        if len(directions) == 1 and re.match(r"(?:隔离)?\s*的?\s*(输入|输出)", tail):
            pairs.update(other + next(iter(directions)) for other in pending)
        pending.clear()
        pairs.update(name + direction for direction in directions)
    return pairs


def _steps(text: str) -> set[str]:
    action = ""
    pending = set()
    steps = set()
    for token in _STEP.findall(re.sub(r"\s+", "", text)):
        if token in ("开启", "打开", "关闭", "关掉"):
            action = "打开" if token in ("开启", "打开") else "关闭"
            steps.update(action + name for name in pending)
            pending.clear()
            continue
        name = "防火墙" if "防火墙" in token else "系统"
        if "通知" in token:
            name += "通知"
        if action:
            steps.add(action + name)
        else:
            pending.add(name)
    return steps


def requested(question: str) -> set[str]:
    text = normalize(question)
    return _circuits(text) | (set() if _FLOW.search(text) else _steps(text))


def scoped_question(question: str, figures: set[str]) -> str | None:
    """显式逐图描述时按图号取本组限定，连续列举的图号仍共享描述。"""
    text = normalize(question)
    marks = list(_FIGURE.finditer(text))
    if len(marks) < 2:
        return question
    clauses = [text[m.end():n.start() if n else None] for m, n in zip(marks, marks[1:] + [None])]
    if not all(_INTERFACE.search(c) or _DIRECTION.search(c) or _VIEW.search(c) or _steps(c) or purposes(c)
               for c in clauses):
        return question
    local = {c for m, c in zip(marks, clauses) if m[1] in figures}
    return next(iter(local)) if len(local) == 1 else None


def flow_requested(question: str) -> bool:
    return bool(_FLOW.search(question))


def supported_targets(body: str, caption: str = "") -> set[str]:
    title, text = normalize(caption), normalize(body)
    pairs = _circuits(title)
    actions = _steps(title)
    if not pairs and (not caption or len(_circuits(text)) == 1):
        pairs = _circuits(text)
    if not actions and (not caption or len(_steps(text)) == 1):
        actions = _steps(text)
    return pairs | actions


def direct_match(question: str, body: str, caption: str = "") -> bool:
    wanted = requested(question)
    if not flow_requested(question) and "通知" in question and re.search("打开|开启|关闭|关掉", question):
        if not any(t.endswith("通知") for t in wanted):
            return False
    if not wanted:
        return True
    if _steps(body) and _steps(caption) and _steps(body).isdisjoint(_steps(caption)):
        return False
    if caption and _STEP.search(caption) and not _steps(caption):
        # 界面图注缺少动作时，只能借用同一对象的正文操作。
        if not any(t in _steps(body) and t[2:] in caption and t.startswith("打开") for t in wanted):
            return False
    return bool(wanted & supported_targets(body, caption))


def explicit_entry(question: str, entry: Entry) -> bool:
    f = entry.fragment
    if flow_requested(question) and "防火墙" in question and "防火墙" in f.section:
        return bool(_steps(f.text))
    targets = requested(question)
    return bool((len(targets) > 1 or _steps(question)) and targets & supported_targets(f.text))


def compatible(question: str, text: str, *, strict: bool = False) -> bool:
    q, t = normalize(question), normalize(text)
    for pattern in (_INTERFACE, _DIRECTION, _VIEW, _DOMAIN):
        wanted, actual = set(pattern.findall(q)), set(pattern.findall(t))
        if wanted and (strict or actual) and wanted.isdisjoint(actual):
            return False
    return True


def correction_reason(proof: FigureProof, entry: Entry, ctx: QueryContext) -> str | None:
    c = proof.correction
    if not c or not c.visible(ctx) or c.verification != "verified" or c.source != proof.source:
        return None
    body = entry.fragment.text
    if c.original not in numbers(body) or numbers(proof.caption) != {c.corrected}:
        return None
    chapter = re.match(r"^#*\s*(\d+(?:\.\d+)*)\s+(.+)", c.chapter)
    if not chapter or c.chapter != entry.fragment.section or c.original == c.corrected:
        return None
    prefix = chapter[1] + "."
    if not c.corrected.startswith(prefix) or not c.corrected[len(prefix):].isdigit():
        return None
    n = int(c.corrected[len(prefix):])
    if c.original.split(".")[-1] != str(n) or c.original.split(".")[0] != chapter[1].split(".")[0]:
        return None
    positions = [c.chapter_anchor, c.caption_anchor, *(a for a, _ in c.neighbors)]
    if len(set(positions)) != len(positions) or not all(a.strip() and safe_label(a) for a in positions):
        return None
    if any(len(numbers(label)) != 1 for _, label in c.neighbors):
        return None
    neighbors = {v for _, caption in c.neighbors for v in numbers(caption)}
    if prefix + str(n - 1) not in neighbors or not neighbors.intersection(
            {prefix + str(n - 2), prefix + str(n + 1)}):
        return None
    # 同章、序列与语义同时支持，不能只依据章节前缀替换。
    caption = re.sub(r"^图\s*[\d.-]+\s*", "", proof.caption)
    overlap = {caption[i:i+2] for i in range(len(caption) - 1) if caption[i:i+2] in body}
    opposite = any(a in body and b in caption for a, b in (("打开", "关闭"), ("关闭", "打开")))
    if opposite or len(overlap) < 2 or not safe_label(c.chapter) or not compatible(body, caption):
        return None
    return (f"原文图{c.original}校准为图{c.corrected}（已核验）；{c.chapter_anchor} {c.chapter}，"
            f"相邻图注{'、'.join(positions[2:])}，目标图注{c.caption_anchor}，正文语义与图注相符")
