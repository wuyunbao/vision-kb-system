"""合并前的品牌一致性及选型补答回归。"""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from mcp_server import brand_config, selector
from mcp_server.selection_contracts import Dependency, Solution
from mcp_server.selection_history import Correction, Turn, _apply
from rag_service.brands import BrandConfigError, load_brands
from test_selection_closure import EXEMPT, GUESS, MANDATORY, presence
from test_selection_history import scoped
from test_selection_requirements import BASE, SRC, fact, sample
from test_selection_scope_review import check, submit


@pytest.mark.parametrize("marker", ["-", "[null]", "参数库未收录"])
@pytest.mark.parametrize("wire", [False, True])
def test_output_reference(marker: str, wire: bool) -> None:
    p, decision = sample("plane", "presence", features=("compound",),
                         common=BASE + (fact("localization_output", "需要"),),
                         inputs={"plane": (fact("search"), fact("datum"), fact("accuracy", .2, "mm")),
                                 "presence": MANDATORY})
    upstream, target = p.tasks
    upstream = upstream.model_copy(update={"outputs": (marker, "X/Y")})

    def plan(output: str | None) -> Solution:
        links = () if not output else (Dependency(upstream_task_id="plane", output=output, basis=SRC),)
        downstream = target.model_copy(update={"dependencies": links})
        draft = p.model_copy(update={"tasks": (upstream, downstream)})
        if wire:
            return Solution.model_validate_json(draft.model_dump_json())
        return Solution.model_validate(draft.model_dump())

    with pytest.raises(ValidationError, match="上游任务输出"):
        plan(marker)
    assert check(plan("X/Y"), decision).can_proceed
    assert not check(plan(None), decision).can_proceed


@pytest.mark.parametrize("add", [True, False])
def test_exemption_history(add: bool) -> None:
    plan, decision = presence(GUESS, *BASE[1:])
    guess, exempt, actual = (scoped(None, item) for item in (GUESS, EXEMPT, BASE[0]))
    first = Correction(previous=guess, current=exempt)
    second = Correction(previous=exempt, current=actual)
    confirmed = submit(plan, decision, additions=(exempt,) if add else (), corrections=() if add else (first,))
    empty = submit(confirmed.draft, decision)
    assert confirmed.report.can_proceed and empty.report.can_proceed
    assert not submit(empty.draft, decision, additions=(actual,)).report.can_proceed
    result = submit(empty.draft, decision, corrections=(second,))
    assert result.corrected == (second,) and result.report.can_proceed
    assert result.superseded == ((guess,) if add else ())
    assert add or confirmed.corrected == (first,)
    assert submit(result.draft, decision).report.can_proceed
    other = scoped(None, fact("distance", 90, "mm"))
    assert not submit(result.draft, decision, additions=(other,)).report.can_proceed


@pytest.mark.parametrize("raw", ["", " ", "大华/OPT", "Hikrobot", "海康机器人/Hikrobot", "未知"])
def test_no_silent_widening(raw: str) -> None:
    engine = Mock()
    query = selector.HardwareQuery(brand=raw)
    assert selector.query_hardware(engine, query).status == "invalid_query"
    assert not engine.mock_calls
    with pytest.raises(ValueError):
        selector._build_sql(query)


def test_team_alias_stays_scoped() -> None:
    # 选型使用团队术语表，发布检索仍按独立品牌表处理。
    assert load_brands().resolve("海康").canonical is None
    sql, params = selector._build_sql(selector.HardwareQuery(brand="海康"), published=True)
    assert "brand = :brand" in sql
    assert params["brand"] == "海康威视/hikvision"


