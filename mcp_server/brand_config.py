"""MCP 独立部署时只读取与 RAG 共享的品牌发布文件。"""
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal, Mapping
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_ROOT = Path(__file__).resolve().parent
DEFAULT_PATH = (_ROOT.parent if _ROOT.name == "mcp_server" else _ROOT) / "config" / "brands.json"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Brand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    brand_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    canonical: str = Field(pattern=r"^\p{Han}+/[A-Za-z][A-Za-z0-9-]*$")
    approved_aliases: tuple[Text, ...]
    source_ref: Text


class _Release(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["1"]
    revision: Text
    brands: tuple[_Brand, ...] = Field(min_length=14, max_length=14)


def _key(value: str) -> str:
    return normalize("NFKC", value).strip().casefold()


def load_names(path: Path) -> Mapping[str, str]:
    try:
        release = _Release.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("品牌配置缺失或损坏") from exc
    names: dict[str, str] = {}
    if len({item.brand_id for item in release.brands}) != len(release.brands):
        raise ValueError("重复品牌 ID")
    if len({_key(item.canonical) for item in release.brands}) != len(release.brands):
        raise ValueError("重复的标准品牌名称")
    for item in release.brands:
        for term in (item.canonical, *item.canonical.split("/"), *item.approved_aliases):
            key = _key(term)
            if not key or names.setdefault(key, item.canonical) != item.canonical:
                raise ValueError("品牌名称或别名冲突")
    for key, owner in names.items():
        if any(names.get(part.strip(), owner) != owner for part in key.split("/")):
            raise ValueError("复合品牌别名冲突")
    return MappingProxyType(names)


_NAMES = load_names(DEFAULT_PATH)
ALLOWED_BRANDS = tuple(dict.fromkeys(_NAMES.values()))


def normalize_brand(value: str) -> str:
    name = _NAMES.get(_key(value)) if isinstance(value, str) else None
    if not name:
        raise ValueError("品牌为空、未收录或存在歧义，请使用标准品牌名")
    return name
