"""管理员报价库模板导出与 Excel(.xlsx)/CSV 批量预检导入模块（零外部重依赖，单文件 <= 260 行）。

特性：
- 导出 Excel/WPS 兼容的 UTF-8-BOM 标准报价模板（.csv，零中文乱码）；
- 原生支持 .xlsx（纯标准库 zipfile + XML 解析）与 .csv（UTF-8-BOM / UTF-8 / GBK）批量上传；
- dry_run=True 预检模式：逐行校验型号是否存在于 vision.v_catalog、单价/数量段/日期合法性、批内与库内日期+数量段重叠冲突；
- dry_run=False 原子提交：单事务批量入库 vision.product_price 并写 admin_operation_logs 操作留痕。
"""

from __future__ import annotations

import csv
import io
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Engine, text

TEMPLATE_HEADERS = [
    "model_raw", "unit_price", "currency", "customer_ref", "price_version",
    "min_qty", "max_qty", "valid_from", "valid_to", "tax_included", "tax_rate", "evidence",
]
TEMPLATE_ZH_HEADERS = [
    "精确型号（必填）", "含税/未税单价（必填）", "币种(CNY/USD/EUR)", "客户口径(默认default)",
    "报价版本(如2026Q1)", "最小数量(默认1)", "最大数量(留空不限)", "生效日期(YYYY-MM-DD)",
    "失效日期(留空长期)", "是否含税(TRUE/FALSE)", "税率(默认0.13)", "报价依据说明",
]
XLSX_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def generate_pricing_template_csv() -> bytes:
    """生成可直接用 Excel / WPS 打开编辑的 UTF-8-BOM 标准报价导入模板。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(TEMPLATE_HEADERS)
    writer.writerow(TEMPLATE_ZH_HEADERS)
    writer.writerow([
        "MV-CS050-10GM", "2680", "CNY", "default", "2026Q1",
        "1", "9", "2026-01-01", "2026-12-31", "TRUE", "0.13", "示例行：导入前请替换为真实报价",
    ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _parse_bool(val: Any, default: bool = True) -> bool:
    if val is None or str(val).strip() == "":
        return default
    return str(val).strip().lower() in ("true", "1", "yes", "y", "是", "含税")


def _parse_iso_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, date):
        return val
    s = str(val).strip().replace("/", "-")
    if not s:
        return None
    # 兼容 Excel 序列日期数字（如 46023 -> 2026-01-01）
    if s.isdigit() and 30000 <= int(s) <= 80000:
        return date(1899, 12, 30) + timedelta(days=int(s))
    return date.fromisoformat(s[:10])


def _col_index(cell_ref: str) -> int:
    col = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in col:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _read_xlsx_rows(raw_bytes: bytes) -> list[list[str]]:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root_ss = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.findall(".//m:t", XLSX_NS)) for si in root_ss.findall("m:si", XLSX_NS)]
        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            candidates = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not candidates:
                return []
            sheet_name = candidates[0]
        sheet = ET.fromstring(zf.read(sheet_name))
        table: list[list[str]] = []
        for row_el in sheet.findall(".//m:sheetData/m:row", XLSX_NS):
            cells: dict[int, str] = {}
            for c_el in row_el.findall("m:c", XLSX_NS):
                ci = _col_index(c_el.attrib.get("r", "A1"))
                ctype = c_el.attrib.get("t", "")
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.findall(".//m:t", XLSX_NS))
                else:
                    v_el = c_el.find("m:v", XLSX_NS)
                    raw_v = v_el.text if v_el is not None and v_el.text is not None else ""
                    val = shared[int(raw_v)] if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared) else raw_v
                cells[ci] = val.strip()
            if cells:
                width = max(cells.keys()) + 1
                table.append([cells.get(i, "") for i in range(width)])
        return table


def parse_batch_rows(filename: str, raw_bytes: bytes) -> list[dict[str, Any]]:
    """解析 .xlsx 或 .csv 上传文件为统一字典行列表（保留原始行号 _row）。"""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "xlsx":
        raw_rows = _read_xlsx_rows(raw_bytes)
        if not raw_rows:
            return []
        headers = [str(c).strip() for c in raw_rows[0]]
        start = 2 if len(raw_rows) > 1 and str(raw_rows[1][0]).startswith("精确型号") else 1
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(raw_rows[start:], start=start + 1):
            if not any(str(c).strip() for c in row):
                continue
            item = {headers[i]: row[i] if i < len(row) else "" for i in range(len(headers)) if headers[i]}
            item["_row"] = idx
            out.append(item)
        return out

    text_body = ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text_body = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    reader = csv.DictReader(io.StringIO(text_body))
    rows: list[dict[str, Any]] = []
    for idx, row in enumerate(reader, start=2):
        if str(row.get("model_raw") or "").startswith("精确型号"):
            continue
        if not any(str(v or "").strip() for v in row.values()):
            continue
        item = {str(k).strip(): v for k, v in row.items() if k}
        item["_row"] = idx
        rows.append(item)
    return rows


def _ranges_overlap(a_start: Any, a_end: Any, b_start: Any, b_end: Any) -> bool:
    if a_end is not None and b_start is not None and a_end < b_start:
        return False
    if b_end is not None and a_start is not None and b_end < a_start:
        return False
    return True


def _validate_single_row(raw: dict[str, Any], variant_map: dict[str, dict[str, str]]) -> tuple[dict[str, Any] | None, str | None]:
    row_no = raw.get("_row", "?")
    model = str(raw.get("model_raw") or "").strip()
    if not model:
        return None, f"第 {row_no} 行：缺少 model_raw（精确型号）"
    matched = variant_map.get(model.lower())
    if not matched:
        return None, f"第 {row_no} 行：型号「{model}」不在已审核参数库 vision.v_catalog 中"
    try:
        price = float(str(raw.get("unit_price", "")).strip())
        if price < 0:
            raise ValueError
    except ValueError:
        return None, f"第 {row_no} 行：unit_price 必须为非负数值"
    try:
        min_qty = int(float(str(raw.get("min_qty") or 1).strip()))
        max_qty_raw = str(raw.get("max_qty") or "").strip()
        max_qty = int(float(max_qty_raw)) if max_qty_raw else None
        if min_qty < 1 or (max_qty is not None and max_qty < min_qty):
            raise ValueError
    except ValueError:
        return None, f"第 {row_no} 行：数量段 min_qty / max_qty 非法"
    try:
        vf = _parse_iso_date(raw.get("valid_from"))
        vt = _parse_iso_date(raw.get("valid_to"))
        if vf is None or (vt is not None and vt < vf):
            raise ValueError
    except ValueError:
        return None, f"第 {row_no} 行：生效/失效日期格式非法（需 YYYY-MM-DD 且 valid_to >= valid_from）"
    currency = (str(raw.get("currency") or "CNY").strip().upper() or "CNY")[:3]
    tax_included = _parse_bool(raw.get("tax_included"), default=True)
    tax_raw = str(raw.get("tax_rate") or "").strip()
    tax_rate = float(tax_raw) if tax_raw else (0.13 if tax_included else 0.0)
    return {
        "_row": row_no,
        "variant_id": matched["variant_id"],
        "brand": matched["brand"],
        "model_raw": matched["model_raw"],
        "customer_ref": str(raw.get("customer_ref") or "default").strip() or "default",
        "price_version": str(raw.get("price_version") or "2026Q1").strip() or "2026Q1",
        "unit_price": round(price, 4),
        "currency": currency,
        "tax_included": tax_included,
        "tax_rate": tax_rate,
        "min_qty": min_qty,
        "max_qty": max_qty,
        "valid_from": vf,
        "valid_to": vt,
        "evidence": str(raw.get("evidence") or "批量导入报价单").strip()[:480],
    }, None


def preview_or_import_pricing_batch(
    engine: Engine,
    operator: str,
    filename: str,
    raw_bytes: bytes,
    dry_run: bool = True,
) -> dict[str, Any]:
    """批量预检（dry_run=True）或事务原子导入（dry_run=False）报价单。"""
    parsed = parse_batch_rows(filename, raw_bytes)
    if not parsed:
        return {"ok": False, "message": "文件中未解析到有效数据行，请检查模板格式", "total_rows": 0, "valid_count": 0, "error_count": 0, "preview": [], "errors": []}

    models = sorted({str(r.get("model_raw") or "").strip().lower() for r in parsed if str(r.get("model_raw") or "").strip()})
    variant_map: dict[str, dict[str, str]] = {}
    existing_ranges: dict[tuple[Any, ...], list[tuple[date, date | None, int, int | None]]] = {}
    with engine.connect() as conn:
        for row in conn.execute(
            text("SELECT variant_id, model_raw, name_zh || '/' || name_en AS brand FROM vision.v_catalog WHERE lower(model_raw) = ANY(:models)"),
            {"models": models},
        ).mappings():
            variant_map[str(row["model_raw"]).lower()] = {
                "variant_id": str(row["variant_id"]),
                "model_raw": str(row["model_raw"]),
                "brand": str(row["brand"]),
            }
        vids = [v["variant_id"] for v in variant_map.values()]
        if vids:
            for row in conn.execute(
                text(
                    "SELECT variant_id, customer_ref, price_version, currency, tax_included, valid_from, valid_to, min_qty, max_qty "
                    "FROM vision.product_price WHERE status = 'approved' AND variant_id = ANY(:vids)"
                ),
                {"vids": vids},
            ).mappings():
                key = (str(row["variant_id"]), row["customer_ref"], row["price_version"], row["currency"], bool(row["tax_included"]))
                existing_ranges.setdefault(key, []).append((row["valid_from"], row["valid_to"], int(row["min_qty"]), row["max_qty"]))

    valid_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_ranges: dict[tuple[Any, ...], list[tuple[date, date | None, int, int | None]]] = {k: list(v) for k, v in existing_ranges.items()}

    for raw in parsed:
        item, err_msg = _validate_single_row(raw, variant_map)
        if err_msg or item is None:
            errors.append(err_msg or "未知校验错误")
            continue
        key = (item["variant_id"], item["customer_ref"], item["price_version"], item["currency"], item["tax_included"])
        conflict = any(
            _ranges_overlap(item["valid_from"], item["valid_to"], ef, et)
            and _ranges_overlap(item["min_qty"], item["max_qty"], emn, emx)
            for ef, et, emn, emx in seen_ranges.get(key, [])
        )
        if conflict:
            errors.append(f"第 {item['_row']} 行：型号「{item['model_raw']}」日期或阶梯数量段与已有/批内记录重叠")
            continue
        seen_ranges.setdefault(key, []).append((item["valid_from"], item["valid_to"], item["min_qty"], item["max_qty"]))
        valid_rows.append(item)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "message": f"预检完成：共 {len(parsed)} 行，可导入 {len(valid_rows)} 行，异常/冲突 {len(errors)} 行",
            "total_rows": len(parsed),
            "valid_count": len(valid_rows),
            "error_count": len(errors),
            "preview": [
                {**{k: v for k, v in r.items() if k not in ("valid_from", "valid_to")}, "valid_from": str(r["valid_from"]), "valid_to": str(r["valid_to"]) if r["valid_to"] else ""}
                for r in valid_rows[:30]
            ],
            "errors": errors[:50],
        }

    if not valid_rows:
        return {"ok": False, "dry_run": False, "message": "无合法可导入行，已取消入库", "imported_count": 0, "error_count": len(errors), "errors": errors[:50]}

    with engine.begin() as conn:
        for r in valid_rows:
            pid = f"pr_{uuid.uuid4().hex[:12]}"
            conn.execute(
                text(
                    "INSERT INTO vision.product_price ("
                    "price_id, variant_id, customer_ref, price_version, unit_price, currency, "
                    "tax_included, tax_rate, unit, min_qty, max_qty, valid_from, valid_to, status, evidence"
                    ") VALUES ("
                    ":pid, :vid, :cref, :ver, :price, :cur, :tax_inc, :tax_r, '台', :minq, :maxq, :vf, :vt, 'approved', :ev)"
                ),
                {
                    "pid": pid, "vid": r["variant_id"], "cref": r["customer_ref"], "ver": r["price_version"],
                    "price": r["unit_price"], "cur": r["currency"], "tax_inc": r["tax_included"],
                    "tax_r": r["tax_rate"], "minq": r["min_qty"], "maxq": r["max_qty"],
                    "vf": r["valid_from"], "vt": r["valid_to"], "ev": r["evidence"],
                },
            )
    from auth import write_admin_op_log

    write_admin_op_log(engine, operator, "batch_import_prices", filename, {"imported": len(valid_rows), "errors": len(errors)})
    return {
        "ok": True,
        "dry_run": False,
        "message": f"批量导入成功：已入库并生效 {len(valid_rows)} 条报价（跳过冲突/异常 {len(errors)} 条）",
        "imported_count": len(valid_rows),
        "error_count": len(errors),
        "errors": errors[:50],
    }
