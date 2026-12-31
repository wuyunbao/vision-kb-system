"""图片工具只审计枚举、计数和服务关联号，摘要不携带证据原文。"""
from collections.abc import Callable
import re
from typing import Any

if __package__:
    from .image_display import summary as summary
    from . import image_retrieval_client as client
    from . import retrieval_client as transport
    from .image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult
else:
    from image_display import summary as summary
    import image_retrieval_client as client
    import retrieval_client as transport
    from image_retrieval_contracts import ImagePlan, ImageQuery, ImageResult

Writer = Callable[[str, dict[str, Any], list[str], str, None, str | None], None]


def execute(request: ImageQuery | ImagePlan, policy: transport.IdentityPolicy | None,
            write: Writer) -> ImageResult:
    trace = client.AuditTrace()
    try:
        result = client.retrieve_images(request, policy=policy, audit=trace)
    except Exception:
        result = ImageResult(**transport.failure("internal"))
    resources = {(r.asset_id, r.revision) for p in result.parts for i in p.images for r in i.resources}
    fields: dict[str, Any] = {
        "intents": [p.intent for p in result.parts],
        "part_count": len(result.parts),
        "resource_count": len(resources),
        "display_count": len(result.display),
    }
    if trace.value:
        fields["retrieval_trace"] = trace.value
    if result.request_id and re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", result.request_id):
        fields["request_id"] = result.request_id
    try:
        write("search_vision_images", fields, list(result.missing_fields), result.status, None, result.error_code)
    except Exception:
        pass  # 审计端不可用时不泄露数据库异常，也不重复发送检索请求。
    return result
