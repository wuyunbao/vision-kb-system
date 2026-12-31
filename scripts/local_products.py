"""离线联调专用。只读快照不作为服务端目录的后备来源。"""
import csv
import re
from unicodedata import normalize
from io import StringIO
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from rag_service.brands import BrandIndex
from rag_service.catalog import Asset, MemoryCatalog, Product, ProductImage, Snapshot, Source, Variant, safe_label
from rag_service.original_image import ImageLimits, valid_image
from rag_service.retrieval import _model_key

LOCAL = dict(scope="local", batch="snapshot")
FIELDS = {"resolutionlength": "水平分辨率", "resolutionheight": "垂直分辨率", "datainterface": "数据接口",
          "lensinterface": "镜头接口", "color": "颜色", "power": "功率", "focallength": "焦距",
          "resolution": "标称分辨率", "resolutionrgb": "RGB分辨率", "resolutiondepth": "深度分辨率",
          "threadedinterface": "螺纹接口", "controlinterface": "控制接口", "powerinterface": "电源接口",
          "lightoutputinterface": "光源输出接口", "powerout": "输出功率", "standbypower": "待机功率",
          "terminal": "接线端子", "connector": "连接器", "aperture": "光圈", "fps": "帧率",
          "workdistance": "工作距离", "weight": "重量", "sensorsize": "传感器尺寸"}
SPEC = re.compile("接口|分辨率|规格|参数|" + "|".join(FIELDS.values()), re.I)
UNSUPPORTED = re.compile("防护等级|畸变|工作温度|视场角|曝光时间|快门|景深|长度|宽度|高度|波长|工作电压|像元尺寸|灵敏度")


