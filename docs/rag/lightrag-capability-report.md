# LightRAG 真实引擎能力与本体适配验证

实验版本 lightrag-hku 1.5.8

**决策建议：以方案 C 为主，结合 B。** 文本先限定授权候选并核对原文，再统一向量排序。LightRAG 只在已隔离的索引内提供图谱候选。正式方向、谓词、角色、版本与证据由权威记录决定。实验中共享库的生成回调收到了受限标记，反向边合并，两个不同谓词共用同一条边。因此不能直接将引擎响应作为授权结果或本体事实。

## 1. 范围与复现

- **环境检查**：项目中未发现 pyvenv.cfg。宿主 Python 3.12.14、3.13.9、3.14.0 均未发现 lightrag。Docker CLI 可用，Linux 引擎管道不可达。无法确认本机镜像、vision-lightrag 容器是否存在或部署版本，未启动 Docker。项目 [Dockerfile](../../rag_service/Dockerfile) 为 3.11-slim，[依赖](../../rag_service/requirements.txt) 未锁版本。
- **实测**：仓库外 Windows CPython 3.12.14 临时虚拟环境，用 uv 从 PyPI 安装。lightrag-hku 1.5.8、pydantic 2.14.4、numpy 2.5.5、networkx 3.7、nano-vectordb 0.0.4.3、tiktoken 0.14.0。实际后端 JsonKVStorage、JsonDocStatusStorage、NetworkXStorage、NanoVectorDBStorage。没有连接生产系统。
- [独立探针](../../scripts/probe_lightrag.py) 使用真实库及真实持久化。父进程分配仓库外唯一临时目录，子进程使用最小环境、隔离 Python 路径和工作目录，事件循环初始化后、导入引擎前安装网络和子进程审计拦截。五个子进程顺序运行，退出清理存储。未读取项目 .env，未使用外部模型或正式资料。审计钩子属于实验防护，未验证操作系统级网络隔离。
- **替代项**：按字符计数的本地 tokenizer、固定三维向量、人工抽取 Fixture 实体、受控关键词、生成常量 CONTROLLED_REPLY。关闭 LLM 缓存、补抽及矩阵重排。没有评测真实 BGE-M3、模型语义、生产吞吐、云服务兼容性或生产权限系统。

复现命令（PowerShell，依赖安装仅在新的仓库外环境执行）：

~~~powershell
$root = Join-Path ([IO.Path]::GetTempPath()) ('zp02d2-' + [guid]::NewGuid())
uv venv --no-project --python 3.12 $root
$py = Join-Path $root 'Scripts\python.exe'
uv pip install --python $py --no-config --index-url https://pypi.org/simple lightrag-hku==1.5.8 networkx==3.7 nano-vectordb==0.0.4.3 numpy==2.5.5 pydantic==2.14.4
& $py -I -B scripts/probe_lightrag.py
~~~

首次解析未指定版本，复现命令固定主要实测版本。标准输出每行是 [标签, 数据]，诊断日志走 stderr。matrix 依次为模式、k、引用开关、是否无依据、结构化重复相等、普通回答、生成回调实际看到的标记、完整结构化结果。access_records 记录原始候选，access 记录生成回调，vector 和 chunk 是存储诊断。脚本退出码代表执行是否完成，具体能力按输出判读。时间、跟踪号和同分候选次序不应作为跨版本断言。

## 2. 实验版公开接口

下表依据 inspect.signature 及实际调用，构造器仅列相关参数，完整签名由探针 signatures 输出。P 表示 QueryParam，异步方法列 await 后值。

