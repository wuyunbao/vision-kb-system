# PostgreSQL 发布视图检索与 MCP 取图

在仓库根目录启动两个独立进程，Python 3.11+，分别使用 rag_service 和 mcp_server 的 requirements.txt 环境。保留 config/brands.json 的相对位置。默认模式和授权发布模式须分别配对。仅向受信服务开放，跨机器使用受保护的 TLS 通道，禁止让终端自行声明身份。

## 默认模式与管理入库

在不同终端运行以下命令，监听参数由本机环境指定。

```powershell
python -m uvicorn rag_service.server:api --host $env:RAG_BIND --port $env:RAG_PORT
python -m uvicorn server:api --app-dir mcp_server --host $env:MCP_BIND --port $env:MCP_PORT
```

- 默认 MCP 注册需求可行性、公式、硬件查询、文字知识检索、方案导出五个工具。配置团队 MCP_API_KEY、VISION_MCP_IDENTITY_KEY、下表的工具数据库及导出配置。文字工具通过 LIGHTRAG_BASE_URL、LIGHTRAG_API_KEY 调用默认 RAG 的 /query。默认入口没有图片工具，仅配置令牌不会切换模式。
- 默认 RAG 使用可写的 WORKING_DIR、LIGHTRAG_API_KEY、LLM_MODEL、LLM_BASE_URL、LLM_API_KEY、EMBEDDING_MODEL、EMBEDDING_BASE_URL。按嵌入服务配置 EMBEDDING_API_KEY、EMBEDDING_DIM 和 EMBEDDING_MAX_TOKEN_SIZE。保留 /documents/text、/documents/status_counts、/kg/custom 和 /kg/stats。默认未给 /retrieve 装配发布依赖，也未挂载 /images/read。
- 旧 /query 复用团队 brand_catalog 和 config/terminology_mapping.json。可显式指定 TERMINOLOGY_PATH，容器内须保留团队模块及对应只读挂载。未设置时使用模块默认文件。无团队模块且无显式路径的独立布局使用 config/brands.json。配置错误或标准名不一致时停止使用错误配置。发布入口始终使用独立的 14 品牌规则，不继承额外别名。
- 并行部署时保留默认 RAG 给管理端，另给下述只读服务分配独立端口、地址与密钥，分别配置调用进程的环境。禁止共用可写工作区。完整 scripts/smoke_test.py 会写入 /kg/custom，仅可在一次性测试库运行，不能指向正式库或只读发布入口。

## 授权发布模式（六个工具，增加 search_vision_images）

通过进程环境或部署密钥管理注入以下配置，不写入仓库。两个服务的监听地址和端口由部署者选择，以下 PowerShell 示例使用 RAG_BIND、RAG_PORT、MCP_BIND、MCP_PORT。

| 进程 | 变量 | 含义 |
|---|---|---|
| RAG | VISION_READ_DSN | psycopg2 DSN，使用 v1.1 仅发布视图角色，禁止使用管理员账号 |
| RAG | VISION_IMAGE_ROOT | 已落地图片的绝对根目录，与 storage_key 相对路径对应 |
| RAG | VISION_BATCH | 当前发布快照的批次标识，切换视图或图片快照时同步更新 |
| RAG | VISION_GRANTS_FILE | 管理端维护的 UTF-8 JSON 文件，按用户与会话共同授权 |
| 两端 | LIGHTRAG_API_KEY、VISION_RAG_TOKEN | RAG 服务密钥和 MCP 向 RAG 委托的 Bearer 凭据 |
| MCP | VISION_MCP_TOKEN | 可信上游向 MCP 提交身份的独立 Bearer 凭据 |
| MCP | LIGHTRAG_BASE_URL | 上述 RAG 服务根 URL，不含 /query 或凭据 |
| MCP | DATABASE_URL | 工具库连接，独立于 VISION_READ_DSN。需 audit_logs 查询、插入及对应序列使用权限，发布选型需读取 v_catalog、v_specs、v_interfaces、v_dimensions，使用权重时还需读取 selection_weights。保留团队其他已启用功能的表权限 |
| MCP | LIBRECHAT_INTERNAL_URL、EXPORT_DIR、EXPORT_BASE_URL | 下载使用登录 Bearer 向内部 /api/user 核验身份，再检查导出归属。配置持久化导出目录和受鉴权的对外下载基址 |

团队 MCP 必须另外配置 MCP_API_KEY 和 VISION_MCP_IDENTITY_KEY，五项密钥分别生成，建议用独立的 32 字节随机值编码为十六进制字符串。授权示例仅用于合成联调，无默认账号。

