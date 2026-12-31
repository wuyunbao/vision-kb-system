"""已发布视图适配。部署者注入专用只读连接、固定发布批次和受控图片根目录。"""
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from .brands import load_brands
from .candidates import SourceKey
from .case_catalog import Case, MemoryCases, CaseAsset, CaseLink, CaseProof, CaseSnapshot, MemoryPictures, Owner
from .case_images import resolve
from .catalog import QueryContext
from .dispatcher import RetrievalDependencies
from .image_access import ImageBytes, ImageKey, Permission, Version
from .knowledge_catalog import Entry, KnowledgeDocument, KnowledgeFragment, MemoryKnowledgeCatalog, Original, Passage
from .manual_catalog import FigureLink, FigureProof, ManualAsset, ManualSnapshot, MemoryManualCatalog
from .published_products import ProductViews
from .request_context import Authorized
from .knowledge_catalog import verified_entries
from .manual_images import _resolve, _visible

# 授权域分别为手册 document_id 或案例 case_id，不能用合集 ID 扩展案例权限。
SQL = """
WITH scopes AS (SELECT jsonb_array_elements_text(%s::jsonb) AS id),
allowed AS MATERIALIZED (
 SELECT c.chunk_id,c.document_id,c.seq,c.title,c.doc_type,c.version,s.document_sha256,
        c.body,c.section_path,c.page_from,c.page_to,c.brand_id,c.category_id,s.anchor,m.case_id,k.title AS case_title,k.industry
 FROM vision.v_chunks c
 JOIN vision.v_chunk_sources s USING (document_id,chunk_id,seq)
 LEFT JOIN vision.v_case_chunks m USING (document_id,chunk_id,seq)
 LEFT JOIN vision.v_cases k ON k.case_id=m.case_id
 WHERE c.doc_type NOT IN ('internal_backlog','evaluation') AND c.version IS NOT DISTINCT FROM s.version AND
 ((c.doc_type IN ('manual','knowledge','faq','sdk') AND c.document_id IN (SELECT id FROM scopes) AND m.case_id IS NULL)
 OR (k.case_id IN (SELECT id FROM scopes) AND m.version IS NOT DISTINCT FROM c.version))
)
, pictures AS MATERIALIZED (
 SELECT * FROM vision.v_chunk_image_sources WHERE chunk_id IN (SELECT chunk_id FROM allowed)
), case_pics AS MATERIALIZED (
 SELECT * FROM vision.v_case_image_sources WHERE case_id IN (SELECT case_id FROM allowed)
), media AS MATERIALIZED (
 SELECT * FROM vision.v_image_info WHERE asset_id IN
 (SELECT asset_id FROM pictures UNION ALL SELECT asset_id FROM case_pics)
)
SELECT jsonb_build_object(
 'texts', (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.document_id,a.seq) FROM allowed a),
 'images', (SELECT jsonb_agg(to_jsonb(i) ORDER BY i.chunk_id,i.asset_id)
 FROM (
   SELECT a.chunk_id,i.asset_id,i.caption,i.locator,i.sha256,i.storage_key,i.purpose,
          info.format,a.case_id,NULL::text AS link_id
   FROM pictures i JOIN allowed a USING(chunk_id)
   JOIN media info USING(asset_id,sha256,storage_key,purpose)
   WHERE a.case_id IS NULL AND a.doc_type='manual'
   UNION ALL
   SELECT a.chunk_id,j.asset_id,j.caption,j.locator,j.sha256,j.storage_key,j.purpose,
          info.format,a.case_id,j.link_id
   FROM case_pics j JOIN allowed a USING(case_id)
   JOIN media info USING(asset_id,sha256,storage_key,purpose)
   WHERE EXISTS (SELECT 1 FROM pictures x
                 WHERE x.chunk_id=a.chunk_id AND x.asset_id=j.asset_id AND x.sha256=j.sha256)
      OR (a.anchor=j.locator AND (SELECT count(*) FROM allowed b
          WHERE b.case_id=a.case_id AND b.anchor=j.locator)=1 AND NOT EXISTS
          (SELECT 1 FROM pictures x WHERE x.asset_id=j.asset_id))
 ) i WHERE i.format IN ('PNG','JPEG')))
"""


@dataclass(frozen=True)
class PublishedRows:
    texts: tuple[dict[str, Any], ...]
    images: tuple[dict[str, Any], ...]

    @classmethod
    def parse(cls, data: dict[str, Any]) -> "PublishedRows":
        return cls(tuple(data["texts"] or ()), tuple(data["images"] or ()))


@dataclass(frozen=True)
class Postgres:
    """connect 返回新的 PostgreSQL DB-API 连接，使用 %s 参数及 JSONB 解码。"""
    connect: Callable[[], Any]

    def __call__(self, scopes: frozenset[str]) -> PublishedRows:
        with closing(self.connect()) as conn, closing(conn.cursor()) as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(SQL, (json.dumps(sorted(scopes)),))
            return PublishedRows.parse(cur.fetchone()[0])


