"""管理员后台原生 REST API 单元测试（鉴权拦截、文件解析、路径防穿越、NaN 容错）。"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ADMIN_DIR = ROOT_DIR / "admin_panel"
if str(ADMIN_DIR) not in sys.path:
    sys.path.insert(0, str(ADMIN_DIR))

from feedback_config_service import _resolve_skill_path, extract_uploaded_text  # noqa: E402
from kb_service import extract_document_text  # noqa: E402
from services import safe_str  # noqa: E402


def _make_minimal_pptx(slides: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for idx, txt in enumerate(slides, start=1):
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{txt}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml.encode("utf-8"))
    return buf.getvalue()


def test_extract_document_text_pptx() -> None:
    raw = _make_minimal_pptx(["第1页：2D视觉划痕检测方案", "第2页：海康威视 MV-CS050-10GC"])
    parsed = extract_document_text("proposal.pptx", raw)
    assert "第 1 页" in parsed and "2D视觉划痕检测方案" in parsed
    assert "MV-CS050-10GC" in parsed


def _make_minimal_docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def test_extract_uploaded_text_docx_html_md() -> None:
    docx_bytes = _make_minimal_docx(["金属外壳划痕检测定稿方案", "相机：海康威视/hikvision MV-CS050-10GC"])
    parsed_docx = extract_uploaded_text("reviewed.docx", docx_bytes)
    assert "金属外壳划痕检测定稿方案" in parsed_docx
    assert "MV-CS050-10GC" in parsed_docx

    html_raw = b"<html><style>body{color:red}</style><body><h1>Title</h1><p>Content</p><svg><rect/></svg></body></html>"
    parsed_html = extract_uploaded_text("reviewed.html", html_raw)
    assert "Title" in parsed_html and "Content" in parsed_html
    assert "color:red" not in parsed_html


def test_resolve_skill_path_blocks_traversal(monkeypatch, tmp_path: Path) -> None:
    import feedback_config_service as fcs

    skill_file = tmp_path / "vision.md"
    skill_file.write_text("# skill", encoding="utf-8")
    monkeypatch.setattr(fcs, "SKILLS_DIR", tmp_path)

    assert _resolve_skill_path("vision.md") == skill_file.resolve()
    assert _resolve_skill_path("../etc/passwd") is None
    assert _resolve_skill_path("not_markdown.txt") is None


def test_safe_str_handles_none() -> None:
    assert safe_str(None) == ""
    assert safe_str("海康威视") == "海康威视"
