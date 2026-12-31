"""选型事实保留原始口径；量纲检查不执行单位换算。"""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Revision = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")]
Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Verification = Literal["verified", "pending", "conflict"]
Number = int | float


def meaningful(value: str | None) -> bool:
    return value is not None and value.strip() not in {"", "-", "[null]", "参数库未收录"}


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", revalidate_instances="always",
                              allow_inf_nan=False, hide_input_in_errors=True)


class Evidence(Contract):
    evidence_id: Id
    document_id: Id
    revision: Revision
    anchor: Text


def register_evidence(index: dict[str, Evidence], source: Evidence) -> None:
    if index.setdefault(source.evidence_id, source) != source:
        raise ValueError("同一证据身份对应多个来源")


class Basis(Contract):
    source: Literal["user", "document", "history", "formula", "assumption"]
    original: Text
    evidence: Evidence | None = None


class Interval(Contract):
    lower: Number
    upper: Number

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.lower > self.upper:
            raise ValueError("区间上下限颠倒")
        return self


UNITS = {
    "length": {"mm", "μm", "µm", "um", "nm", "m", "cm"},
    "area": {"mm²", "mm2", "mm^2", "cm²", "m²"},
    "angle": {"°", "deg", "rad"},
    "time": {"s", "ms", "μs", "µs", "us", "s/件"},
    "speed": {"mm/s", "m/s", "m/min"},
    "pixels": {"px", "pixel", "MP"},
    "resolution": {"px", "pixel"},
    "frame_rate": {"fps"},
    "rotation_rate": {"rpm", "r/min"},
    "line_rate": {"Hz", "kHz", "lines/s"},
    "percentage": {"%"},
    "dimensionless": {None, "1"},
    "text": {None},
    "enum": {None},
}


class Requirement(Contract):
    # 原名称与工况仍保留；只有显式标识才用于跨来源语义匹配。
    field_id: Id | None = None
    region_id: Id | None = None
    station_id: Id | None = None
    imaging_id: Id | None = None
    name: Text
    dimension: str
    unit: Text | None = None
    value: Number | Text | Interval | tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]] | None = None
    comparison: Literal["eq", "lt", "le", "gt", "ge", "range", "tolerance"] = "eq"
    condition: Text
    state: Literal["confirmed", "missing", "conflict", "pending", "not_applicable"]
    basis: Basis

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.dimension not in UNITS:
            raise ValueError("未知量纲")
        if self.unit not in UNITS[self.dimension] and (self.unit is not None or self.value is not None):
            raise ValueError("参数单位与量纲不符")
        if self.state in ("missing", "not_applicable") and self.value is not None:
            raise ValueError("缺失或不适用不能带实值")
        if self.state == "confirmed" and (self.value is None or self.basis.source == "assumption"):
            raise ValueError("假设或空值不能作为确认参数")
        if self.value is None:
            return self
        if (self.comparison == "range") != isinstance(self.value, Interval):
            raise ValueError("区间与比较方式不符")
        if (self.dimension in ("text", "enum")) != isinstance(self.value, str):
            raise ValueError("文字与数值条件不符")
        if (self.dimension == "resolution") != isinstance(self.value, tuple):
            raise ValueError("分辨率应保留宽高两个方向")
        if isinstance(self.value, str) and self.comparison != "eq":
            raise ValueError("文字条件不支持数值比较")
        return self


class ModelMention(Contract):
    """历史线索与用户点名均无权替代当前目录核验。"""
    origin: Literal["user_specified", "history_recommendation", "history_query"]
    model_raw: Text
    basis: Basis
    needs_recheck: Literal[True] = True

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        if self.basis.source != ("user" if self.origin == "user_specified" else "history"):
            raise ValueError("型号引用来源不一致")
        return self


Reason = Literal["requirement_missing", "condition_conflict", "condition_review", "brand_empty", "brand_unknown",
                 "brand_ambiguous", "variant_pending", "not_recorded", "equipment_pending",
                 "no_candidate", "formula_unavailable", "not_connected", "service_error", "configuration_error"]


class Outcome(Contract):
    status: Literal["ok", "partial", "clarify", "no_match", "error"]
    reasons: tuple[Reason, ...] = ()
    missing_fields: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def coherent(self) -> Self:
        reasons = set(self.reasons)
        errors = {"formula_unavailable", "not_connected", "service_error", "configuration_error"}
        if self.status == "ok" and (reasons or self.missing_fields):
            raise ValueError("完整结果不能带未解决问题")
        if self.status != "ok" and not reasons:
            raise ValueError("非完整结果需要原因")
        if ("requirement_missing" in reasons) != bool(self.missing_fields):
            raise ValueError("用户缺项需要明确字段")
        if self.status == "no_match" and reasons != {"no_candidate"}:
            raise ValueError("无匹配必须基于有效查询")
        if self.status == "error" and not reasons <= errors:
            raise ValueError("服务错误不能代替业务判断")
        if self.status == "clarify" and reasons & (errors | {"no_candidate", "not_recorded"}):
            raise ValueError("服务或参数库问题不能作为用户缺参")
        if self.status == "partial" and reasons <= errors:
            raise ValueError("单独的服务失败不能作为业务部分命中")
        return self
