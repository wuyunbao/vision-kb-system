"""公开逻辑 ID 在同类对象中跨来源唯一，文档与资源另按版本定位。"""

from collections.abc import Iterable
from typing import Annotated, Literal, Self, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ResourceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Revision = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")]
Score = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
Intent = Literal["auto", "drawing", "manual", "case", "knowledge", "upload"]
Match = Literal["exact_model", "variant", "text", "graph", "linked_image", "hash", "ocr", "visual_candidate"]
Verification = Literal["verified", "pending", "conflict"]
ErrorCode = Literal["unavailable", "timeout", "access_denied", "invalid_request", "internal"]
_ERROR_MESSAGES: dict[ErrorCode, str] = {
    "unavailable": "检索服务暂不可用",
    "timeout": "查询超时",
    "access_denied": "资源不可用",
    "invalid_request": "请检查查询条件",
    "internal": "查询失败，请稍后重试",
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)


class RetrievalRequest(Contract):
    question: str = ""
    intent: Intent = "auto"
    brand_filter: list[Text] = Field(default_factory=list)
    category_ids: list[ResourceId] = Field(default_factory=list)
    model: Text | None = None
    variant_id: ResourceId | None = None
    # 只限制语法。服务端仍须独立验证主体、访问域及资源归属。
    attachment_id: ResourceId | None = None
    mode: Literal["local", "global", "hybrid", "naive", "mix"] = "hybrid"
    top_k: int = Field(default=8, ge=1, le=50)
    min_score: Score | None = None

    @field_validator("attachment_id")
    @classmethod
    def check_attachment(cls, value: str | None) -> str | None:
        if value and value.casefold().startswith(("sk-", "bearer_", "token_", "api_key_")):
            raise ValueError("附件引用不得使用凭据")
        return value

    @model_validator(mode="after")
    def check_query(self) -> Self:
        if not (self.question.strip() or self.model or self.attachment_id):
            raise ValueError("需要问题、型号或附件引用")
        if self.intent == "upload" and not self.attachment_id:
            raise ValueError("图片查询需要附件引用")
        return self


class Supported(Contract):
    evidence_ids: list[ResourceId] = Field(min_length=1)


class Hit(Supported):
    match: Match
    score: Score | None = None
    score_kind: Literal["normalized_cosine"] | None = None

    @model_validator(mode="after")
    def check_score(self) -> Self:
        if (self.score is None) != (self.score_kind is None):
            raise ValueError("分数必须与度量同时提供")
        if self.score is not None and self.match in {"hash", "exact_model", "variant"}:
            raise ValueError("确定性匹配不使用向量相似度")
        return self


class ProductHit(Hit):
    product_id: ResourceId
    brand: Text
    model: Text
    variant_ids: list[ResourceId] = Field(default_factory=list)

    @field_validator("variant_ids")
    @classmethod
    def check_variants(cls, values: list[str]) -> list[str]:
        _unique(values)
        return values


class FragmentHit(Hit):
    fragment_id: ResourceId
    document_id: ResourceId
    revision: Revision
    excerpt: Text


class CaseRef(Hit):
    case_id: ResourceId
    title: Text
    role: Literal["illustration", "adopted", "alternative", "mentioned"]
    solution_revision: Revision | None = None

    @model_validator(mode="after")
    def check_adoption(self) -> Self:
        if self.role == "adopted" and not self.solution_revision:
            raise ValueError("实际采用须指明方案版本")
        return self


class DocRef(Contract):
    document_id: ResourceId
    title: Text
    revision: Revision


class EvidenceRef(Contract):
    evidence_id: ResourceId
    document_id: ResourceId
    revision: Revision
    anchor: Text
    page: int | None = Field(default=None, ge=1)
    quote: Text | None = None
    completeness: Literal["complete", "incomplete"]
    claim: Text


class ImageResource(Contract):
    asset_id: ResourceId
    revision: Revision
    kind: Literal["dimension", "manual", "case", "installation", "wiring", "optical", "other"]
    availability: Literal["ready", "missing", "unreadable", "remote_only"]
    quality: Literal["normal", "low", "unknown"]
    shared: bool


class ImageAssociation(Supported):
    link_id: ResourceId
    asset_id: ResourceId
    revision: Revision
    target_kind: Literal["product", "case", "fragment"]
    target_id: ResourceId
    variant_id: ResourceId | None = None
    extent: Literal["variant", "model", "series", "category", "case", "fragment"]
    verification: Verification

    @model_validator(mode="after")
    def check_target(self) -> Self:
        expected = self.extent if self.extent in {"case", "fragment"} else "product"
        if self.target_kind != expected or (self.extent == "variant") != bool(self.variant_id):
            raise ValueError("关联对象、适用范围或规格不一致")
        return self


