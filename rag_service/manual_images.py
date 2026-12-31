"""只沿明确的手册关联取图。正文相同不意味着锚点或图片可以互换。"""

import re
from collections.abc import Callable
from collections import defaultdict
from dataclasses import dataclass, replace

from .candidates import SourceKey
from .catalog import QueryContext, safe_label
from .contracts import EvidenceRef, ImageAssociation, ImageRef, ImageResource, RetrievalResult
from .knowledge_catalog import Entry
from .manual_catalog import FigureLink, FigureProof, ManualAsset, ManualCatalog, ManualSnapshot
from .manual_targets import (
    compatible, correction_reason, direct_match, flow_requested, normalize, numbers as _numbers,
    purposes, requested, scoped_question, supported_targets,
)

_WARN = {"missing": "手册图片缺失", "unreadable": "手册图片不可读",
         "remote_only": "手册图片尚未在内网落地"}


def _consistent(link: FigureLink, proof: FigureProof, entry: Entry, reason: str | None) -> bool:
    if not link.anchor.strip() or link.anchor != proof.anchor:
        return False
    if proof.page is not None and (type(proof.page) is not int or proof.page < 1):
        return False
    if not all(safe_label(s) and not re.search(r"[\\/]|[\x00-\x1f]", s.replace("I/O", "IO"))
               for s in (proof.anchor, proof.caption)):
        return False
    if any(s.casefold().startswith(("sk-", "bearer_", "token_", "api_key_"))
           for s in (link.link_id, link.asset_id, link.revision, proof.evidence_id)):
        return False
    body = _numbers(entry.fragment.text)
    caption = _numbers(proof.caption)
    if not compatible(entry.fragment.text, proof.caption):
        return False
    declared = {normalize(n).strip() for n in (link.figure, proof.figure) if n is not None}
    if any(not re.fullmatch(r"\d+(?:[.-]\d+)*", n) for n in declared):
        return False
    numbers = declared | caption
    if len(numbers) > 1:
        return False
    if reason and proof.correction:
        return link.anchor in proof.correction.image_anchors
    # 只有“如下图”时由独立锚点映射证明。正文点名时必须有来源侧图号支持。
    return not body or bool((caption or proof.figure) and numbers and numbers <= body)


@dataclass(frozen=True, slots=True)
class Binding:
    asset: ManualAsset
    link: FigureLink
    proof: FigureProof
    reason: str | None = None
    ambiguous: bool = False

    def numbers(self) -> set[str]:
        return _numbers(self.proof.caption) or ({normalize(self.proof.figure).strip()} if self.proof.figure else set())

    def evidence(self) -> EvidenceRef:
        p = self.proof
        return EvidenceRef(evidence_id=p.evidence_id, document_id=p.source.document_id,
                           revision=p.source.revision, anchor=p.anchor, page=p.page,
                           quote=p.caption.strip() or None, completeness="complete",
                           claim=self.reason or p.caption.strip() or "手册原文锚点已核对配图")

    def association(self) -> ImageAssociation:
        l = self.link
        return ImageAssociation(link_id=l.link_id, asset_id=l.asset_id, revision=l.revision,
                                target_kind="fragment", target_id=l.source.fragment_id, extent="fragment",
                                verification="verified", evidence_ids=[l.source.evidence_id, l.evidence_id])


def _known(source: SourceKey, entries: dict[SourceKey, Entry]) -> bool:
    # 不允许未经校验的 model_copy 通过布尔值与整数的相等比较冒用页码。
    if type(source) is not SourceKey or source.page is not None and type(source.page) is not int:
        return False
    return source in entries


def _visible(snapshot: ManualSnapshot, ctx: QueryContext, entries: dict[SourceKey, Entry]) -> set[Binding]:
    assets = defaultdict(set)
    proofs = defaultdict(set)
    for a in snapshot.assets:
        if a.visible(ctx):
            assets[a.asset_id, a.revision].add(a)
    for p in snapshot.proofs:
        if p.visible(ctx) and _known(p.source, entries):
            if p.correction and not correction_reason(p, entries[p.source], ctx):
                if not _numbers(p.caption).intersection(_numbers(entries[p.source].fragment.text)):
                    continue
                p = replace(p, correction=None)
            proofs[p.evidence_id].add(p)
    rows = set()
    blocked = set()
    for link in snapshot.links:
        if not link.visible(ctx) or not _known(link.source, entries):
            continue
        key = link.asset_id, link.revision
        doc = entries[link.source].document
        scoped = [a for a in assets[key] if (a.brand_ids, a.category_ids) == (doc.brand_ids, doc.category_ids)]
        if len(scoped) != 1:
            continue
        if link.verification == "conflict":
            blocked.add((link.source, *key))
            continue
        if link.verification != "verified" or len(proofs[link.evidence_id]) != 1:
            continue
        proof = next(iter(proofs[link.evidence_id]))
        if (proof.asset_id, proof.revision, proof.source) == (*key, link.source):
            reason = correction_reason(proof, entries[link.source], ctx)
            rows.add(Binding(scoped[0], link, proof, reason))
    return {r for r in rows if (r.link.source, r.link.asset_id, r.link.revision) not in blocked}


