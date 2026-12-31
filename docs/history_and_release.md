# 双端历史、后台追溯和交付核验

## 双端历史与权限

Web 和微信小程序通过登录凭证访问同一份方案记录。服务端从 LibreChat 登录态解析用户身份，客户端传入的邮箱、角色或来源不授予访问权。普通用户只能看自己的方案。小程序用 `mine=true`，管理员在个人列表中也只看自己的记录。历史接口不接受客户端直接提交生成结果，正式方案经 MCP 导出后出现。

| 操作 | 请求和约定 |
|---|---|
| 首页 | GET /api/v1/vision/solutions?mine=true&limit=20，默认按编号降序 |
| 查看更早记录 | 加 before_id，使用上一页的 next_cursor。has_more 为 false 时结束 |
| 补取新增记录 | 将上一轮最大编号作为 after_id，按编号升序取数。若 has_more 为 true，继续传本页 next_cursor。按 id 去重。历史修改、并发提交或切换账号时重新拉取首页 |
| 详情 | GET /api/v1/vision/solutions/{id}。普通用户不能查询他人详情，结构化报价金额字段被过滤，价格档位保留 |
| 会话 | GET /api/v1/vision/conversations。按时间合并 Web 与统一会话，保留来源端。旧记录没有 clients 时只知道最后使用端 |

before_id 和 after_id 互斥。total 延用原约定，表示本页数量。小程序前端在页面显示时刷新、隐藏时清空，依赖调用方提供有效的 accessToken。登录、续签和微信账号绑定由接入方联调。金额过滤覆盖结构化字段，用户或模型写入正文的数字仍需在发布前检查。

## 管理员维护

原生后台 /api/admin 统一验证 ADMIN 登录态，不接受开发跳过鉴权参数。登录后在方案记录页筛选、加载更多、展开需求与生成结果，或导出全部匹配行。导出只包含清单字段，不导出完整方案、原始输入和价格字段。人工备注可能包含业务信息，按内部资料管理。

- GET /api/admin/solutions 支持 category、issue_category、review_status、user_email、keyword、before_id 和 limit。GET /api/admin/solutions/{id} 返回详情。
- GET /api/admin/solutions/export.csv 使用相同筛选，忽略页大小与游标。CSV 为带 BOM 的 UTF-8，危险前缀按文本处理。导出日志仅记录数量和过滤字段名。
- GET /api/admin/operation-logs 支持 operator_email、action、target 精确筛选及 before_id 翻页。权重记录修改前后值，Skill 记录内容摘要，权限记录目标账号和角色，知识库记录文件和分类。
- 权重、规则、知识库、Skill 和提示词统一经 /api/admin/review 预览和审核。权重记录修改前后值，Skill 与提示词保存变更摘要。固定用户名登录使用内部邮箱映射。
- 同一 PostgreSQL 事务内的标注、审核状态和权重修改随日志一起提交。文件、MongoDB 或知识库属于外部系统。遇到 503 先核对实际状态，避免重复提交。不要用日志成功代替内容审批。
- 现有 v1.1 库按 [试用部署说明](phase1_trial.md) 升级。09_rule_audit.sql 用数据库角色标识规则维护人，规则维护账号需有两个日志表 INSERT 和相应序列的 USAGE 权限。只读检索和 MCP 账号不得修改规则。受限 vision.audit_log 保留变更前后数据，后台只看状态摘要。迁移不回填旧记录。

## 合并、测试与交接

1. 核对 PR 相对 main 的文件清单，检查数据库迁移顺序、公共接口字段、角色授权和冲突。确认客户资料、密钥和实际导出物不在提交内。逐条处理评审意见，不直接推送主干。
2. 按试用说明运行 Python 回归，另执行 `node --test tests/solution_history.test.cjs`。数据库集成测试必须在独立空库运行，检查报告中没有跳过数据库用例。完整冒烟脚本会写测试数据，仅在专用联调环境运行。
3. 双端使用同一试用账号生成、刷新、翻页，再用另一普通账号核对不可访问。核对管理员筛选与导出行数、规则变更前后审计记录。用已知原图验证命中，撤审后验证不能取图。对同一组需求记录版本、模型、样本、工具用时和总用时，分别核对不同需求下的布局。实测前不填写通过。
4. 交接时演示按审计号追溯、生成失败排查、日志筛选、反馈复验和备份恢复。把版本、回滚点、演练结果与未解决问题记入仓库外的验收单，操作人和接收人共同确认。

## 正式部署前检查

可选的 deploy/release.compose.yml 供同机 Nginx 使用，叠加在主配置和试用配置之后。需使用支持 !override 的 Compose。先在独立部署环境准备下列文件和变量。

- VISION_ORIGIN 为公开 HTTPS 根地址，不带路径或末尾斜杠。VISION_CHAT_ENV 指向仅供 LibreChat 的私有环境文件，保留所需登录及工具密钥，排除数据库管理员和应用连接串。
- NGINX_CONF 指向替换域名、证书与上游端口后的站点副本。微信发布副本的 app.js 路径设为 MINI_APP_JS。小程序的 apiBase 和 authBase 须匹配 VISION_ORIGIN，默认关闭 useMock。单独配置并验证两个 HTTPS 沙箱入口。不要使用本地开发域名或将真实配置提交到仓库。
- 配置 VISION_MCP_DATABASE_URL、数据库、网关及模型变量。若数据库不开放宿主机端口，先在维护网络执行授权、升级和数据预检。默认后台沿用已有数据库维护账号，投产前应由部署方核查授权范围。

```sh
set -o pipefail
docker compose -f docker-compose.yml -f deploy/phase1.compose.yml -f deploy/release.compose.yml config --format json |
  python scripts/release_check.py --nginx "$NGINX_CONF" --app "$MINI_APP_JS"
```

检查程序只读取本地配置。不要把管道中的解析结果写入共享日志。退出码 0 表示所检查项一致，1 表示存在待处理项，2 表示配置无效。检查不连接客户系统，不验证证书有效期、DNS、微信白名单、备案、模型账号可用性或远端备份。正式切换前仍需在目标机器验证这些项目，并完成真实账号和样例验收。回滚时恢复上个已验证的镜像与配置，保留数据卷和审计记录。
