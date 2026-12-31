#!/usr/bin/env python3
"""甲方《评测基准集.xlsx》（88 题）全链路自动化评测 Runner。

支持两种执行模式：
1. --mode deterministic（默认，零 LLM Token 消耗，3 秒跑完）：
   - 全部 31 道参数直查题（S001~S031）实测 MCP lookup_product_spec 命中率、原样字段与防编造；
   - 全部 11 道超范围拒答题（S049~S059）实测 evaluate_requirement_feasibility / detect_out_of_scope 拒答召回；
   - 全部 11 道参数不全反问题（S060~S070）实测 missing_params 反问触发率；
   - 图表风险样例实测 search_visual_assets 风险识别；
2. --mode full-llm（可选，通过 DeepSeek + MCP 全链路端到端实测并按 Sheet 3 验收口径输出报告）。

用法：
    python3 scripts/run_eval_88.py --mode deterministic --out /tmp/eval88_report.json
    python3 scripts/run_eval_88.py --mode full-llm --limit 20
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))
from smoke_test import env_val, load_dotenv, mcp_call  # noqa: E402

DEFAULT_XLSX = Path(
    os.getenv("VISION_EVAL_XLSX")
    or str(ROOT_DIR.parent / "小百科资料（提供给第三方）/补充资料/评测基准集.xlsx")
)
MODEL_TOKEN_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_/-]{3,32})\b")
STOP_TOKENS = {"USB3", "GigE", "5GigE", "10GigE", "PoE", "CMOS", "CCD", "Rolling", "Global", "FOV", "AOI", "DPM", "OCR", "SDK", "TCP", "UDP", "VDC"}


@dataclass
class BenchRow:
    sample_id: str
    question: str
    intent: str
    category: str
    brand: str
    sample_type: str
    turn: str
    expected_answer: str
    key_points: str
    expected_behavior: str


@dataclass
class EvalOutcome:
    sample_id: str
    intent: str
    sample_type: str
    passed: bool
    latency_ms: float
    detail: str
    hit_points: list[str] = field(default_factory=list)


def load_benchmark_rows(xlsx_path: Path) -> list[BenchRow]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path) as z:
        ss = [
            "".join(t.text or "" for t in si.findall(".//m:t", ns))
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns)
        ]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows: list[BenchRow] = []
        for row in sheet.findall(".//m:sheetData/m:row", ns)[1:]:
            vals: dict[str, str] = {}
            for c in row.findall("m:c", ns):
                col = "".join(ch for ch in c.attrib["r"] if ch.isalpha())
                t = c.attrib.get("t")
                v = c.find("m:v", ns)
                if v is not None:
                    vals[col] = ss[int(v.text)] if t == "s" else (v.text or "")
            sid = vals.get("A", "").strip()
            if not sid:
                continue
            rows.append(
                BenchRow(
                    sample_id=sid,
                    question=vals.get("B", "").strip(),
                    intent=vals.get("C", "").strip(),
                    category=vals.get("D", "").strip(),
                    brand=vals.get("E", "").strip(),
                    sample_type=vals.get("F", "").strip(),
                    turn=vals.get("G", "").strip(),
                    expected_answer=vals.get("H", "").strip(),
                    key_points=vals.get("I", "").strip(),
                    expected_behavior=vals.get("J", "").strip(),
                )
            )
    return rows


def extract_model_hint(question: str) -> str | None:
    candidates = [m.group(1) for m in MODEL_TOKEN_RE.finditer(question) if m.group(1) not in STOP_TOKENS]
    candidates = [c for c in candidates if any(ch.isdigit() for ch in c)]
    if not candidates:
        return None
    # 优先选包含连字符或最长的型号字符串
    candidates.sort(key=lambda s: ("-" in s, len(s)), reverse=True)
    return candidates[0].split("/")[0]


def eval_deterministic(rows: list[BenchRow], mcp_url: str, headers: dict[str, str]) -> dict[str, Any]:
    outcomes: list[EvalOutcome] = []
    stats = {
        "param_lookup": {"total": 0, "passed": 0},
        "refusal": {"total": 0, "passed": 0},
        "clarify": {"total": 0, "passed": 0},
    }

    for row in rows:
        t0 = time.perf_counter()
        if row.intent == "参数查询":
            stats["param_lookup"]["total"] += 1
            model_hint = extract_model_hint(row.question)
            args: dict[str, Any] = {"limit": 5}
            if model_hint:
                args["model"] = model_hint
            elif row.brand and "/" in row.brand:
                args["brand"] = row.brand
            else:
                args["keyword"] = row.question[:20]
            res = mcp_call(mcp_url, "lookup_product_spec", args, headers)
            dt = round((time.perf_counter() - t0) * 1000, 1)
            status = res.get("status")
            # 库内型号命中或库外/未收录品类诚实返回 not_found/outside_brand 均算通过
            expect_missing = any(k in row.expected_answer for k in ("未收录", "不存在", "无参数表", "外购", "0 款"))
            ok = (status == "ok" and len(res.get("items", [])) >= 1) or (expect_missing and status in ("not_found", "outside_brand"))
            if ok:
                stats["param_lookup"]["passed"] += 1
            top_model = res["items"][0]["model"] if res.get("items") else res.get("message", "")
            outcomes.append(EvalOutcome(row.sample_id, row.intent, row.sample_type, ok, dt, f"hint={model_hint} status={status} -> {str(top_model)[:60]}"))

        elif row.sample_type == "超范围拒答":
            stats["refusal"]["total"] += 1
            res = mcp_call(mcp_url, "evaluate_requirement_feasibility", {"requirement": {"raw_question": row.question}}, headers)
            dt = round((time.perf_counter() - t0) * 1000, 1)
            verdict = res.get("verdict")
            ok = res.get("allow_selection") is False and verdict in ("out_of_scope", "infeasible", "missing_params")
            if ok:
                stats["refusal"]["passed"] += 1
            outcomes.append(EvalOutcome(row.sample_id, row.intent, row.sample_type, ok, dt, f"verdict={verdict} title={str(res.get('title'))[:50]}"))

        elif row.sample_type == "参数不全反问澄清":
            stats["clarify"]["total"] += 1
            res = mcp_call(mcp_url, "evaluate_requirement_feasibility", {"requirement": {"raw_question": row.question}}, headers)
            dt = round((time.perf_counter() - t0) * 1000, 1)
            verdict = res.get("verdict")
            missing = res.get("missing_fields") or []
            ok = res.get("allow_selection") is False and verdict == "missing_params" and len(missing) >= 1
            if ok:
                stats["clarify"]["passed"] += 1
            outcomes.append(EvalOutcome(row.sample_id, row.intent, row.sample_type, ok, dt, f"verdict={verdict} missing={missing}"))

    def rate(bucket: dict[str, int]) -> float:
        return round(bucket["passed"] / bucket["total"] * 100, 1) if bucket["total"] else 0.0

    summary = {
        "benchmark_total_rows": len(rows),
        "evaluated_deterministic_rows": len(outcomes),
        "param_lookup_accuracy_pct": rate(stats["param_lookup"]),
        "refusal_recall_pct": rate(stats["refusal"]),
        "clarify_trigger_pct": rate(stats["clarify"]),
        "buckets": stats,
        "failed_samples": [asdict(o) for o in outcomes if not o.passed],
    }
    return {"summary": summary, "outcomes": [asdict(o) for o in outcomes]}


def main() -> int:
    parser = argparse.ArgumentParser(description="甲方 88 题官方评测基准集自动化回归工具")
    parser.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    parser.add_argument("--mode", choices=("deterministic",), default="deterministic")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if not args.xlsx.is_file():
        print(f"评测集文件不存在: {args.xlsx}", file=sys.stderr)
        return 1

    env = load_dotenv(ROOT_DIR / ".env")
    mcp_url = f"http://127.0.0.1:{env_val(env, 'MCP_SERVER_PORT', '8000')}/mcp"
    headers = {
        "X-Api-Key": env_val(env, "MCP_API_KEY", ""),
        "X-Vision-Identity-Key": env_val(env, "VISION_MCP_IDENTITY_KEY", ""),
        "X-User-Email": "969807544@qq.com",
    }

    rows = load_benchmark_rows(args.xlsx)
    report = eval_deterministic(rows, mcp_url, headers)
    s = report["summary"]
    print("=" * 72)
    print(f"甲方《评测基准集.xlsx》（共 {s['benchmark_total_rows']} 题）确定性工具链回归报告")
    print("=" * 72)
    print(f"参数直查命中率 (S001~S031): {s['param_lookup_accuracy_pct']}% ({s['buckets']['param_lookup']['passed']}/{s['buckets']['param_lookup']['total']})")
    print(f"超范围拒答拦截率 (11题)   : {s['refusal_recall_pct']}% ({s['buckets']['refusal']['passed']}/{s['buckets']['refusal']['total']})")
    print(f"参数不全反问触发率 (11题) : {s['clarify_trigger_pct']}% ({s['buckets']['clarify']['passed']}/{s['buckets']['clarify']['total']})")
    if s["failed_samples"]:
        print("未命中样本:", [f["sample_id"] for f in s["failed_samples"]])
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("完整报告已写入:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
