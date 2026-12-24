"""管理员后台 REST API 的 Pydantic 请求体校验模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SolutionAnnotationBody(BaseModel):
    solution_category: str = Field(default="未分类", max_length=80)
    issue_category: str = Field(default="", max_length=80)
    review_note: str = Field(default="", max_length=1000)


class CreateUserBody(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    name: str = Field(min_length=1, max_length=80)
    username: str = Field(default="", max_length=80)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["USER", "ADMIN"] = "USER"


class UpdateRoleBody(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    role: Literal["USER", "ADMIN"]


class ReviewDecisionBody(BaseModel):
    decision: Literal["approved", "rejected"]


class WeightsUpdateBody(BaseModel):
    weights: dict[str, float]


class AddTermBody(BaseModel):
    standard_term: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(min_length=1)


class SaveSkillBody(BaseModel):
    path: str = Field(min_length=1, max_length=260)
    content: str
