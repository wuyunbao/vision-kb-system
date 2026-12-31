"""品牌解析端口。正式配置与别名解析均由注入方提供。"""
from typing import Literal, Protocol

Status = Literal["unspecified", "empty", "matched", "unknown", "ambiguous"]


class BrandMatch(Protocol):
    @property
    def status(self) -> Status: ...

    @property
    def brand_id(self) -> str | None: ...

    @property
    def canonical(self) -> str | None: ...


class BrandResolver(Protocol):
    def resolve(self, value: str | None) -> BrandMatch: ...


def resolve_brand(resolver: BrandResolver, raw: str | None) -> BrandMatch:
    if raw is not None and not isinstance(raw, str):
        raise ValueError("品牌输入应为文字")
    result = resolver.resolve(raw)
    if result.status == "matched":
        if not result.brand_id or not result.canonical:
            raise ValueError("品牌身份不完整")
    elif result.status not in ("unspecified", "empty", "unknown", "ambiguous") or (
        result.brand_id is not None or result.canonical is not None
    ):
        raise ValueError("品牌解析结果不一致")
    return result
