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
- 若 `.env` 设置了 `MCP_API_KEY`，在请求头加入 `Authorization: Bearer <MCP_API_KEY>`（同时在 `config/librechat.yaml` 的 `mcpServers.vision-kb.headers` 加入相同请求头）；
- 导入持久化 Skill 包（仓库 `skills/vision-solution-generator/` 或打包后的 `vision-kb-skill-v2.1.zip`）即可复用全部拒答、缺参追问、F01~F16 口径与实时 2.5D 绘图能力。
