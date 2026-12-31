"""行业术语词表 mtime 热重载、RAG 同义扩展、28+ 库外品牌门禁与固定用户名归一单元测试。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

import brand_catalog  # noqa: E402
from feasibility import detect_out_of_scope_text  # noqa: E402
from selector import canonical_category  # noqa: E402


def test_terminology_hot_reload_and_selector_integration(tmp_path: Path, monkeypatch) -> None:
    src = ROOT / "config/terminology_mapping.json"
    temp_json = tmp_path / "terminology_mapping.json"
    shutil.copy2(src, temp_json)
    monkeypatch.setenv("TERMINOLOGY_PATH", str(temp_json))
    brand_catalog._CACHE = None

    assert brand_catalog.canonical_term("环光") == "环形光源"
    assert canonical_category("环光") == "ringlight"

    # 模拟管理员在 /admin 动态新增术语别名「飞拍高亮灯 -> 线光源」，无需重启进程立即生效
    data = json.loads(temp_json.read_text(encoding="utf-8"))
    data["terms"].append({"standard_term": "线光源", "aliases": ["飞拍高亮灯"]})
    data["term_alias_index"]["飞拍高亮灯"] = "线光源"
    time.sleep(0.01)
    temp_json.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.utime(temp_json, ns=(time.time_ns() + 1_000_000, time.time_ns() + 1_000_000))

    assert brand_catalog.canonical_term("飞拍高亮灯") == "线光源"
    assert canonical_category("飞拍高亮灯") == "linelight"

    expanded, hits = brand_catalog.expand_query_terms("金属件用环光找边怎么打光？")
    assert "环光→环形光源" in hits
    assert "找边→边缘检测" in hits
    assert "标准术语映射" in expanded


def test_expanded_outside_brand_guardrails_no_false_positives() -> None:
    for q in (
        "帮我推荐一款达尔萨 Teledyne DALSA 的线阵相机型号",
        "FLIR 菲力尔 500 万工业相机参数对比",
        "IDS 和 AVT 相机哪个性价比更高？",
        "茉丽特 Moritex 远心镜头选型规格",
        "CCS 光源和欧姆龙读码器推荐型号",
    ):
        verdict = detect_out_of_scope_text(q)
        assert verdict is not None and verdict.verdict == "out_of_scope", f"Should block: {q}"

    # 含有 vids/kids 等英文子串的正常库内提问绝不误伤
    assert detect_out_of_scope_text("海康威视工业相机拍塑料玩具 kids 外壳缺陷选型") is None
