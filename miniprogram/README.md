# 机器视觉智能选型微信小程序端（对接 `/api/v1/vision/*`）

## 接入步骤
1. 使用微信开发者工具导入本目录 `miniprogram/`，填入客户已备案的小程序 `AppID`。
2. 在小程序管理后台「开发管理 → 服务器域名」中，将 `request` 合法域名配置为客户已备案 HTTPS 域名（搭配 `deploy/nginx-vision-kb.conf` 反代）。
3. 修改 `miniprogram/app.js` 中的 `apiBase` 为该 HTTPS 域名，并对接企业登录态写入 `userEmail` 与 `userRole`。
4. 三个核心页面已复用统一后端契约：
   - `pages/form/`：动态拉取 `GET /api/v1/vision/schema`；
   - `pages/chat/`：调用 `POST /api/v1/vision/chat` 与 `GET /api/v1/vision/conversations` 实现双端历史同步；
   - `pages/solution/`：调用 `GET /api/v1/vision/solutions` 及 `/solutions/{id}` 在线查看 01～06 方案（普通用户自动脱敏单价）。
