"""扩展 MCP 工具与受控资源路由注册模块（保持 server.py 精简 <= 400 行）。

包含：
1. lookup_product_spec：只读型号/参数字典直查（不触发工程选型 FOV/缺陷拦截）；
2. verify_hardware_compatibility：成套兼容/互斥规则与配件表联动校验；
3. evaluate_bom_pricing：BOM 核价、预算排序与普通用户单价隐藏 RBAC 隔离；
4. search_visual_assets：尺寸图/案例样图匹配检索与图表风险识别；
5. GET /assets/{asset_id}：受 LibreChat JWT 保护的厂商尺寸图/样图安全出图端点。
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Callable, Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastmcp import FastMCP
from sqlalchemy import Engine

from access import Principal, current_user
from asset_search import resolve_asset_for_download, search_visual_assets
from catalog_lookup import lookup_product_spec as run_lookup_product_spec
from catalog_compatibility import verify_hardware_compatibility as run_verify_compatibility
from feasibility import RequirementInput
from kit_selector import select_compatible_kit as run_select_compatible_kit
from pricing import evaluate_bom_pricing as run_evaluate_pricing


def register_extra_tools_and_routes(
    mcp: FastMCP,
    api: FastAPI,
    audited: Callable[[str], Callable[[Callable[..., Any]], Callable[..., Any]]],
    get_engine: Callable[[], Engine | None],
    user_role_ctx: ContextVar[str],
) -> None:
    """向 FastMCP 与 FastAPI 统一注册扩展工具和受控资产出图路由。"""

    @mcp.tool()
    @audited("lookup_product_spec")
    def lookup_product_spec(
        model: str | None = None,
        brand: str | None = None,
        category: str | None = None,
        keyword: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """【只读产品型号与参数字典直查】当用户直接询问某个具体型号的分辨率/像元/接口/快门/焦距/功率/工作距离或浏览库内某品牌产品列表时调用，无需工件 FOV；严禁用来替代工程选型 query_hardware_sql。空字段严格声明参数库未收录，严禁编造。"""
        engine = get_engine()
        if engine is None:
            return {"status": "error", "message": "数据库连接未配置，无法查询参数库"}
        return run_lookup_product_spec(engine, model=model, brand=brand, category=category, keyword=keyword, limit=limit)

    @mcp.tool()
    @audited("select_compatible_kit")
    def select_compatible_kit(
        requirement: RequirementInput,
        camera_category: str | None = None,
        lens_category: str | None = None,
        light_category: str | None = None,
        brand_preference: str | None = None,
        budget_limit: float | None = None,
        need_controller: bool = True,
    ) -> dict[str, Any]:
        """【推荐首选·成套联合兼容选型】基于工况需求一次性完成可行性校验、相机↔镜头（卡口/像面/解析力）与光源↔控制器（电压/1.2倍功率余量）联合匹配，直接输出经济/主流均衡/高性能三套零冲突配置、RBAC脱敏价格档位、推荐配件及历史相似落地案例。"""
        engine = get_engine()
        if engine is None:
            return {"status": "error", "message": "数据库连接未配置，无法执行成套选型"}
        req_obj = requirement if isinstance(requirement, RequirementInput) else RequirementInput.model_validate(requirement)
        return run_select_compatible_kit(
            engine,
            requirement=req_obj,
            camera_category=camera_category,
            lens_category=lens_category,
            light_category=light_category,
            brand_preference=brand_preference,
            budget_limit=budget_limit,
            user_role=user_role_ctx.get("USER"),
            need_controller=need_controller,
        )

    @mcp.tool()
    @audited("verify_hardware_compatibility")
    def verify_hardware_compatibility(
        camera_model: str | None = None,
        lens_model: str | None = None,
        light_model: str | None = None,
        controller_model: str | None = None,
    ) -> dict[str, Any]:
        """【成套硬件兼容/互斥校验】校验相机↔镜头（接口卡口、靶面尺寸、镜头分辨率）、光源↔控制器（电压、通道数、1.2倍功率余量）及中孔/平行互斥规则，并联动输出配件关联表推荐配件。"""
        engine = get_engine()
        if engine is None:
            return {"status": "error", "message": "数据库连接未配置，无法执行兼容校验"}
        return run_verify_compatibility(
            engine,
            camera_model=camera_model,
            lens_model=lens_model,
            light_model=light_model,
            controller_model=controller_model,
        )

    @mcp.tool()
    @audited("evaluate_bom_pricing")
    def evaluate_bom_pricing(
        bom_items: list[dict[str, Any]],
        budget_limit: float | None = None,
        strategy: Literal["balanced", "performance", "budget"] = "balanced",
        customer_ref: str = "default",
    ) -> dict[str, Any]:
        """【BOM 核价与预算比选（RBAC单价隔离）】基于已审核报价视图校验预算限额与性价比；普通用户仅返回价格档位与预算合规结论、严格隐藏具体单价，仅管理员可见单价明细。未录报价严禁编造金额。"""
        engine = get_engine()
        if engine is None:
            return {"status": "error", "message": "数据库连接未配置，无法执行核价"}
        return run_evaluate_pricing(
            engine,
            bom_items=bom_items,
            user_role=user_role_ctx.get("USER"),
            customer_ref=customer_ref if user_role_ctx.get("USER") == "ADMIN" else "default",
            budget_limit=budget_limit,
            strategy=strategy,
        )

    @mcp.tool()
    @audited("search_visual_assets")
    def search_visual_assets(
        query: str = "",
        model: str | None = None,
        brand: str | None = None,
        category: str | None = None,
        limit: int = 6,
    ) -> dict[str, Any]:
        """【图片纳入 RAG 资料匹配】按型号、品牌、品类或案例关键词匹配已核准的厂商尺寸图与案例样图，返回受控预览 URL、共用图提示及低清/冲突/缺失图表风险告警。"""
        engine = get_engine()
        if engine is None:
            return {"status": "error", "message": "数据库连接未配置，无法检索图文资料"}
        return search_visual_assets_impl(engine, query=query, model=model, brand=brand, category=category, limit=limit)

    @api.get("/api/v1/vision/assets/{asset_id}")
    @api.get("/assets/{asset_id}")
    async def get_protected_asset(
        asset_id: str,
        user: Principal = Depends(current_user),
    ) -> FileResponse:
        """受 LibreChat Bearer JWT 保护的厂商尺寸图/样图安全下载与预览接口。"""
        _ = user  # 任何已登录认证用户均可预览已发布尺寸图
        engine = get_engine()
        if engine is None:
            raise HTTPException(status_code=503, detail="数据库未配置")
        file_path, media_type = resolve_asset_for_download(engine, asset_id)
        if file_path is None:
            raise HTTPException(status_code=404, detail="图片资源不存在或未通过发布审核")
        return FileResponse(path=file_path, media_type=media_type)


def search_visual_assets_impl(
    engine: Engine,
    query: str = "",
    model: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    return search_visual_assets(engine, query=query, model=model, brand=brand, category=category, limit=limit)