T = TypeVar("T")


def _unique(values: Iterable[T]) -> set[T]:
    items = list(values)
    if len(items) != len(set(items)):
        raise ValueError("目录或引用 ID 重复")
    return set(items)


class ImageRef(Hit):
    """同内容归组后仍按来源版本和关联分别核验。"""

    resources: list[ImageResource] = Field(min_length=1)
    associations: list[ImageAssociation] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        if self.match == "linked_image" and not self.associations:
            raise ValueError("关联查图必须提供业务关联")
        keys = _unique((r.asset_id, r.revision) for r in self.resources)
        for link in self.associations:
            if (link.asset_id, link.revision) not in keys:
                raise ValueError("图片关联缺少对应资源版本")
        return self


class RetrievalResult(Contract):
    schema_version: Literal["1"] = "1"
    request_id: ResourceId
    status: Literal["ok", "clarify", "no_match", "partial", "error"]
    question: str
    intent: Intent
    answer: Text
    products: list[ProductHit] = Field(default_factory=list)
    fragments: list[FragmentHit] = Field(default_factory=list)
    documents: list[DocRef] = Field(default_factory=list)
    images: list[ImageRef] = Field(default_factory=list)
    cases: list[CaseRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    warnings: list[Text] = Field(default_factory=list)
    missing_fields: list[Text] = Field(default_factory=list)
    error_code: ErrorCode | None = None

    @classmethod
    def failure(cls, request_id: str, intent: Intent, code: ErrorCode) -> Self:
        """异常时不回显原始请求或底层异常文本。"""
        return cls(request_id=request_id, intent=intent, status="error", question="",
                   answer=_ERROR_MESSAGES[code], error_code=code)

    @model_validator(mode="after")
    def check_status(self) -> Self:
        has_hits = bool(self.products or self.fragments or self.images or self.cases)
        if self.status in {"ok", "partial"} and not has_hits:
            raise ValueError("命中结果不能为空")
        if self.status in {"no_match", "error"} and (has_hits or self.evidence or self.documents):
            raise ValueError("无命中或异常时不应返回候选或证据")
        if self.status == "clarify" and not (self.missing_fields or self.warnings):
            raise ValueError("需要待补字段或澄清说明")
        if self.status == "partial" and not self.warnings:
            raise ValueError("部分命中必须说明降级原因")
        if self.status == "error" and self.question != "":
            raise ValueError("异常响应不得回显原始问题")
        if (self.status == "error") != bool(self.error_code):
            raise ValueError("异常状态与错误类别不一致")
        if self.error_code and (self.answer != _ERROR_MESSAGES[self.error_code] or self.warnings or self.missing_fields):
            raise ValueError("异常响应只允许对应的安全提示")
        return self

    def _check_targets(self, links: list[ImageAssociation]) -> None:
        targets = {
            "product": _unique(p.product_id for p in self.products),
            "fragment": _unique(f.fragment_id for f in self.fragments),
            "case": _unique(c.case_id for c in self.cases),
        }
        owners: dict[str, str] = {}
        for product in self.products:
            for variant in product.variant_ids:
                if variant in owners:
                    raise ValueError("规格 ID 不得重复或跨产品复用")
                owners[variant] = product.product_id
        for link in links:
            if link.target_id not in targets[link.target_kind]:
                raise ValueError("图片关联目标未在对应命中列表中返回")
            if link.variant_id is not None and owners.get(link.variant_id) != link.target_id:
                raise ValueError("图片关联规格不属于目标产品")

    @model_validator(mode="after")
    def check_references(self) -> Self:
        documents = _unique((d.document_id, d.revision) for d in self.documents)
        _unique(e.evidence_id for e in self.evidence)
        _unique((r.asset_id, r.revision) for image in self.images for r in image.resources)
        links = [link for image in self.images for link in image.associations]
        _unique(link.link_id for link in links)
        self._check_targets(links)
        evidence = {e.evidence_id: e for e in self.evidence}
        if any((e.document_id, e.revision) not in documents for e in self.evidence):
            raise ValueError("证据缺少对应文档版本")
        for item in [*self.products, *self.fragments, *self.cases, *self.images, *links]:
            ids = _unique(item.evidence_ids)
            if not ids <= evidence.keys():
                raise ValueError("命中项存在悬空证据")
            sources = [evidence[i] for i in ids]
            if isinstance(item, FragmentHit) and any(
                (e.document_id, e.revision) != (item.document_id, item.revision) for e in sources
            ):
                raise ValueError("片段证据与文档版本不符")
            if isinstance(item, ImageAssociation) and item.verification != "verified":
                continue
            if not any(e.completeness == "complete" for e in sources):
                raise ValueError("命中或已核关联缺少完整证据")
        return self
