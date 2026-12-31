# 机器视觉智能选型微信小程序端（对接 `/api/v1/vision/*`）

## 一、快速联调（Mock 模式，无需后端）

1. 微信开发者工具导入本目录 `miniprogram/`，AppID 可先用测试号 / `touristappid`。
2. 默认连接真实接口。打开需求录入页点击「进入模拟联调」，页面使用 `utils/mock.js`，可直接跑通：
   - **需求录入**：动态表单（方案形态 / 任务 / 材质 / 数值参数 / 价格档位），带必填校验、草稿保存、清空；
   - **智能问答**：结构化需求自动带入对话、快捷问题、加载态、失败重试、方案跳转；
   - **方案库**：搜索 + 分类筛选、01~06 方案详情（需求 / 公式 / 选型 / BOM / 布局 / 流程 / 注意事项 / 导出文件）。
3. 真机预览需要：小程序 AppID、已备案 HTTPS 域名（`request` 合法域名）、`apiBase`、`authBase` 均改为该域名，并把 `useMock` 置为 `false`（也可运行时调用 `getApp().setMock(false)`）。

## 二、接入真实后端

1. 修改 `app.js` 中 `apiBase` 和 `authBase` 为已备案 HTTPS 域名（搭配 `deploy/nginx-vision-kb.conf` 反代）。
2. 登录态：在对话页用管理员分配的固定用户名登录。企业登录接入时也可调用 `getApp().setSession(token, { email, role })`，`utils/api.js` 会自动附带 `Authorization: Bearer <token>` 与 `X-Client-Type: miniprogram`。
3. 接口契约（与后端 `mcp_server/api_v1.py` 一致）：

| 页面 | 接口 | 说明 |
|---|---|---|
| 需求录入 | `GET /api/v1/vision/schema` | 表单字典：方案形态、材质、外形、价格档位、14 品牌、公式目录 |
| 智能问答 | `POST /api/v1/vision/chat` | 入参 `conversation_id / message / structured_params / client_type=miniprogram`；返回 `reply_markdown / verdict / solution_id / conversation_id` |
| 智能问答 | `GET /api/v1/vision/conversations`、`/conversations/{id}` | 双端历史同步（已预留封装，可扩展会话列表页） |
| 方案库 | `GET /api/v1/vision/solutions?category=&keyword=` | 方案列表（普通用户仅本人记录） |
| 方案详情 | `GET /api/v1/vision/solutions/{id}` | 01~06 结构化方案，普通用户自动脱敏单价 |
| 兼容预检（预留） | `POST /api/v1/vision/compatibility/check` | 对应 `mcp_server/compatibility.py`，后端落地后前端直接可用 |

## 三、目录结构

```
miniprogram/
├── app.js / app.json / app.wxss      # 全局配置、登录态、Mock 开关、公共样式
├── project.config.json / sitemap.json
├── utils/
│   ├── api.js                        # 统一请求封装（Mock/真实自动切换 + v1 接口清单）
│   ├── mock.js                       # Mock 数据与路由（与真实接口返回结构一致）
│   └── format.js                     # Markdown 纯文本化、时间、结构化需求摘要
└── pages/
    ├── form/                         # 需求录入（动态表单 + 校验 + 草稿）
    ├── chat/                         # 智能问答（结构化需求带入 + 重试 + 方案跳转）
    └── solution/                     # 方案库与 01~06 方案详情
```

## 四、对接约定

- 需求字段与后端 `RequirementInput` 对齐：`scene_mode / task_type / fov_x_mm / fov_y_mm / min_defect_mm / tolerance_mm / wd_mm / motion_speed_mm_s / takt_s / shots_per_part / material / raw_question`；`price_tier` 为附加偏好字段。
- 未填写的数值字段不会以 0 或默认值提交，后端缺参时返回追问清单。
- 价格仅展示档位（经济/主流/高端），不展示具体金额；管理员角色由后端按 token 判定。
