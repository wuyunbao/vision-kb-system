"""C1 原始字节反查。仅接收受信端口，不解析客户端文件名、路径或摘要。"""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from io import BytesIO

from .brands import BrandIndex
from .catalog import QueryContext
from .contracts import RetrievalRequest, RetrievalResult
from .knowledge_retrieval import Scope
from .original_catalog import AttachmentReader, OriginalCatalog, OriginalFile, OriginalSnapshot
from .original_results import allowed_origins, publish
from .original_sources import Fact, Filters, Origin, facts, intersect, newest


@dataclass(frozen=True, slots=True)
class ImageLimits:
    max_bytes: int = 16 * 1024 * 1024
    max_pixels: int = 16_000_000
    max_side: int = 8192
    max_decoded_bytes: int = 64_000_000

    def __post_init__(self) -> None:
        for n in (self.max_bytes, self.max_pixels, self.max_side, self.max_decoded_bytes):
            if type(n) is not int or n < 1:
                raise ValueError("图片资源限制必须是正整数")


def _single_png(data: bytes) -> bool:
    # Pillow 对非法或重复的动画控制块可能仅发出警告并退回静态图。
    if b"acTL" not in data:
        return True
    offset = 8
    seen = False
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], "big")
        if data[offset + 4:offset + 8] == b"acTL":
            if seen or size != 8 or int.from_bytes(data[offset + 8:offset + 12], "big") != 1:
                return False
            seen = True
        offset += size + 12
    return offset == len(data)


def valid_image(data: bytes, limits: ImageLimits) -> bool:
    if type(data) is not bytes or not 0 < len(data) <= limits.max_bytes:
        return False
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
        fmt = "PNG"
    elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        fmt = "JPEG"
    else:
        return False
    from PIL import Image, ImageFile

    if ImageFile.LOAD_TRUNCATED_IMAGES or (fmt == "PNG" and not _single_png(data)):
        return False
    try:
        # 直接执行 Pillow 的警告阈值，不在请求线程中改写进程级 warnings.filters。
        with Image.open(BytesIO(data), formats=(fmt,)) as im:
            w, h = im.size
            pixels = w * h
            if (min(w, h) < 1 or max(w, h) > limits.max_side or pixels > limits.max_pixels
                    or pixels * 4 > limits.max_decoded_bytes or getattr(im, "n_frames", 1) != 1
                    or (Image.MAX_IMAGE_PIXELS is not None and pixels > Image.MAX_IMAGE_PIXELS)):
                return False
            if fmt == "JPEG" and "mp" in im.info:
                # JPEG 插件可能将损坏的 MPO 降级为普通 JPEG，须确认索引确为单帧。
                get_mp = getattr(im, "_getmp", None)
                if get_mp is None or (get_mp() or {}).get(0xB001) != 1:
                    return False
            im.verify()
        with Image.open(BytesIO(data), formats=(fmt,)) as im:
            im.load()
            return im.format == fmt and im.size == (w, h)
    except (OSError, ValueError, SyntaxError, Warning, Image.DecompressionBombError):
        return False


def _current(group: list[OriginalFile]) -> list[OriginalFile]:
    if all(type(f.generation) is int and f.generation >= 0 for f in group):
        rank = max(f.generation for f in group if f.generation is not None)
        group = [f for f in group if f.generation == rank]
    else:
        revision = newest({f.asset.revision for f in group})
        group = [f for f in group if f.asset.revision == revision]
    if not group or any(f.asset != group[0].asset or f.data != group[0].data for f in group):
        return []
    return group


def _eligible(files: tuple[OriginalFile, ...], ctx: QueryContext) -> tuple[OriginalFile, ...]:
    groups = defaultdict(list)
    for file in files:
        if file.asset.visible(ctx):
            groups[file.asset.asset_id].append(file)
    return tuple(f for group in groups.values() for f in _current(group))


def _declared(file: OriginalFile) -> str | None:
    value = getattr(file.asset, "content_hash", None)
    if value and re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", value, re.I):
        return value.split(":")[-1].lower()
    return None