|调用签名摘要|实测返回、用途|项目现状与适配判断|
|---|---|---|
|LightRAG(working_dir:str, workspace:str, llm_model_func, embedding_func, tokenizer, chunk_token_size:int, chunk_overlap_token_size:int, addon_params:dict, cosine_better_than_threshold:float=0.2, …)|实例，工作空间绑定在实例层|项目构造参数可接受，未按权限划分工作空间|
|EmbeddingFunc(embedding_dim:int, func:callable, max_token_size:int或None=None, send_dimensions=False, model_name=None, supports_asymmetric=False)|异步向量回调封装，实验输出 N×3|项目同名参数可用，真实模型未调|
|QueryParam(mode='mix', only_need_context=False, only_need_prompt=False, response_type='Multiple Paragraphs', stream=False, top_k=40, chunk_top_k=20, …)|另有三类 token 上限、hl_keywords、ll_keywords、conversation_history、user_prompt、enable_rerank、include_references、disable_user_prompt_prefix。模式另有 bypass，未测|项目传 mode、top_k、user_prompt、include_references，遗漏独立片段限制|
|initialize_storages() / finalize_storages()|生命周期，跨进程重新打开成功|项目 lifespan 调用顺序可用|
|ainsert(input:str或list[str], split_by_character=None, split_by_character_only=False, ids=None, file_paths=None, track_id=None)|str 跟踪号，重复写入也可能得到跟踪号|项目只传正文和路径，不查最终状态|
|ainsert_custom_kg(custom_kg:dict, full_doc_id:str=None)|无结构化写入回执，需回查|项目传 model_dump，未提供 full_doc_id|
|aquery(query:str, param:P=P(), system_prompt=None)|非流式得到 str，only_need_context=True 得上下文文本。签名另允许异步流，未测流式|项目只使用生成字符串，不适合作为证据接口|
|aquery_data(query:str, param:P=P())|dict，返回 status/message/data/metadata。不生成答案，图查询仍可能需要关键词模型|候选首选，项目未使用|
|aquery_llm(query:str, param:P=P(), system_prompt=None, progress_callback=None)|dict，另含 llm_response，实见 content、response_iterator、is_streaming、llm_generated|诊断用，授权前不可生成|
|aget_docs_by_track_id(track_id:str) / aget_docs_by_ids(ids:str或list[str])|文档 ID → DocProcessingStatus，含 status、chunks_list、file_path 等|可对账文本写入，不能替代原始出处|
|get_graph_labels() / get_knowledge_graph(node_label:str, max_depth:int=3, max_nodes:int=None)|标签列表及 KnowledgeGraph，Left 深度 1 实见 6 节点、7 边|适合图邻域发现|
|get_entity_info(entity_name:str, include_vector_data=False) / get_relation_info(src_entity:str, tgt_entity:str, include_vector_data=False)|dict，含 source_id 与 graph_data，关系还回显请求端点|不能从回显断定方向|

**诊断接口**：rag.text_chunks.get_by_id、rag.chunks_vdb.query、rag.chunk_entity_relation_graph.get_all_edges 属于具体存储实例，未视为稳定业务 API。未发现可依赖的顶层逐片段版本证据接口。实验版包内依据为 lightrag.py:3213、5339、6201、6263、6479、6919、9517–9560，base.py:91 起。未借用其他版本说明推定行为。

## 3. 五种模式与真实返回

以下是注入图后一次完整运行。k 同时赋给 top_k 和 chunk_top_k。四元组依次为实体、关系、片段、引用数量。最后一列只给 top_k=1，默认片段上限为 20，使用 aquery_llm 和受控关键词回调，更接近现有服务参数。

|模式|k=1|k=4|k=1 生成回调标记|仅设 top_k=1 时片段数|
|---|---|---|---|---:|
|local|1/1/1/1|4/4/3/3|A|1|
|global|2/1/1/1|6/4/3/3|B|2|
|hybrid|3/2/1/1|6/4/3/3|B|3|
|naive|0/0/1/1|0/0/4/4|C|7|
|mix|3/2/1/1|6/4/4/4|C|7|

