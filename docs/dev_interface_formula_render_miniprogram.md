# 公式 / 图示 / 小程序开发接口说明（本次新增模块）

本文档说明本次新增的 4 块能力及其对外接口，供 MCP 工具、REST v1、渲染导出与小程序同学对接。

## 1. 2.5D 素材库（`mcp_server/assets/svg_2_5d/` + `svg_assets.py`）

- 清单：`assets/svg_2_5d/manifest.json`（version 2.0，5 类共 24 个元件：cameras 5 / lenses 3 / lights 6 / mechanics 4 / workpieces 6）。
- 元件均为单文件内联 SVG，局部等轴测坐标（原点为底面中心），`anchors` 为局部坐标锚点，`tags` 供检索。
- 加载器 `svg_assets.py`：
  - `list_assets(category=None, tag=None)` / `get_asset(asset_id)` / `read_asset_svg(asset_id)`
  - `inline_asset(asset_id, x, y, scale=1.0, rotate=0.0, opacity=None)` → `<g transform=...>` 片段（已剥离外层 `<svg>`）
  - `validate_library()` → 问题列表（空表示通过）
  - `render_asset_gallery_svg(category=None, columns=4)` → 素材库总览图
- 已接入：`scene_layout._draw_workpiece()` 使用 `workpiece_*` 元件；`rotary_axis` 安装使用 `mount_rotary_axis_iso`。
- 新增元件只需：放 SVG 到对应分类目录 + 在 manifest 增加条目（含 viewBox / anchors / tags），`validate_library()` 会校验。

## 2. 兼容互斥规则引擎（`mcp_server/compatibility.py` + `data/compatibility_rules.json`）

### 2.1 调用

```python
from compatibility import check_compatibility

result = check_compatibility(
    items=[
        {"category": "工业相机", "brand": "...", "model": "...", "attrs": {
            "camera_type": "area_2d", "lens_mount": "C", "sensor_diagonal_mm": 11.1,
            "resolution_mp": 5.0, "width_px": 2448, "height_px": 2048, "fps": 15,
            "bit_depth": 8, "interface_bandwidth_mbps": 1000}},
        {"category": "工业镜头", "model": "...", "attrs": {
            "lens_mount": "C", "lens_type": "fa", "image_circle_mm": 17.6,
            "resolution_mp": 5.0, "min_wd_mm": 100, "max_wd_mm": 1000}},
        {"category": "光源", "model": "...", "attrs": {"lighting": "brightfield_ring", "power_w": 12}},
        {"category": "光源控制器", "model": "...", "attrs": {"channel_power_w": 30}},
    ],
    requirement={"task_type": "detection", "material": "diffuse_metal", "wd_mm": 300},
)
result.to_dict()  # {verdict, allow_selection, conflicts[], missing_attrs[], skipped_rules[], rules_checked, source, summary}
```

- `category` 支持中英文别名（工业相机/相机/3D相机/读码器、工业镜头、光源、光源控制器）；`attrs` 也可把字段直接放在 item 顶层。
- 缺失字段不会猜测：写入 `missing_attrs` 并跳过对应规则（`skipped_rules`）。
- `verdict`：`pass` / `warning` / `block`；仅无 error 时 `allow_selection=True`。
- 当前 15 条 Mock 规则（`data/compatibility_rules.json`）：接口不匹配 E-301、像面不足 E-302、镜头分辨率 W-301、线阵镜头 E-303、3D 镜头 W-302、接口带宽 E-304、线扫线光 W-303、背光检测 W-304、镜面环形光 W-305、远心平行光 W-306、光源功率 E-305、结构光/线激光照明 W-307/W-308、WD 下限 E-306、WD 上限 W-309。

### 2.2 切换参数库规则（预留）

- 环境变量 `VISION_COMPAT_RULE_SOURCE=mock|db`，默认 `mock`；`VISION_COMPAT_RULES_PATH` 可覆盖 Mock 文件路径。
- DB 规则视图约定（参数库同学建视图/表后即可切换）：

```sql
CREATE VIEW vision.v_compat_rules AS
SELECT rule_id, code, kind, severity, title, message, suggestion, config, enabled
FROM vision.compat_rules;  -- config JSONB 含 left/right/target/target_attr/when_values/allowed/forbidden/req_attr/limit_attr
```

- `load_rules_from_db(engine)` 已实现；视图不存在时抛 `CompatibilitySourceError`（可读提示，不裸露堆栈）。
- 建议注册为 MCP 工具 / REST `POST /api/v1/vision/compatibility/check`，入参 `{items, requirement}`，直接返回 `result.to_dict()`。

## 3. 多场景图示与 Mock 样例（`scene_layout.py` / `scene_render.py` / `data/scene_samples.json`）

- `scene_layout.py` 增强：工件/旋转轴复用素材库；新增 `rotary_axis`、`side_angle` 安装方式绘制；叠加 FOV 虚线框与标注；SVG 根节点声明中文字体（修复 cairosvg 光栅化中文方块问题，`svg_primitives.FONT_FAMILY` 已把容器内 WenQuanYi 置首）。
- `scene_render.py` 统一入口：
  - `render_scene_bundle(payload_or_spec, include_lightpath=True)` → `{station_count, layout_25d, topology, workflow, simple_lightpath}`
  - `list_scene_samples()` / `load_scene_sample(id)` / `render_scene_sample(id)`
- 内置 6 组 Mock 场景（`data/scene_samples.json`，均通过 `SolutionPayload` 校验）：
  `single_station_scratch`、`dual_station_brake_disc`、`pallet_depalletizing_3d`、`shaft_rotary_linescan`、`film_web_linescan`、`multi_camera_box`。
- 渲染导出侧可直接改为调用 `render_scene_bundle(payload)` 复用（当前 `renderer.py` 已分别调用 `scene_layout` 三个函数，行为一致）。

## 4. 小程序 Mock 联调（`miniprogram/`）

- 详见 `miniprogram/README.md`：默认 `app.js` 的 `useMock: true` 走 `utils/mock.js`；`setMock(false)` 切真实后端。
- 已封装并预留 `POST /api/v1/vision/compatibility/check`（`utils/api.js#checkCompatibility`）。
- 表单字段与 `RequirementInput` 对齐，未填数值不提交；对话支持重试、方案跳转；方案页支持搜索/分类/01~06 详情/导出链接复制。

## 5. 本次测试

- 新增 `tests/test_svg_assets.py`、`tests/test_compatibility.py`、`tests/test_scene_samples.py`（共 30 例）。
- 全量（排除需 admin_panel/vision_db 目录的两份既有测试）94 项通过。
