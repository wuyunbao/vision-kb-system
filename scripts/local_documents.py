"""本地联调，保留行号和图片引用，不抓取外链。"""
from dataclasses import dataclass, field
from pathlib import Path
import re

from html.parser import HTMLParser

from rag_service.candidates import SourceKey
from rag_service.case_catalog import Case, CaseAsset, CaseLink, CaseProof, CaseSnapshot, MemoryPictures
from rag_service.knowledge_catalog import (
    Entry, KnowledgeDocument, KnowledgeFragment, MemoryKnowledgeCatalog, Original, Passage,
)
from rag_service.manual_catalog import (
    FigureLink, FigureProof, ManualAsset, ManualSnapshot, MemoryManualCatalog,
)
from scripts.local_products import LOCAL, key


def title(path: Path) -> str:
    return re.sub(r"_\d{14}_\d+$", "", path.stem.removeprefix("MinerU_markdown_")).replace("+", " ")


@dataclass
class Library:
    documents: list[KnowledgeDocument] = field(default_factory=list)
    fragments: list[KnowledgeFragment] = field(default_factory=list)
    originals: list[Original] = field(default_factory=list)
    cases: list[Case] = field(default_factory=list)
    pictures: list[CaseLink] = field(default_factory=list)
    figures: list[FigureLink] = field(default_factory=list)
    captions: list[FigureProof] = field(default_factory=list)

    def add(self, doc: KnowledgeDocument, start: int, end: int, section: str, text: str) -> SourceKey:
        ident = f"{doc.document_id}_{start}"
        common = dict(**LOCAL, document_id=doc.document_id, revision=doc.revision, fragment_id=ident)
        passage = Passage(f"第{start}至{end}行", text, section=section)
        frag = KnowledgeFragment(**common, text=text, section=section, anchor=passage.anchor, evidence_id="e"+ident)
        self.fragments.append(frag)
        self.originals.append(Original(**common, passage=passage))
        return SourceKey.of(Entry(doc, frag))

    def knowledge(self) -> MemoryKnowledgeCatalog:
        return MemoryKnowledgeCatalog(tuple(self.documents), tuple(self.fragments), tuple(self.originals))

    def manuals(self) -> MemoryManualCatalog:
        assets = tuple(ManualAsset(**LOCAL, asset_id=x.asset_id, revision=x.revision, kind="manual",
                                   availability="remote_only", quality="unknown") for x in self.figures)
        return MemoryManualCatalog(ManualSnapshot(assets, tuple(self.figures), tuple(self.captions)))

    def illustrations(self) -> MemoryPictures:
        assets = tuple(CaseAsset(**LOCAL, asset_id=x.asset_id, revision=x.revision,
                                 availability="remote_only") for x in self.pictures)
        proofs = tuple(CaseProof(**LOCAL, case_id=x.case_id, source=x.source, asset_id=x.asset_id,
                                 revision=x.revision, anchor=x.anchor, evidence_id=x.evidence_id)
                       for x in self.pictures)
        return MemoryPictures(CaseSnapshot(assets, tuple(self.pictures), proofs))


def _remote(source: SourceKey, line: int) -> dict[str, str | SourceKey]:
    ident = f"{source.document_id}_img_{line}"
    return dict(**LOCAL, source=source, asset_id=ident, revision=source.revision,
                anchor=f"第{line}行", evidence_id="e"+ident)


class _CaseParser(HTMLParser):
    """只消费有明确段落及标题的案例，外链仅登记锚点。"""

    def __init__(self, lib: Library, doc: KnowledgeDocument) -> None:
        super().__init__()
        self.lib, self.doc = lib, doc
        self.section = doc.title
        self.source: SourceKey | None = None
        self.tag = ""
        self.start = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        if tag in {"h1", "h2", "h3", "p"}:
            self.start, self.tag, self.parts = line, tag, []
        elif tag == "img" and self.source and re.match("https?://", dict(attrs).get("src") or ""):
            link = _remote(self.source, line)
            self.lib.pictures.append(CaseLink(**link, link_id="l"+str(link["asset_id"]),
                                              case_id=self.doc.document_id, verification="verified"))

    def handle_data(self, data: str) -> None:
        if self.tag:
            self.parts.append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag != self.tag:
            return
        self.tag = ""
        text = "".join(self.parts)
        if tag.startswith("h"):
            self.section, self.source = text, None
        if text and tag in {"p", "h3"}:
            self.source = self.lib.add(self.doc, self.start, self.getpos()[0], self.section, text)


