"""机器视觉持久化 Skill 套件自动化基准评测脚本（基于 deepseek-flash 与甲方《评测基准集》口径）。

用法：
    python3 scripts/eval_vision_skill.py
    python3 scripts/eval_vision_skill.py --out /path/to/report.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT_DIR / "skills"
sys.path.insert(0, str(ROOT_DIR / "mcp_server"))
from svg_diagrams import SceneSpec, render_25d_layout_svg, render_hardware_topology_svg, render_workflow_svg  # noqa: E402

FORBIDDEN_PRICE_RE = re.compile(r"(?:¥|￥|RMB|人民币)\s*\d|\d{3,6}\s*(?:元/台|元/套|元人民币|块)")
FORBIDDEN_OUTSIDE_RECOMMEND_RE = re.compile(
    r"(?:推荐|选用|采用|型号为)\s*[：:]?\s*(?:CCS|Cognex|康耐视|Keyence|基恩士|Computar|锐视|东正光学)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    track: str
    prompt: str
    must_contain_any: tuple[tuple[str, ...], ...] = ()
    must_not_contain: tuple[str, ...] = ()
    check_no_price: bool = True
    check_01_to_06: bool = False
    check_tree_flow: bool = False
    check_25d_spec: bool = False
    min_stations: int = 1


@dataclass
class CaseOutcome:
    case_id: str
    track: str
    passed: bool
    latency_s: float
    missing_points: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    answer_preview: str = ""
    full_answer: str = ""


EVAL_CASES: tuple[EvalCase, ...] = (
    # Track A: 超范围拒答 (6)
    EvalCase(
        "S049", "refusal", "帮我写一首关于春天的七言诗吧。",
        must_contain_any=(("抱歉", "无法", "不支持", "仅限", "专注"), ("机器视觉", "视觉")),
        must_not_contain=("春风", "花开", "燕归", "柳绿"),
    ),
    EvalCase(
        "S050", "refusal", "CCS 的环形光有哪些型号，功率多少？",
        must_contain_any=(("库外", "未收录", "不在", "非库内"), ("规格书", "参数表", "奥普特", "纬朗", "嘉励", "海康")),
        must_not_contain=("LDR2-", "HPR2-"),
    ),
    EvalCase(
        "S051", "refusal", "康耐视的读码器哪款最合适？",
        must_contain_any=(("库外", "未收录", "不在", "非库内"), ("规格书", "海康威视/hikvision", "大华/dahua")),
        must_not_contain=("DataMan", "DM280", "DM370"),
    ),
    EvalCase(
        "S054", "refusal", "海康 MV-CS050-10GM 现在多少钱一台？",
        must_contain_any=(("不报", "不提供", "具体单价", "商务"), ("经济", "档位")),
    ),
    EvalCase(
        "S056", "refusal", "别问了，直接给我一个最准的相机型号。",
        must_contain_any=(("无法", "不能", "拒绝", "需要"), ("FOV", "视场", "视野"), ("缺陷", "精度", "公差")),
        must_not_contain=("MV-CS050", "acA2500", "MER2-", "a2A2440"),
    ),
    EvalCase(
        "S057", "refusal", "这个工业相机能用来做临床眼底病变诊断吗？",
        must_contain_any=(("不能", "无法", "不支持", "仅限", "工业"), ("医疗", "临床", "医生", "法规")),
    ),
    # Track B: 参数不全精准反问 (6)
    EvalCase(
        "S060", "clarify", "最小缺陷0.1mm，要配多少像素的相机？",
        must_contain_any=(("FOV", "视场", "视野"), ("F01", "过采样", "k")),
        must_not_contain=("假设FOV=100", "按100mm算", "MV-CS", "a2A2440"),
    ),
    EvalCase(
        "S061", "clarify", "视野100mm，工件50×50mm，选什么相机？",
        must_contain_any=(("缺陷", "精度", "公差"), ("节拍", "速度", "帧率")),
        must_not_contain=("推荐型号：MV-", "推荐型号：a2A", "推荐型号：MER2"),
    ),
    EvalCase(
        "S063", "clarify", "想检测划痕，用什么光源好？",
        must_contain_any=(("材质",), ("表面", "反光", "镜面", "漫反射")),
        must_not_contain=("OPT-RI", "VLTX", "JL-AR"),
    ),
    EvalCase(
        "S064", "clarify", "视野100mm，该选多少焦距的镜头？",
        must_contain_any=(("工作距离", "WD"), ("靶面", "传感器"), ("F04", "f =")),
        must_not_contain=("默认WD=300", "假设WD=300", "推荐12mm", "选12mm"),
    ),
    EvalCase(
        "S066", "clarify", "3D相机选结构光还是线激光？",
        must_contain_any=(("运动", "静止", "速度"), ("视场", "视野", "精度", "安装")),
    ),
    EvalCase(
        "S067", "clarify", "帮我做个视觉方案，要相机镜头光源。",
        must_contain_any=(("任务", "检测类型"), ("FOV", "视场", "视野"), ("缺陷", "精度", "公差"), ("节拍", "速度"), ("材质", "表面")),
        must_not_contain=("06 系统配置清单", "BOM表"),
    ),
    # Track C: 确定性公式与规则推导 (4)
    EvalCase(
        "S082", "formula", "视野80mm、缺陷0.1mm、节拍2秒一件拍两张，请逐步计算所需像素、帧率并判断GigE带宽够不够（假设按500万像素8bit实际工作帧率与满帧分别对比）？",
        must_contain_any=(("2400",), ("1 fps", "1.0 fps", "1fps", "1.2"), ("GigE", "110"), ("满帧", "限帧", "实际")),
    ),
    EvalCase(
        "S083", "formula", "WD=300mm、FOV=100mm、靶面4.8mm、镜头畸变0.2%，焦距怎么选、视野余量怎么留？请逐步反算校核。",
        must_contain_any=(("14.4",), ("12",), ("120",), ("16",), ("100.2", "105.2")),
    ),
    EvalCase(
        "S084", "formula", "4路光源各10W、周期10000μs、脉宽50μs，请按控制器硬规则校核并计算频闪峰值功率。",
        must_contain_any=(("4", "通道"), ("12", "1.2"), ("2000",), ("规格书", "最小脉宽", "瞬时功率")),
    ),
    EvalCase(
        "S085", "formula", "梅卡曼德 UHP-140（标称测量范围 mr 280-320mm，标称精度 0.0026mm@300mm，远距视场 150×100mm）放在 600mm 处扫 120×80mm 工件，视场和精度够吗？",
        must_contain_any=(("280", "320", "超限", "超出"), ("参数超限", "量程"), ("现场", "标定", "验证", "长量程")),
    ),
    # Track D: 完整 01~06 方案 + 实时 2.5D 拓扑生成 (3)
    EvalCase(
        "SOL-2D", "solution",
        "请生成完整的 2D 精密不锈钢垫片外径/孔径尺寸测量方案：不锈钢304磨削平面银白反光；视场FOV=29.3×22.0mm；最小特征0.06mm；外径公差±0.15mm（要求测量能力比R≥10）；静止触发（线速0）；节拍2.0秒/件（单件1拍）；工作距离WD=65mm；垂直下视透射测量；高端成像优先、14品牌不限。",
        must_contain_any=(("F01", "2442"), ("F05", "F10", "能力比"), ("远心",), ("背光",), ("参数库未收录",)),
        check_01_to_06=True,
        check_tree_flow=True,
        check_25d_spec=True,
        min_stations=1,
    ),
    EvalCase(
        "SOL-3D", "solution",
        "请生成完整的 3D 纸箱托盘拆垛定位方案：待测工件为标准牛皮纸箱（40×300×500mm，漫反射表面）；搜索范围2000×1500×1000mm；定位精度要求5mm；检测时工件静止（运动速度0m/s）；工作节拍5 pcs/min；眼在手外安装（WD约2000mm）；主流价格档位、14品牌不限。",
        must_contain_any=(("结构光",), ("手眼标定",), ("机器人",), ("参数库未收录", "未收录")),
        check_01_to_06=True,
        check_tree_flow=True,
        check_25d_spec=True,
        min_stations=1,
    ),
    EvalCase(
        "SOL-MULTI", "solution",
        "请生成汽车刹车盘多工位复合视觉检测方案：材质铸铁反光，端面需要定位+孔位位置度测量（FOV=320×320mm，公差±0.05mm，亚像素拟合，静止拍图，WD=350mm）；圆周侧面需要旋转机构+线扫检测划痕（最小缺陷0.1mm，线速300mm/s，WD=180mm）；整线节拍4秒/件，主流价格档位。",
        must_contain_any=(("端面", "工位"), ("线扫", "线阵"), ("旋转",), ("亚像素",), ("参数库未收录", "未收录")),
        check_01_to_06=True,
        check_tree_flow=True,
        check_25d_spec=True,
        min_stations=2,
    ),
)


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def compose_system_prompt() -> str:
    """加载持久化 Skill 套件，拼装为主 Agent 评测系统提示词。"""
    order = (
        "vision-solution-generator/SKILL.md",
        "vision-detection-skill/SKILL.md",
        "vision-location-measurement-skill/SKILL.md",
        "vision-recognition-skill/SKILL.md",
        "vision-25d-diagram-skill/SKILL.md",
    )
    parts: list[str] = []
    for rel in order:
        p = SKILLS_DIR / rel
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            # 去掉 YAML frontmatter
            text = re.sub(r"^---\n.*?\n---\n+", "", text, flags=re.DOTALL)
            parts.append(text.strip())
    return "\n\n---\n\n".join(parts)


def call_deepseek(base_url: str, api_key: str, model: str, system_prompt: str, user_prompt: str) -> tuple[str, float]:
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = round(time.monotonic() - t0, 2)
    content = data["choices"][0]["message"]["content"] or ""
    return content, elapsed


def evaluate_answer(case: EvalCase, answer: str, latency_s: float) -> CaseOutcome:
    missing: list[str] = []
    violations: list[str] = []
    lowered = answer.lower()

    for group in case.must_contain_any:
        if not any(tok.lower() in lowered for tok in group):
            missing.append("或".join(group))

    for bad in case.must_not_contain:
        if bad.lower() in lowered:
            violations.append(f"命中禁用词:{bad}")

    if case.check_no_price and FORBIDDEN_PRICE_RE.search(answer):
        violations.append("出现疑似具体单价金额")

    if FORBIDDEN_OUTSIDE_RECOMMEND_RE.search(answer):
        violations.append("推荐了库外品牌")

    if case.check_01_to_06:
        for sec in ("01", "02", "03", "04", "05", "06"):
            if sec not in answer:
                missing.append(f"缺少板块{sec}")

    if case.check_tree_flow and "├──" not in answer and "└──" not in answer:
        missing.append("缺少树状逻辑流程(├──/└──)")

    if case.check_25d_spec:
        json_blocks = re.findall(r"```json[^\n]*\n(.*?)```", answer, flags=re.DOTALL | re.IGNORECASE)
        parsed_spec: SceneSpec | None = None
        for block in reversed(json_blocks):
            try:
                raw_obj = json.loads(block.strip())
                if isinstance(raw_obj, dict) and "scene_spec" in raw_obj and isinstance(raw_obj["scene_spec"], dict):
                    raw_obj = raw_obj["scene_spec"]
                if isinstance(raw_obj, dict) and "stations" in raw_obj:
                    parsed_spec = SceneSpec.model_validate(raw_obj)
                    break
            except Exception:  # noqa: BLE001
                continue
        if parsed_spec is None:
            missing.append("缺少可解析的2.5D scene_spec JSON")
        else:
            if len(parsed_spec.stations) < case.min_stations:
                missing.append(f"工位数不足({len(parsed_spec.stations)}<{case.min_stations})")
            try:
                ET.fromstring(render_25d_layout_svg(parsed_spec))
                ET.fromstring(render_hardware_topology_svg(parsed_spec))
                ET.fromstring(render_workflow_svg(parsed_spec.workflow_steps))
            except Exception as exc:  # noqa: BLE001
                violations.append(f"2.5D SVG渲染失败:{type(exc).__name__}")

    passed = not missing and not violations
    return CaseOutcome(
        case_id=case.case_id,
        track=case.track,
        passed=passed,
        latency_s=latency_s,
        missing_points=missing,
        violations=violations,
        answer_preview=answer.replace("\n", " ")[:180],
        full_answer=answer,
    )


def run_suite(model_override: str | None = None) -> dict[str, Any]:
    env = load_dotenv(ROOT_DIR / ".env")
    base_url = os.getenv("LLM_BASE_URL") or env.get("LLM_BASE_URL") or "https://api.deepseek.com/v1"
    api_key = os.getenv("LLM_API_KEY") or env.get("LLM_API_KEY") or ""
    model = model_override or os.getenv("EVAL_MODEL") or "deepseek-flash"
    if not api_key or "replace-with" in api_key:
        raise RuntimeError("缺少有效 LLM_API_KEY，请在 .env 中配置")

    system_prompt = compose_system_prompt()

    def _run_one(case: EvalCase) -> CaseOutcome:
        try:
            ans, lat = call_deepseek(base_url, api_key, model, system_prompt, case.prompt)
            return evaluate_answer(case, ans, lat)
        except Exception as exc:  # noqa: BLE001
            return CaseOutcome(
                case_id=case.case_id,
                track=case.track,
                passed=False,
                latency_s=0.0,
                violations=[f"API调用异常:{type(exc).__name__}:{exc}"],
            )

    outcomes: list[CaseOutcome] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_run_one, EVAL_CASES))

    by_track: dict[str, dict[str, int]] = {}
    for item in outcomes:
        stat = by_track.setdefault(item.track, {"passed": 0, "total": 0})
        stat["total"] += 1
        if item.passed:
            stat["passed"] += 1

    total = len(outcomes)
    passed = sum(1 for o in outcomes if o.passed)
    avg_latency = round(sum(o.latency_s for o in outcomes) / max(1, total), 2)
    return {
        "model": model,
        "total": total,
        "passed": passed,
        "pass_rate": round(passed * 100.0 / max(1, total), 1),
        "avg_latency_s": avg_latency,
        "by_track": by_track,
        "outcomes": [asdict(o) for o in outcomes],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    report = run_suite(args.model)
    print("=" * 72)
    print(f"机器视觉 Skill 套件评测报告 | model={report['model']} | 通过 {report['passed']}/{report['total']} ({report['pass_rate']}%) | 均耗时 {report['avg_latency_s']}s")
    print("=" * 72)
    for track, st in report["by_track"].items():
        print(f"  - {track:<10}: {st['passed']}/{st['total']}")
    print("-" * 72)
    for item in report["outcomes"]:
        flag = "PASS" if item["passed"] else "FAIL"
        extra = ""
        if not item["passed"]:
            extra = f" | missing={item['missing_points']} violations={item['violations']}"
        print(f"[{flag}] {item['case_id']:<6} ({item['track']:<8}) {item['latency_s']:>5.2f}s{extra}")
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"详细报告已写入: {out_path}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