def _resource(a: ManualAsset, shared: bool) -> ImageResource:
    if a.kind not in {"manual", "installation", "wiring", "optical", "other"}:
        raise ValueError("图种不属于手册")
    return ImageResource(asset_id=a.asset_id, revision=a.revision, kind=a.kind,
                         availability=a.availability, quality=a.quality, shared=shared)


def _prefer_corrections(rows: set[Binding]) -> set[Binding]:
    # 先核验每条关联，再按原始引用裁决。位置有歧义也不能回退到已被纠正的编号。
    corrections = defaultdict(set)
    for row in rows:
        c = row.proof.correction
        if c and row.reason:
            for anchor in c.image_anchors:
                corrections[c.source, c.original].add((c.corrected, row.link.asset_id, row.link.revision, anchor))
    accepted = set()
    for row in rows:
        c = row.proof.correction
        if c and row.reason:
            ambiguous = len(corrections[c.source, c.original]) != 1
            accepted.add(replace(row, ambiguous=ambiguous))
        elif not any((row.link.source, n) in corrections for n in row.numbers()):
            accepted.add(row)
    return accepted


def _resolve(rows: set[Binding], entries: dict[SourceKey, Entry]) -> set[Binding]:
    rejected = set()
    candidates = set()
    ids = {s.evidence_id for s in entries}
    links = defaultdict(set)
    assets = defaultdict(set)
    for row in rows:
        l = row.link
        if row.proof.correction and not _consistent(l, row.proof, entries[l.source], row.reason):
            continue
        links[l.link_id].add(l)
        assets[l.asset_id, l.revision].add(row.asset)
        key = l.source, l.asset_id, l.revision
        if not _consistent(l, row.proof, entries[l.source], row.reason):
            rejected.add(key)
        if l.verification != "verified" or l.evidence_id in ids:
            continue
        try:
            _resource(row.asset, False)
            row.association()
            row.evidence()
        except ValueError:
            continue
        candidates.add(row)
    return _prefer_corrections({
        r for r in candidates if len(links[r.link.link_id]) == 1
        and len(assets[r.link.asset_id, r.link.revision]) == 1
        and (r.link.source, r.link.asset_id, r.link.revision) not in rejected})


def _stable(first: set[Binding], current: set[Binding]) -> set[Binding]:
    # 歧义是组裁决，不能充当关联身份。任一快照提出的可信异议都要保留。
    disputed = {(c.source, c.original) for r in first | current
                if r.ambiguous and (c := r.proof.correction)}
    before = {replace(r, ambiguous=False) for r in first}
    after = {replace(r, ambiguous=False) for r in current}
    return {replace(r, ambiguous=True) if (c := r.proof.correction) and (c.source, c.original) in disputed
            else r for r in before & after}


def read_pictures(catalog: ManualCatalog, ctx: QueryContext,
                  entries: dict[SourceKey, Entry], question: str, refresh: Callable[[], None]) -> set[Binding]:
    keys = frozenset(entries)
    if not keys:
        return set()
    try:
        first = _resolve(_visible(catalog.read(ctx, keys), ctx, entries), entries)
    except Exception:
        return set()
    refresh()
    if not entries:
        return set()
    try:
        current = _resolve(_visible(catalog.read(ctx, frozenset(entries)), ctx, entries), entries)
        wanted = _numbers(question)
        selected = set()
        for r in _stable(first, current):
            if wanted and not wanted.intersection(r.numbers()):
                continue
            text = entries[r.link.source].fragment.text
            local = scoped_question(question, r.numbers())
            targets = purposes(local or "")
            if targets and not any(t in r.proof.caption or t == "光路" and r.asset.kind == "optical" for t in targets):
                continue
            if not local or not direct_match(local, text, r.proof.caption):
                continue
            # 并列图不能用整段共用的主题替一张没有该主题的图注作证。
            description = r.proof.caption if len(_numbers(text)) > 1 else text + " " + r.proof.caption
            if compatible(local, r.proof.caption) and compatible(local, description, strict=True):
                selected.add(r)
        return selected
    except Exception:
        # 图片端口故障不应清空已经核实的正文，也不向外转述底层异常。
        return set()


