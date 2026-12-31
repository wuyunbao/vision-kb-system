"""核对 /retrieve 的分项、来源索引及事实身份；不重新判定型号或资料版本。"""
import unicodedata
from collections.abc import Iterator
from typing import Literal

from pydantic import Field

if __package__:
    from . import image_retrieval_contracts as c
else:
    import image_retrieval_contracts as c


class _Fragment(c.Fragment):
    excerpt: c.Text


class _Evidence(c.Evidence):
    claim: c.Text
    quote: c.Text | None


class _Result(c.ImagePart):
    schema_version: Literal["1"]
    request_id: c.Id
    question: str
    answer: c.Text
    fragments: list[_Fragment]
    evidence: list[_Evidence]


class _Part(c.Contract):
    result: _Result
    top_k: c.Limit
    mode: c.Mode
    min_score: c.Score | None


class _Ref(c.Contract):
    kind: Literal["product", "variant", "fragment", "case", "resource", "document", "link", "evidence"]
    id: c.Id
    revision: c.Revision | None
    parts: list[int]
    case_section: c.Text | None


class _Response(c.Contract):
    request_id: c.Id
    status: c.Status
    parts: list[_Part] = Field(max_length=4)
    sources: list[_Ref]
    warnings: list[c.Text]
    missing_fields: list[c.Missing]
    error_code: c.Code | None
    message: str


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("响应不一致")


_SAFE_ERRORS = {"timeout": "查询超时", "unavailable": "检索服务暂不可用", "internal": "查询失败，请稍后重试"}


def _status(data: _Response) -> None:
    _require(not data.error_code and not data.message and data.status != "error")
    if not data.parts:
        _require(data.status == "clarify" and bool(data.warnings and data.missing_fields))
        return
    states, notes, fields = set(), [], []
    for n, part in enumerate(data.parts, 1):
        r = part.result
        _require(r.request_id == data.request_id and (r.status == "error") == bool(r.error_code))
        _require(r.error_code not in {"access_denied", "invalid_request", "invalid_response"})
        states.add(r.status)
        hits = bool(r.products or r.fragments or r.images or r.cases)
        if r.status in {"ok", "partial"}:
            _require(hits and (r.status == "ok" or bool(r.warnings)))
        if r.status in {"no_match", "error"}:
            _require(not (hits or r.evidence or r.documents))
        if r.status == "error":
            _require(not (r.question or r.warnings or r.missing_fields))
            _require(r.error_code is not None and r.answer == _SAFE_ERRORS.get(r.error_code))
        if r.status == "clarify":
            _require(bool(r.missing_fields or r.warnings))
        if r.status != "ok":
            reason = "、".join(r.warnings) if r.status == "partial" else r.answer
            notes.append(f"第{n}项（{r.status}）{reason}")
            fields.extend(r.missing_fields)
    if states == {"ok"}:
        expected = "ok"
    elif states & {"ok", "partial"}:
        expected = "partial"
    else:
        _require("error" not in states)
        expected = "clarify" if "clarify" in states else "no_match"
    _require(data.status == expected and data.warnings == notes and data.missing_fields == list(dict.fromkeys(fields)))


_KINDS = {
    "drawing": ("product", {"dimension"}),
    "manual": ("fragment", {"manual", "installation", "wiring", "optical", "other"}),
    "case": ("case", {"case"}),
}