```json
[{"user":"alice","conversation":"chat1","scopes":["fake_v","fake_b","demo11_manual","demo11_case1"]}]
```

scopes 分别使用已授权的规格 ID、手册文档 ID、案例 ID。未配置的身份组合拒绝访问。启动时校验文件，每次授权检查重新读取。文件丢失、重复绑定、空表或格式无效时拒绝访问，不回退旧授权。批次、环境变量变更仍须重启各进程。数据库关联撤销由实时查表核验。正式授权映射、共享库凭据、实际图片挂载和审计库由部署方交接。

可选手册索引仅在 RAG 进程设置 VISION_MANUAL_INDEX。启用时指定已有索引根目录，检查 sources.json、分区文件摘要、原文与授权批次、lightrag-hku 版本及 VISION_BGE_DEPLOYMENT 与建索引环境一致。EMBEDDING_BASE_URL 指向对应 BAAI/bge-m3 服务（1024 维，512 token）。VISION_MANUAL_COSINE 需给出已验证的原始余弦阈值（大于 0 且不超过 1），不要直接沿用旧查询阈值。未启用时移除 VISION_MANUAL_INDEX。

## 授权发布的两个终端分别执行

```powershell
python -m uvicorn rag_service.published_start:create --factory --host $env:RAG_BIND --port $env:RAG_PORT
```

```powershell
python -m uvicorn server:published_app --factory --app-dir mcp_server --host $env:MCP_BIND --port $env:MCP_PORT
```

RAG 仅挂载健康检查、/retrieve、/query、/images/read，未配置 VISION_MANUAL_INDEX 时不启动引擎，启用时需加载已核验的手册索引。/health 表示进程就绪，非实时数据库探测。MCP 保留原有工具和审计。仅允许受信网关访问 MCP 全部路由，检索身份策略不替代其他工具的访问控制。

网关对 /mcp 每次请求提供 Authorization Bearer 上游凭据、X-Vision-User、X-Vision-Conversation。文字工具沿用 question、mode、top_k。出现 variant_id 澄清时保留原问题，附加唯一选择，如 `LAB-TEST-77 有哪些接口【规格ID=fake_v】`。/retrieve 可直接提交 question 和 variant_id，可另附相同 model。

图片工具仅给引用。受信读取端从 display 取 asset_id、revision，向 /images/read 提交两字段 JSON。携带 X-API-Key、下游 Authorization Bearer、相同用户和会话头、X-Vision-Delegation（v1. 加新生成的 UUIDv4 无连字符小写十六进制）。校验 X-Vision-Authorized 与委托标识、句点、X-Retrieval-Trace 的拼接一致。凭据不得下发浏览器。

## 本地联合验证

独立测试环境需包含两个服务依赖、pytest、Pillow、本地 postgres:16 镜像和 Docker Compose。仅在独立进程运行，参数为 v1.1 六份 SQL 所在目录。

```powershell
python -B tests/verify_published_network.py $env:VISION_TEST_PACK
```

脚本使用一次性库、随机回环端口、合成授权及 PNG。真实 Streamable HTTP 验证参数简写、手册、案例、选择规格、图片清单、授权读取和撤权。外部 LightRAG 包仅在测试进程隔离，未接审计库。成功时输出 network OK。

## 从默认部署切换

默认 Compose 不自动启用发布视图或图片读取。按上面的两个工厂启动对应应用，网关与客户端必须指向同一发布环境。RAG 工厂按仓库根目录导入，镜像仅含服务目录时先验证包路径。保留需要写入 LightRAG 的原有管理入口，不能把发布进程用作入库服务。

- MCP 另需 MONGO_URI、LIBRECHAT_INTERNAL_URL 和按需只读挂载的 VISION_QUOTE_GRANTS（预算与明细分权）。统一会话使用 LLM_BASE_URL、LLM_MODEL、LLM_API_KEY。确认模型端点支持结构化抽取后再启用。
- 同源网关将 /exports/、/api/v1/vision/ 转给 MCP，保留登录凭据和服务端归属检查。管理接口独立路由，勿对外暴露委托头。授权图片使用下文单独的代理路径。
- 上线用两个合成账号检查六个工具、查询引用、图片读取、撤权及越权拒绝。未建立可信的会话归属和授权同步前，新会话不自动继承知识范围。回退时同步撤下图片开关、代理路由和动态委托配置，恢复五工具入口。

## 普通聊天可选接入

