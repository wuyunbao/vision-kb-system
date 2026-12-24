# 机器视觉智能问答与选型系统 - 生产部署与接入指南

## 1. 一键部署步骤（客户服务器）
1. 准备 Linux 服务器（Docker ≥ 24、Docker Compose v2、建议 ≥ 16GB 内存）。
2. 复制环境变量并修改真实配置：
   ```bash
   cp .env.example .env
   ```
   必改项：
   - `HOST_IP`：改为服务器局域网/公网可达 IP（若走 HTTPS 域名反代，同步更新 `EXPORT_BASE_URL`）；
   - `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`：填入客户商业大模型 API Key；
   - `CREDS_KEY`（64 位 hex）、`CREDS_IV`（32 位 hex）、`JWT_SECRET`、`JWT_REFRESH_SECRET`、`POSTGRES_PASSWORD`；
   - `MCP_API_KEY`：若对外接 Workbuddy，设置高强度密钥；留空则仅限内网免密。
3. 启动全栈服务并执行 12 项自动化体检：
   ```bash
   docker compose up -d --build
   python3 scripts/smoke_test.py
   ```

## 2. HTTPS 域名与微信小程序接入
- 部署 [`deploy/nginx-vision-kb.conf`](../deploy/nginx-vision-kb.conf)，替换 `YOUR_DOMAIN` 与证书路径；
- 将 `miniprogram/` 导入微信开发者工具，配置已备案小程序 AppID 与 `apiBase: 'https://YOUR_DOMAIN'`；
- 在微信公众平台配置 `request` 合法域名为 `https://YOUR_DOMAIN`。

## 3. Workbuddy / 外部 Agent 接入 MCP 与 Skill
- MCP 地址：`https://YOUR_DOMAIN/mcp`（或内网 `http://<HOST_IP>:8000/mcp`，协议 `streamable-http`）；
- 若 `.env` 设置了 `MCP_API_KEY`，在请求头加入 `Authorization: Bearer <MCP_API_KEY>`（LibreChat 已通过 X-Api-Key 从环境读取）；
- 导入持久化 Skill 包（仓库 `skills/vision-solution-generator/` 或打包后的 `vision-kb-skill-v2.1.zip`）即可复用全部拒答、缺参追问、F01~F16 口径与实时 2.5D 绘图能力。

## 三个分支集成后的升级步骤

1. 在本机 .env 中设置独立生成的 VISION_MCP_IDENTITY_KEY，和 MCP_API_KEY 使用不同的值。前者只供 LibreChat 及 MCP 两个服务使用，不要下发给浏览器或第三方 Agent。后者用于工具访问。仅有工具访问密钥不能代表用户导出文件。变更后重建并重启 LibreChat、MCP 和 LightRAG。请勿在非受信网络明文传输凭证。
2. MCP 通过 LIBRECHAT_INTERNAL_URL 验证 Bearer 令牌。反向代理保留 /exports/、/api/v1/ 与 Authorization 请求头。旧版匿名导出没有可核验的所有者，请登录后重新生成。前端通过带令牌的请求下载文件，单独复制链接到地址栏不会附带令牌。
3. 在同一个 PostgreSQL 库中按 vision_db/README.md 安装 v1.1 并为 MCP 账号授予发布视图的只读权限。保留 public.audit_logs 的写入和查询权限。安装 vision 命名空间后选型不再回退到旧示例表，空库需先审核产品再启用。合并代码不会执行导入。
4. 查询硬件和导出需传入同一份 requirement，含明确的 oversampling_factor。F01 仅支持 3、5、10，旧值 2 需重新确认。场景最多 6 个工位、7 个流程步骤。PPT 失败时检查 partial、export_message 和其余三个文件链接。
5. 使用隔离测试账号在 shell 中设置 VISION_SMOKE_EMAIL、VISION_SMOKE_PASSWORD，再运行 python scripts/smoke_test.py。选型命中测试需要已审核、至少 2400 像素且支持 GigE 的相机。勿将测试账号提交入库。

### 公式编号迁移

以 21 项注册表为准。旧版 F02、F03、F04、F05、F06、F07、F08 依次迁移至 B01、F04、B02、B03、F07、B04、B05。按 schema 的 required_params 更新字段。ToF 从秒改为纳秒，输入数值需乘 10⁹。同名顶层非空参数优先于 params。F01 的 result 保留计算精度，选型和交付使用 recommended_pixels。
