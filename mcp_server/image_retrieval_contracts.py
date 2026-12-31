"""图片检索 v1 边界。只公开来源定位、业务对象与图片元数据。"""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

if __package__:
    from .retrieval_client import Code, Missing, Mode
else:
    from retrieval_client import Code, Missing, Mode

Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Revision = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")]
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Limit = Annotated[int, Field(ge=1, le=50)]
Status = Literal["ok", "partial", "clarify", "no_match", "error"]
Task = Literal["drawing", "manual", "case", "knowledge"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True, revalidate_instances="always")


class ImageQuery(Contract):
    question: str = ""
    intent: Literal["auto"] | Task = "auto"
    model: Text | None = None
    variant_id: Id | None = None
    category_ids: list[Id] = Field(default_factory=list)
    brand_filter: list[Text] = Field(default_factory=list)
    top_k: Limit = 8
    min_score: Score | None = None
    mode: Mode = "hybrid"

    @model_validator(mode="after")
    def require_target(self) -> Self:
        if not self.question.strip() and not self.model:
            raise ValueError("需要问题或型号")
        return self


class ImagePlan(Contract):
    queries: list[ImageQuery] = Field(min_length=1, max_length=4)


class ResourceKey(Contract):
    asset_id: Id
    revision: Revision


class Resource(ResourceKey):
    kind: Literal["dimension", "manual", "case", "installation", "wiring", "optical", "other"]
    availability: Literal["ready", "missing", "unreadable", "remote_only"]
    quality: Literal["normal", "low", "unknown"]
    shared: bool


class Supported(Contract):
    evidence_ids: list[Id] = Field(min_length=1)


class Association(Supported):
    link_id: Id
    asset_id: Id
    revision: Revision
    target_kind: Literal["product", "fragment", "case"]
    target_id: Id
    variant_id: Id | None
    extent: Literal["variant", "model", "series", "category", "fragment", "case"]
    verification: Literal["verified", "pending", "conflict"]


class Hit(Supported):
    match: Literal["exact_model", "variant", "text", "graph", "linked_image"]
    score: Score | None
    score_kind: Literal["normalized_cosine"] | None

    @model_validator(mode="after")
    def validate_metric(self) -> Self:
        if (self.score is None) != (self.score_kind is None):
            raise ValueError
        if self.score is not None and self.match in {"exact_model", "variant"}:
            raise ValueError
        return self


class Image(Hit):
    match: Literal["linked_image"]
    resources: list[Resource] = Field(min_length=1)
    associations: list[Association] = Field(min_length=1)


class Product(Hit):
    product_id: Id
    brand: Text
    model: Text
    variant_ids: list[Id]


class Document(Contract):
    document_id: Id
    revision: Revision
    title: Text


class Fragment(Hit):
    fragment_id: Id
    document_id: Id
    revision: Revision


class Case(Hit):
    case_id: Id
    title: Text
    role: Literal["illustration", "adopted", "alternative", "mentioned"]
    solution_revision: Revision | None


class Evidence(Contract):
    evidence_id: Id
    document_id: Id
    revision: Revision
    anchor: Text
    page: int | None = Field(ge=1)
    completeness: Literal["complete", "incomplete"]
    claim: Text | None


class ImagePart(Contract):
    intent: Task
    status: Status
    products: list[Product]
    documents: list[Document]
    fragments: list[Fragment]
    cases: list[Case]
    images: list[Image]
    evidence: list[Evidence]
    warnings: list[Text]
    missing_fields: list[Missing]
    error_code: Code | None


class Display(ResourceKey):
    """仅供后续独立鉴权取图。parts 为可展示此资源的分项序号，从 1 开始。"""
    parts: list[int]
    verified_links: list[Id]


class ImageResult(Contract):
    status: Status
    request_id: Id | None = None
    retrieval_trace: Id | None = None
    parts: list[ImagePart] = Field(default_factory=list)
    display: list[Display] = Field(default_factory=list)
    warnings: list[Text] = Field(default_factory=list)
    missing_fields: list[Missing] = Field(default_factory=list)
    error_code: Code | None = None
    message: str = ""