def _local(r: _Result, body: set[str]) -> None:
    docs = {(d.document_id, d.revision) for d in r.documents}
    evidence = {e.evidence_id: e for e in r.evidence}
    _require(all((e.document_id, e.revision) in docs for e in r.evidence))
    targets = {"product": {p.product_id: p for p in r.products},
               "fragment": {f.fragment_id: f for f in r.fragments},
               "case": {x.case_id: x for x in r.cases}}
    _require(all(x.role != "adopted" or x.solution_revision for x in r.cases))
    links = [a for i in r.images for a in i.associations]
    for item in [*r.products, *r.fragments, *r.cases, *r.images, *links]:
        ids = set(item.evidence_ids)
        _require(len(ids) == len(item.evidence_ids) and ids <= evidence.keys())
        if not isinstance(item, c.Association) or item.verification == "verified":
            _require(any(evidence[k].completeness == "complete" for k in ids))
        if isinstance(item, c.Fragment):
            _require(all((evidence[k].document_id, evidence[k].revision) ==
                         (item.document_id, item.revision) for k in ids))
    for image in r.images:
        _require(r.intent in _KINDS)
        expected, kinds = _KINDS[r.intent]
        _require(all(resource.kind in kinds for resource in image.resources))
        keys = {(a.asset_id, a.revision) for a in image.resources}
        _require(keys == {(a.asset_id, a.revision) for a in image.associations})
        _require(set(image.evidence_ids) == {k for a in image.associations for k in a.evidence_ids})
        for a in image.associations:
            kind = a.extent if a.extent in {"fragment", "case"} else "product"
            target = targets[kind].get(a.target_id)
            _require(a.target_kind == kind == expected and target is not None)
            _require((a.variant_id is not None) == (a.extent == "variant"))
            if a.variant_id:
                _require(isinstance(target, c.Product) and a.variant_id in target.variant_ids)
            if isinstance(target, (c.Fragment, c.Case)):
                ids = set(a.evidence_ids)
                _require(len(ids) == 2 and len(ids & body) == 1 and bool(ids.intersection(target.evidence_ids)))
                if a.verification == "verified":
                    _require(all(evidence[k].completeness == "complete" for k in ids))
                    _require(len({(evidence[k].document_id, evidence[k].revision) for k in ids}) == 1)


Key = tuple[str, str, str | None]


def _facts(r: _Result) -> Iterator[tuple[Key, object]]:
    for p in r.products:
        yield ("product", p.product_id, None), (p.brand, p.model)
        for v in p.variant_ids:
            yield ("variant", v, None), p.product_id
    for d in r.documents:
        yield ("document", d.document_id, d.revision), d.title
    for f in r.fragments:
        yield ("fragment", f.fragment_id, None), (f.document_id, f.revision, f.excerpt)
    for x in r.cases:
        yield ("case", x.case_id, None), (x.title, x.role, x.solution_revision)
    for image in r.images:
        targets = {a.target_id for a in image.associations}
        for resource in image.resources:
            scoped = r.intent in {"manual", "case"} and resource.shared == (len(targets) > 1)
            yield ("resource", resource.asset_id, resource.revision), resource.model_dump(
                exclude={"shared"} if scoped else set())
        for a in image.associations:
            yield ("link", a.link_id, None), (a.model_dump(exclude={"evidence_ids"}), set(a.evidence_ids))
    for e in r.evidence:
        yield ("evidence", e.evidence_id, None), e.model_dump(exclude={"claim"})


def _index(data: _Response) -> None:
    body = {key for p in data.parts for item in [*p.result.fragments, *p.result.cases]
            for key in item.evidence_ids}
    facts: dict[Key, object] = {}
    positions: dict[Key, list[int]] = {}
    claims: dict[str, set[tuple[str, str]]] = {}
    for n, part in enumerate(data.parts, 1):
        r = part.result
        _local(r, body)
        for key, fact in _facts(r):
            _require(facts.setdefault(key, fact) == fact)
            numbers = positions.setdefault(key, [])
            _require(n not in numbers)
            numbers.append(n)
        for e in r.evidence:
            claims.setdefault(e.evidence_id, set()).add((r.intent, e.claim))
    _require(len(data.sources) == len(positions))
    for ref, key in zip(data.sources, positions):
        _require((ref.kind, ref.id, ref.revision) == key and ref.parts == positions[key])
        if ref.kind == "evidence" and len({v for _, v in claims[ref.id]}) > 1:
            fact = facts[key]
            _require(isinstance(fact, dict) and fact["completeness"] == "complete")
            _require(claims[ref.id] == {("case", ref.case_section), ("knowledge", fact["quote"])})
        else:
            _require(ref.case_section is None)


