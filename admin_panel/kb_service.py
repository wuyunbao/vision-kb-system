"""知识库文档多格式解析、LightRAG 实时健康/图谱监控与批量入库服务。"""

from __future__ import annotations

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import httpx
from sqlalchemy import Engine, text

from services import safe_str, write_admin_op_log

ALLOWED_DOC_EXTENSIONS: tuple[str, ...] = (".pdf", ".docx", ".pptx", ".html", ".htm", ".md", ".txt")
DOC_TYPES: tuple[str, ...] = (
    "厂商手册/规格书",
    "行业落地案例",
    "选型规则/FAQ",
    "现场故障排障指南",
    "人工复核定稿方案",
)


def _extract_docx(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        xml_name = "word/document.xml" if "word/document.xml" in zf.namelist() else "word\\document.xml"
        tree = ET.fromstring(zf.read(xml_name))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines = ["".join(t.text or "" for t in p.findall(".//w:t", ns)).strip() for p in tree.findall(".//w:p", ns)]
    return "\n".join(line for line in lines if line)


def _extract_pptx(raw: bytes) -> str:
    """无重型依赖解析 .pptx 全部幻灯片正文与备注文本（按页码顺序）。"""
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    sections: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        slide_names = sorted(
            (n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.findall(r"\d+", s)[-1]),
        )
        for idx, sname in enumerate(slide_names, start=1):
            tree = ET.fromstring(zf.read(sname))
            texts = [t.text.strip() for t in tree.findall(".//a:t", ns) if t.text and t.text.strip()]
            note_name = f"ppt/notesSlides/notesSlide{idx}.xml"
            if note_name in zf.namelist():
                ntree = ET.fromstring(zf.read(note_name))
                note_texts = [t.text.strip() for t in ntree.findall(".//a:t", ns) if t.text and t.text.strip()]
                if note_texts:
                    texts.append("【备注】" + " ".join(note_texts))
            if texts:
                sections.append(f"## 第 {idx} 页\n" + "\n".join(texts))
    return "\n\n".join(sections).strip()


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
        return _extract_pdf(raw)
    if lower.endswith(".docx"):
        return _extract_docx(raw)
    if lower.endswith(".pptx"):
        return _extract_pptx(raw)
    decoded = raw.decode("utf-8", errors="ignore")
    if lower.endswith((".html", ".htm")):
        decoded = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", decoded, flags=re.DOTALL | re.IGNORECASE)
        decoded = re.sub(r"<[^>]+>", "\n", decoded)
    return re.sub(r"\n{3,}", "\n\n", decoded).strip()


def _lightrag_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LIGHTRAG_API_KEY", "").strip()
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def push_document_to_lightrag(text_content: str, file_source: str) -> tuple[bool, str]:
    base_url = (os.getenv("LIGHTRAG_BASE_URL") or "").rstrip("/")
    if not base_url:
        return False, "未配置 LIGHTRAG_BASE_URL"
    timeout = float(os.getenv("LIGHTRAG_TIMEOUT_SECONDS") or "60")
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                f"{base_url}/documents/text",
                json={"text": text_content, "file_source": file_source},
                headers=_lightrag_headers(),
            )
        if resp.status_code == 409:
            return True, "该文档已存在于 LightRAG 知识库队列中"
        resp.raise_for_status()
        return True, "已成功推送至 LightRAG 知识图谱入库队列"
    except httpx.TimeoutException:
        return False, "LightRAG 推送超时，请稍后重试"
    except httpx.HTTPStatusError as exc:
        return False, f"LightRAG 返回异常状态码 {exc.response.status_code}"
    except httpx.RequestError:
        return False, "LightRAG 服务暂不可用，请检查容器状态"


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
                    "WHERE action IN ('upload_kb_document', 'upload_reviewed_solution', 'approve_feedback') "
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


def ingest_kb_document(
    engine: Engine,
    operator_email: str,
    filename: str,
    raw: bytes,
    doc_type: str,
    category: str,
) -> dict[str, Any]:
    """解析单份知识库文档并推送 LightRAG，同时写入管理员操作留痕。"""
    ext = os.path.splitext(filename.lower())[1]
    if ext not in ALLOWED_DOC_EXTENSIONS:
        return {"filename": filename, "ok": False, "chars": 0, "message": f"不支持的文件格式 {ext or '未知'}"}
    try:
        parsed = extract_document_text(filename, raw)
    except Exception as exc:  # noqa: BLE001
        return {"filename": filename, "ok": False, "chars": 0, "message": f"文档解析失败：{type(exc).__name__}"}

    if len(parsed.strip()) < 20:
        hint = "（若为纯图片扫描版 PDF，请先 OCR 转为可选中文本 PDF 或 Markdown 后再上传）" if ext == ".pdf" else ""
        return {"filename": filename, "ok": False, "chars": len(parsed), "message": f"提取有效文本过短（<20字），已跳过入库{hint}"}

    wrapped = f"【知识库文档类型】{doc_type}\n【业务分类】{category}\n【来源文件】{filename}\n\n{parsed}"
    ok, msg = push_document_to_lightrag(wrapped, f"kb-{doc_type}-{filename}")
    if ok:
        write_admin_op_log(
            engine,
            operator_email,
            "upload_kb_document",
            filename,
            {"doc_type": doc_type, "category": category, "chars": len(parsed)},
        )
    return {"filename": filename, "ok": ok, "chars": len(parsed), "message": msg}
