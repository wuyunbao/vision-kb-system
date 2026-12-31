"""仅发布两次授权读取均能证明的案例插图关系。"""

import re
from collections import defaultdict
from dataclasses import dataclass

from .candidates import SourceKey
from .case_catalog import CaseAsset, CaseLink, CasePictures, CaseProof, Owner, public
from .catalog import QueryContext
from .contracts import EvidenceRef, ImageAssociation, ImageRef, ImageResource
from .knowledge_catalog import Entry


@dataclass(frozen=True, slots=True)
class Picture:
    asset: CaseAsset
    link: CaseLink
    proof: CaseProof

    def resource(self, shared: bool) -> ImageResource:
        a = self.asset
        return ImageResource(asset_id=a.asset_id, revision=a.revision, availability=a.availability,
                             quality=a.quality, kind="case", shared=shared)

    def reference(self) -> EvidenceRef:
        p = self.proof
        return EvidenceRef(evidence_id=p.evidence_id, document_id=p.source.document_id,
                           revision=p.source.revision, anchor=p.anchor, completeness="complete",
                           claim=f"案例章节「{p.source.section}」引用插图，仅证明引用关系。")

    def association(self) -> ImageAssociation:
        l = self.link
        return ImageAssociation(link_id=l.link_id, asset_id=l.asset_id, revision=l.revision,
                                target_kind="case", extent="case", target_id=l.case_id,
                                verification="verified", evidence_ids=[l.source.evidence_id, l.evidence_id])


def _valid(pic: Picture, reserved: set[str]) -> bool:
    l, p = pic.link, pic.proof
    if (p.case_id, p.source, p.asset_id, p.revision, p.anchor) != (
            l.case_id, l.source, l.asset_id, l.revision, l.anchor):
        return False
    if p.evidence_id in reserved or not public(p.anchor) or "/" in p.anchor:
        return False
    if not all(public(v) for v in (l.link_id, l.evidence_id, l.asset_id, l.revision)):
        return False
    try:
        pic.resource(False)
        pic.reference()
        pic.association()
    except ValueError:
        return False
    return True


def _known(owner: Owner, entries: dict[Owner, Entry]) -> bool:
    s = owner.source
    return (type(s) is SourceKey and (s.page is None or type(s.page) is int)
            and owner in entries and bool(s.section.strip()))


@dataclass(frozen=True, slots=True)
class Read:
    pictures: frozenset[Picture] = frozenset()
    incomplete: frozenset[Owner] = frozenset()


def resolve(port: CasePictures, ctx: QueryContext, entries: dict[Owner, Entry],
            reserved: set[str]) -> Read:
    if not entries:
        return Read()
    snap = port.read(ctx, frozenset(entries))
    assets = defaultdict(set)
    proofs = defaultdict(set)
    links = defaultdict(set)
    blocked = set()
    incomplete = set()
    pending = set()
    for a in snap.assets:
        if a.visible(ctx):
            assets[a.asset_id, a.revision].add(a)
    for p in snap.proofs:
        if p.visible(ctx) and _known(Owner(p.case_id, p.source), entries):
            proofs[p.evidence_id].add(p)
    for l in snap.links:
        owner = Owner(l.case_id, l.source)
        if not l.visible(ctx) or not _known(owner, entries):
            continue
        doc = entries[owner].document
        eligible = [a for a in assets[l.asset_id, l.revision]
                    if (a.brand_ids, a.category_ids) == (doc.brand_ids, doc.category_ids)]
        if len(eligible) != 1:
            continue
        if l.verification == "conflict":
            blocked.add((owner, l.asset_id, l.revision))
            incomplete.add(owner)
        elif l.verification == "verified":
            links[l.link_id].add((l, eligible[0]))
        elif l.verification == "pending":
            pending.add((owner, l.asset_id, l.revision))
    accepted = set()
    for group in links.values():
        for l, asset in group:
            owner = Owner(l.case_id, l.source)
            if (owner, l.asset_id, l.revision) in blocked:
                continue
            if len(group) != 1 or len(proofs[l.evidence_id]) != 1:
                incomplete.add(owner)
                continue
            pic = Picture(asset, l, next(iter(proofs[l.evidence_id])))
            if _valid(pic, reserved):
                accepted.add(pic)
                pending.discard((owner, l.asset_id, l.revision))
            else:
                incomplete.add(owner)
    incomplete.update(owner for owner, _, _ in pending)
    return Read(frozenset(accepted), frozenset(incomplete))


def stable(first: Read, last: Read, owners: set[Owner]) -> Read:
    def owner(p: Picture) -> Owner:
        return Owner(p.link.case_id, p.link.source)

    changed = {owner(p) for p in first.pictures ^ last.pictures}
    kept = frozenset(p for p in first.pictures & last.pictures if owner(p) in owners)
    return Read(kept, frozenset((changed | first.incomplete | last.incomplete) & owners))


def _group(rows: list[Picture]) -> ImageRef:
    resources = {(p.asset.asset_id, p.asset.revision): p for p in rows}
    shared = len({p.link.case_id for p in rows}) > 1
    links = [p.association() for p in rows]
    return ImageRef(match="linked_image", resources=[resources[k].resource(shared) for k in sorted(resources)],
                    associations=links, evidence_ids=list(dict.fromkeys(i for l in links for i in l.evidence_ids)))


def images(rows: list[Picture], warnings: list[str]) -> list[ImageRef]:
    groups = defaultdict(list)
    status = {"remote_only": "案例图片尚未在内网落地。", "missing": "案例图片缺失。", "unreadable": "案例图片不可读。"}
    for pic in rows:
        a = pic.asset
        key = (a.asset_id, a.revision)
        if a.content_hash and re.fullmatch("[0-9a-f]{64}", a.content_hash):
            key = ("hash", a.content_hash, "case")
        groups[key].append(pic)
        if a.availability != "ready":
            warnings.append(status[a.availability])
        elif a.quality == "low":
            warnings.append("该图片清晰度较低，仅供参考，具体参数请以产品手册或原始规格资料为准。")
        elif a.quality == "unknown":
            warnings.append("案例图片质量尚未确认。")
    return [_group(group) for group in groups.values()]
