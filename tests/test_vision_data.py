"""Offline checks for the public import contract. No customer files or database required."""
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "vision_db"
sys.path.insert(0, str(DB))
sys.path.insert(0, str(ROOT / "clean_v1/scripts"))
try:
    from import_data import CONTRACT, records
    from parameters import interfaces, numeric
finally:
    del sys.path[:2]


def test_empty_templates_cover_contract() -> None:
    expected = {f"{name}.{spec['format']}" for name, spec in CONTRACT.items()}
    assert len(expected) == 33
    assert {f.name for f in (DB / "templates").iterdir() if f.suffix in (".csv", ".jsonl")} == expected
    for name, spec in CONTRACT.items():
        path = DB / "templates" / f"{name}.{spec['format']}"
        assert not list(records(path, spec))
        assert set(spec["pk"]) <= set(spec["required"]) <= spec["columns"].keys()
        if spec["format"] == "jsonl":
            keys = json.loads((DB / "reference" / f"{name}.keys.json").read_text(encoding="utf-8"))
            assert set(keys) == set(spec["columns"])


def test_brand_and_field_dictionary() -> None:
    with (DB / "reference/brand.csv").open(encoding="utf-8") as source:
        brands = list(csv.DictReader(source))
    assert len(brands) == len({r["brand_id"] for r in brands}) == 14
    assert all(r["name_zh"] and r["name_en"] for r in brands)
    with (DB / "reference/source_mapping_517.csv").open(encoding="utf-8") as source:
        fields = list(csv.DictReader(source))
    assert len({r["source_table"] for r in fields}) == 25
    assert len(fields) == len({(r["source_table"], r["source_field"]) for r in fields}) == 517
    assert all(isinstance(json.loads(r["suggested_targets"]), list) for r in fields)


def test_measurements_and_interfaces() -> None:
    assert numeric("16 μm", "mm") == (Decimal("0.016"), None, "=")
    assert numeric("未知", "mm") is None
    assert numeric("10 W", "mm") is None
    assert interfaces("M42/M58/F/C", "mount") == ["M42", "M58", "F", "C"]


def test_reject_duplicate_json_keys(tmp_path: Path) -> None:
    path = tmp_path / "chunk.jsonl"
    path.write_text('{"chunk_id":"a","chunk_id":"b"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="JSON 键重复"):
        list(records(path, CONTRACT["chunk"]))


def test_reject_wrong_header(tmp_path: Path) -> None:
    path = tmp_path / "brand.csv"
    path.write_text("name_en,name_zh,brand_id\n", encoding="utf-8")
    with pytest.raises(ValueError, match="表头"):
        list(records(path, CONTRACT["brand"]))