def manual_targets(question: str, entries: list[Entry], rows: set[Binding]) -> list[Entry]:
    linked = {r.link.source for r in rows}
    wanted = _numbers(question)
    result = []
    for e in entries:
        f = e.fragment
        if SourceKey.of(e) in linked:
            result.append(e)
        elif wanted and not wanted.intersection(_numbers(f.text)):
            continue
        else:
            local = scoped_question(question, _numbers(f.text))
            if local and "接线" in purposes(local):
                # 只用该图号对应的描述，不能借用同段其他图片的接线用途。
                parts = re.split(r"(?=图\s*\d)", normalize(f.text))
                if not any("接线" in p and (not wanted or wanted & _numbers(p)) for p in parts):
                    continue
            if not local or not direct_match(local, f.text) or not compatible(local, f.text, strict=True):
                continue
            result.append(e)
    if flow_requested(question):
        # 有明确步骤序号时按流程展示，不让相似度靠前的后续步骤挤掉中间步骤。
        steps = [re.match(r"^\s*(\d{1,4})(?:\s+|[、)）])", e.fragment.text) for e in result]
        if all(steps) and len({(e.document.document_id, e.document.revision) for e in result}) == 1:
            ordered = sorted(zip(steps, result), key=lambda pair: int(pair[0][1]))
            return [e for _, e in ordered]
    elif requested(question):
        result.sort(key=lambda e: SourceKey.of(e) not in linked)
    return result


def representatives(groups: list[list[Entry]], rows: set[Binding], limit: int) -> list[list[Entry]]:
    """每个正文组先占一席。还有名额时分出其他有图的真实来源，答案仍按正文合并。"""
    linked = {r.link.source for r in rows if not r.ambiguous}
    ready = {r.link.source for r in rows if not r.ambiguous and r.asset.availability == "ready"}
    remaining = limit - len(groups)
    result = []
    for group in groups:
        ordered = sorted(group, key=lambda e: (SourceKey.of(e) not in ready, SourceKey.of(e) not in linked))
        primary = [ordered[0]]
        result.append(primary)
        for e in ordered[1:]:
            if remaining > 0 and SourceKey.of(e) in linked:
                result.append([e])
                remaining -= 1
            else:
                primary.append(e)
    return result


def _image(rows: list[Binding]) -> ImageRef:
    assets = {(r.asset.asset_id, r.asset.revision): r.asset for r in rows}
    shared = len({r.link.source for r in rows}) > 1
    links = [r.association() for r in rows]
    return ImageRef(match="linked_image", resources=[_resource(assets[k], shared) for k in sorted(assets)],
                    associations=links, evidence_ids=list(dict.fromkeys(i for l in links for i in l.evidence_ids)))


def attach_pictures(hit: RetrievalResult, rows: set[Binding], truncated: bool = False) -> RetrievalResult:
    if not hit.fragments:
        return hit
    owners = {f.fragment_id: f for f in hit.fragments}
    evidence = {e.evidence_id: e for e in hit.evidence}
    groups = defaultdict(list)
    warnings = []
    if re.search(r"(所有|全部)\s*的?\s*通知", hit.question) and any(
            t.endswith("通知") for t in requested(hit.question)):
        warnings.append("仅核实原文所述的通知设置，是否覆盖全部通知尚未确认。")
    if truncated and flow_requested(hit.question):
        warnings.append("当前返回数量未覆盖全部操作步骤。")
    found = set()
    covered = set()
    directions = set()
    for row in sorted(rows, key=lambda r: (r.asset.availability != "ready", r.link.link_id)):
        s, a = row.link.source, row.asset
        target = owners.get(s.fragment_id)
        if not target or (target.document_id, target.revision) != (s.document_id, s.revision):
            continue
        if s.evidence_id not in target.evidence_ids:
            continue
        if row.ambiguous:
            warnings.append(f"{row.reason}。图片归属尚未唯一核实，未返回该图。")
            continue
        evidence[row.proof.evidence_id] = row.evidence()
        found.update(row.numbers())
        covered.update(supported_targets(target.excerpt, row.proof.caption))
        directions.update(re.findall("输入|输出", row.proof.caption))
        key = (a.asset_id, a.revision)
        if a.content_hash and re.fullmatch("[0-9a-f]{64}", a.content_hash):
            key = ("sha256", a.content_hash, a.kind)
        groups[key].append(row)
        if a.availability != "ready":
            warnings.append(_WARN[a.availability])
        elif a.quality == "low":
            warnings.append("该图片清晰度较低，仅供参考，具体参数请以产品手册或原始规格资料为准。")
        elif a.quality == "unknown":
            warnings.append("手册图片质量待核")
    missing = _numbers(hit.question) - found
    unmet = requested(hit.question) - covered
    if unmet:
        warnings.append("尚未覆盖的配图目标：" + "、".join(sorted(unmet)))
    elif groups and all(word in hit.question for word in ("输入", "输出")) and len(directions) == 1:
        warnings.append("当前结果仅含" + next(iter(directions)) + "方向的配图，未覆盖两个方向。")
    if missing:
        warnings.append("未核验到指定配图：" + "、".join("图" + n for n in sorted(missing)))
    elif not groups:
        warnings.append("未取得可核验的手册配图，已保留原文。")
    payload = hit.model_dump()
    payload.update(images=[_image(group) for group in groups.values()], evidence=list(evidence.values()),
                   warnings=list(dict.fromkeys(hit.warnings + warnings)), status="partial" if warnings else hit.status)
    return RetrievalResult.model_validate(payload)
