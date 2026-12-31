"""只读知识快照。原文定位由上游提供，不从召回摘要推断。"""

from dataclasses import dataclass, replace
from typing import Literal, Protocol

from pydantic import TypeAdapter

from .catalog import QueryContext, Record, safe_label
from .contracts import ResourceId, Revision

_ID = TypeAdapter(ResourceId)
_REV = TypeAdapter(Revision)


def _validate_ids(*groups: tuple[str, ...]) -> None:
    for group in groups:
        if not isinstance(group, tuple):
            raise ValueError("适用范围必须使用 ID 元组")
        for item in group:
            _ID.validate_python(item, strict=True)


@dataclass(frozen=True, slots=True)
class Passage:
    anchor: str
    text: str
    page: int | None = None
    section: str = ""
    page_to: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeDocument(Record):
    document_id: str
    title: str
    revision: str
    kind: Literal["manual", "faq", "article", "case"]
    applicability: Literal["specific", "general", "unknown"] = "unknown"
    brand_ids: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        Record.__post_init__(self)
        _validate_ids(self.brand_ids, self.category_ids)


@dataclass(frozen=True, slots=True, kw_only=True)
class KnowledgeFragment(Record):
    fragment_id: str
    document_id: str
    revision: str
    text: str
    anchor: str
    section: str
    page: int | None = None
    page_to: int | None = None
    keywords: tuple[str, ...] = ()
    origin: Literal["original", "ocr", "description"] = "original"
    evidence_id: str | None = None
    brand_ids: tuple[str, ...] = ()
    category_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        Record.__post_init__(self)
        _validate_ids(self.brand_ids, self.category_ids)


def _effective(doc: KnowledgeDocument, f: KnowledgeFragment) -> KnowledgeDocument | None:
    # 只继承单值范围，混合文档不推导品牌和品类的笛卡尔积。
    for declared, local in ((doc.brand_ids, f.brand_ids), (doc.category_ids, f.category_ids)):
        if declared and not set(local).issubset(declared):
            return None
        if len(local or declared) > 1:
            return None
    return replace(doc, brand_ids=f.brand_ids or doc.brand_ids,
                   category_ids=f.category_ids or doc.category_ids)


@dataclass(frozen=True, slots=True)
class Entry:
    document: KnowledgeDocument
    fragment: KnowledgeFragment

    def accessible(self, ctx: QueryContext) -> bool:
        d, f = self.document, self.fragment
        return (d.visible(ctx) and f.visible(ctx) and f.origin == "original"
                and (d.document_id, d.revision) == (f.document_id, f.revision))


@dataclass(frozen=True, slots=True, kw_only=True)
class Original(Record):
    document_id: str
    revision: str
    fragment_id: str
    passage: Passage


class KnowledgeCatalog(Protocol):
    def read(self, context: QueryContext) -> tuple[Entry, ...]:
        """仅提供原文可访问且片段适用范围已经核定的记录。"""
        ...

    def original(self, context: QueryContext, entry: Entry) -> Passage | None: ...


@dataclass(frozen=True, slots=True)
class MemoryKnowledgeCatalog:
    documents: tuple[KnowledgeDocument, ...]
    fragments: tuple[KnowledgeFragment, ...]
    originals: tuple[Original, ...]

    def read(self, context: QueryContext) -> tuple[Entry, ...]:
        # 不可见原文不能参与缓存冲突消解。正文一致性由召回前后的原文核验负责。
        authorized = {(o.document_id, o.revision, o.fragment_id)
                      for o in self.originals if o.visible(context)}
        docs: dict[tuple[str, str], set[KnowledgeDocument]] = {}
        for d in self.documents:
            if d.visible(context):
                docs.setdefault((d.document_id, d.revision), set()).add(d)
        groups: dict[str, set[Entry]] = {}
        for f in self.fragments:
            if not f.visible(context) or f.origin != "original":
                continue
            versions = docs.get((f.document_id, f.revision), set())
            if len(versions) == 1 and (doc := _effective(next(iter(versions)), f)):
                groups.setdefault(f.fragment_id, set()).add(Entry(doc, f))
        # 相同逻辑 ID 指向多个版本或内容时不能按读入顺序选择。
        unique = (next(iter(group)) for group in groups.values() if len(group) == 1)
        return tuple(e for e in unique if (e.document.document_id, e.document.revision,
                                           e.fragment.fragment_id) in authorized)

    def original(self, context: QueryContext, entry: Entry) -> Passage | None:
        if not entry.accessible(context) or entry not in self.read(context):
            return None
        f = entry.fragment
        matches = {o.passage for o in self.originals if o.visible(context)
                   and (o.document_id, o.revision, o.fragment_id) == (f.document_id, f.revision, f.fragment_id)}
        return next(iter(matches)) if len(matches) == 1 else None


def verified_entries(catalog: KnowledgeCatalog, ctx: QueryContext,
                     entries: tuple[Entry, ...]) -> set[Entry]:
    """仅核验本轮 read 已授权的子集。动态目录必须经过其自身的原文权限检查。"""
    if type(catalog) is not MemoryKnowledgeCatalog:
        return {e for e in entries if verified(e, catalog.original(ctx, e))}
    # 不可变内存快照按批次核对，避免逐条 original 重建整个目录。
    passages: dict[tuple[str, str, str], set[Passage]] = {}
    for o in catalog.originals:
        if o.visible(ctx):
            passages.setdefault((o.document_id, o.revision, o.fragment_id), set()).add(o.passage)
    valid = set()
    for e in entries:
        f = e.fragment
        matches = passages.get((f.document_id, f.revision, f.fragment_id))
        if matches and len(matches) == 1 and verified(e, next(iter(matches))):
            valid.add(e)
    return valid


def verified(entry: Entry, source: Passage | None) -> bool:
    d, f = entry.document, entry.fragment
    if not source or source != Passage(f.anchor, f.text, f.page, f.section, f.page_to):
        return False
    if f.page is not None and (type(f.page) is not int or f.page < 1):
        return False
    if f.page_to is not None and (type(f.page_to) is not int or not f.page or f.page_to < f.page):
        return False
    if "/" in d.title or not all(v.strip() and safe_label(v) for v in (d.title, f.anchor, f.text)):
        return False
    try:
        _REV.validate_python(d.revision, strict=True)
        if f.evidence_id is not None:
            _ID.validate_python(f.evidence_id, strict=True)
        for value in (d.document_id, f.fragment_id, *d.category_ids):
            _ID.validate_python(value, strict=True)
    except ValueError:
        return False
    return True
