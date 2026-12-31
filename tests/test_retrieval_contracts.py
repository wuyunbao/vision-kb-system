import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from rag_service.contracts import (
    CaseRef, DocRef, EvidenceRef, FragmentHit, ImageAssociation, ImageRef, ImageResource,
    ProductHit, RetrievalRequest, RetrievalResult,
)


def test_request_defaults_and_routes() -> None:
    q = RetrievalRequest(question="镜头/光源如何配合？")
    assert (q.mode, q.top_k, q.min_score, q.intent) == ("hybrid", 8, None, "auto")
    assert RetrievalRequest(model="OPT-CO40", intent="drawing", top_k=1, min_score=0).model
    assert RetrievalRequest(intent="upload", attachment_id="file_21", top_k=50, min_score=1).attachment_id
    assert RetrievalRequest(question="手册 https://example.invalid/a").question
    q.brand_filter.append("OPT")
    assert not RetrievalRequest(question="其他问题").brand_filter


@pytest.mark.parametrize("data", [
    {}, {"question": "　"}, {"model": " "}, {"question": "查图", "intent": "upload"},
    {"question": "查图", "scope_id": "other"}, {"question": "查图", "intent": "unknown"},
    {"question": "查图", "mode": "other"}, {"model": "a", "brand_filter": [" "]},
    *({"model": "a", "top_k": v} for v in (0, 51, True, 2.5)),
    *({"model": "a", "min_score": v} for v in (-0.1, 1.1, float("nan"), float("inf"), -float("inf"), "0", True)),
])
def test_bad_query(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest.model_validate(data)


@pytest.mark.parametrize("ref", [
    "", "../file", "/private/photo", r"C:\folder\image.png", "https://example.invalid/img",
    "data:image/png;base64,AA==", "Bearer sample", "a?signature=example", b"file", "x" * 129,
])
def test_opaque_resources(ref: object) -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest.model_validate({"attachment_id": ref})
    with pytest.raises(ValidationError):
        ImageResource.model_validate({**resource().model_dump(), "asset_id": ref})


def resource(asset: str = "a") -> ImageResource:
    return ImageResource(asset_id=asset, revision="r", kind="dimension", availability="ready",
                         quality="normal", shared=True)


def result(**changes: Any) -> RetrievalResult:
    data = dict(
        request_id="q", status="ok", question="查图", intent="drawing", answer="查到对应型号",
        documents=[DocRef(document_id="d", revision="r", title="产品表")],
        evidence=[EvidenceRef(evidence_id="e", document_id="d", revision="r", anchor="第 2 行",
                              claim="型号来源", completeness="complete")],
        products=[ProductHit(product_id="p", model="OPT-CO40", brand="奥普特/OPT",
                             match="exact_model", evidence_ids=["e"])],
    )
    return RetrievalResult.model_validate(data | changes)


def test_shared_image_multiple_sources() -> None:
    links = [
        ImageAssociation(link_id=f"l{i}", asset_id=asset, revision="r", target_kind="product",
                         target_id=f"p{i}", extent="model", verification=state, evidence_ids=["e"])
        for i, (asset, state) in enumerate([("a", "verified"), ("a", "pending"), ("b", "conflict")])
    ]
    image = ImageRef(resources=[resource(), resource("b")], associations=links, match="hash", evidence_ids=["e"])
    products = [ProductHit(product_id=f"p{i}", model=f"sample-{i}", brand="奥普特/OPT",
                           match="hash", evidence_ids=["e"]) for i in range(3)]
    response = result(images=[image], products=products)
    restored = RetrievalResult.model_validate_json(response.model_dump_json())
    assert restored == response
    assert [link.verification for link in restored.images[0].associations] == ["verified", "pending", "conflict"]
    assert len(restored.images[0].resources) == 2


def test_case_image_without_product() -> None:
    case = CaseRef(case_id="c", title="上料", role="illustration", match="graph", evidence_ids=["e"])
    link = ImageAssociation(link_id="l", asset_id="a", revision="r", target_kind="case",
                            target_id="c", extent="case", verification="pending", evidence_ids=["e"])
    asset = resource().model_copy(update={"kind": "case", "availability": "remote_only"})
    img = ImageRef(resources=[asset], associations=[link], match="linked_image", evidence_ids=["e"])
    assert not result(products=[], cases=[case], images=[img], status="partial", warnings=["仅有外链"]).products
    with pytest.raises(ValidationError):
        ImageRef(resources=[resource("b")], associations=[link], match="hash", evidence_ids=["e"])


@pytest.mark.parametrize("field", ["locator", "path", "base64", "url", "access_token"])
def test_no_storage_fields(field: str) -> None:
    with pytest.raises(ValidationError):
        ImageResource.model_validate({**resource().model_dump(), field: "forbidden"})


@pytest.mark.parametrize("case", ["dangling", "version", "duplicate", "blank", "incomplete", "page"])
def test_evidence_integrity(case: str) -> None:
    payload = result().model_dump()
    e = payload["evidence"][0]
    if case == "dangling":
        payload["products"][0]["evidence_ids"] = ["missing"]
    elif case == "duplicate":
        payload["evidence"].append({**e, "claim": "另一断言"})
    else:
        e.update({"version": {"revision": "old"}, "blank": {"anchor": " "},
                  "incomplete": {"completeness": "incomplete"}, "page": {"page": 0}}[case])
    with pytest.raises(ValidationError):
        RetrievalResult.model_validate(payload)


def test_fragment_version_and_scoring() -> None:
    data = dict(fragment_id="f", document_id="d", revision="r", excerpt="条形光",
                match="text", evidence_ids=["e"], score=0.5, score_kind="normalized_cosine")
    fragment = FragmentHit.model_validate(data)
    assert result(fragments=[fragment]).fragments[0].score == 0.5
    with pytest.raises(ValidationError):
        result(fragments=[fragment.model_copy(update={"revision": "old"})])
    for change in ({"score": None}, {"score_kind": None}, {"score": 1.1}, {"score_kind": "probability"}):
        with pytest.raises(ValidationError):
            FragmentHit.model_validate(data | change)


def test_status_and_independent_lists() -> None:
    partial = result(status="partial", warnings=["尺寸图缺失"])
    assert partial.products and not partial.images
    base = dict(request_id="q", intent="knowledge", question="资料", answer="知识库未收录")
    empty = RetrievalResult.model_validate(base | {"status": "no_match"})
    assert not empty.evidence and not empty.products and not empty.warnings
    for status in ("clarify", "error", "ok", "partial"):
        with pytest.raises(ValidationError):
            RetrievalResult.model_validate(base | {"status": status})
    assert RetrievalResult.model_validate(base | {"status": "clarify", "missing_fields": ["brand"]})
    assert RetrievalResult.model_validate(base | {"question": "", "status": "error",
                                                "error_code": "timeout", "answer": "查询超时"})
    with pytest.raises(ValidationError):
        result(status="error", error_code="unsafe")


def test_safe_error_and_attachment() -> None:
    failure = RetrievalResult.failure("q", "upload", "access_denied")
    assert failure.answer == "资源不可用" and not failure.question
    with pytest.raises(ValidationError):
        RetrievalResult.model_validate({**failure.model_dump(), "answer": "内部异常详情"})
    with pytest.raises(ValidationError):
        RetrievalRequest(attachment_id="Bearer_example")


def test_image_link_evidence_cannot_be_upgraded() -> None:
    payload = result().model_dump()
    payload["products"][0]["variant_ids"] = ["v"]
    payload["evidence"].append({**payload["evidence"][0], "evidence_id": "pending", "completeness": "incomplete"})
    link = ImageAssociation(link_id="l", asset_id="a", revision="r", target_kind="product",
                            target_id="p", extent="variant", variant_id="v", verification="pending",
                            evidence_ids=["pending"])
    img = ImageRef(resources=[resource()], associations=[link], match="linked_image", evidence_ids=["e"])
    payload["images"] = [img.model_dump()]
    assert RetrievalResult.model_validate(payload).images
    payload["images"][0]["associations"][0]["verification"] = "verified"
    with pytest.raises(ValidationError, match="完整证据"):
        RetrievalResult.model_validate(payload)
    payload["images"][0]["associations"][0]["evidence_ids"] = ["unknown"]
    with pytest.raises(ValidationError, match="悬空"):
        RetrievalResult.model_validate(payload)


def test_documented_result() -> None:
    path = Path(__file__).resolve().parents[1] / "docs/rag/retrieval-design.md"
    example = path.read_text("utf8").split("```json", 1)[1].split("```", 1)[0]
    response = RetrievalResult.model_validate(json.loads(example))
    assert response.products[0].model == "JL-MAL-184-V1"
    assert response.images[0].associations[0].target_id == response.products[0].product_id


def test_resource_only_hash_and_linked_image() -> None:
    img = ImageRef(resources=[resource()], match="hash", evidence_ids=["e"])
    assert not result(products=[], images=[img]).images[0].associations
    with pytest.raises(ValidationError, match="业务关联"):
        ImageRef.model_validate(img.model_dump() | {"match": "linked_image"})


@pytest.mark.parametrize(("kind", "target", "extent"), [
    ("product", "p0", "model"), ("case", "p", "case"), ("fragment", "p", "fragment"),
])
def test_wrong_target(kind: str, target: str, extent: str) -> None:
    link = ImageAssociation(link_id="l", asset_id="a", revision="r", target_kind=kind,
                            target_id=target, extent=extent, verification="pending", evidence_ids=["e"])
    img = ImageRef(resources=[resource()], associations=[link], match="linked_image", evidence_ids=["e"])
    with pytest.raises(ValidationError, match="关联目标"):
        result(images=[img])


def test_variant_ownership() -> None:
    product = result().products[0].model_dump()
    with pytest.raises(ValidationError, match="重复"):
        ProductHit.model_validate(product | {"variant_ids": ["v", "v"]})
    products = [product | {"product_id": pid, "variant_ids": ["v"]} for pid in ("p", "other")]
    with pytest.raises(ValidationError, match="跨产品"):
        result(products=products)
    products[1]["variant_ids"] = ["other_v"]
    link = ImageAssociation(link_id="l", asset_id="a", revision="r", target_kind="product",
                            target_id="p", extent="variant", variant_id="other_v",
                            verification="verified", evidence_ids=["e"])
    img = ImageRef(resources=[resource()], associations=[link], match="linked_image", evidence_ids=["e"])
    with pytest.raises(ValidationError, match="不属于"):
        result(images=[img], products=products)


def test_independent_fragment_versions_and_manual_image() -> None:
    payload = result().model_dump()
    payload["products"] = []
    payload["fragments"] = []
    for i, revision in enumerate(["r", "old"]):
        if i:
            payload["documents"].append({**payload["documents"][0], "revision": revision})
        ids = [f"source{i}", f"second{i}"]
        payload["evidence"].extend({**payload["evidence"][0], "evidence_id": key, "revision": revision}
                                   for key in ids)
        payload["fragments"].append(dict(fragment_id=f"f{i}", document_id="d", revision=revision,
                                         excerpt="原文", match="text", evidence_ids=ids))
    link = ImageAssociation(link_id="l", asset_id="a", revision="r", target_kind="fragment",
                            target_id="f0", extent="fragment", verification="verified", evidence_ids=["e"])
    manual = ImageResource.model_validate(resource().model_dump() | {"kind": "manual"})
    payload["images"] = [ImageRef(resources=[manual], associations=[link], match="linked_image", evidence_ids=["e"])]
    assert len(RetrievalResult.model_validate(payload).fragments) == 2


@pytest.mark.parametrize(("doc", "revision", "ids"), [
    ("d", "old", ["e2"]), ("d", "old", ["e", "e2"]), ("other", "r", ["e", "e2"]),
])
def test_every_fragment_source_must_match(doc: str, revision: str, ids: list[str]) -> None:
    payload = result().model_dump()
    source = dict(document_id=doc, revision=revision)
    payload["documents"].append({**source, "title": "另一来源"})
    payload["evidence"].append({**payload["evidence"][0], **source, "evidence_id": "e2"})
    payload["fragments"] = [dict(fragment_id="f", document_id="d", revision="r", match="text",
                                 excerpt="原文", evidence_ids=ids)]
    with pytest.raises(ValidationError, match="片段证据"):
        RetrievalResult.model_validate(payload)


@pytest.mark.parametrize("question", ["原始问题", "/private/user/upload.png", " "])
def test_direct_error_rejects_echo(question: str) -> None:
    error = RetrievalResult.failure("q", "auto", "internal").model_dump()
    with pytest.raises(ValidationError, match="回显"):
        RetrievalResult.model_validate(error | {"question": question})


def test_degraded_results_need_explanation() -> None:
    for warnings in ([], ["  "]):
        with pytest.raises(ValidationError):
            result(status="partial", warnings=warnings)
    assert result(status="clarify", warnings=["请选择规格"]).status == "clarify"