@dataclass(frozen=True)
class Binding:
    asset: ManualAsset | CaseAsset
    link: FigureLink | CaseLink
    proof: FigureProof | CaseProof
    storage: str
    media: str


@dataclass(frozen=True)
class Content:
    knowledge: MemoryKnowledgeCatalog
    cases: MemoryCases
    mapping: tuple[tuple[str, str], ...]
    bindings: tuple[Binding, ...]

    def figures(self) -> ManualSnapshot:
        rows = [b for b in self.bindings if isinstance(b.link, FigureLink)]
        return ManualSnapshot(tuple(dict.fromkeys(x.asset for x in rows)),
                              tuple(x.link for x in rows), tuple(x.proof for x in rows))

    def pictures(self) -> MemoryPictures:
        rows = [b for b in self.bindings if isinstance(b.link, CaseLink)]
        return MemoryPictures(CaseSnapshot(tuple(dict.fromkeys(x.asset for x in rows)),
                                          tuple(x.link for x in rows), tuple(x.proof for x in rows)))


_MANUAL = {"illustration", "optical", "structure", "workflow", "workpiece", "defect"}
_KINDS = {"manual": "manual", "faq": "faq", "knowledge": "article", "sdk": "article"}


def _binding(row: dict[str, Any], entry: Entry) -> Binding | None:
    src, doc = SourceKey.of(entry), entry.document
    aid, digest, purpose = row["asset_id"], row["sha256"], row["purpose"]
    owner = row.get("case_id")
    fmt = row.get("format", "PNG")
    if not row["locator"] or fmt not in {"PNG", "JPEG"} or not row.get("storage_key"):
        return None
    if owner:
        if (doc.kind != "case" or owner != entry.fragment.scope or not row.get("link_id")
                or purpose not in _MANUAL | {"case_image"}):
            return None
    elif doc.kind != "manual" or purpose not in _MANUAL or not row["caption"]:
        return None
    ref = sha256(json.dumps([src.model_dump(), aid, digest, row["locator"], row["caption"], owner,
                             row.get("link_id"), purpose, fmt], sort_keys=True).encode()).hexdigest()[:32]
    common = dict(scope=entry.fragment.scope, batch=entry.fragment.batch, asset_id=aid, revision="img_" + ref)
    quality = "low" if row.get("quality") == "low" else "normal"
    attrs = dict(**common, availability="ready", quality=quality, content_hash=digest,
                 brand_ids=doc.brand_ids, category_ids=doc.category_ids)
    fields = dict(**common, source=src, evidence_id="ev_" + ref, anchor=row["locator"].replace(" / ", " · "))
    media = "image/" + fmt.lower()
    if owner:
        link = CaseLink(**fields, case_id=owner, link_id=row["link_id"], verification="verified")
        return Binding(CaseAsset(**attrs), link, CaseProof(**fields, case_id=owner), row["storage_key"], media)
    asset = ManualAsset(**attrs, kind="optical" if purpose == "optical" else "manual")
    figure = FigureLink(**fields, link_id="fig_" + ref, verification="verified")
    proof = FigureProof(**fields, page=entry.fragment.page, caption=row["caption"])
    return Binding(asset, figure, proof, row["storage_key"], media)


def _anchor(row: dict[str, Any]) -> str:
    if (row["anchor"] or "").strip():
        return row["anchor"]
    start, end = row["page_from"], row.get("page_to")
    if not start or (end is not None and end < start):
        return ""
    return f"第 {start}–{end} 页" if end and end != start else f"第 {start} 页"


def _build(rows: PublishedRows, ctx: QueryContext) -> Content:
    entries: dict[str, Entry] = {}
    originals, mapping = [], []
    cases: dict[str, Case] = {}
    documents: dict[tuple[str, str], KnowledgeDocument] = {}
    for row in rows.texts:
        owner, doc, cid = row["case_id"], row["document_id"], row["chunk_id"]
        scope = owner or doc
        revision = row["version"] or (row["document_sha256"] or "")[:32]
        if scope not in ctx.scopes or not revision or not _anchor(row):
            continue
        if row["doc_type"] in {"evaluation", "internal_backlog"} or not owner and row["doc_type"] not in _KINDS:
            continue
        if cid in entries:
            raise ValueError("发布切片归属不唯一")
        common = dict(scope=scope, batch=ctx.batch, revision=revision, document_id=doc)
        if owner:
            case = Case(**common, case_id=owner, title=row["case_title"].replace("/", "、"),
                        industry=row.get("industry") or "")
            if cases.setdefault(owner, case) != case:
                raise ValueError("案例来源冲突")
            mapping.append((owner, cid))
        doc_row = KnowledgeDocument(**common, title=row["title"].replace("/", "、"),
                                    kind="case" if owner else _KINDS[row["doc_type"]],
                                    applicability="specific" if row["brand_id"] or row["category_id"] else "unknown",
                                    brand_ids=(row["brand_id"],) if row["brand_id"] else (),
                                    category_ids=(row["category_id"],) if row["category_id"] else ())
        first = documents.setdefault((doc, revision), doc_row)
        if first != doc_row:
            if replace(doc_row, scope=first.scope) != first:
                raise ValueError("同一文档元数据不一致")
            doc_row = first
        passage = Passage(_anchor(row), row["body"], row["page_from"], row["section_path"] or "", row.get("page_to"))
        frag = KnowledgeFragment(**common, fragment_id=cid, evidence_id=cid, text=passage.text,
                                 page=passage.page, page_to=passage.page_to, section=passage.section, anchor=passage.anchor)
        entries[cid] = Entry(doc_row, frag)
        originals.append(Original(**common, fragment_id=cid, passage=passage))
    knowledge = MemoryKnowledgeCatalog(tuple(dict.fromkeys(x.document for x in entries.values())),
                                       tuple(x.fragment for x in entries.values()), tuple(originals))
    bindings = tuple(b for i in rows.images if i["chunk_id"] in entries
                     and (b := _binding(i, entries[i["chunk_id"]])))
    return Content(knowledge, MemoryCases(tuple(cases.values())), tuple(mapping), bindings)


