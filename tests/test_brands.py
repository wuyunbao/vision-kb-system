import hashlib
import re
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from rag_service.brands import DEFAULT_PATH, BrandConfigError, BrandIndex, load_brands


@pytest.fixture
def index() -> BrandIndex:
    return load_brands()


def test_release(index: BrandIndex) -> None:
    assert len(index.canonical_names) == 14
    assert index.config.schema_version == "1" and index.config.revision
    assert index.digest == hashlib.sha256(DEFAULT_PATH.read_bytes()).hexdigest()
    skill = DEFAULT_PATH.parents[1] / "skills/vision-solution-generator/SKILL.md"
    lines = skill.read_text("utf8").splitlines()
    line = next(lines[i + 1] for i, text in enumerate(lines) if "14 个标准品牌白名单" in text)
    names = [re.sub("（注：[^）]*）", "", item).strip().strip("`") for item in line.rstrip("。").split("、")]
    assert len(names) == 14 and index.canonical_names == set(names)
    terms = DEFAULT_PATH.with_name("terminology_mapping.json")
    rows = json.loads(terms.read_text("utf8"))["brands"]
    assert len(rows) == 14 and index.canonical_names == {row["standard_name"] for row in rows}
    with pytest.raises(ValidationError):
        index.config.brands[0].canonical = "修改"


def test_resolve_all(index: BrandIndex) -> None:
    for brand in index.config.brands:
        cn, en = brand.canonical.split("/")
        for value in (brand.canonical, cn, en, en.swapcase(), brand.canonical.lower(), *brand.approved_aliases):
            result = index.resolve(value)
            assert (result.status, result.brand_id, result.canonical) == ("matched", brand.brand_id, brand.canonical)


def test_unicode(index: BrandIndex) -> None:
    assert index.resolve("　ＯｐＴ  ").canonical == "奥普特/OPT"


@pytest.mark.parametrize(("value", "status"), [
    (None, "unspecified"), ("", "empty"), ("　", "empty"), ("未收录", "unknown"),
    ("海康机器人/Hikrobot", "unknown"), ("华睿科技/Huaray", "unknown"),
    ("OPT-CO40", "unknown"), ("大华/OPT", "ambiguous"),
])
def test_no_fallback(index: BrandIndex, value: str | None, status: str) -> None:
    result = index.resolve(value)
    assert result.status == status and result.canonical is None and result.brand_id is None


def test_explicit_alias_and_conflict(tmp_path: Path) -> None:
    path = tmp_path / "brands.json"
    data = json.loads(DEFAULT_PATH.read_bytes())
    first, second = data["brands"][:2]
    first["approved_aliases"] = ["Demo"]
    path.write_text(json.dumps(data), encoding="utf8")
    assert load_brands(path).resolve("ＤＥＭＯ").brand_id == first["brand_id"]
    second["approved_aliases"] = [" demo "]
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(BrandConfigError, match="冲突"):
        load_brands(path)


@pytest.mark.parametrize("case", ["count", "brand_id", "canonical", "version", "bad_name", "missing_en", "missing_cn"])
def test_invalid_config(tmp_path: Path, case: str) -> None:
    path = tmp_path / "brands.json"
    data = json.loads(DEFAULT_PATH.read_bytes())
    brands = data["brands"]
    if case == "count":
        brands.pop()
    elif case == "version":
        data["schema_version"] = "99"
    elif case in {"brand_id", "canonical"}:
        brands[1][case] = brands[0][case]
    else:
        brands[0]["canonical"] = {"bad_name": "ABC/XYZ", "missing_en": "品牌/", "missing_cn": "/ABC"}[case]
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(BrandConfigError):
        load_brands(path)


def test_missing_and_broken(tmp_path: Path) -> None:
    path = tmp_path / "missing.json"
    with pytest.raises(BrandConfigError, match="不存在"):
        load_brands(path)
    path.write_text("{", encoding="utf8")
    with pytest.raises(BrandConfigError, match="JSON"):
        load_brands(path)


def test_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index: BrandIndex) -> None:
    monkeypatch.chdir(tmp_path)
    assert load_brands().digest == index.digest


@pytest.mark.parametrize("alias", ["大华/OPT", "　大华 ／ ＯｐＴ ", "demo/OPT"])
def test_compound_alias_conflict(tmp_path: Path, alias: str) -> None:
    data = json.loads(DEFAULT_PATH.read_bytes())
    by_id = {b["brand_id"]: b for b in data["brands"]}
    by_id["jiali"]["approved_aliases"] = [alias]
    by_id["dahua"]["approved_aliases"] = ["DEMO"]
    path = tmp_path / "compound.json"
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(BrandConfigError, match="冲突"):
        load_brands(path)
