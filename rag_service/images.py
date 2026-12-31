"""只消费已授权的尺寸图映射，不解析路径或读取文件。"""

from collections import defaultdict
from dataclasses import dataclass, field

from .catalog import Asset, ProductImage, Snapshot, Source, Variant
from .contracts import ImageAssociation, ImageRef


_PRIORITY = {"variant": 0, "model": 1, "series": 2, "category": 3}


@dataclass(slots=True)
class DrawingSelection:
    images: list[ImageRef] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    clarify: bool = False
    degraded: bool = False
    illustrative_only: bool = False


@dataclass(frozen=True, slots=True)
class Mapping:
    asset: Asset
    link: ProductImage
    coverage: frozenset[str | None]

    def warning(self) -> str | None:
        if self.link.verification == "pending":
            return "尺寸图映射待核验"
        if self.link.verification == "conflict":
            return "尺寸图映射存在冲突"
        if self.asset.availability != "ready":
            return {"missing": "尺寸图缺失", "unreadable": "尺寸图不可读",
                    "remote_only": "尺寸图尚未在内网落地"}[self.asset.availability]
        if self.asset.quality != "normal":
            return "尺寸图清晰度不足" if self.asset.quality == "low" else "尺寸图质量待核"
        return None

    def association(self) -> ImageAssociation:
        link = self.link
        return ImageAssociation(link_id=link.link_id, asset_id=link.asset_id, revision=link.revision,
                                target_id=link.product_id, target_kind="product", extent=link.extent,
                                verification=link.verification, variant_id=link.variant_id,
                                evidence_ids=list(dict.fromkeys(s.evidence_id for s in link.sources)))


def _group_result(rows: list[Mapping], shared: bool) -> ImageRef:
    assets = {(r.asset.asset_id, r.asset.revision): r.asset for r in rows}
    links = [r.association() for r in rows]
    return ImageRef(match="linked_image", resources=[a.public(shared) for a in assets.values()],
                    associations=links, evidence_ids=list(dict.fromkeys(i for link in links for i in link.evidence_ids)))


def _resolve(data: Snapshot) -> list[Mapping]:
    """在授权快照内按产品、资源版本和实际规格计算可用范围。"""
    assets = {(a.asset_id, a.revision): a for a in data.assets}
    variants: dict[str, set[str | None]] = defaultdict(set)
    for variant in data.variants:
        variants[variant.product_id].add(variant.variant_id)
    conflicts: dict[tuple[str, str, str], list[ProductImage]] = defaultdict(list)
    for link in data.links:
        if link.verification == "conflict":
            conflicts[link.product_id, link.asset_id, link.revision].append(link)

    rows = []
    for link in data.links:
        asset = assets.get((link.asset_id, link.revision))
        if asset is None:
            continue
        coverage = {link.variant_id} if link.variant_id else (variants[link.product_id].copy() or {None})
        if link.verification == "verified":
            for block in conflicts.get((link.product_id, link.asset_id, link.revision), []):
                if _PRIORITY[block.extent] > _PRIORITY[link.extent]:
                    continue
                if block.variant_id is None:
                    coverage.clear()
                    break
                coverage.discard(block.variant_id)
        if coverage:
            rows.append(Mapping(asset, link, frozenset(coverage)))
    return rows


def _different_coverage(rows: list[Mapping], variants: tuple[Variant, ...]) -> bool:
    # 通用示意不能掩盖精确图仅覆盖部分规格的情况，即使内容组相同。
    coverage = {v.variant_id: set() for v in variants}
    for row in rows:
        for vid in row.coverage:
            if vid in coverage:
                coverage[vid].add((row.asset.group, row.link.extent in {"variant", "model"}))
    return len({frozenset(groups) for groups in coverage.values()}) > 1


def _rank(row: Mapping) -> tuple[bool, int, str, str, str]:
    return (row.warning() is not None, _PRIORITY[row.link.extent], row.asset.asset_id,
            row.asset.revision, row.link.link_id)


def _collect(rows: list[Mapping], shared_groups: set[tuple[str, ...]], top_k: int) -> DrawingSelection:
    result = DrawingSelection()
    groups: dict[tuple[str, ...], list[Mapping]] = defaultdict(list)
    # 先按当前有效映射排序再分组，同内容以最佳可用来源决定组序。
    for row in sorted(rows, key=_rank):
        warning = row.warning()
        if warning:
            result.degraded = True
            if warning not in result.warnings:
                result.warnings.append(warning)
            if row.asset.availability == "ready" or row.link.verification != "verified":
                continue
        groups[row.asset.group].append(row)
    exact = False
    illustrative = False
    for group, members in list(groups.items())[:top_k]:
        scopes = {r.link.extent for r in members if not r.warning()}
        exact |= bool(scopes & {"variant", "model"})
        generic = scopes & {"series", "category"}
        illustrative |= bool(generic)
        shared = group in shared_groups
        if "category" in scopes:
            result.warnings.append("品类通用示意，不能作为该型号或规格的精确尺寸依据")
        if "series" in scopes:
            result.warnings.append("系列通用示意，不能作为该型号或规格的精确尺寸依据")
        if shared and scopes and not generic:
            result.warnings.append("系列通用示意，尺寸以参数表为准")
        result.images.append(_group_result(members, shared))
        result.sources.extend(s for r in members for s in r.link.sources)
    result.illustrative_only = illustrative and not exact
    result.degraded |= result.illustrative_only
    result.warnings = list(dict.fromkeys(result.warnings))
    return result


def select_drawings(data: Snapshot, product_id: str, variants: tuple[Variant, ...], top_k: int) -> DrawingSelection:
    """先比较可用图组的完整集合，再限制返回数量。"""
    ids = {v.variant_id for v in variants} or {None}
    rows: list[Mapping] = []
    targets: dict[tuple[str, ...], set[tuple[str, str | None]]] = defaultdict(set)
    for row in _resolve(data):
        if row.link.verification == "verified":
            targets[row.asset.group].update((row.link.product_id, vid) for vid in row.coverage)
        if row.link.product_id == product_id and row.coverage & ids:
            rows.append(row)
    if not rows:
        return DrawingSelection(degraded=True, warnings=["当前范围内无可核对的尺寸图映射"])
    valid = [r for r in rows if r.warning() is None]
    if _different_coverage(valid, variants):
        warnings = sorted({warning for r in rows if (warning := r.warning())})
        return DrawingSelection(clarify=True, warnings=warnings)
    # 不能把已剔除某一规格的宽泛关联重新作为整型号关联公开。
    rows = [r for r in rows if r.link.variant_id or ids <= r.coverage or r.warning()]
    shared = {group for group, owners in targets.items() if len(owners) > 1}
    result = _collect(rows, shared, top_k)
    if not valid and _different_coverage(rows, variants):
        result.warnings.append("各规格的尺寸图关联不一致，不能作为通用图")
    return result