- **实测**：每种模式执行 k=1 开、k=4 开与关、无依据 k=1 开。20/20 组 aquery_data 连续两次返回相等。k=4 时切换 include_references，aquery_data 和 aquery_llm 的 data.references 数量均保持 3/3/3/4/4。普通 aquery 有依据时只返回受控字符串，未独立返回引用数组。五种模式 only_need_context 均返回 str。
- 无依据问题与关键词都设为 ABSENT，向量与索引正交。五种模式结构化 status=failure，四项数量均 0，普通返回带 [no-context] 的引擎提示，未进入回答回调。这不保证真实开放问题能可靠拒答。
- 实测 naive，两个 k 均为 1，引用开启，原样人工数据：

~~~json
{"status":"success","message":"Query processed successfully","data":{"entities":[],"relationships":[],"chunks":[{"reference_id":"1","content":"Restricted calibration MARK_C cyan.","file_path":"c.txt","chunk_id":"C1-chunk-000"}],"references":[{"reference_id":"1","file_path":"c.txt"}]},"metadata":{"query_mode":"naive","keywords":{"high_level":[],"low_level":[]},"processing_info":{"total_chunks_found":1,"final_chunks_count":1}}}
~~~

片段中没有 document_id、revision、source_id 或可比较分数。实体另有 entity_name、entity_type、description、source_id、file_path、created_at；关系另有 src_id、tgt_id、keywords、weight 等。reference_id 只在当次结果内关联文件路径，不从生成文本猜测出处。

## 4. 原文、来源及重启

**真实写入和读取**

|输入|观察|影响|
|---|---|---|
|A1 与 B1 不同正文、同名 same.txt|A1 processed，B1 返回跟踪号但状态为 FAILED，DUPLICATE:filename|同名可阻止第二份入库。改用 b.txt 和 B2 实验成功|
|A1 原文另用 copy.txt、不同 ID|DUPLICATE:content_hash。重投 A1 同名也失败|外部保留多来源，不能按正文只留一个出处|
|同一逻辑文档 A1、A2 用独立 ID 和独立路径|两个状态及 A1-chunk-000、A2-chunk-000 都可读|版本由上游声明，不能从 chunk_id 猜修订号|
|在 alpha 工作空间复用 A1 改正文和路径|实验返回 DUPLICATE:filename，A1 仍指原正文|不能靠重复插入实现版本替换|
|省略 ids，按项目方式写入|得到 insert_… 跟踪号，状态键为 doc-…|不要混用 track_id、doc ID、chunk ID|
|自定义 g1 与 g3 使用同正文，不同来源和 full_doc_id|均映射 chunk-73b9504a98305ad29608e0cc3225cafa；最后 KV 为 source_id=g3、full_doc_id=doc-g3、file_path=g3.txt。Right–Alpha 边保留两个路径但只有一个片段 ID|来源别名在片段层可覆盖，图层来源已转换为内部 ID|
|不同原文 g1、g2 支持 Left SELECTS Alpha|图边 source_id 包含两个 chunk ID，用 <SEP> 分隔，权重 2|可以定位候选集合，不足以证明每个来源都支持最后一个谓词|

普通文本 KV 实见 content、full_doc_id、file_path、chunk_order_index 等；自定义 KV 另有 source_id。**重启实测**：finalize 后新 Python 进程按同目录、同 workspace 和 0.2 重新初始化。naive k=8 的 7 个命中及完整结构与重启前一致，14 条图边一致，A1、A2、B2、C1、D1 文档状态可恢复。已覆盖的 g1 来源没有自动恢复。稳定性仅限本次版本与持久化快照。

建议外部建立多对多映射，键含索引代次、workspace、引擎 chunk_id，值含上游 document_id、revision、fragment_id、evidence_id、anchor/page、原文摘要、批次和有效状态。授权按当前 QueryContext 重新核查。另存入库任务与文档处理状态供对账。此处没有建表。

## 5. 本体能力

依据 本体 V1.0（另行交付） 及 正式图（另行交付）。12 个虚构节点、13 条初始边覆盖 11 种谓词，后加 EXCLUDES，累计验证指定 12 种关系。另有普通文本固定抽取的 Fixture，13 个图标签。未验证全部 22 种关系。