def key(text: str) -> str:
    return "r" + sha256(text.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Row:
    product: Product
    variant: Variant
    drawing: str
    columns: frozenset[str]


def load_rows(folder: Path, brands: BrandIndex) -> list[Row]:
    rows = []
    for path in sorted(folder.glob("*.csv")):
        if not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError("目录外的资料")
        raw_bytes = path.read_bytes()
        revision = sha256(raw_bytes).hexdigest()[:24]
        with StringIO(raw_bytes.decode("utf-8-sig"), newline="") as stream:
            reader = csv.DictReader(stream)
            fields = {k: v for k, v in FIELDS.items() if k in (reader.fieldnames or ())}
            if "interface" in (reader.fieldnames or ()):
                fields["interface"] = "镜头接口" if path.stem.endswith("lens") else "设备接口"
            columns = frozenset(fields.values())
            for data in reader:
                raw, model = data["brand"], data["productmodel"]
                brand = brands.resolve(raw)
                if not brand.brand_id or not model.strip():
                    raise ValueError("资料缺少型号或有效品牌")
                pid = key(str((path.stem, brand.brand_id, _model_key(model))))
                vid = f"{path.stem}_{reader.line_num}"
                src = Source(**LOCAL, evidence_id="e_" + vid, document_id=path.stem, revision=revision,
                             title=path.name, anchor=f"第{reader.line_num}行", variant_id=vid)
                product = Product(**LOCAL, product_id=pid, category_id=path.stem, brand_id=brand.brand_id,
                                  brand_raw=raw, model_raw=model, sources=(src,))
                attrs = tuple((label, data[k]) for k, label in fields.items()
                              if data.get(k) and data[k].strip() and safe_label(data[k]))
                variant = Variant(**LOCAL, product_id=pid, variant_id=vid, attributes=attrs, sources=(src,))
                rows.append(Row(product, variant, (data.get("dimension") or "").strip(), columns))
    if not rows:
        raise ValueError("未找到产品记录")
    return rows


def drawing(root: Path, relative: str, reviewed: frozenset[str]) -> Asset:
    path = (root / relative).resolve()
    limits = ImageLimits()
    status, revision, quality = "missing", "unknown", "unknown"
    try:
        if path.is_relative_to(root.resolve()) and path.is_file():
            status = "unreadable"
            with path.open("rb") as stream:
                raw = stream.read(limits.max_bytes + 1)
            if len(raw) <= limits.max_bytes and valid_image(raw, limits):
                digest = sha256(raw).hexdigest()
                status, revision = "ready", key(digest)
                if digest in reviewed:
                    quality = "normal"
    except (OSError, ValueError):
        status = "unreadable"
    return Asset(**LOCAL, asset_id=key(relative), revision=revision, availability=status,
                 quality=quality, content_group=revision if status == "ready" else None)


def catalog(rows: list[Row], root: Path, model: str, reviewed: frozenset[str] = frozenset(),
            *, pictures: bool = True) -> MemoryCatalog:
    # 包含引用同一路径的其他型号，以便原有算法判断共图。
    selected = [r for r in rows if _model_key(r.product.model_raw) == _model_key(model)]
    assets = {name: drawing(root, name, reviewed) for name in {r.drawing for r in selected if pictures and r.drawing}}
    products, variants, links = {}, [], []
    for row in rows:
        if row.drawing not in assets and _model_key(row.product.model_raw) != _model_key(model):
            continue
        p, v = row.product, row.variant
        products.setdefault(p.product_id, p)
        variants.append(v)
        if asset := assets.get(row.drawing):
            links.append(ProductImage(**LOCAL, link_id="l_" + v.variant_id, product_id=p.product_id,
                                      variant_id=v.variant_id, sources=v.sources, extent="variant",
                                      verification="verified", asset_id=asset.asset_id, revision=asset.revision))
    return MemoryCatalog(Snapshot(tuple(products.values()), tuple(variants), tuple(assets.values()), tuple(links)))


_COLOR = re.compile(r"黑白|彩色|近红外|(?:红外|紫外|\bIR)\d*|(?:粉红|[深浅]?[红黄蓝绿白黑紫橙粉青灰棕])[色光]", re.I)
_MOUNT = re.compile(r"(?<![A-Za-z0-9-])(?:M\d+(?:\.\d+)?|C[S]?|F|V\d+)(?:口)?(?![A-Za-z0-9-])", re.I)


def qualifiers(text: str) -> dict[str, set[str]]:
    text = normalize("NFKC", text).upper()
    groups = {"颜色": {x.rstrip("色光") for x in _COLOR.findall(text)},
              "镜头接口": {x.removesuffix("口") for x in _MOUNT.findall(text)},
              "焦距": set(re.findall(r"(?:焦距[为是:= ]*)?(\d+(?:\.\d+)?)\s*MM(?=焦距|的|规格|版本|$)", text))}
    return {k: v for k, v in groups.items() if v}


def missing_options(rows: list[Row], conditions: dict[str, set[str]]) -> bool:
    return any(not any(matches(row, {field: {value}}) for row in rows)
               for field, values in conditions.items() for value in values)


def matches(row: Row, conditions: dict[str, set[str]]) -> bool:
    attrs = dict(row.variant.attributes)
    for name, wanted in conditions.items():
        value = normalize("NFKC", attrs.get(name, "")).upper().strip()
        if name == "颜色":
            value = value.rstrip("色光")
        if name == "焦距":
            value = value.removesuffix("MM").strip()
        if value not in wanted:
            return False
    return True


def labels_for(text: str, columns: frozenset[str]) -> set[str]:
    labels = {label for label in (*FIELDS.values(), "设备接口") if label.casefold() in text.casefold()}
    if "接口" in text and not any(x.endswith("接口") for x in labels):
        labels.update({x for x in columns if x.endswith("接口") or x in {"接线端子", "连接器"}} or {"接口"})
    if "分辨率" in text and not any(x.endswith("分辨率") for x in labels):
        labels.update({x for x in columns if x.endswith("分辨率")} or {"分辨率"})
    if "功率" in text and "功率" not in columns and "输出功率" in columns:
        labels.discard("功率")
        if not labels.intersection({"输出功率", "待机功率"}):
            labels.add("输出功率")
    if labels.intersection({"待机功率", "输出功率"}):
        labels.discard("功率")
    return labels