def _case(lib: Library, doc: KnowledgeDocument, raw: str, industry: str) -> None:
    lib.cases.append(Case(**LOCAL, case_id=doc.document_id, document_id=doc.document_id,
                          revision=doc.revision, title=doc.title, industry=industry))
    parser = _CaseParser(lib, doc)
    parser.feed(raw)
    parser.close()


def _steps(lib: Library, doc: KnowledgeDocument, lines: list[str]) -> None:
    heads = [i for i, x in enumerate(lines) if x.startswith("# ")]
    for start, stop in zip(heads, heads[1:] + [len(lines)]):
        steps = [x for x in lines[start+1:stop] if re.match(r"^\d+\s+\D", x)]
        if len(steps) > 1 and len(" ".join(steps)) <= 1800:
            lib.add(doc, start+1, stop, lines[start][2:], " ".join(steps))


def _link(lib: Library, source: SourceKey, line: int, caption: str) -> None:
    data = _remote(source, line)
    lib.figures.append(FigureLink(**data, link_id="l"+str(data["asset_id"]), verification="verified"))
    lib.captions.append(FigureProof(**data, caption=caption))


def _manual(lib: Library, doc: KnowledgeDocument, lines: list[str]) -> None:
    pending: list[int] = []
    leading: tuple[SourceKey, str] | None = None
    section = doc.title
    for i, line in enumerate(lines, 1):
        text = line.strip()
        if not text:
            continue
        if re.match(r"!\[.*?\]\(https?://", text):
            if leading:
                _link(lib, leading[0], i, leading[1])
                leading = None
            else:
                pending.append(i)
            continue
        leading = None
        if text.startswith("#"):
            pending.clear()
            section = text.lstrip("# ")
            continue
        source = lib.add(doc, i, i, section, text)
        if pending and re.match(r"图\s*\d+[.-]\d+", text):
            for n in pending:
                _link(lib, source, n, text)
        elif "接线图" in section and re.fullmatch(r"(?:NPN|PNP)型?(?:输入|输出)接线[：:]", text, re.I):
            leading = source, text
        pending.clear()


def _article(lib: Library, doc: KnowledgeDocument, lines: list[str]) -> None:
    heads = [i for i, line in enumerate(lines) if re.match(r"^#{1,4} ", line)]
    parent = ""
    for start, end in zip(heads, heads[1:] + [len(lines)]):
        section = lines[start].lstrip("# ")
        if lines[start].startswith("## "):
            parent = section
        elif parent.startswith("案例") and lines[start].startswith("### "):
            section = parent + " " + section
        if start + 1 == end:
            continue
        for pos in range(start + 1, end, 10):
            stop = min(end, pos + 10)
            text = " ".join(x.strip() for x in lines[pos:stop] if x.strip())
            if text:
                lib.add(doc, pos + 1, stop, section, text)


def read_documents(root: Path, files: list[Path]) -> Library:
    lib = Library()
    for path in files:
        relative = path.resolve().relative_to(root.resolve())
        raw = path.read_text(encoding="utf-8-sig")
        kind = "case" if path.suffix == ".html" else "manual" if "手册" in relative.parts else "article"
        if kind == "article" and re.search(r"^### Q\d+ ", raw, re.M):
            kind = "faq"
        if path.suffix not in (".md", ".html"):
            raise ValueError("仅用于已转写手册、资料和案例")
        doc = KnowledgeDocument(**LOCAL, document_id=key(relative.as_posix()), revision=key(raw),
                                title=title(path).removeprefix(path.parent.name + "-"), kind=kind)
        lib.documents.append(doc)
        if kind == "case":
            _case(lib, doc, raw, path.parent.name)
        elif kind == "manual":
            _manual(lib, doc, raw.splitlines())
            _steps(lib, doc, raw.splitlines())
        else:
            _article(lib, doc, raw.splitlines())
    return lib
