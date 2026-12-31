"""只读联调包。待审核资料仅用于离线核查，不构造正式图片或产品发布记录。"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
import re
from typing import Any
from unicodedata import normalize
from uuid import uuid4

from rag_service.brands import load_brands
from rag_service.case_catalog import Case, MemoryCases
from rag_service.catalog import QueryContext, safe_label
from rag_service.contracts import RetrievalRequest
from rag_service.dispatcher import RetrievalDependencies, retrieve
from rag_service.knowledge_catalog import KnowledgeDocument, KnowledgeFragment, Original, Passage
from rag_service.retrieval_intent import CASE_NUMBER, _models
from rag_service.manual_targets import numbers
from scripts.local_documents import Library

Row = dict[str, Any]
SCOPE = "offline_review"


def _display(value: str) -> str:
    if not safe_label(value):
        raise ValueError("定位或标题不适合展示")
    return value.replace("/", "、")


def _candidate(row: Row) -> bool:
    return row.get("status") in ("approved", "pending") and row.get("redacted", True) is True


def _safe(value: Any) -> bool:
    if isinstance(value, dict):
        return all(_safe(x) for x in value.values())
    if isinstance(value, list):
        return all(_safe(x) for x in value)
    return not isinstance(value, str) or (safe_label(value) and not re.search(r"(?:https?:|file:|^/|[A-Z]:/)", value, re.I))


def _review(row: Row) -> Row:
    return {k: row[k] for k in ("status", "is_current", "redacted") if k in row}


def _read(root: Path) -> dict[str, list[Row]]:
    schema = json.loads((root / "contract.json").read_text("utf-8-sig"))
    tables = defaultdict(list)
    seen = set()
    with (root / "sample.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            item = json.loads(line, parse_float=Decimal)
            name, row = item["table"], item["row"]
            spec = schema[name]
            key = (name, *(row[field] for field in spec["pk"]))
            if None in key or key in seen:
                raise ValueError("缺失或重复的来源主键")
            seen.add(key)
            for field, kind in spec["columns"].items():
                if row.get(field) is not None and kind in {"pos", "amount", "numeric"}:
                    value = Decimal(str(row[field]))
                    if not value.is_finite() or (kind == "pos" and value <= 0) or (kind == "amount" and value < 0):
                        raise ValueError("无效数值")
                    row[field] = value
            tables[name].append(row)
    return tables


def _check(root: Path, asset: Row) -> str:
    key = asset["storage_key"]
    if not key:
        return "外链缺图" if asset["quality"] == "external" else "缺少文件"
    if Path(key).anchor or ".." in Path(key).parts or ":" in key:
        return "路径拒绝"
    try:
        path = (root / key).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            return "路径拒绝"
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError, ValueError):
        return "文件不可读"
    return "本地摘要一致" if digest == asset["sha256"] else "摘要冲突"


@dataclass
class Package:
    root: Path
    tables: dict[str, list[Row]]
    batch: str

    @classmethod
    def load(cls, root: Path) -> "Package":
        tables = _read(root)
        batch, = tables["import_batch"]
        return cls(root.resolve(), tables, batch["batch_id"])

    def with_cases(self, snapshot: Path) -> "Package":
        """内部快照只补原文归属，同键的原始记录必须一致。"""
        chunks = {r["chunk_id"]: dict(r) for r in self.rows("chunk")}
        for row in json.loads(snapshot.read_text("utf-8-sig")):
            case, = self.rows("solution_case", case_id=row["case_id"], document_id=row["document_id"])
            doc, = self.rows("document", document_id=row["document_id"])
            if not (_candidate(case) and _candidate(doc) and row["status"] == "pending" and row["redacted"] is True):
                raise ValueError("内部案例状态异常")
            current = chunks.setdefault(row["chunk_id"], row)
            if any(current[k] != v for k, v in row.items() if k in current):
                raise ValueError("切片身份或原文冲突")
            current["case_id"] = row["case_id"]
        return Package(self.root, {**self.tables, "chunk": list(chunks.values())}, self.batch)

    def rows(self, table: str, **filters: str) -> list[Row]:
        return [r for r in self.tables.get(table, []) if r.get("batch_id", self.batch) == self.batch
                and all(r.get(k) == v for k, v in filters.items())]

    def images(self, table: str, field: str, ids: list[str]) -> list[Row]:
        groups: dict[str, Row] = {}
        for link in self.rows(table):
            if link[field] not in ids or not _candidate(link):
                continue
            aid = link["asset_id"]
            assets = self.rows("asset", asset_id=aid)
            if not assets or not _candidate(assets[0]):
                continue
            asset = assets[0]
            if table == "variant_asset" and asset["purpose"] != "dimension":
                continue
            if aid not in groups:
                groups[aid] = dict(asset_id=aid, quality=asset["quality"], status=asset["status"],
                                   upstream_displayable=asset["displayable"], publishable=False, check=_check(self.root, asset), links=[])
            detail = {k: link[k] for k in (
                field, "link_id", "locator", "caption", "status", "conflict_note", "is_shared"
            ) if k in link}
            if link.get("conflict_note") is not None:
                detail["blocked_by"] = "conflict_note"
            elif link["status"] == "pending" or asset["status"] == "pending":
                detail["blocked_by"] = "待审核"
            groups[aid]["links"].append(detail)
        return list(groups.values())

    def specs(self, product: Row, tail: str) -> Row:
        mounts = set(re.findall(r"(?<![A-Z0-9])(?:[A-Z]|M\d+)(?![A-Z0-9])", tail.upper()))
        axis = re.search(r"([XYZ])\s*向?\s*分辨率", tail.upper())
        if axis:
            mounts.discard(axis[1])
        selected = []
        for variant in self.rows("variant", product_id=product["product_id"]):
            if not _candidate(variant):
                continue
            vid = variant["variant_id"]
            interfaces = [i["interface_code"] for i in self.rows("variant_interface", variant_id=vid, kind="mount")]
            if mounts and not mounts.intersection(i.upper() for i in interfaces):
                continue
            row = dict(variant_id=vid, mount=interfaces, status=variant["status"], orderable=variant["is_orderable"])
            if axis:
                field = axis[1].lower() + "_resolution_mm"
                data = self.rows("spec_camera3d", variant_id=vid)
                value = data[0].get(field) if data else None
                row[field] = str(value) if value is not None else "参数库未收录"
            selected.append(row)
        ids = [s["variant_id"] for s in selected]
        status = "no_match" if not ids else "clarify" if len(ids) > 1 else "candidate"
        return dict(route="structured", status=status, model=product["model_raw"], product_id=product["product_id"],
                    variants=selected, reason="未匹配规格" if not ids else "请确认规格" if len(ids) > 1 else None,
                    images=self.images("variant_asset", "variant_id", ids))

    def library(self, docs: list[Row], only: set[str] | None = None) -> Library:
        lib = Library()
        for d in docs:
            ident = d["document_id"]
            cases = self.rows("solution_case", document_id=ident)
            if len(cases) > 1 or (cases and not _candidate(cases[0])):
                continue
            # unknown 只用于内存目录要求的非空版本，输出保留原始空值。
            common = dict(document_id=ident, revision=d["version"] or "unknown", scope=SCOPE, batch=self.batch)
            title = _display(d["title"])
            kind = "case" if cases else d["doc_type"] if d["doc_type"] in ("manual", "faq") else "article"
            lib.documents.append(KnowledgeDocument(**common, title=title, kind=kind,
                                                   applicability="specific" if d["brand_id"] else "unknown",
                                                   brand_ids=(d["brand_id"],) if d["brand_id"] else ()))
            if cases:
                case = cases[0]
                lib.cases.append(Case(**common, case_id=case["case_id"], title=_display(case["title"]),
                                      industry=case["industry"] or ""))
            for c in sorted(self.rows("chunk", document_id=ident), key=lambda r: r["seq"]):
                cid = c["chunk_id"]
                if c["redacted"] is not True or not _candidate(c) or (only is not None and cid not in only):
                    continue
                anchor = c["anchor"] or (f"第 {c['page_from']} 页" if c["page_from"] else "")
                passage = Passage(anchor, c["body"], c["page_from"], c["section_path"] or "")
                lib.fragments.append(KnowledgeFragment(**common, fragment_id=cid, evidence_id=cid,
                                     anchor=passage.anchor, text=passage.text, page=passage.page, section=passage.section))
                lib.originals.append(Original(**common, fragment_id=cid, passage=passage))
        return lib

    def linked(self, product: Row, docs: list[Row]) -> Row:
        # 型号走主键关联，词项检索只确认关联证据所在的原文，不用型号绕过参数查询保护。
        matches = []
        model = product["model_raw"]
        pattern = r"(?<![a-z0-9./-])" + re.escape(model) + r"(?![a-z0-9./-])"
        for link in self.rows("document_product", product_id=product["product_id"]):
            cid, _, excerpt = (link["evidence"] or "").partition(" / ")
            if not _candidate(link) or not re.search(pattern, excerpt, re.I):
                continue
            doc = [d for d in docs if d["document_id"] == link["document_id"]]
            chunks = self.rows("chunk", document_id=link["document_id"], chunk_id=cid)
            if not doc or not chunks or not _candidate(chunks[0]) or not re.search(pattern, chunks[0]["body"], re.I):
                continue
            phrases = [v for v in re.findall(r"[\u4e00-\u9fff]{2,}", excerpt) if v in chunks[0]["body"]]
            if not phrases:
                continue
            term = max(phrases, key=len)
            hit = self.search(term, doc, {cid})
            if hit["sources"]:
                matches.append(dict(link_id=link["link_id"], term=term, confidence=link["confidence"],
                                    status=link["status"], retrieval=hit))
        return dict(route="document_product", product_id=product["product_id"], matches=matches,
                    status="candidate" if matches else "no_match", reason=None if matches else "关联原文未核实")

    def search(self, question: str, docs: list[Row], ids: set[str] | None = None) -> Row:
        lib = self.library(docs, ids)
        deps = RetrievalDependencies(brands=load_brands(), knowledge=lib.knowledge(), cases=MemoryCases(tuple(lib.cases)))
        ctx = QueryContext(uuid4().hex, frozenset({SCOPE}), self.batch)
        intent = "manual" if docs and all(d["doc_type"] == "manual" for d in docs) else "auto"
        hit = retrieve(RetrievalRequest(question=question, intent=intent), ctx, deps)
        found = [f.fragment_id for f in hit.fragments]
        indexed = {(f.document_id, f.fragment_id, f.revision): f for f in lib.fragments}
        ordered = [indexed[r.document_id, r.fragment_id, r.revision] for r in hit.fragments]
        records = {d["document_id"]: d for d in docs}
        chunks = {r["chunk_id"]: r for r in self.rows("chunk")}
        sources = [dict(chunk_id=f.fragment_id, document_id=f.document_id, version=records[f.document_id]["version"],
                        document=_review(records[f.document_id]), chunk=_review(chunks[f.fragment_id]),
                        anchor=f.anchor, page=f.page, seq=chunks[f.fragment_id]["seq"],
                        case_id=chunks[f.fragment_id].get("case_id"))
                   for f in ordered]
        images = self.images("asset_chunk", "chunk_id", list(found))
        if requested := numbers(question):
            for image in images:
                image["links"] = [link for link in image["links"]
                                  if set(requested).intersection(numbers(link.get("caption") or ""))]
            images = [image for image in images if image["links"]]
        cases = [x.case_id for x in hit.cases]
        images.extend(self.images("case_asset", "case_id", cases))
        warnings = list(hit.warnings)
        if images:
            warnings.append("图片仅核查上游关联，不可发布。")
        return dict(route="retrieve", status=hit.status, answer=hit.answer, warnings=warnings,
                    sources=sources, cases=cases, images=images,
                    reason=hit.error_code or (hit.answer if not sources else None))

    def query(self, question: str) -> Row:
        result = self._query(normalize("NFKC", question).strip())
        output = dict(batch_id=self.batch, internal_only=True, **result)
        if not _safe(output):
            return dict(status="blocked", internal_only=True, reason="输出含不安全定位")
        return output

    def _query(self, q: str) -> Row:
        docs = [d for d in self.rows("document") if d["redacted"] is True and _candidate(d) and d["doc_type"] != "evaluation"]
        choices = [p for p in self.rows("product") if re.search(
            r"(?<![a-z0-9./-])" + re.escape(p["model_search"]) + r"(?![a-z0-9./-])", q.casefold())]
        if len(choices) > 1:
            return dict(status="clarify", reason="多个型号")
        number = CASE_NUMBER.search(q)
        if choices and not number:
            product = choices[0]
            model = product["model_raw"]
            if not re.search("依据|资料|文档|手册", q):
                return self.specs(product, re.sub(re.escape(model), "", q, flags=re.I))
            return self.linked(product, docs)
        if number:
            rows = [c for c in self.rows("solution_case") if _candidate(c)
                    and any(d["document_id"] == c["document_id"] for d in docs)
                    and re.search(r"案例\s*" + number[1] + r"(?!\d)", c["locator"])]
            if len(rows) != 1:
                return dict(status="clarify" if rows else "no_match", reason="案例定位不唯一或缺失")
            case = rows[0]
            bom = sorted(self.rows("case_bom", case_id=case["case_id"]), key=lambda r: r["line_no"])
            doc = next(d for d in docs if d["document_id"] == case["document_id"])
            if choices or _models(q):
                model = choices[0]["model_raw"] if choices else None
                matches = [r for r in bom if model and r["match_status"] == "matched"
                           and (r["model_raw"] or "").casefold() == model.casefold()]
                return dict(route="case_bom", case_id=case["case_id"], document_id=doc["document_id"],
                            locator=case["locator"], status="candidate" if matches else "no_match",
                            answer="当前配置命中该型号，待审核。" if matches else "当前配置未找到该型号的采用依据。",
                            configuration=[{k: r[k] for k in ("line_no", "bom_id", "model_raw", "variant_id")}
                                           for r in matches])
            question = q[number.end():].strip(" ：的")
            mapped = [r for r in self.rows("chunk", document_id=doc["document_id"])
                      if r.get("case_id") == case["case_id"]]
            if question and not re.search("配置|清单|BOM", question, re.I):
                if not mapped:
                    return dict(status="no_match", reason="没有对应案例的切片映射")
                # 只读限定切片，不让一文一案的案例目录继承整本合集。
                subset = Package(self.root, {"chunk": mapped}, self.batch)
                result = subset.search(question, [doc])
                return dict(case_id=case["case_id"], **result)
            return dict(route="structured", status="candidate", review=_review(case), case_id=case["case_id"],
                        title=_display(case["title"]), version=doc["version"], document=_review(doc),
                        document_id=case["document_id"], locator=case["locator"],
                        configuration=[{k: r[k] for k in ("bom_id", "line_no", "component",
                                                           "match_status", "variant_id")} for r in bom])
        if _models(q) and re.search(r"[a-z]+[-\d][a-z0-9.-]*\d", q, re.I):
            return dict(status="no_match", reason="样例未匹配型号")
        return self.search(q, docs)
