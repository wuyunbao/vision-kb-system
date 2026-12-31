"""仅消费 /retrieve 元数据。asset_id 不是取图凭据。"""
import json
import re
import unicodedata
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import unquote

from pydantic import TypeAdapter

if __package__:
    from . import retrieval_client as transport
    from .image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
    from .image_retrieval_conversion import convert
else:
    import retrieval_client as transport
    from image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
    from image_retrieval_conversion import convert

_INPUT = TypeAdapter(ImageQuery | ImagePlan)
_PRIVATE = re.compile(
    r"\\|(?:^|[\s（(:：=])/{1,2}\S+|(?:^|[\s=])(?:localhost|[\w.-]+\.internal)\b"
    r"|(?:^|[^\w])\.\./|/(?:srv|tmp|home|var|mnt|opt|private|storage)/|[0-9a-f]{64}"
    r"|(?:x-vision-(?:user|conversation|message|parent|delegation)|cookie|x-api-key)\s*[:=]"
    r"|(?:^|[?&])(?:sig|access_token|x-amz-signature|credential)="
    r"|(?:data:|base64\s*[:;,])|(?:^|\s)File \"[^\"]+\", line \d+"
    r"|(?:^|[^a-z0-9_-])(?:attachment|att|token|api_key|bearer)_[A-Za-z0-9_-]+"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f]", re.I,
)


_FIGURE = re.compile(r"(?:图|(?<![a-z])fig(?:ure)?\.?)\s*$", re.I)
_CHAPTER = re.compile(r"(?:第\s*|章节\s*|^#{1,6}\s+)\Z", re.M)


def _technical_text(value: str, field: str) -> None:
    text = unicodedata.normalize("NFKC", value)
    if transport._PRIVATE.search(text) or _PRIVATE.search(text):
        raise ValueError
    if field in {"question", "anchor", "claim", "title", "warnings"}:
        def mask(match: re.Match[str]) -> str:
            before, after = text[:match.start()], text[match.end():]
            figure = _FIGURE.search(before) and not re.match(r"[:/\d]|[.]\d", after)
            section = _CHAPTER.search(before) and (
                re.match(r"\s*[章节]", after) or
                (not before.rstrip().endswith("第") and re.match(r"\.?\s+[A-Za-z一-鿿]", after)))
            if not (figure or section) or transport._NETWORK.search(text):
                return match[0]
            address = IPv4Address(match[0])
            if not address.is_global or address.is_multicast:
                raise ValueError
            return "编号"

        text = transport._ADDRESS.sub(mask, text)
    transport._check(text, "", "response" if field in {"claim", "title"} else field)


def _screen(value: object, secrets: set[str], field: str = "") -> None:
    if isinstance(value, list):
        for entry in value:
            _screen(entry, secrets, field)
    elif isinstance(value, dict):
        for name, entry in value.items():
            _screen(entry, secrets, name)
    elif isinstance(value, str):
        for _ in range(4):
            decoded = unquote(value)
            if decoded == value:
                break
            value = decoded
        else:
            raise ValueError
        _technical_text(value, field)
        for secret in secrets:
            if secret and (value == secret or (len(secret) >= 8 and secret in value)
                           or re.search(r"(?<![A-Za-z0-9_-])" + re.escape(secret) + r"(?![A-Za-z0-9_-])", value)):
                raise ValueError


def _failure(code: transport.Code) -> ImageResult:
    return ImageResult(**transport.failure(code))


def _read(reply: transport._Reply, secrets: set[str], query: ImageQuery | ImagePlan) -> ImageResult:
    res = reply.response
    if res.status_code != 200:
        return _failure(transport._HTTP.get(res.status_code, "unavailable"))
    if res.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return _failure("invalid_response")
    trace = res.headers["X-Retrieval-Trace"]
    data = json.loads(res.content.decode("utf8"), object_pairs_hook=transport._unique)
    result = convert(data, trace, query)
    secrets.update([reply.key, reply.proof, *reply.headers.values()])
    _screen(result.model_dump(), secrets)
    return result


@dataclass(slots=True)
class AuditTrace:
    value: str | None = None


def retrieve_images(request: ImageQuery | ImagePlan | dict[str, Any], *,
                    policy: transport.IdentityPolicy | None = None,
                    audit: AuditTrace | None = None) -> ImageResult:
    """受信装配端提供 policy；业务请求不接受主体、授权范围或附件。"""
    if audit is not None:
        audit.value = None
    if not isinstance(policy, transport.IdentityPolicy) or not policy.require_chat:
        return _failure("access_denied")
    try:
        query = _INPUT.validate_python(request, strict=True)
        payload = query.model_dump(exclude_none=True)
        _screen(payload, set())
    except (ValueError, TypeError, RecursionError):
        return _failure("invalid_request")
    try:
        incoming = policy.request()
        bound = replace(policy, request=lambda: incoming)
        secrets = {v for k, v in incoming.headers.items() if k.lower().startswith("x-vision-")}
        for name in ("authorization", "x-api-key", "mcp-session-id", "cookie"):
            secrets.update(v.split()[-1] for v in incoming.headers.getlist(name) if v.strip())
    except Exception:
        return _failure("access_denied")
    token = transport.TRACE.set(None)
    try:
        reply = transport._exchange("/retrieve", payload, bound)
        if isinstance(reply, str):
            return _failure(reply)
        return _read(reply, secrets, query)
    except (ValueError, TypeError, KeyError, RecursionError):
        return _failure("invalid_response")
    except Exception:
        return _failure("internal")
    finally:
        if audit is not None:
            audit.value = transport.TRACE.get()
        transport.TRACE.reset(token)
