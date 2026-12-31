"""HTTP 复核回归。仅使用人工原文、内存目录和测试附件。"""
from dataclasses import replace
from unittest.mock import Mock

import pytest

import knowledge_samples as k
import test_original_image as original
from rag_service import retrieval_api as api
from rag_service.composite import CompositeRequest, CompositeResult, retrieve_composite
from rag_service.composite_merge import index
from rag_service.contracts import RetrievalRequest as Q
from rag_service.dispatcher import RetrievalDependencies
from test_retrieval_api import CTX, D, DEPS, DOC_CTX, FAQ, Client, compare


def attachment(ref: str) -> RetrievalDependencies:
    return replace(D, attachments=original.port(record=replace(original.RECORD, attachment_id=ref)),
                   originals=original.MemoryOriginals(original.SINGLE))


def authorized(ref: str, deps: RetrievalDependencies) -> Client:
    client = Client()
    client.access = replace(client.access, context=lambda: CTX, dependencies=lambda ctx: deps,
                            authorize_attachment=lambda ctx, key: ctx == CTX and key == ref)
    return client


@pytest.mark.parametrize("angle", ["D:18.9°, H:15.1°", "D:90.06°, H:77.16°", "V:32°", "h:23.54 °"])
def test_angles(angle: str) -> None:
    text = f"微距镜头视场角标注 {angle}，表示角度。"
    row = k.fragment(k.FAQ, "lens", "第1行", "微距镜头视场角", text)
    deps = replace(DEPS, knowledge=k.memory((k.FAQ,), (row,)))
    hit = compare(Client(), Q(question=f"微距镜头视场角{angle}是角度吗？"), deps)
    assert hit.status == "ok"
    assert hit.parts[0].result.evidence[0].quote == hit.parts[0].result.fragments[0].excerpt == text


@pytest.mark.parametrize("private", [
    "asset.internal:1234/path", "service:8080", "D:8080/path", "D:/private/item.csv",
    "lens.internal:9988", "https://private.invalid", "api-key=private", "iVBORw0KGgo",
])
def test_angle_does_not_hide_address(private: str, monkeypatch: pytest.MonkeyPatch) -> None:
    client = Client()
    text = f"微距镜头 D:34.57° {private}"
    client.post(422, json={"question": text})
    hit = retrieve_composite(Q(question=FAQ), DOC_CTX, DEPS)
    hit.parts[0].result.answer = text
    monkeypatch.setattr(api, "retrieve_composite", Mock(return_value=hit))
    client.post(500, json={"question": FAQ})


@pytest.mark.parametrize("ref", [
    "1", "ok", "upload", "hybrid", "resource", "x", "ref_123", original.TOKEN,
    "link", "document", "evidence",
])
def test_protocol(ref: str) -> None:
    deps = attachment(ref)
    client = authorized(ref, deps)
    hit = compare(client, Q(attachment_id=ref), deps, CTX)
    assert hit.status == "ok" and hit.parts[0].result.images
    assert client.events[0].intents == ("upload",)


@pytest.mark.parametrize("ref", ["hash", "verified", "dimension", "normal", "ready", "complete", "product"])
def test_nested_literals(ref: str, monkeypatch: pytest.MonkeyPatch) -> None:
    deps = attachment(ref)
    client = authorized(ref, deps)
    # 冻结的 C1 对这些值先行拒绝。单独注入有效响应验证 HTTP 对嵌套协议常量的处理。
    core = retrieve_composite(Q(attachment_id=ref), CTX, deps)
    assert client.post(200 if core.status == "ok" else 503, json={"attachment_id": ref}) == core
    valid = retrieve_composite(Q(attachment_id="x"), CTX, attachment("x"))
    monkeypatch.setattr(api, "retrieve_composite", Mock(return_value=valid))
    if ref == "dimension":
        # 同一个词同时出现在资源类型和动态锚点，后者仍应拦截。再隔离测试固定类型。
        client.post(500, json={"attachment_id": ref})
        valid.parts[0].result.evidence[0].anchor = "第2行"
    assert client.post(json={"attachment_id": ref}) == valid


def inject(hit: CompositeResult, field: str, ref: str) -> None:
    result = hit.parts[0].result
    marker = f"登记附件（{ref}）"
    if field in {"question", "answer"}:
        setattr(result, field, marker)
    elif field in {"model", "brand"}:
        setattr(result.products[0], field, marker)
    elif field == "title":
        result.documents[0].title = marker
    elif field in {"anchor", "claim"}:
        setattr(result.evidence[0], field, marker)
    elif field == "asset_id":
        result.images[0].resources[0].asset_id = ref
        result.images[0].associations[0].asset_id = ref
    elif field == "link_id":
        result.images[0].associations[0].link_id = ref
    else:
        getattr(result, field).append(marker)
    hit.sources = index(hit.parts)
    CompositeResult.model_validate_json(hit.model_dump_json())


@pytest.mark.parametrize("field", [
    "question", "answer", "model", "brand", "title", "anchor", "claim", "asset_id",
    "link_id", "warnings", "missing_fields",
])
def test_dynamic(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ref = "resource"
    deps = attachment(ref)
    client = authorized(ref, deps)
    query = Q(attachment_id=ref)
    result = retrieve_composite(query, CTX, deps)
    inject(result, field, ref)
    monkeypatch.setattr(api, "retrieve_composite", Mock(return_value=result))
    error = client.post(500, json=query.model_dump())
    assert ref not in error.model_dump_json() and ref not in repr(client.events)


@pytest.mark.parametrize("missing", [("attachments",), ("originals",), ("attachments", "originals")])
@pytest.mark.parametrize("case", ["single", "mixed", "structured"])
def test_ports(missing: tuple[str, ...], case: str) -> None:
    ref = original.TOKEN
    ports = attachment(ref)
    reader, catalog = Mock(wraps=ports.attachments), Mock(wraps=ports.originals)
    deps = replace(replace(ports, attachments=reader, originals=catalog), **dict.fromkeys(missing))
    client = authorized(ref, deps)
    single = Q(attachment_id=ref)
    req = {"single": single, "mixed": Q(attachment_id=ref, question="反查原图后提供GPIO输出电路图"),
           "structured": CompositeRequest(queries=[single, Q(question=FAQ)])}[case]
    hit = compare(client, req, deps, CTX, 503 if case == "single" else 200)
    assert hit.request_id == CTX.request_id
    if case == "single":
        assert hit.error_code == "unavailable"
    else:
        assert hit.status == "clarify" and hit.missing_fields == ["intent"]
    reader.read.assert_not_called()
    catalog.read.assert_not_called()
    assert ref not in repr(client.events)+hit.model_dump_json()


@pytest.mark.parametrize("case", ["unbound", "denied", "scope", "collision"])
def test_no_access(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ref = original.TOKEN
    deps = replace(D, attachments=Mock(), originals=Mock())
    client = authorized(ref, deps)
    if case == "unbound":
        client.access = replace(client.access, authorize_attachment=None)
    elif case == "denied":
        client.access = replace(client.access, authorize_attachment=lambda ctx, key: False)
    elif case == "scope":
        client.access = replace(client.access, context=lambda: replace(CTX, scopes=frozenset({"other"})))
    else:
        client.access = replace(client.access, context=lambda: replace(CTX, request_id=ref))
    spy = Mock()
    monkeypatch.setattr(api, "retrieve_composite", spy)
    result = client.post(422 if case == "collision" else 403, json={"attachment_id": ref})
    assert ref not in repr(client.events)+result.model_dump_json()
    spy.assert_not_called()
    deps.attachments.read.assert_not_called()
    deps.originals.read.assert_not_called()