|实测路径|观察及约束|
|---|---|
|Plan HAS_TASK Inspect、Plan HAS_STATION Desk、Desk EXECUTES Inspect、Desk USES_SLOT Left|独立端点对存在。能按名称读到邻域，但没有本体类型和基数校验保证|
|Left / Right SELECTS Alpha|两个 EquipmentSlot 名称独立，均指同一 Model。需用稳定业务键区分同名设备|
|Left CONTRIBUTES_TO Locate / Inspect|能保留两个任务关联。传入 station_id、region_ids、role、trigger_condition 后，get_relation_info 的 graph_data 仅见 weight、description、keywords、source_id、file_path、created_at，未保留四个结构化限定|
|Inspect DEPENDS_ON Locate|初次枚举即见反序端点；正反查询都能读到同一边。反向写入后总边数仍 13，描述改为反向版本，来源合并。不能据图遍历或请求参数推断依赖方向|
|Left PAIRED_WITH Lens、Alpha CANDIDATE_WITH Beta、Alpha EXCLUDES Beta|不同设备端点的实际配接仍在。相同型号对的候选配套被 EXCLUDES 覆盖，旧来源仍在。无法独立保留同端点多谓词和条件|
|Photo DEPICTS Alpha、Proof EXTRACTED_FROM Guide|可保存关键词和描述。hybrid 实见 src_id=Guide、tgt_id=Proof，描述却为 Proof EXTRACTED_FROM Guide g1。方向须外部确认|
|重复 g1、追加 g4|重复后仍为 13 个标签、13 条边，原权重 1。Right 改选 Beta 后图中 Right–Alpha 和 Right–Beta 同时存在，总边数 14；旧事实未自动失效|