def _related_docs(s: OriginalSnapshot, matched: tuple[OriginalFile, ...], ctx: QueryContext) -> set[str]:
    assets = {(f.asset.asset_id, f.asset.revision) for f in matched}
    docs = {src.document_id for f in matched for src in f.origins if src.visible(ctx)}
    links = [l for l in s.product_links if l.visible(ctx) and (l.asset_id, l.revision) in assets]
    products = {l.product_id for l in links}
    for item in (*s.products, *s.variants, *links):
        if item.visible(ctx) and item.product_id in products:
            docs.update(src.document_id for src in item.sources if src.visible(ctx))
    for link in (*s.manual_links, *s.case_links):
        if link.visible(ctx) and (link.asset_id, link.revision) in assets:
            docs.add(link.source.document_id)
    return docs


def _version_origins(s: OriginalSnapshot, matched: tuple[OriginalFile, ...],
                     ctx: QueryContext, key: str, cache: dict[bytes, str]) -> set[Origin]:
    # 只检查与当前命中资源有关的文档，但同文档的其他资源不受 prior 限制。
    docs = _related_docs(s, matched, ctx)
    result: set[Origin] = set()
    for f in s.files:
        if not f.origins or f.asset.availability != "ready" or type(f.data) is not bytes or not f.data:
            continue
        if not any(src.visible(ctx) and src.document_id in docs for src in f.origins):
            continue
        rows = {r for r in allowed_origins((f,), ctx, key) if r.source.document_id in docs}
        if not rows:
            continue
        declared = _declared(f)
        if declared:
            if f.data not in cache:
                cache[f.data] = hashlib.sha256(f.data).hexdigest()
            if cache[f.data] != declared:
                continue
        result.update(rows)
    return result


def _matches(files: tuple[OriginalFile, ...], data: bytes, digest: bytes,
             prior: set[tuple[str, str]] | None) -> tuple[OriginalFile, ...]:
    result = []
    for file in files:
        a, raw = file.asset, file.data
        if prior is not None and (a.asset_id, a.revision) not in prior:
            continue
        if a.availability != "ready" or type(raw) is not bytes or len(raw) != len(data):
            continue
        declared = _declared(file)
        if declared and declared != digest.hex():
            continue
        # 逐字节复核后才可复用附件的完整解码结论。
        if hashlib.sha256(raw).digest() == digest and raw == data:
            result.append(file)
    return tuple(result)


def lookup_original_image(request: RetrievalRequest, brands: BrandIndex, catalog: OriginalCatalog,
                          context: QueryContext | None, attachments: AttachmentReader, *,
                          limits: ImageLimits = ImageLimits()) -> RetrievalResult:
    """top_k 按内容组计。精确匹配不使用向量 mode、min_score 或自由文本。"""
    rid = "unavailable"
    try:
        if not isinstance(context, QueryContext):
            return RetrievalResult.failure(rid, "upload", "access_denied")
        ctx = QueryContext(context.request_id, context.scopes, context.batch)
        req = RetrievalRequest.model_validate(request.model_dump())
        key = req.attachment_id
        if key != ctx.request_id:
            rid = ctx.request_id
        if req.intent != "upload" or not key:
            return RetrievalResult.failure(rid, "upload", "invalid_request")
        data = attachments.read(ctx, key)
        if data is None:
            return RetrievalResult.failure(rid, "upload", "access_denied")
        if not valid_image(data, limits):
            return RetrievalResult.failure(rid, "upload", "invalid_request")
        selected = set()
        for name in req.brand_filter:
            brand = brands.resolve(name).brand_id
            if not brand:
                return RetrievalResult(request_id=rid, intent="upload", question="", status="clarify",
                                       answer="请确认品牌。", missing_fields=["brand_filter"])
            selected.add(brand)
        filters = Filters(Scope(frozenset(selected), frozenset(req.category_ids), False), req.model, req.variant_id)
        digest = hashlib.sha256(data).digest()
        cache = {data: digest.hex()}
        prior = None
        stable: set[Fact] = set()
        for step in range(3):
            snap = catalog.read(ctx)
            snap = replace(snap, files=_eligible(snap.files, ctx))
            files = _matches(snap.files, data, digest, prior)
            prior = {(f.asset.asset_id, f.asset.revision) for f in files}
            origins = _version_origins(snap, files, ctx, key, cache) if files else set()
            rows = facts(snap, ctx, brands, filters, files, origins) if files else set()
            stable = intersect(stable, rows) if step else rows
            if attachments.read(ctx, key) != data:
                return RetrievalResult.failure(rid, "upload", "access_denied")
            if not stable:
                break
        return publish(rid, stable, key)
    except TimeoutError:
        return RetrievalResult.failure(rid, "upload", "timeout")
    except Exception:
        return RetrievalResult.failure(rid, "upload", "unavailable")
