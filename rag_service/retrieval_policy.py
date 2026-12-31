"""可选知识检索策略。阈值只由调用方注入，不修改默认检索行为。"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from .candidates import SourceKey
from .knowledge_catalog import Entry
from .policy_evidence import formula_match, formula_terms, sufficient
from .text_matching import supports, terms

_CODE = re.compile(r"f(?:0[1-9]|1[0-6])")
# 明确故障须由标题主旨支撑。正文中的排除步骤、相邻故障或手段不能单独作为诊断依据。
_TOPICS = tuple(re.compile(p) for p in (
    r"掉线|断连|断开连接|连接中断|离线",
    r"丢帧|缺帧|掉帧",
    r"拖影|运动模糊|长尾|拉丝",
    r"失焦|合焦|对不.*焦|发虚",
    r"焦距",
    r"空洞|缺一块",
    r"噪点|飞点|毛刺",
))
_MOUNT = re.compile("卡口|装不上|接口对不上|镜头接口")
_GENERIC = {"怎么", "影响", "设备", "工业", "相机", "实际", "正常", "设置", "系统", "哪些", "检查"}
_SPECIFIC = re.compile("序列号|工单|库存|质保|报警代码|错误码|重试|队列|证书|晶体管|管理员|规程编号|良率")


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip().rstrip("?。！!")


def _supported_detail(question: str, entry: Entry) -> bool:
    return (all(detail in entry.fragment.text for detail in _SPECIFIC.findall(question))
            and sufficient(question, entry))


def _aligned(question: str, entry: Entry) -> bool:
    f = entry.fragment
    if _MOUNT.search(question) and not (_MOUNT.search(f.section) or "lensinterface" in f.text):
        return False
    return all(not p.search(question) or p.search(f.section) for p in _TOPICS)


@dataclass(frozen=True, slots=True)
class RetrievalPolicy:
    semantic_floor: float

    def __post_init__(self) -> None:
        if type(self.semantic_floor) not in (int, float) or not 0 <= self.semantic_floor <= 1:
            raise ValueError("语义准入分数无效")

    def protected(self, question: str, query: set[str],
                  entries: dict[SourceKey, Entry]) -> list[SourceKey] | Literal["clarify"] | None:
        """空列表表示目标明确但缺少依据。None 表示允许继续语义补充。"""
        if "尺寸图" in query:
            return []
        exact, formula, strong = [], [], []
        codes = {t for t in query if _CODE.fullmatch(t)}
        if len(codes) > 1:
            return []
        conflict = False
        for key, entry in entries.items():
            required = formula_terms(query, entry) if codes else query
            if not supports(required, entry) or not _supported_detail(question, entry):
                continue
            f = entry.fragment
            if codes:
                match = formula_match(question, next(iter(codes)), entry)
                if match:
                    formula.append(key)
                elif match is False:
                    if entry.document.kind != "faq" and codes <= terms(f.section):
                        return "clarify"
                    conflict = True
                continue
            if entry.document.kind == "faq" and _normalize(f.section) == _normalize(question):
                exact.append(key)
            if not _aligned(question, entry):
                continue
            overlap = (query & terms(f.section)) - _GENERIC
            if len(overlap) >= 2 and len(overlap) * 3 >= len(query) * 2:
                strong.append(key)
        if exact:
            return exact
        if codes:
            if conflict and not formula:
                return "clarify"
            headings = [s for s in formula if codes <= terms(s.section)]
            return headings or formula
        if strong and len({entries[k].fragment.text for k in strong}) == 1:
            return strong
        return None

    def admit(self, question: str, query: set[str], entry: Entry, score: float | None) -> bool:
        if (score is None or score < self.semantic_floor or not _aligned(question, entry)
                or not _supported_detail(question, entry)):
            return False
        f = entry.fragment
        # 相似度之外还要有标题主题、业务方向或正文中的多个具体词项支撑。
        if any(p.search(question) and p.search(f.section) for p in _TOPICS):
            return True
        concrete = query - _GENERIC
        return bool(concrete & {"过曝", "偏暗"} or concrete & terms(f.section)
                    or len(concrete & terms(f.text)) >= 2)
