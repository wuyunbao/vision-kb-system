"""品牌字段的独立解析器。仅 unspecified 表示未指定过滤条件。"""

import hashlib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "brands.json"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class BrandConfigError(ValueError):
    """配置不安全时拒绝生成索引。"""


class Brand(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    brand_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    canonical: str = Field(pattern=r"^\p{Han}+/[A-Za-z][A-Za-z0-9-]*$")
    approved_aliases: tuple[Text, ...]
    source_ref: Text


class BrandConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"]
    revision: Text
    brands: tuple[Brand, ...] = Field(min_length=14, max_length=14)


@dataclass(frozen=True, slots=True)
class BrandMatch:
    status: Literal["matched", "unspecified", "empty", "unknown", "ambiguous"]
    brand_id: str | None = None
    canonical: str | None = None


def _key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _component_ids(key: str, lookup: Mapping[str, Brand]) -> set[str]:
    return {lookup[part.strip()].brand_id for part in key.split("/") if part.strip() in lookup}


@dataclass(frozen=True, slots=True)
class BrandIndex:
    config: BrandConfig
    digest: str
    _lookup: Mapping[str, Brand]

    @property
    def canonical_names(self) -> frozenset[str]:
        return frozenset(b.canonical for b in self.config.brands)

    def resolve(self, value: str | None) -> BrandMatch:
        if value is None:
            return BrandMatch("unspecified")
        key = _key(value)
        if not key:
            return BrandMatch("empty")
        brand = self._lookup.get(key)
        if brand:
            return BrandMatch("matched", brand.brand_id, brand.canonical)
        # 中英文指向不同品牌时不择一命中。
        candidates = _component_ids(key, self._lookup)
        return BrandMatch("ambiguous" if len(candidates) > 1 else "unknown")


def load_brands(path: str | Path = DEFAULT_PATH) -> BrandIndex:
    """读取发布文件。摘要按原始字节计算，便于比对挂载内容。"""
    try:
        raw = Path(path).read_bytes()
        config = BrandConfig.model_validate_json(raw)
    except OSError as exc:
        raise BrandConfigError("品牌配置文件不存在或无法读取") from exc
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        if error["type"] == "json_invalid":
            raise BrandConfigError("品牌配置 JSON 损坏") from exc
        if error["loc"] == ("schema_version",):
            raise BrandConfigError("缺失或不支持的品牌配置版本") from exc
        raise BrandConfigError(f"品牌配置结构错误（必须有 14 个品牌）{error['loc']}") from exc

    lookup: dict[str, Brand] = {}
    ids: set[str] = set()
    for brand in config.brands:
        if brand.brand_id in ids:
            raise BrandConfigError(f"重复品牌 ID {brand.brand_id}")
        ids.add(brand.brand_id)
        for term in (brand.canonical, *brand.canonical.split("/"), *brand.approved_aliases):
            key = _key(term)
            if not key or lookup.setdefault(key, brand) != brand:
                raise BrandConfigError(f"标准品牌或别名冲突 {term}")
    # 全部别名登记后再检查，避免漏掉后出现的品牌或简称。
    for key, owner in lookup.items():
        if "/" in key and _component_ids(key, lookup) - {owner.brand_id}:
            raise BrandConfigError(f"复合别名与品牌组成部分冲突 {key}")
    return BrandIndex(config, hashlib.sha256(raw).hexdigest(), MappingProxyType(lookup))
