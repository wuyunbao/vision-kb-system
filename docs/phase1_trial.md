# V1.0 图文检索、生成留痕与试用联调

适用于已有 v1.1 数据底座的项目。数据审批、客户试用和完整服务验收各自单独记录。在仓库根目录执行命令，客户文件、账号和实际反馈保存在仓库外。

## 1. 安装与升级

准备 PostgreSQL 16、Python 3.11+ 和 Docker Compose。按 [部署指南](deployment_guide.md) 配置私有环境，设置不同的 MCP_API_KEY 和 VISION_MCP_IDENTITY_KEY，后者仅由 LibreChat 和 MCP 使用。为 MCP 准备专用、非库主、无继承特权的登录角色。在部署进程环境中提供 VISION_MCP_DATABASE_URL，格式为 SQLAlchemy 的 postgresql+psycopg2 连接串，容器内数据库主机用 postgres。不要把连接串写入仓库。命令行工具使用 libpq 的 PGHOST、PGPORT、PGUSER、PGDATABASE 和本机凭证文件，确认均指向试用库。

- **新库**使用下列叠加配置。空数据卷首次启动会按顺序执行 init、01、04、07、08、09、10。建库完成后再创建专用账号和授权。只启动数据库不会导入任何客户文件。
- **已有库**先备份并核对数据库名。已装 v1.1 时只需执行 07、08、09 和 10。旧版仅有 public.audit_logs 的库先执行 01 和 04。已有 vision 命名空间禁止重复执行 01。切勿清空数据卷来触发初始化。08 会在 public.audit_logs 上增加结果列、索引和触发器，请在维护窗口操作。

```sh
docker compose -f docker-compose.yml -f deploy/phase1.compose.yml config --quiet
docker compose -f docker-compose.yml -f deploy/phase1.compose.yml up -d postgres
# 仅已安装 v1.1 的存量库执行下一行
psql -X -v ON_ERROR_STOP=1 -f vision_db/07_image_index.sql -f vision_db/08_generation_trace.sql -f vision_db/09_rule_audit.sql -f vision_db/10_catalog_views.sql
# MCP_ROLE 是已建专用账号的名称
psql -X -v reader="$MCP_ROLE" -f deploy/phase1_grants.psql
```

授权脚本供 MCP 应用使用。已安装 09 的试用库追加执行 10，并重新执行授权脚本。10 提供审核通过的系列参数、已验证的配件和不含原始文件路径的质量提醒。反馈权限只允许更新问题分类与备注。需要核价时按[核价授权](selection-budget.md)单独配置报价视图和客户授权。单独的检索账号只需原 05 脚本和 vision.v_image_links 的 SELECT 权限。应用账号不应拥有原始数据、报价底表或审核写权限。数据库、后台、模型与 MCP 端口限定在受信试用网内，通过 HTTPS 网关开放 Web 和带登录校验的资源路径。

## 2. 数据、文件与预检

DATA_ROOT 指向含 clean_v1 和原资料子目录的数据根，storage_key 相对此根解析。使用独立 Python 环境安装 vision_db、clean_v1/scripts 下的 requirements。导入先模拟回滚，再对确认的空试用库提交。已有批次相同内容可重跑，审批后数据已变化时按受控更新流程维护。

```sh
python vision_db/import_data.py "$DATA_ROOT/clean_v1"
python vision_db/import_data.py "$DATA_ROOT/clean_v1" --commit
psql -X -v ON_ERROR_STOP=1 -f vision_db/02_checks.sql
python scripts/stage_images.py "$DATA_ROOT/clean_v1/asset.csv" "$DATA_ROOT"
python scripts/phase1_preflight.py
```

图片打包只读取清单内 approved 且 displayable 的 PNG、JPEG、WebP，校验 SHA-256 后按摘要存入 data/approved-images。清单随审批同步更新。此目录由 MCP 容器只读挂载。未发布或冲突的关联不会通过数据库视图。撤审后访问时重新检查，已下载的副本需按资料管理流程处理。

预检用有核查权限的部署账号执行，返回 0 表示数据检查通过，1 表示全项试用仍有缺口，2 表示核验中断。冒烟测试相机条件来自现有 smoke_test.py。真实报价为空时只验证缺价路径，不能据此验收核价和预算比选。预检统计不会批准数据。

## 3. 服务启动和验收

