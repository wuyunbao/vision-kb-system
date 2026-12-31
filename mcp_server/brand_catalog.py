"""选型、导出和知识图谱检索共用的热重载品牌与行业术语映射词表。

支持能力：
1. 基于文件 mtime_ns 的毫秒级零重启热加载（管理员在 /admin 新增术语后即时在 mcp_server 与 rag_service 生效）；
2. 14 个标准品牌别名归一化（canonical_brand）；
3. 行业简称与口语术语归一化（canonical_term）及检索词同义扩展（expand_query_terms）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

INTERNAL_EMAIL_DOMAIN = "visionkb.local"


@dataclass
class _CatalogCache:
    mtime_ns: int
    allowed_brands: tuple[str, ...]
    brand_map: dict[str, str]
    term_map: dict[str, str]


_CACHE: _CatalogCache | None = None


def _terminology_path() -> Path:
    return Path(
        os.environ.get("TERMINOLOGY_PATH")
        or Path(__file__).resolve().parents[1] / "config/terminology_mapping.json"
    )


_PATH = _terminology_path()


def _load_catalog() -> _CatalogCache:
    global _CACHE  # noqa: PLW0603
    path = _terminology_path()
    st_mtime = path.stat().st_mtime_ns
    if _CACHE is not None and _CACHE.mtime_ns == st_mtime:
        return _CACHE

    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("brands") or []
    allowed = tuple(row["standard_name"] for row in rows)
    if len(set(allowed)) != 14:
        raise ValueError("请核对 14 个标准品牌")

    b_map: dict[str, str] = {}
    for row in rows:
        name = row["standard_name"]
        for alias in (name, *name.split("/"), *(row.get("aliases") or [])):
            key = str(alias).strip().casefold()
            if not key or b_map.setdefault(key, name) != name:
                raise ValueError("术语表中的品牌别名为空或有歧义")

    t_map: dict[str, str] = {}
    for k, v in (payload.get("term_alias_index") or {}).items():
        if str(k).strip() and str(v).strip():
            t_map[str(k).strip().casefold()] = str(v).strip()
    for item in payload.get("terms") or []:
        std = str(item.get("standard_term") or "").strip()
        if not std:
            continue
        t_map[std.casefold()] = std
        for al in item.get("aliases") or []:
            if str(al).strip():
                t_map[str(al).strip().casefold()] = std

    _CACHE = _CatalogCache(mtime_ns=st_mtime, allowed_brands=allowed, brand_map=b_map, term_map=t_map)
    return _CACHE


ALLOWED_BRANDS: tuple[str, ...] = _load_catalog().allowed_brands
_NAMES = _load_catalog().brand_map


def canonical_brand(value: str) -> str | None:
    """将品牌简称/英文名归一为 14 个标准品牌名（实时读取最新词表）。"""
    if not value or not value.strip():
        return None
    return _load_catalog().brand_map.get(value.strip().casefold())


def canonical_term(value: str) -> str:
    """将行业口语简称归一为词表中的标准术语（未命中则原样返回）。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    return _load_catalog().term_map.get(cleaned.casefold(), cleaned)


def expand_query_terms(query: str) -> tuple[str, list[str]]:
    """扫描自然语言提问中的行业简称并追加标准术语提示，提升 RAG 召回一致性。"""
    raw = (query or "").strip()
    if not raw:
        return "", []
    lowered = raw.casefold()
    hits: list[str] = []
    seen_std: set[str] = set()
    # 按别名长度降序匹配，优先命中长词并过滤 1 字过短词防误伤
    for alias, std in sorted(_load_catalog().term_map.items(), key=lambda kv: len(kv[0]), reverse=True):
        if len(alias) < 2 or alias == std.casefold():
            continue
        if alias in lowered and std not in seen_std and std.casefold() not in lowered:
            seen_std.add(std)
            hits.append(f"{alias}→{std}")
    if not hits:
        return raw, []
    expanded = f"{raw}（标准术语映射：{'；'.join(hits[:6])}）"
    return expanded, hits[:6]
