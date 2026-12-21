# Web 端与微信小程序统一 REST/JSON 接口契约（v1）

> 适用范围：一期（W1 接口规范锁定、Web 端表单与方案查询复用）及二期（W5 微信小程序接入、双端历史同步、W6 角色权限与单价隔离）。  
> 服务挂载：`mcp_server` FastAPI（默认 `http://<HOST_IP>:8000/api/v1/vision/*`，生产环境由 Nginx 统一反代至 HTTPS 域名）。

---

## 1. 通用约定

### 1.1 请求头（Headers）
| Header | 必填 | 说明 | 示例 |
|---|---|---|---|
| `Content-Type` | 是（POST） | 固定 `application/json` | `application/json` |
| `Authorization` | 生产必填 | Bearer Token（Web/小程序统一登录态） | `Bearer eyJ...` |
| `X-Client-Type` | 推荐 | 端类型：`web` \| `miniprogram` | `miniprogram` |
| `X-User-Id` | 内部透传 | 用户唯一标识（用于双端会话归集） | `969807544@qq.com` |
| `X-User-Role` | 内部透传 | 角色：`USER` \| `ADMIN`（决定是否返回单价明细） | `USER` |

### 1.2 统一响应信封
```json
{
  "code": 0,
  "message": "ok",
  "data": {},
  "request_id": "req_8f2a1c9d"
}
```
- `code = 0`：成功；
- `code = 4001`：参数校验失败或缺失必填字段（`data.missing_fields` 列出缺项）；
- `code = 4031`：无权限访问（如普通用户请求单价或管理员接口）；
- `code = 4041`：资源不存在（方案/会话未找到）；
- `code = 5001`：上游模型或知识图谱服务异常。

---

## 2. 接口清单

### 2.1 获取需求表单字典与公式目录
`GET /api/v1/vision/schema`

- **用途**：Web 端弹窗与微信小程序表单共用同一份后端枚举，避免多端字段漂移。
- **返回 `data`**：包含 `scene_modes`、`task_categories`、`geometries`、`materials`、`brands`（14 个标准品牌）、`price_tiers`、`solution_categories`、`formulas`（F01~F08 目录）。

### 2.2 参数边界校验与确定性公式核算
`POST /api/v1/vision/validate-and-calc`

- **请求体**：
```json
{
  "formula_id": "F01",
  "params": {
    "fov_mm": 120,
    "min_defect_mm": 0.15,
    "oversampling_factor": 3
  }
}
```
- **返回 `data`**：包含 `formula_id`、`status`（`ok | warning | missing_fields | error`）、`result`、`unit`、`recommended_pixels`、`warnings`、`missing_fields`、`message`。

### 2.3 统一对话与选型入口（W5 小程序接入）
`POST /api/v1/vision/chat`

- **请求体**：
```json
{
  "conversation_id": "conv_optional",
  "client_type": "miniprogram",
  "message": "需要设计一套 2D 金属外壳表面划痕检测方案",
  "structured_params": {
    "mode": "2d_area",
    "categories": ["表面缺陷检测"],
    "geometry": "flat",
    "material": "specular_metal",
    "is_mirror": true,
    "dimensions_mm": "120 × 80",
    "accuracy_mm": "0.15",
    "motion_speed_ms": 0,
    "price_tier": "主流"
  },
  "stream": false
}
```
- **返回 `data`**：`conversation_id`、`reply_markdown`、`missing_fields`、`solution_id`（若已生成方案）、`solution_summary`。

### 2.4 双端历史会话同步（W5 P2）
- `GET /api/v1/vision/conversations?user_id=<id>&client_type=<web|miniprogram>&limit=20`
- `GET /api/v1/vision/conversations/{conversation_id}`

### 2.5 方案分类查询与在线查看（01～06 结构化数据）
- `GET /api/v1/vision/solutions?category=&keyword=&review_status=&limit=20`
  - 返回方案列表：`id`、`created_at`、`category`、`title`、`review_status`、`html_url`、`docx_url`、`xlsx_url`。
- `GET /api/v1/vision/solutions/{solution_id}`
  - 返回完整 `01～06` 结构化方案数据（含 `requirement_summary`、`solution_overview`、`formula_results`、`selected_hardware`、`bom`、`warnings`、`html_url`、`docx_url`、`xlsx_url`）；
  - **单价隔离规则**：当 `X-User-Role != "ADMIN"` 时，仅保留 `price_tier`（经济/主流/高端），自动剥离任何 `unit_price` / `total_price` 明细字段。