```sh
docker compose -f docker-compose.yml -f deploy/phase1.compose.yml up -d --build
docker compose -f docker-compose.yml -f deploy/phase1.compose.yml ps
```

先在独立联调环境配置 VISION_SMOKE_EMAIL 和 VISION_SMOKE_PASSWORD，运行 python scripts/smoke_test.py。原脚本会向 LightRAG 写测试三元组、生成文件和审计记录，勿对客户正式知识库执行。再使用试用账号通过 Web 逐项核对。

| 流程 | 通过条件 |
|---|---|
| 登录、追问、续聊 | 登录有效，缺参先追问，静止速度 0 保留。另一个普通用户不能续聊或下载前者文件 |
| 规格与配件 | query_hardware_sql 返回 variant_id、spec、common_spec、verified_accessories。仅返回已验证配套。候选、缺失与排除关系不得直接转为推荐 |
| 图文 | 型号、已审切片和案例各取一例，核对图片、页码或资料 ID 与来源。未审、冲突、撤审、文件缺失和文件篡改都不能返回图片字节 |
| 方案与文件 | 同一需求核验 01 需求、02 布局光路、03 硬件、04 流程、05 算法、06 清单。HTML、PPTX、DOCX、XLSX 分别核对。无报价不写零元，不公开单价 |
| 留痕 | 核对原始工具输入、调用结果、生成快照、审核编号及下载归属。导出部分成功须显示失败格式，完整失败不能获得下载地址 |

使用 [反馈清单](phase1_feedback.csv) 的仓库外副本收集问题，记录脱敏场景、版本、审计号和复验结论。不记录登录令牌、原始客户资料或具体单价。回退时先停用试用流量，恢复上次验证的应用版本和配置。07、08、09 和 10 为增量对象，旧服务不写 tool_result 时触发器不执行。保留历史记录和数据卷，必要时在独立实例验证备份再切换。

## 4. 接口约定与追溯

- MCP 工具 search_image_assets(query, limit) 接收型号、关键词、规格或资料 ID、图片 ID、原图 SHA-256。search_knowledge_graph 额外返回 images 和 image_status，引用中的 chunk_id 优先匹配。上游没有提供切片 ID 时用问题文本检索。仅图文索引失败时保留文本答案。
- Web 调用均携带 Bearer 登录令牌。GET /api/v1/vision/images?q=关键词 返回关联列表。POST /api/v1/vision/images/match 的请求体直接传原图二进制，最大 12 MiB，只匹配字节一致的文件。通过返回的 url 带令牌取图。每项对应一条关联，同一张图可能有多个规格，不据此推断唯一型号。source_kind 为 product、chunk、case 时，source_id 分别指向规格、文档切片、案例。摘要查重不覆盖裁剪图和相似图。
- 公式和兼容核对取 v_specs 的实际类型化字段及 v_interfaces。像元用 pixel_um，靶面用 sensor_format，焦距与工作距离使用毫米上下限，功率区分单路和总功率。空值表示未知。参数命中不证明接口、靶面、功率全部兼容。
- public.audit_logs 保留每次 MCP 调用的 tool_args、tool_result 和方案 JSON。仅有可信身份的导出尝试写入 vision.generation_record。编号为 mcp- 加审计序号。partial 对应 done 并保留 export_status 和错误摘要，失败或拒绝对应 failed。两表在同一事务写入。旧库应完成迁移后再验收，既有历史不自动回填。
- 有权核查的人员运行 `psql -X -v audit_id="$AUDIT_ID" -f deploy/phase1_trace.psql`。仅在用户、会话和消息标识均一致时串联本轮调用。缺少标识只查本次导出。LibreChat 的 requestHeaders 依赖实际对话上下文，需在 Web 新建对话和续聊各验证一次。未触发 MCP 的普通消息仍由原会话服务管理。

## 5. 可复现测试

在独立虚拟环境安装 mcp_server 和 vision_db 的 requirements、pytest、PyYAML、openai、pypdf、python-multipart、numpy、bcrypt 及 clean_v1/scripts 的 requirements。运行 `python -m pytest -q tests`。数据库集成用例要求 PHASE1_TEST_DSN 为 SQLAlchemy 的 postgresql+psycopg2 连接串，指向名称以 phase1_test 开头的独立空库。每项测试在外层事务创建表和虚构样例，结束时回滚。未设置该变量会跳过数据库集成用例。