在隔离的 LibreChat 配置中保留 vision-kb 的 streamable-http 类型与 /mcp 地址。只放行该地址对应的受信主机及端口。将以下字段合入现有 mcpServers.vision-kb，服务凭据仅通过 LibreChat 服务进程环境注入。静态头用于服务认证，动态头在聊天时从实际请求解析，工具发现不依赖会话。

```yaml
    apiKey:
      source: admin
      authorization_type: custom
      custom_header: X-Api-Key
      key: '${MCP_API_KEY}'
    headers:
      X-Api-Key: '${MCP_API_KEY}'
      X-Vision-Identity-Key: '${VISION_MCP_IDENTITY_KEY}'
      Authorization: 'Bearer ${VISION_MCP_TOKEN}'
    requestHeaders:
      X-User-Email: '{{LIBRECHAT_USER_EMAIL}}'
      X-Vision-User: '{{LIBRECHAT_USER_ID}}'
      X-Vision-Conversation: '{{LIBRECHAT_BODY_CONVERSATIONID}}'
```

1. 登录独立账号并保存普通聊天。由管理员核对账号 ID、已保存会话 ID 和可见范围，由可信管理端在同目录写临时文件后原子替换上述授权文件。多实例必须使用一致的文件，挂载父目录以便文件替换可见。新聊天不会继承其他会话的授权。已明确关闭工具的历史会话保留原选择，需要时由用户重新启用。
2. 在独立代理进程配置 VISION_CHAT_URL（LibreChat 内部根地址，不含末尾斜杠）、LIGHTRAG_BASE_URL、LIGHTRAG_API_KEY 和 VISION_RAG_TOKEN。仅对同源网关开放。代理复核登录和会话归属后才会使用下游凭据。

```powershell
python -m uvicorn mcp_server.image_proxy_start:create --factory --host $env:PROXY_BIND --port $env:PROXY_PORT
```

3. 同源网关精确转发取图路径，登录和聊天流保持原路由。仅在代理可用时在 SPA 的 head 内注入下列开关。示例中的 vision_proxy 为部署方定义的上游。HTML 替换仅应用于 SPA 入口，使用未压缩 HTML，关闭该入口旧缓存。

```nginx
location = /api/vision/images/read {
    proxy_pass http://vision_proxy;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header Cookie "";
    proxy_cache off;
}
```

```html
<meta name="vision-images" content="enabled">
```

4. 普通聊天先查明确型号的接口，再询问该型号尺寸图。图片工具只传引用，打开历史会话时重新鉴权。停用时撤掉页面开关、刷新入口缓存，移除取图专用路由并停止代理。恢复旧服务时撤掉委托 Bearer 和动态身份头，保留团队认证头，恢复默认 MCP 入口及其默认 RAG 地址和匹配的密钥，重启对应进程并重新发现五工具。

显式声明管理员 API Key 认证可避免 LibreChat 在无凭据探测收到 401 时误走 OAuth。仅在隔离配置或经批准的部署配置中使用。重启后检查工具发现与实际调用两步，确认用户、会话随每个请求传递。

## 离线分区索引与图片联调

仅处理只读视图已经发布、给定用户和会话确实可见的资料。普通资料使用文档 ID，案例使用映射的案例 ID。授权文件应同时列明可见产品规格。每个分区用一个新子目录。准备好以上 RAG 进程变量及本地嵌入服务后，在仓库根目录运行下列 PowerShell 命令。由运维设置索引父目录、分区 ID 列表和验证身份。

```powershell
$base = $env:VISION_MANUAL_INDEX
foreach ($id in $ids) {
    $env:VISION_MANUAL_INDEX = Join-Path $base $id
    python -B -m scripts.build_manual_index $id $user $conversation --local-only
    if ($LASTEXITCODE) { throw '索引构建失败，禁止切换发布目录' }
}
$env:VISION_MANUAL_INDEX = $base
```

仅使用可信且可作为目录名的分区标识。离线模式将原文按不超过 500 UTF-8 字节的窗口分块，等文子块合并保存全部父来源，不调用外部抽取模型。相同快照重复执行应显示 inserted 0。内容、授权批次、模型或来源变化时，使用新目录重建并核对清单，再切换只读服务。不要直接修改旧目录。服务兼容单份 sources.json 和包含多个独立分区的父目录。

在一个已授权会话中先查询参数，再问尺寸图，分别核对手册图号及案例配图。图片必须有已审核关联、有效来源和受控根目录内原件，展示时复查版本、内容和授权。外链不自动下载。已知原图反查仅供受信内部调用 rag_service.published_originals.reverse，传入服务端授权上下文及绑定用户、会话和有效期的内存附件，不接受客户端传入的路径或摘要。
