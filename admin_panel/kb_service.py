"""知识库文档多格式解析、LightRAG 实时健康/图谱监控与批量入库服务。"""

from __future__ import annotations

from html.parser import HTMLParser
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import httpx
from sqlalchemy import Engine, text

from services import safe_str
from material import UnsafeMaterial, clean, delimited, restricted, table

ALLOWED_DOC_EXTENSIONS: tuple[str, ...] = (".pdf", ".docx", ".pptx", ".html", ".htm", ".md", ".txt")
DOC_TYPES: tuple[str, ...] = (
    "厂商手册/规格书",
    "行业落地案例",
    "选型规则/FAQ",
    "现场故障排障指南",
    "人工复核定稿方案",
)


class _HTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.rows: list[list[str]] | None = None
        self.cell = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if self.rows is not None:
                raise UnsafeMaterial
            self.rows = []
        elif self.rows is not None:
            if tag == "tr":
                self.rows.append([])
            elif tag in ("th", "td"):
                if not self.rows or any(k in ("colspan", "rowspan") and v != "1" for k, v in attrs):
                    raise UnsafeMaterial
                self.rows[-1].append("")
                self.cell = True
        elif tag in ("br", "p", "li", "div", "section", "h1", "h2", "h3", "h4", "hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self.rows is not None:
            self.parts.extend(("\n", table(self.rows), "\n"))
            self.rows = None
        elif tag in ("th", "td", "tr"):
            self.cell = False
        elif tag in ("p", "li", "div", "section", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.rows is None:
            self.parts.append(data)
        elif self.cell:
            self.rows[-1][-1] += data.strip()
        elif data.strip():
            raise UnsafeMaterial


def _office(tree: ET.Element) -> str:
    result: list[str] = []

    def visit(node: ET.Element) -> None:
        if node.tag.endswith("}tbl"):
            if any(x.tag.endswith(("}gridSpan", "}vMerge", "}tbl")) for x in list(node.iter())[1:]):
                raise UnsafeMaterial
            rows = [["".join(t.text or "" for t in cell.findall(".//{*}t")).strip()
                     for cell in row.findall("{*}tc")] for row in node.findall("{*}tr")]
            result.append(table(rows))
        elif node.tag.endswith("}p"):
            result.append("".join(t.text or "" for t in node.findall(".//{*}t")))
        else:
            for child in node:
                visit(child)

    visit(tree)
    return "\n".join(result)


def _extract_office(raw: bytes, slides: bool) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if not slides:
            name = next(n for n in archive.namelist() if n.replace("\\", "/") == "word/document.xml")
            return _office(ET.fromstring(archive.read(name)))
        files = sorted((n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                       key=lambda n: int(re.findall(r"\d+", n)[0]))
        sections = []
        for i, name in enumerate(files, 1):
            sections.extend([f"## 第 {i} 页", _office(ET.fromstring(archive.read(name)))])
            note = name.replace("slides/slide", "notesSlides/notesSlide")
            if note in archive.namelist():
                sections.append(_office(ET.fromstring(archive.read(note))))
        return "\n".join(sections)


def _extract_pdf(raw: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append(f"--- 第 {idx} 页 ---\n{txt}")
    return "\n\n".join(pages).strip()


def extract_document_text(filename: str, raw: bytes) -> str:
    """统一提取多格式文档纯文本（支持 .pdf / .docx / .pptx / .html / .md / .txt）。"""
    lower = filename.lower().strip()
    if lower.endswith(".pdf"):
        decoded = _extract_pdf(raw)
        if restricted(decoded):
            raise UnsafeMaterial  # PDF 阅读顺序不能保证列与表头仍然对应
    elif lower.endswith((".docx", ".pptx")):
        decoded = _extract_office(raw, lower.endswith(".pptx"))
    elif lower.endswith((".html", ".htm")):
        parser = _HTML()
        parser.feed(re.sub(r"<(script|style|svg)\b[^>]*>.*?</\1>", "", raw.decode("utf-8-sig"), flags=re.S | re.I))
        parser.close()
        if parser.rows is not None:
            raise UnsafeMaterial
        decoded = "".join(parser.parts)
    elif lower.endswith((".txt", ".md")):
        decoded = delimited(raw.decode("utf-8-sig"))
    else:
        raise UnsafeMaterial
    return clean(decoded, strict=True)


def _lightrag_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LIGHTRAG_API_KEY", "").strip()
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def get_lightrag_status(engine: Engine) -> dict[str, Any]:
    """聚合 LightRAG 健康状态、文档处理队列计数、图谱节点/边数及最近上传留痕。"""
    base_url = (os.getenv("LIGHTRAG_BASE_URL") or "").rstrip("/")
    headers = _lightrag_headers()
    health: dict[str, Any] = {"status": "unavailable"}
    status_counts: dict[str, int] = {}
    kg_stats: dict[str, Any] = {"node_count": 0, "edge_count": 0, "sample_entities": []}

    if base_url:
        try:
            with httpx.Client(timeout=8.0) as client:
                r_h = client.get(f"{base_url}/health")
                if r_h.status_code == 200:
                    health = r_h.json()
                r_c = client.get(f"{base_url}/documents/status_counts", headers=headers)
                if r_c.status_code == 200:
                    status_counts = r_c.json().get("status_counts") or {}
                r_k = client.get(f"{base_url}/kg/stats", headers=headers)
                if r_k.status_code == 200:
                    kg_stats = r_k.json()
        except (httpx.RequestError, ValueError):
            pass

    recent_uploads: list[dict[str, Any]] = []
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, created_at, operator_email, action, target, detail "
                    "FROM admin_operation_logs "
                    "WHERE action IN ('upload_kb_document', 'upload_reviewed_solution', 'approve_feedback', 'review_approve') AND (action <> 'review_approve' OR detail->>'kind'='knowledge') "
                    "ORDER BY id DESC LIMIT 40"
                )
            ).mappings().all()
        recent_uploads = [
            {
                "id": int(r["id"]),
                "created_at": safe_str(r["created_at"])[:19],
                "operator_email": safe_str(r["operator_email"]),
                "action": safe_str(r["action"]),
                "target": safe_str(r["target"]),
                "detail": r["detail"] if isinstance(r["detail"], dict) else {},
            }
            for r in rows
        ]
    except Exception:  # noqa: BLE001
        pass

    return {
        "healthy": health.get("status") == "healthy",
        "embedding_model": safe_str(health.get("embedding_model")),
        "llm_model": safe_str(health.get("llm_model")),
        "status_counts": status_counts,
        "node_count": int(kg_stats.get("node_count") or 0),
        "edge_count": int(kg_stats.get("edge_count") or 0),
        "sample_entities": list(kg_stats.get("sample_entities") or [])[:15],
        "doc_types": list(DOC_TYPES),
        "allowed_extensions": list(ALLOWED_DOC_EXTENSIONS),
        "recent_uploads": recent_uploads,
    }