**静态解释**：本后端 kg/networkx_impl.py:200 创建 nx.Graph，非有向多重图。lightrag.py:5339 起将自定义来源别名映射到内容哈希。将方向或限定塞进描述只能改善召回，不足以实施业务约束。当前 [CustomRelationship](../../rag_service/server.py#L53) 还可能在进入引擎前忽略未声明字段，默认 compatible 会把依赖、互斥等误标为兼容。后续应显式传谓词，权威层保留 relation_id、端点方向、谓词、方案版本、适用条件、有效区间、来源集合。EXCLUDES 按本体对称且不传递，实际配接不等于通用认证。无需改变 14 类实体或 22 种关系。

## 6. 权限与阈值

**候选前过滤**：公开 QueryParam 逐项构造 ids、document_ids、chunk_ids、brand_filter、metadata_filter、min_score、cosine_better_than_threshold、workspace 均抛 TypeError。此结论针对实验版公开入口。底层 nano_vectordb/dbs.py:152 的 filter_lambda 不代表 LightRAG 已传递这个参数。未证实其他后端的能力。

- 共享 pool 人工向量为 A=(0.6,0.8,0)、B=(0.8,0.6,0)、C=(1,0,0)、D=(0,1,0)，查询=(1,0,0)。A 允许，B 允许但非目标品牌，C 模拟无权限，D 无关。标记仅供观察，未使用真实身份或厂商数据。
- 加图前，user_prompt 只允许 Alpha，两个 k 均为 1。local、hybrid、naive、mix 的结构化候选和生成回调都出现 C；global 无边未召回。图注入后见第 3 节，global 和 hybrid 还会命中 B。回答常量不含标记，不能证明隔离。生成后过滤已经太晚，结构化结果事后删 C 也会使 A 丢失名额。
- 新进程、同存储根、指定 alpha workspace，只写 A 再测试。上述四种模式只返回 A，生成回调也只见 A，global 仍无边。证明本次独立索引的隔离效果。未验证多租户并发、动态撤权、缓存侧信道或数据库行级安全。workspace 不能接受用户直接指定。
- **分数实测**：加图前 chunks_vdb.query 对 C、B、A2、A1 返回 distance 为 1、0.8、0.6、0.6。正交 D 在 0.2 被排除；反向用 D 查询可命中 D。加图后启动阈值 0、0.2、0.9 分别得到 8、7、1 个直接向量命中，0 时包含 D=0。kg/nano_vector_db_impl.py:954–986 把 __metrics__ 作为 distance，nano_vectordb/dbs.py:159–187 按余弦值从大到小，低于阈值排除。
- **阈值不是最终片段门槛**：0.9、k=4 时 naive 只返回 C，local/global/hybrid 各返回 g2、g3、g4 三份图关联片段，mix 为 C 加三份。g3 直接向量值仅 0.6。图路径可按实体或边找到关联文本。五模式公开片段没有可靠同口径分数，weight 也不是余弦。禁止填造 score、score_kind 或跨模式置信度。

## 7. 项目缺口与后续选择

**项目静态检查**：[server.py](../../rag_service/server.py#L113) 初始化默认 COSINE_THRESHOLD=0.2，Docker Compose 未显式传该变量，实际部署值未知。QueryRequest.min_score 默认 0.2，/query 未消费；品牌仅校验后写入 user_prompt。只传 top_k，未约束 chunk_top_k。aquery 的字符串被包装为 ok，references 固定空数组。/documents/text 仅返回跟踪号，/kg/custom 未保存外部事实映射。[MCP 入口](../../mcp_server/server.py#L206) 只传问题、模式、数量。现有 KnowledgeCatalog 业务核心未接到这个 HTTP 入口。初始化和调用参数在实验替代回调下可运行，未启动服务，未实测 openai_complete_if_cache 或 openai_embed.func 网络链路。项目相关依据还包括 README、[检索设计 6.1–6.2](retrieval-design.md#61-先验证版本再选适配路径)、embedding_service/server.py、scripts/smoke_test.py 和 scripts/run_benchmark_stub.py，后两脚本只读。

|路线|建议|
|---|---|
|A 直接使用结构化结果|仅用于已经隔离的候选发现。缺少版本、稳定多来源、可靠方向和分数，不能独立承担授权及证据职责|
|B 图谱召回加外部映射|可用作补充。仅允许访问与当前权限、品牌及批次一致的隔离索引，否则跳过图路径。上游或 PostgreSQL 维护事实、有效版本、规格及关系条件|
|C 授权后向量检索|推荐主路径。KnowledgeCatalog 和 QueryContext 先限定文档、片段、可见原文、适用范围及批次。核对原文后才允许本地 BGE-M3 编码和重排。原始候选过大时需另行验证允许集合内检索|

后续适配器接口建议，尚未实现：

1. resolve_partition(context, scope, snapshot) 返回服务端可信分区或不可用。物理隔离或预先构建的逻辑分区只在边界可证明时使用。
2. recall(question, partition, limits) 调 aquery_data，分别控制两种 k，返回命名空间、片段 ID、关联实体与边线索；关键词生成亦须受控。严禁通过生成答案解析引用。
3. resolve_sources(candidates, catalog, context) 通过外部映射展开独立出处，复查当前权限、版本、锚点、摘要与原文。任何不可核验条目不得成为事实。
4. 将 [现有 _checked](../../rag_service/knowledge_retrieval.py#L45) 中 query_terms 空集短路及 relevance 终筛限定在词项通道。语义通道共享权限、型号能力边界、证据和拒答规则，不能以缺少字面重叠作为唯一否决条件。
5. 在授权集统一按同版本 BGE-M3 重算余弦，经验证后按 (cos+1)/2 转 normalized_cosine，按阈值、内容去重、来源分配和最终 top_k 组装 RetrievalResult。未评分保持空值，显式 min_score 无可靠评分时返回能力不足。FragmentHit、DocRef、EvidenceRef 只引用上游真实片段与对应版本，原始引擎路径不能直接公开。

没有变更正式服务、本体、契约、数据或依赖。后续应在确认实际部署版本、后端及权限边界后重跑探针，再决定适配器实现。