def _display(data: _Response, warnings: list[str]) -> list[c.Display]:
    selected: dict[tuple[str, str], c.Display] = {}
    for n, part in enumerate(data.parts, 1):
        for image in part.result.images:
            for resource in image.resources:
                key = resource.asset_id, resource.revision
                links = [a for a in image.associations if (a.asset_id, a.revision) == key]
                verified = [a.link_id for a in links if a.verification == "verified"]
                if len(verified) != len(links):
                    warnings.append("未核验或冲突关联不可用作图片依据。")
                if any(a.verification == "conflict" for a in links):
                    continue
                if resource.availability != "ready" or not verified or part.result.status == "clarify":
                    continue
                if resource.quality == "low":
                    warnings.append("低清图片仅供参考，不能用于可靠尺寸判读。")
                if resource.quality == "unknown":
                    warnings.append("图片质量待核验，仅供参考。")
                item = selected.setdefault(key, c.Display(asset_id=key[0], revision=key[1], parts=[], verified_links=[]))
                item.parts.append(n)
                item.verified_links.extend(k for k in verified if k not in item.verified_links)
    return list(selected.values())


def _model_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _target(r: _Result, requested: c.ImageQuery, check_echo: bool) -> None:
    if r.status == "error":
        return
    # 路由层可在取得任何资料前要求澄清，此时没有问题回显。
    prompt_only = r.status == "clarify" and not r.question and not (
        r.products or r.images or r.cases or r.fragments or r.evidence or r.documents)
    if check_echo and not prompt_only:
        _require(r.question.strip() == requested.question.strip())
    if requested.model or requested.variant_id:
        _require(r.intent == "drawing")
        if r.status in {"ok", "partial"}:
            _require(bool(r.products))
    for product in r.products:
        if requested.model:
            _require(_model_key(product.model) == _model_key(requested.model))
        if requested.variant_id:
            _require(product.variant_ids == [requested.variant_id] and product.match == "variant")
    if requested.variant_id:
        for image in r.images:
            # 型号、系列或品类共图仍保留其原始范围，不能改写成规格专用图。
            _require(all(a.variant_id in {None, requested.variant_id} for a in image.associations))


def _check_plan(data: _Response, query: c.ImageQuery | c.ImagePlan) -> None:
    if not data.parts:
        return
    if isinstance(query, c.ImagePlan):
        queries = query.queries
        _require(len(queries) == len(data.parts))
    else:
        _require(query.intent == "auto" or len(data.parts) == 1)
        queries = [query] * len(data.parts)
    for part, requested in zip(data.parts, queries):
        _require((part.mode, part.top_k, part.min_score) ==
                 (requested.mode, requested.top_k, requested.min_score))
        _require(requested.intent in {"auto", part.result.intent})
        check_echo = isinstance(query, c.ImagePlan) or len(data.parts) == 1
        if check_echo or part.result.intent == "drawing":
            _target(part.result, requested, check_echo)
    if isinstance(query, c.ImageQuery) and (query.model or query.variant_id):
        _require(sum(p.result.intent == "drawing" for p in data.parts) == 1)


def _project(r: _Result) -> c.ImagePart:
    public = r.model_dump(exclude={
        "question": True, "answer": True, "schema_version": True, "request_id": True,
        "fragments": {"__all__": {"excerpt"}}, "evidence": {"__all__": {"quote"}},
    })
    # 图注也可能与 quote 完全相同，必须先按用途识别独立图证。
    body = {k for item in [*r.fragments, *r.cases] for k in item.evidence_ids}
    proofs = {k for image in r.images for k in image.evidence_ids} - body
    for evidence in public["evidence"]:
        if r.intent in {"knowledge", "manual"} and evidence["evidence_id"] not in proofs:
            evidence["claim"] = None
    return c.ImagePart.model_validate(public)


def convert(payload: object, trace: str, query: c.ImageQuery | c.ImagePlan) -> c.ImageResult:
    data = _Response.model_validate(payload)
    _check_plan(data, query)
    _status(data)
    _index(data)
    # 不传递原问题、整段回答、原文摘录或引文副本。
    parts = [_project(p.result) for p in data.parts]
    notes = data.warnings.copy()
    display = _display(data, notes)
    return c.ImageResult(status=data.status, request_id=data.request_id, retrieval_trace=trace,
                         parts=parts, display=display, warnings=list(dict.fromkeys(notes)),
                         missing_fields=data.missing_fields)