def test_sql_brands() -> None:
    index = load_brands()
    assert frozenset(selector.ALLOWED_BRANDS) == index.canonical_names
    assert selector.validate_query(selector.HardwareQuery()) is None
    assert selector.validate_query(selector.HardwareQuery(price_tier="未知"))
    for item in index.config.brands:
        for raw in (item.canonical, *item.canonical.split("/"), *item.approved_aliases):
            query = selector.HardwareQuery(brand=raw)
            assert selector.validate_query(query) is None
            sql, params = selector._build_sql(query)
            assert "brand = :brand" in sql and item.canonical not in sql
            assert params["brand"] == item.canonical == index.resolve(raw).canonical
            assert set(params["allowed_brands"]) == index.canonical_names


def test_config_failures(tmp_path: Path) -> None:
    file = tmp_path / "brands.json"
    data = json.loads(brand_config.DEFAULT_PATH.read_bytes())
    data["brands"][0]["approved_aliases"] = ["大华/OPT"]
    for content in (None, "{", "{}", json.dumps(data)):
        if content is not None:
            file.write_text(content, encoding="utf8")
        with pytest.raises(ValueError, match="品牌"):
            brand_config.load_names(file)


def test_duplicate_canonical_brand_rejected_by_both_services(tmp_path: Path) -> None:
    file = tmp_path / "brands.json"
    data = json.loads(brand_config.DEFAULT_PATH.read_bytes())
    data["brands"][1]["canonical"] = data["brands"][0]["canonical"]
    file.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(BrandConfigError, match="品牌"):
        load_brands(file)
    with pytest.raises(ValueError, match="品牌"):
        brand_config.load_names(file)


def test_legacy_and_render() -> None:
    # 隔离外部引擎和 Word 导出依赖，避免改写其他用例的模块缓存。
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-B", "-c", """
import sys
from types import SimpleNamespace
sys.path[:0] = ["tests", "mcp_server"]
from test_retrieval_service import _engine
_engine()
sys.modules["docxtpl"] = SimpleNamespace(DocxTemplate=object)
from renderer import SelectedHardware
from brand_catalog import ALLOWED_BRANDS
from fastapi import HTTPException
from rag_service import server
from unittest.mock import patch
from rag_service.brands import BrandConfigError

def guard(*values: str) -> str:
    return server._apply_brand_guardrail(server.QueryRequest(query="品牌查询", brand_filter=list(values)))

def rendered_brand(value: str) -> str:
    return SelectedHardware(brand=value, model="TEST").brand

assert guard() and rendered_brand("") == ""
assert set(server.ALLOWED_BRANDS) == set(ALLOWED_BRANDS)
assert rendered_brand("海康") == "海康威视/hikvision" and rendered_brand("海康") in guard("海康")
for name in server.ALLOWED_BRANDS:
    for term in (name, *name.split("/")):
        assert name in guard(term)
        assert rendered_brand(term) == name
for value in ("", " ", "大华/OPT", "Hikrobot", "海康机器人/Hikrobot", "未知"):
    try:
        guard("OPT", value)
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError(value)
    if value.strip():
        try:
            rendered_brand(value)
        except ValueError:
            continue
        raise AssertionError(value)
with patch.object(server, "load_brands", side_effect=BrandConfigError()):
    try:
        guard()
    except HTTPException as exc:
        assert exc.status_code == 503
    else:
        raise AssertionError("配置错误未阻断")
"""], cwd=root, check=True, timeout=45)

@pytest.mark.parametrize("field", ["workpiece_id", "task_id", "region_id", "station_id", "imaging_id", "condition"])
def test_preserve_other_scopes(field: str) -> None:
    plan, _ = presence(GUESS, *BASE[1:])
    guess, exempt, actual = (scoped(None, item) for item in (GUESS, EXEMPT, BASE[0]))
    part = "owner" if field in {"workpiece_id", "task_id"} else "requirement"
    other = guess.model_copy(update={part: getattr(guess, part).model_copy(update={field: "other"})})
    turn = Turn(base=plan.version, version=plan.version, corrections=(Correction(previous=exempt, current=actual),))
    assert _apply((other, guess, exempt), turn) == ((other,), (actual,), (guess,))
