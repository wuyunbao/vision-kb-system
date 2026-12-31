"""受信会话内的原图反查。每轮重新核验发布视图，不开放客户端摘要或文件路径。"""
from dataclasses import dataclass, replace
from hashlib import sha256

from .brands import load_brands
from .catalog import QueryContext, Snapshot
from .contracts import RetrievalRequest, RetrievalResult
from .dispatcher import retrieve
from .image_access import ImageAccess, ImageKey, ImageUnavailable, read_image
from .original_catalog import MemoryAttachments, OriginalFile, OriginalSnapshot
from .original_image import ImageLimits
from .published import Published
from .request_context import Authorized


@dataclass(frozen=True)
class _Originals:
    source: Published
    auth: Authorized
    digest: str

    def read(self, context: QueryContext) -> OriginalSnapshot:
        if context != self.auth.context:
            raise PermissionError
        data = self.source._load(context)
        files = {}
        links = []
        catalog = Snapshot((), (), (), ())
        if views := self.source.products:
            selected = views.by_digest(context, self.digest)
            catalog = selected.catalog.read(context)
            for drawing in selected.drawings:
                if drawing.digest != self.digest:
                    continue
                file = self._read(drawing.asset.asset_id, drawing.asset.revision)
                if file is not None:
                    # 同一获审尺寸图可有多条规格授权。只展示首个仍可读的资源，逐条保留关联证据。
                    current = files.setdefault(drawing.asset.asset_id, OriginalFile(drawing.asset, file))
                    links.append(replace(drawing.link, revision=current.asset.revision))
        checked = []
        for binding in sorted(data.bindings, key=lambda b: b.asset.revision):
            asset = binding.asset
            if asset.content_hash != self.digest:
                continue
            raw = self._read(asset.asset_id, asset.revision)
            if raw is None:
                continue
            # 发布视图给每条关联签发不同读取版本。逐条验权和验字节后才可共用展示引用。
            first = files.setdefault(asset.asset_id, OriginalFile(asset, raw))
            shared = first.asset
            if type(shared) is not type(asset) or raw != first.data:
                raise ValueError("原件身份冲突")
            if replace(asset, scope=shared.scope, revision=shared.revision) != shared:
                continue
            checked.append(replace(binding, asset=shared,
                                   link=replace(binding.link, revision=shared.revision),
                                   proof=replace(binding.proof, revision=shared.revision)))
        visible = replace(data, bindings=tuple(checked))
        figures, cases = visible.figures(), visible.pictures().snapshot
        return OriginalSnapshot(tuple(files.values()), catalog.products, catalog.variants, tuple(links),
                                data.knowledge, figures.links, figures.proofs, data.cases.cases,
                                cases.links, cases.proofs, data.mapping)

    def _read(self, asset_id: str, revision: str) -> bytes | None:
        try:
            key = ImageKey(asset_id=asset_id, revision=revision)
            version, raw = read_image(ImageAccess(self.source), self.auth, key)
            return raw if version.digest == self.digest else None
        except (PermissionError, ImageUnavailable, FileNotFoundError):
            return None


def reverse(source: Published, auth: Authorized, attachments: MemoryAttachments,
            request: RetrievalRequest) -> RetrievalResult:
    """调用方必须提供服务端认证结果和受信附件会话，不能由问题参数构造。"""
    ctx, actor = auth.context, auth.actor
    session = attachments.session
    if (session.subject, session.conversation) != (actor.user, actor.conversation):
        return RetrievalResult.failure(ctx.request_id, "upload", "access_denied")
    raw = attachments.read(ctx, request.attachment_id or "")
    if raw is None:
        return RetrievalResult.failure(ctx.request_id, "upload", "access_denied")
    if len(raw) > ImageLimits().max_bytes:
        return RetrievalResult.failure(ctx.request_id, "upload", "invalid_request")
    originals = _Originals(source, auth, sha256(raw).hexdigest())
    from .dispatcher import RetrievalDependencies
    deps = RetrievalDependencies(brands=load_brands(), attachments=attachments, originals=originals)
    return retrieve(request, ctx, deps)