@dataclass(frozen=True)
class Published:
    fetch: Callable[[frozenset[str]], PublishedRows]
    root: Path
    batch: str

    @classmethod
    def from_postgres(cls, connect: Callable[[], Any], root: Path, batch: str) -> "Published":
        """调用方用受信配置构造 psycopg2 连接工厂，每次返回独立只读账号连接。"""
        return cls(Postgres(connect), root, batch)

    @property
    def products(self) -> ProductViews | None:
        return ProductViews(self.fetch.connect, self.batch) if isinstance(self.fetch, Postgres) else None

    def _load(self, ctx: QueryContext) -> Content:
        if self.batch != ctx.batch:
            raise PermissionError
        data = _build(self.fetch(ctx.scopes), ctx)
        return replace(data, bindings=tuple(
            b if self._local(b.storage) else replace(b, asset=replace(b.asset, availability="missing"))
            for b in data.bindings))

    def dependencies(self, ctx: QueryContext) -> RetrievalDependencies:
        data = self._load(ctx)
        return RetrievalDependencies(brands=load_brands(), knowledge=data.knowledge, cases=data.cases,
                                     case_chunks=data.mapping, case_pictures=data.pictures(), product_views=self.products,
                                     manual_images=MemoryManualCatalog(data.figures()))

    def _allowed(self, auth: Authorized, key: ImageKey) -> tuple[Binding, ...]:
        ctx = auth.context
        data = self._load(ctx)
        # 读取时重查视图和原文，不能仅凭用户提交的资源标识或文件摘要授权。
        entries = verified_entries(data.knowledge, ctx, data.knowledge.read(ctx))
        index = {SourceKey.of(e): e for e in entries if e.document.kind == "manual"}
        valid = {r.link for r in _resolve(_visible(data.figures(), ctx, index), index)}
        owners = {Owner(e.fragment.scope, SourceKey.of(e)): e for e in entries if e.document.kind == "case"}
        checked = resolve(data.pictures(), ctx, owners, {SourceKey.of(e).evidence_id for e in entries})
        valid.update(p.link for p in checked.pictures)
        return tuple(b for b in data.bindings if b.link in valid
                     and (b.asset.asset_id, b.asset.revision) == (key.asset_id, key.revision))

    def permissions(self, auth: Authorized, key: ImageKey) -> tuple[Permission, ...]:
        if key.revision.startswith("dim_") and (views := self.products):
            return views.permissions(auth, key)
        allowed = self._allowed(auth, key)
        if not allowed:
            return ()
        first = allowed[0]
        resource = Version(**key.model_dump(), kind="case" if isinstance(first.asset, CaseAsset) else first.asset.kind,
                           digest=first.asset.content_hash, media_type=first.media,
                           availability=first.asset.availability, quality=first.asset.quality, shared=False)
        return tuple(Permission(resource=resource, scope=b.link.scope, batch=self.batch,
                                user=auth.actor.user, conversation=auth.actor.conversation, active=True,
                                link_id=b.link.link_id, evidence_id=b.proof.evidence_id,
                                verification=b.link.verification, displayable=True)
                     for b in allowed)

    def read(self, auth: Authorized, key: ImageKey, limit: int) -> ImageBytes | None:
        if key.revision.startswith("dim_") and (views := self.products):
            names = {d.name for d in views.bindings(auth, key)}
        else:
            names = {b.storage for b in self._allowed(auth, key)}
        if len(names) != 1:
            return None
        path = self._local(names.pop())
        if not path:
            return None
        with path.open("rb") as stream:
            return ImageBytes(key, self.batch, stream.read(limit + 1))

    def _local(self, name: str) -> Path | None:
        relative = Path(name)
        if relative.anchor or ".." in relative.parts or ":" in str(relative):
            return None
        try:
            path = (self.root / relative).resolve(strict=True)
            return path if path.is_relative_to(self.root.resolve()) and path.is_file() else None
        except (OSError, ValueError, RuntimeError):
            return None
