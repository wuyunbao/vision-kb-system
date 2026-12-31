"""管理后台硬件参数库、配件关联、兼容规则与报价管理路由（拆分自 api_server.py，保持单文件 <= 400 行）。"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from catalog_service import (
    get_catalog_summary,
    query_accessory_relations,
    query_compatibility_rules,
    query_hardware_catalog,
)
from pricing_batch import generate_pricing_template_csv, preview_or_import_pricing_batch
from pricing_service import (
    create_pricing_rule,
    create_product_price,
    list_pricing_overview,
    update_price_status,
)
from services import get_engine


class PricingRuleBody(BaseModel):
    version: str = Field(default="v1", max_length=64)
    description: str = Field(min_length=1, max_length=500)
    parameters: dict[str, Any] = Field(default_factory=dict)
    evidence: str = Field(default="管理员后台录入", max_length=500)
    approve: bool = True


class ProductPriceBody(BaseModel):
    model_raw: str = Field(min_length=1, max_length=160)
    customer_ref: str = Field(default="default", max_length=120)
    price_version: str = Field(default="2026Q1", max_length=64)
    unit_price: float = Field(ge=0)
    currency: str = Field(default="CNY", min_length=3, max_length=3)
    tax_included: bool = True
    tax_rate: float | None = Field(default=0.13, ge=0, le=1)
    min_qty: int = Field(default=1, ge=1)
    max_qty: int | None = Field(default=None, ge=1)
    valid_from: str = Field(min_length=8, max_length=20)
    valid_to: str | None = Field(default=None, max_length=20)
    evidence: str = Field(default="管理员后台录入", max_length=500)
    approve: bool = True


class PriceStatusBody(BaseModel):
    status: str = Field(min_length=1, max_length=32)


def build_catalog_and_pricing_routes(
    require_admin: Callable[[Request], tuple[str | None, JSONResponse | None]],
    parse_body: Callable[..., Any],
    ok: Callable[..., JSONResponse],
    err: Callable[..., JSONResponse],
) -> list[Route]:
    async def get_catalog_summary_api(request: Request) -> JSONResponse:
        _, auth_err = require_admin(request)
        return auth_err if auth_err else ok(get_catalog_summary(get_engine()))

    async def get_catalog_hardware_api(request: Request) -> JSONResponse:
        _, auth_err = require_admin(request)
        if auth_err:
            return auth_err
        q = request.query_params
        return ok(query_hardware_catalog(
            get_engine(),
            brand_id=(q.get("brand_id") or "").strip() or None,
            family=(q.get("family") or "").strip() or None,
            category_id=(q.get("category_id") or "").strip() or None,
            keyword=(q.get("keyword") or "").strip() or None,
            page=int(q.get("page") or "1"),
            page_size=int(q.get("page_size") or "25"),
        ))

    async def get_catalog_accessories_api(request: Request) -> JSONResponse:
        _, auth_err = require_admin(request)
        if auth_err:
            return auth_err
        q = request.query_params
        return ok(query_accessory_relations(
            get_engine(),
            relation_type=(q.get("relation_type") or "").strip() or None,
            match_status=(q.get("match_status") or "").strip() or None,
            keyword=(q.get("keyword") or "").strip() or None,
            page=int(q.get("page") or "1"),
            page_size=int(q.get("page_size") or "25"),
        ))

    async def get_catalog_rules_api(request: Request) -> JSONResponse:
        _, auth_err = require_admin(request)
        return auth_err if auth_err else ok({"items": query_compatibility_rules(get_engine())})

    async def get_pricing_api(request: Request) -> JSONResponse:
        _, auth_err = require_admin(request)
        if auth_err:
            return auth_err
        kw = (request.query_params.get("keyword") or "").strip() or None
        return ok(list_pricing_overview(get_engine(), keyword=kw))

    async def post_pricing_rule_api(request: Request) -> JSONResponse:
        operator, auth_err = require_admin(request)
        if auth_err or not operator:
            return auth_err or err("未授权", 401)
        body, perr = await parse_body(request, PricingRuleBody)
        if perr or body is None:
            return perr or err("参数无效", 422)
        success, msg, rid = create_pricing_rule(
            get_engine(), operator, body.version, body.description, body.parameters, body.evidence, body.approve
        )
        return ok({"pricing_rule_id": rid}, msg) if success else err(msg, 400)

    async def post_product_price_api(request: Request) -> JSONResponse:
        operator, auth_err = require_admin(request)
        if auth_err or not operator:
            return auth_err or err("未授权", 401)
        body, perr = await parse_body(request, ProductPriceBody)
        if perr or body is None:
            return perr or err("参数无效", 422)
        success, msg, pid = create_product_price(
            get_engine(), operator, body.model_raw, body.customer_ref, body.price_version,
            body.unit_price, body.currency, body.tax_included, body.tax_rate,
            body.min_qty, body.max_qty, body.valid_from, body.valid_to, body.evidence, body.approve,
        )
        return ok({"price_id": pid}, msg) if success else err(msg, 400)

    async def patch_product_price_status_api(request: Request) -> JSONResponse:
        operator, auth_err = require_admin(request)
        if auth_err or not operator:
            return auth_err or err("未授权", 401)
        body, perr = await parse_body(request, PriceStatusBody)
        if perr or body is None:
            return perr or err("参数无效", 422)
        price_id = str(request.path_params["price_id"])
        success, msg = update_price_status(get_engine(), operator, price_id, body.status)
        return ok({"price_id": price_id, "status": body.status}, msg) if success else err(msg, 400)

    async def get_pricing_template_api(request: Request) -> Response:
        _, auth_err = require_admin(request)
        if auth_err:
            return auth_err
        content = generate_pricing_template_csv()
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="vision_pricing_template.csv"'},
        )

    async def post_pricing_batch_import_api(request: Request) -> JSONResponse:
        operator, auth_err = require_admin(request)
        if auth_err or not operator:
            return auth_err or err("未授权", 401)
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            return err("请上传 .xlsx 或 .csv 报价文件", 400)
        dry_run = str(form.get("dry_run", "true")).strip().lower() not in ("false", "0", "no")
        filename = str(getattr(upload, "filename", "") or "prices.xlsx")
        res = preview_or_import_pricing_batch(get_engine(), operator, filename, await upload.read(), dry_run=dry_run)
        return ok(res, res.get("message", "ok")) if res.get("ok") else err(res.get("message", "导入失败"), 400)

    return [
        Route("/api/admin/catalog/summary", get_catalog_summary_api, methods=["GET"]),
        Route("/api/admin/catalog/hardware", get_catalog_hardware_api, methods=["GET"]),
        Route("/api/admin/catalog/accessories", get_catalog_accessories_api, methods=["GET"]),
        Route("/api/admin/catalog/rules", get_catalog_rules_api, methods=["GET"]),
        Route("/api/admin/pricing", get_pricing_api, methods=["GET"]),
        Route("/api/admin/pricing/rules", post_pricing_rule_api, methods=["POST"]),
        Route("/api/admin/pricing/prices", post_product_price_api, methods=["POST"]),
        Route("/api/admin/pricing/prices/{price_id:str}/status", patch_product_price_status_api, methods=["PATCH"]),
        Route("/api/admin/pricing/template", get_pricing_template_api, methods=["GET"]),
        Route("/api/admin/pricing/batch-import", post_pricing_batch_import_api, methods=["POST"]),
    ]
