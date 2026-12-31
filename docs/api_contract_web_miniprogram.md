# Web 端与微信小程序统一 REST/JSON 接口契约（v1）

> 适用范围：一期（W1 接口规范锁定、Web 端表单与方案查询复用）及二期（W5 微信小程序接入、双端历史同步、W6 角色权限与单价隔离）。
> 服务挂载：`mcp_server` FastAPI（默认 `http://<HOST_IP>:8000/api/v1/vision/*`，生产环境由 Nginx 统一反代至 HTTPS 域名）。

---

## 1. 通用约定

### 1.1 请求头（Headers）
| Header | 必填 | 说明 | 示例 |
|---|---|---|---|
| `Content-Type` | 是（POST） | 固定 `application/json` | `application/json` |
| `Authorization` | 私有资源必填 | Bearer Token（Web/小程序统一登录态） | `Bearer eyJ...` |
| `X-Client-Type` | 推荐 | 端类型：`web` \| `miniprogram` | `miniprogram` |

会话、聊天、方案列表与详情、导出文件均需传入有效 LibreChat Bearer 令牌。服务端通过 /api/user 确认身份。小程序宿主需在登录后提供 globalData.accessToken。请求中的用户编号、邮箱或角色均不能替代认证。仅管理员可查询其他用户方案，会话只允许本人访问。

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
- `code = 4031`：旧接口权限码。私有接口同时检查 HTTP 状态；
- `code = 4041`：资源不存在（方案/会话未找到）；
- `code = 5001`：上游模型或知识图谱服务异常。

---

## 2. 接口清单

### 2.1 获取需求表单字典与公式目录
`GET /api/v1/vision/schema`

- **用途**：Web 端弹窗与微信小程序表单共用同一份后端枚举，避免多端字段漂移。
- **返回 `data`**：包含 `scene_modes`、`task_categories`、`geometries`、`materials`、`brands`（14 个标准品牌）、`price_tiers`、`solution_categories`、`formulas`（F01~F16、B01~B05 目录）。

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
  "conversation_id": null,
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
#### 传参和单位

首次请求省略 `conversation_id` 或传 null。后续使用服务端返回的原值。请求体中的 `client_type` 优先，其次 X-Client-Type，缺省 web。只接受 web 或 miniprogram。当前接口为一次性 JSON，stream 不开启流式传输。Web 原生聊天仍使用 LibreChat 和 MCP。

| 条件 | 解释 |
|---|---|
| mode、categories、geometry | 取 schema 枚举。面阵、线阵、3D 分别映射 area、line、3d。旋转展开需补充 rotary、直径 mm、转速 rpm 和覆盖关系。多工位需分别确认任务与采集条件 |
| dimensions_mm、accuracy_mm | 前者仅记录工件尺寸。后者须说明物理含义。单测量任务 ±0.05 mm 转为 tolerance_mm 全宽 0.10 mm，裸数不推断 |
| motion_speed_ms、takt_rate | 表单用 m/s，0 为静止，0.5 转 500 mm/s。40 pcs/min 即 1.5 秒/件 |
| min_clearance_mm、max_wd_mm | 避让下限和安装上限。另需实际 wd_mm 及 fov_x_mm、fov_y_mm |
| oversampling_factor、brand | 采样系数 3、5 或 10，品牌约束相机。光照与工件颜色分别确认 |
| price_tier、extra_notes、use_subpixel | 记录偏好与备注，并提示另行核实。档位不产生金额或筛选承诺 |
| requirement | 保留旧需求对象。motion_speed_mm_s 用 mm/s，takt_s 用秒。未显式提交的默认值不视为已确认。无法自动核验的设备锁定条件需人工确认 |
| plan | 可选完整替换，沿用 MCP Plan。views 分组，station、direction、trigger、lighting、shots 和运动时 exposure_us 逐组确认。tasks 含 name、kind、region、output、uses、datum 和 criterion。defect_mm、accuracy_mm、tolerance_mm、character_mm、module_mm、feature_mm 分别对应缺陷、定位、公差全宽、字符、码元、特征。多任务共享须提供 share_basis，禁止把独立光路合并。budget 可含 limit 十进制字符串、unit 元或万元、preference、metric、view（从 1 开始） |

结构化提交时 message 用于说明操作，技术修改另发普通消息，避免同时传多套条件。结构化字段互相冲突时先澄清。更换任务组合请先重新开始。旧 `POST /api/v1/vision/evaluate-feasibility` 可单独核验 RequirementInput。

#### 普通消息和确认

以下为合成示例。每个对象单独 POST /api/v1/vision/chat，将示意 ID 替换为本人的真实返回值。咨询可单独发起。自然语言需要配置现有模型，抽取无法核验时会追问。

