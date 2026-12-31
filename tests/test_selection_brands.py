import pytest

from mcp_server.selection_brands import resolve_brand
from rag_service.brands import load_brands

INDEX = load_brands()


def test_complete_release() -> None:
    assert len(INDEX.config.brands) == 14
    for brand in INDEX.config.brands:
        match = resolve_brand(INDEX, brand.canonical)
        assert (match.status, match.brand_id, match.canonical) == ("matched", brand.brand_id, brand.canonical)


@pytest.mark.parametrize("raw,status,expected", [
    (None, "unspecified", None), ("", "empty", None), ("  ", "empty", None),
    ("奥普特/OPT", "matched", "opt"), ("奥普特/Opt", "matched", "opt"), ("OPT", "matched", "opt"),
    ("长步道/CHIOPT", "matched", "chiopt"), ("长步道/Chiopt", "matched", "chiopt"),
    ("巴斯勒/Basler", "matched", "basler"), ("海康机器人/Hikrobot", "unknown", None),
    ("华睿科技/Huaray", "unknown", None), ("大恒图像/Daheng", "unknown", None),
    ("大华/OPT", "ambiguous", None), ("未知品牌", "unknown", None),
])
def test_resolution(raw: str | None, status: str, expected: str | None) -> None:
    result = resolve_brand(INDEX, raw)
    assert result == INDEX.resolve(raw)
    assert (result.status, result.brand_id) == (status, expected)
