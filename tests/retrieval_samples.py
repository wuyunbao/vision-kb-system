"""使用标准型号测试检索。行号、规格、关联和权限为合成夹具，不作为厂商参数。"""

from dataclasses import replace

from rag_service.brands import load_brands
from rag_service.catalog import (
    Asset, MemoryCatalog, Product, ProductImage, QueryContext, Snapshot, Source, Variant,
)
from rag_service.contracts import RetrievalRequest, RetrievalResult
from rag_service.retrieval import lookup_drawing

BRANDS = load_brands()
CTX = QueryContext(request_id="req", scopes=frozenset({"demo"}), batch="release")
META = {"scope": "demo", "batch": "release"}


def sample() -> Snapshot:
    products: list[Product] = []
    variants: list[Variant] = []
    assets: dict[str, Asset] = {}
    links: list[ProductImage] = []

    def add(pid: str, brand: str, model: str, table: str,
            rows: list[tuple[str, str, str]], field: str = "") -> None:
        # 行号含表头。合并来源用逗号分隔，未给出的规格属性不补值。
        for code, asset, lines in rows:
            vid = pid + "_" + (code if code.isascii() and code.isalnum() else lines)
            sources = tuple(Source(**META, evidence_id=f"{table}_{line}", document_id=table,
                                   variant_id=vid, revision="sample", title=table + ".csv",
                                   anchor=f"第{line}行 productmodel、dimension" + (f"、{field}" if field else ""))
                            for line in lines.split(","))
            variants.append(Variant(**META, variant_id=vid, product_id=pid, sources=sources,
                                    attributes=((field, code),) if field else ()))
            assets.setdefault(asset, Asset(**META, asset_id=asset, revision="sample", quality="normal",
                                          availability="ready"))
            links.append(ProductImage(**META, link_id="l_" + vid, asset_id=asset, revision="sample",
                                      product_id=pid, variant_id=vid, extent="variant",
                                      verification="verified", sources=sources))
        products.append(Product(**META, product_id=pid, brand_id=BRANDS.resolve(brand).brand_id,
                                brand_raw=brand, model_raw=model, category_id=table,
                                category_name={"linescanlens": "线扫镜头", "normallens": "普通镜头"}.get(table),
                                sources=tuple(s for v in variants if v.product_id == pid for s in v.sources)))

    add("mal", "嘉励/jiali", "JL-MAL-184-V1", "arealight", [("1", "mal1", "2")])
    add("id13", "海康威视/hikvision", "MV-ID3013PM", "codereader",
        [("6", "readerA", "39"), ("12", "readerA", "173"), ("13.6", "readerA", "174")], "focallength")
    add("id50", "海康威视/hikvision", "MV-ID3050PM", "codereader",
        [("8", "readerA", "66"), ("12", "readerA", "129"), ("17", "readerA", "130"),
         ("27", "readerA", "131")], "focallength")
    for pid, brand, model, colors, start, asset in [
        ("cox", "嘉励/jiali", "JL-COX2-150X120", "红白蓝绿", 88, "cox8"),
        ("co", "奥普特/OPT", "OPT-CO40", "白红蓝绿", 357, "co2"),
    ]:
        add(pid, brand, model, "coaxiallight", [(c, asset, str(start+i)) for i, c in enumerate(colors)], "颜色")
    add("ch", "海康威视/hikvision", "MV-CH250-90YM", "normalcamera",
        [("C", "chE", "712"), ("M58", "chF", "932")], "镜头接口")
    # 模拟同型号跨类别且分别确认资源的映射。
    add("line", "长步道/CHIOPT", "MC2501A", "linescanlens", [("1", "mc1", "154")])
    add("normal", "长步道/CHIOPT", "MC2501A", "normallens", [("1", "mc2", "112")])
    add("ral", "巴斯勒/Basler", "raL2048-48gm", "linescancamera",
        [(k, "ral1", n) for k, n in zip(["M42", "M58", "F", "C"], ["2", "3", "84", "146"])], "镜头接口")
    add("r5", "大华/dahua", "R5016MG-12M-WGG01", "codereader", [("1", "r5A", "2,97")])
    for i, model in enumerate(["AX7C10M/CK250", "AX5E07M/CK250", "AX5F57M/CK250", "AX7Q00MK470"]):
        add(f"ax{i}", "大华/dahua", model, "normalcamera", [("1", "ax"+"ABBC"[i], str(617+i))])
    for i, suffix in enumerate(["", "C"]):
        add(f"ww{i}", "视清/coolens", f"WWK40-108{suffix}-111V3", "telecentriclens",
            [("1", f"wwk{i}", str(302+i))])
    for key in ("cox8", "axA", "axB", "axC"):
        assets[key] = replace(assets[key], availability="missing" if key == "cox8" else "unreadable")
    return Snapshot(tuple(products), tuple(variants), tuple(assets.values()), tuple(links))


def query(model: str, data: Snapshot | None = None, **kwargs: object) -> RetrievalResult:
    request = RetrievalRequest.model_validate({"model": model, "intent": "drawing", **kwargs})
    response = lookup_drawing(request, BRANDS, MemoryCatalog(data or sample()), CTX)
    assert RetrievalResult.model_validate_json(response.model_dump_json()) == response
    return response
