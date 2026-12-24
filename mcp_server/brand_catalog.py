"""选型、导出和检索共用经核对的术语表。"""
import json
import os
from pathlib import Path

_PATH = Path(os.environ.get("TERMINOLOGY_PATH") or
             Path(__file__).resolve().parents[1] / "config/terminology_mapping.json")
_ROWS = json.loads(_PATH.read_text(encoding="utf-8"))["brands"]
ALLOWED_BRANDS = tuple(row["standard_name"] for row in _ROWS)
if len(set(ALLOWED_BRANDS)) != 14:
    raise ValueError("请核对 14 个标准品牌")

_NAMES: dict[str, str] = {}
for row in _ROWS:
    name = row["standard_name"]
    for alias in (name, *name.split("/"), *row["aliases"]):
        key = alias.strip().casefold()
        if not key or _NAMES.setdefault(key, name) != name:
            raise ValueError("术语表中的品牌别名为空或有歧义")


def canonical_brand(value: str) -> str | None:
    return _NAMES.get(value.strip().casefold())
