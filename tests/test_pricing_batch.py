"""管理员报价批量模板导出、Excel/CSV 解析与冲突校验单元测试。"""

from __future__ import annotations

import io
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "admin_panel"))

from pricing_batch import (  # noqa: E402
    _ranges_overlap,
    _validate_single_row,
    generate_pricing_template_csv,
    parse_batch_rows,
)


def _build_minimal_xlsx(rows: list[list[str]]) -> bytes:
    """构造最小标准 .xlsx（纯标准库，无外部依赖）用于测试原生 XML 解析器。"""
    sheet_rows = []
    for r_idx, vals in enumerate(rows, start=1):
        cells = []
        for c_idx, v in enumerate(vals):
            col = chr(ord("A") + c_idx)
            cells.append(f'<c r="{col}{r_idx}" t="inlineStr"><is><t>{v}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_template_csv_and_parse_roundtrip() -> None:
    raw = generate_pricing_template_csv()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM 防 Excel 中文乱码
    rows = parse_batch_rows("vision_pricing_template.csv", raw)
    assert len(rows) == 1
    assert rows[0]["model_raw"] == "MV-CS050-10GM"
    assert rows[0]["unit_price"] == "2680"


def test_parse_xlsx_with_excel_serial_date() -> None:
    xlsx = _build_minimal_xlsx([
        ["model_raw", "unit_price", "valid_from", "min_qty", "max_qty"],
        ["MV-CS050-10GM", "2999.5", "46023", "1", "10"],  # 46023 == 2026-01-01
    ])
    rows = parse_batch_rows("quotes.xlsx", xlsx)
    assert len(rows) == 1
    vmap = {"mv-cs050-10gm": {"variant_id": "v1", "brand": "海康威视/hikvision", "model_raw": "MV-CS050-10GM"}}
    item, err = _validate_single_row(rows[0], vmap)
    assert err is None and item is not None
    assert item["valid_from"] == date(2026, 1, 1)
    assert item["unit_price"] == 2999.5


def test_validate_rejects_unknown_model_and_bad_ranges() -> None:
    vmap = {"mv-cs050-10gm": {"variant_id": "v1", "brand": "海康威视/hikvision", "model_raw": "MV-CS050-10GM"}}
    _, err_unknown = _validate_single_row({"_row": 2, "model_raw": "FAKE-999", "unit_price": "100", "valid_from": "2026-01-01"}, vmap)
    assert err_unknown and "不在已审核参数库" in err_unknown

    _, err_neg = _validate_single_row({"_row": 3, "model_raw": "MV-CS050-10GM", "unit_price": "-5", "valid_from": "2026-01-01"}, vmap)
    assert err_neg and "非负数值" in err_neg

    _, err_qty = _validate_single_row({"_row": 4, "model_raw": "MV-CS050-10GM", "unit_price": "100", "min_qty": "10", "max_qty": "5", "valid_from": "2026-01-01"}, vmap)
    assert err_qty and "数量段" in err_qty

    assert _ranges_overlap(date(2026, 1, 1), date(2026, 6, 30), date(2026, 6, 1), None) is True
    assert _ranges_overlap(date(2026, 1, 1), date(2026, 3, 31), date(2026, 4, 1), date(2026, 12, 31)) is False
