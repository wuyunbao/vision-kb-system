"""授权案例内的词项命中与证据选择。排名只用于排序，不输出为相似度。"""

import re
from dataclasses import dataclass

from .case_catalog import Case
from .case_targets import evidence, norm, parts_supported, picture_targets, supports_picture, targets
from .knowledge_catalog import Entry

_TASK = re.compile("定位|检测|识别|测量|抓取|读码|引导")
_PROCESS = re.compile("上料|下料|焊接|分切|贴合|涂装|打标|雕刻|装箱|搬运")
_SECTIONS = ("架设示意图", "方案描述", "方案优势", "方案架构", "检测示意图", "检测需求")
_FILLER = re.compile("行业|应用案例|案例|解决方案|视觉方案|技术需求|如何|怎么|是否|哪些|配图|图片|示意图|"
                     "请问|提供|展示|给出|需要|中的|以及|有没有|相关|查找|推荐|介绍|查询|[的与和并给请及]")
_GENERIC = {"相机", "方案", "技术", "视觉", "设备", "系统", "位置", "使用", "进行", "实现"}


def terms(text: str) -> set[str]:
    result = set()
    for token in re.findall(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*|[\u4e00-\u9fff]+", norm(text)):
        if token.isascii():
            result.add(token)
        else:
            result.update(token[i:i+2] for i in range(len(token)-1))
    return result


def sections(question: str) -> tuple[str, ...]:
    text = norm(question).replace("架设图", "架设示意图")
    return tuple(s for s in _SECTIONS if s in text)


def picture_sections(question: str, case: Case, entries: tuple[Entry, ...]) -> set[str]:
    names = {e.fragment.section for e in entries if e.fragment.section.strip()}
    requested = picture_targets(question, case, sections(question))
    if requested:
        return {s for s in names if any(supports_picture(t, s) for t in requested)}
    # 小节标题可能带序号，仅以本案例内明确点名的小节限定配图。
    selected = set()
    for s in names:
        label = re.sub(r"^[()一二三四五六七八九十\d、.\s]+", "", norm(s)).strip(": ")
        if label == norm(case.title):
            continue
        if len(label) >= 3 and label in norm(question):
            selected.add(s)
        elif s.rstrip().endswith(("：", ":")) and _TASK.search(label):
            # 以小节的具体检测对象缩小范围，通用的“检测”本身不能选图。
            obj = _TASK.sub("", label)
            if len(obj) >= 2 and obj in norm(question).replace("划伤", "划痕"):
                selected.add(s)
    return selected or names


@dataclass(frozen=True, slots=True)
class Match:
    case: Case
    rows: tuple[Entry, ...]
    score: tuple[int, ...]
    missing: tuple[str, ...]


def _body(row: Entry, case: Case) -> bool:
    f = row.fragment
    return norm(f.text) not in {norm(case.title), norm(f.section)}


def _select(rows: tuple[Entry, ...], query: set[str], tasks: set[str],
            requested: tuple[str, ...]) -> tuple[Entry, ...]:
    def rank(e: Entry) -> tuple[int, ...]:
        f = e.fragment
        overlap = terms(f.text) & query
        return (int(any(s in f.section for s in requested)), len(overlap - tasks),
                len(overlap), int("方案描述" in f.section))

    ordered = sorted(rows, key=rank, reverse=True)
    chosen = []
    remaining = tasks.copy()
    for e in ordered:
        hits = terms(e.fragment.text) & (query | tasks)
        if (len(chosen) < 4 and (hits or rank(e)[0])) or remaining & hits:
            chosen.append(e)
            remaining -= hits
    return tuple(chosen or ordered[:2])


def _match(case: Case, entries: tuple[Entry, ...], text: str, industry: bool,
           requested: tuple[str, ...]) -> Match | None:
    bodies = tuple(e for e in entries if _body(e, case))
    if not bodies:
        return None
    title = norm(case.title)
    core = title.removesuffix("视觉解决方案").removesuffix("解决方案")
    exact = bool(core and core in text)
    tasks = set(_TASK.findall(text))
    cleaned = text
    for name in requested:
        cleaned = cleaned.replace(name, " ")
    query = terms(_FILLER.sub(" ", cleaned))
    subject = terms(_TASK.sub(" ", _FILLER.sub(" ", cleaned))) - _GENERIC
    identity = terms(" ".join((title, *case.scenarios, *case.task_tags)))
    headings = terms(" ".join(e.fragment.section for e in entries))
    body = set().union(*(terms(e.fragment.text) for e in bodies))
    if not parts_supported(text, identity | body):
        return None
    matched = subject & (identity | body | headings)
    # 仅相同章节或任务词不能证明是用户指定的工件。
    if not exact and subject and (not matched or 3 * len(matched) < len(subject)):
        return None
    if not exact and not subject and not (industry or tasks):
        return None
    if not set(_PROCESS.findall(text)) <= body | identity:
        return None
    if not exact and not tasks <= body | identity:
        return None
    focus = terms(_FILLER.sub(" ", cleaned.replace(core, " ") if exact else cleaned))
    if any(t.isascii() and any(c.isdigit() for c in t) and t not in identity | body for t in focus):
        return None
    if exact and focus and not focus.intersection(body | identity | headings | tasks | _GENERIC):
        return None
    chosen = _select(bodies, focus or query, tasks, requested)
    concrete = targets(text, case)
    proofs = evidence(concrete, bodies)
    labels = set()
    if concrete:
        # 章节名仅可定位相应插图，不能独立证明正文具备检测能力。
        labels = {t for t in concrete if "图" in text and any(
            supports_picture(t, e.fragment.section) for e in entries)}
        if not proofs and not labels:
            return None
        chosen = tuple(dict.fromkeys((*proofs.values(), *chosen)))
    missing = tasks - set().union(*(terms(e.fragment.text) for e in chosen))
    missing.update(t.label for t in concrete if t not in proofs and t not in labels)
    score = (int(exact), len(subject & identity), len(matched), len(tasks - missing), len(query & body))
    return Match(case, chosen, score, tuple(sorted(missing)))


def rank_cases(question: str, groups: dict[Case, tuple[Entry, ...]]) -> list[Match]:
    text = norm(question).replace("架设图", "架设示意图")
    industries = {norm(c.industry) for c in groups if c.industry}
    industries.update(("锂电", "汽车制造", "3c电子"))
    selected = {name for name in industries if name in text}
    for name in sorted(selected, key=lambda n: (-len(n), n)):
        text = text.replace(name, " ")
    hits = []
    for case, rows in groups.items():
        if selected and norm(case.industry) not in selected:
            continue
        hit = _match(case, rows, text, bool(selected), sections(question))
        if hit:
            hits.append(hit)
    if any(h.score[0] for h in hits):
        hits = [h for h in hits if h.score[0]]
    return sorted(hits, key=lambda h: (tuple(-v for v in h.score), h.case.case_id))