```jsonl
{"message":"什么是远心镜头","client_type":"web"}
{"conversation_id":"conv_example","client_type":"miniprogram","message":"工件是铝件，镜面，工作距离250毫米，视野100×75毫米","structured_params":null}
{"conversation_id":"conv_example","message":"上料工位正面，外触发拍1张，暗场，采样3，正面划痕最小缺陷0.2毫米，输出OK/NG"}
{"conversation_id":"conv_example","message":"取消预算上限，改为性能优先，比较帧率"}
{"conversation_id":"conv_example","message":"确认生成方案"}
```

每次先展示 `data.reply_markdown`，并保存 `conversation_id`。示例响应节选如下，实际型号、追问和文件由业务结果决定。

```jsonl
{"code":0,"message":"ok","request_id":"req_example","data":{"conversation_id":"conv_example","status":"clarify","reply_markdown":"请提供实际工作距离（毫米）。","missing_fields":["请提供实际工作距离（毫米）。"],"solution_id":null}}
{"code":0,"data":{"conversation_id":"conv_example","revision":3,"status":"pending_confirmation","pending_confirmation":true,"solution_summary":"铝件选型通过，工业相机 LAB-CAM × 1…","reply_markdown":"核对后请回复“确认生成方案”，也可继续修改。"}}
{"code":0,"data":{"status":"generated","solution_id":6,"files":{"html":"/exports/example.html"},"reply_markdown":"方案 #6 已生成。"}}
```

- 其他字段包括 client_type、model（答复方）、degraded、follow_up_questions 和 warnings。可选 revision 回传上轮值以防旧页面覆盖。冲突时刷新详情。请求号只作追踪。
- consult 表示咨询，clarify 表示需补充，rejected 表示拒绝或需重新选型，no_match 表示没有可确认组合，paused 表示暂不生成。partial 且无 solution_id 时禁止下载，有 ID 时仅使用 files 中成功交付的格式。
- 仅 pending_confirmation 为真时允许提示确认。请单独发送“确认生成方案”。重复确认复用已交付 ID。发送“暂时不要生成”暂停，“重新开始”清空需求。action 可选 consult、restart、select（配合“重新选型”）、confirm（仍须明确确认原文）。另一会话有新选型时原引用可能失效，需重新选型。
- HTTP 200 时仍需检查 code 和 status。code=0 表示已处理，业务可能未命中。5001 或 unavailable 表示上游或审计异常。401 重新登录后恢复历史，403 检查授权，404 或 4041 不可见或不存在，409 刷新会话，400/422 核对参数，503 检查登录、存储与数据库。导出超时请先查历史方案，避免盲目重发。

同会话重交表单时保留未变化的任务目标。精度变化且含义不清时需重新说明对应任务的尺度和单位。换目标时请补充新目标的部位、输出和技术判据，若仅改名请明确说明。改单被拒绝时，不能继续确认旧选型。请单独重述修改，涉及多个未明确归属的条件时重新开始或提交完整 plan。既有交付仍可从历史消息查看。

### 2.4 会话归集

- GET /api/v1/vision/conversations?client_type=web&limit=20 可省略端类型，按最近更新时间排列，统一会话按最近交互端归类。仅本人可读。
- GET /api/v1/vision/conversations/{conversation_id} 返回按时间顺序的 messages。统一会话可按消息的 solution_id 追溯已生成方案，can_continue=true 可续聊。恢复时以详情的布尔值 pending_confirmation 判断当前能否确认，旧记录无待确认引用时为 false。can_continue 仅表示能否续聊，最近一条为咨询也可能仍可确认。原生 Web 会话通过账户邮箱映射，只读，需另开统一会话。

### 2.5 方案查询与下载

- GET /api/v1/vision/solutions?category=&keyword=&review_status=&limit=20 返回 data.items，含 id、title、category、review_status、created_at、各文件 URL 及导出状态。
- GET /api/v1/vision/solutions/{solution_id} 的 data.solution 内，01 需求看 requirements，02 概述与布局看 summary、scene_spec 和 layout，03 设备与公式看 selected_hardware 和 formula_results，04 流程看 workflow_steps，05 算法看 algorithm_recommendations，06 清单看 bom。风险与告警看 notes、pptx_warnings、export_status 和 export_message。旧方案可能没有部分字段。
- 使用登录 Bearer 请求 GET /exports/{filename}。使用 files 或 html_url、docx_url、xlsx_url、pptx_url 的受保护路径，不能将令牌拼入 URL，不向第三方域转发。缺失或无权下载返回 404。
- 普通方案及聊天只展示档位或定性预算结论，管理员同样受限。实际报价权限独立复核，走 GET /api/v1/vision/solutions/{solution_id}/quote，核价资格不等于明细查看资格。
- 本接口不负责微信登录页面、历史列表 UI、文件打开器、原生跨端写回或生产 HTTPS 域名配置。
