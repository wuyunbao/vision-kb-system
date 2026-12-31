# 机器视觉知识库与图片 RAG 检索设计

基于 [GraphRAG 本体](../ontology/vision-ontology.md) 的检索设计。以下示例均为合成数据。

## 1. 目标与职责

同一问题可以有多个检索通道，但每项结论都要能返回原始依据。型号、规格与产品参数以权威产品数据为准。文档解释以可定位原文为准。图片说明其匹配方式、适用范围和核验状态。未确认授权的资料只在内网处理。

|责任方|交付边界|
|---|---|
|数据负责人|源资料治理、字段整理、产品及配件表、图片文件整理、手册与案例图文清洗入库，提供可消费的映射及版本|
|检索负责人|解析查询、检索过滤、排序、图片匹配、关联证据、MCP 返回与必要的前端对接|
|待共同决定|切片执行方、批量向量化与索引构建、图谱映射与注入、OCR 和图片描述生成、资源服务与授权、更新通知和重建责任|
|边界外|公式、方案排版与导出沿用公式与导出模块。本轮不改本体、不建表、不引入重型模型或独立向量库|

## 2. 调用结构

实线表示推荐的请求路径，虚线表示需授权或能力验证的接口。图示为目标设计。现有入口见 [RAG 服务](../../rag_service/server.py#L193) 和 [MCP 工具](../../mcp_server/server.py#L205)。

```mermaid
flowchart LR
  UI[LibreChat] --> M[FastMCP 工具与审计]
  M --> R[FastAPI 检索编排]
  R --> A[精确型号与规格解析]
  A --> P[(PostgreSQL 只读产品及映射)]
  R --> B[按权限与业务元数据选候选]
  B --> L[LightRAG 适配器]
  L --> T[本地 BGE-M3 文本向量]
  B --> D[上游文档片段与图文映射]
  L -.-> E[证据定位与候选核验]
  D --> E
  P --> E
  UI -.-> U[授权附件通道]
  U -.-> C[原图哈希及可选识别]
  C -.-> R
  E --> O[合并去重与结构化结果]
  O --> M
  M --> UI
  UI -.-> F[按资源 ID 鉴权取图]
```

建议在 rag_service 提供内部 POST /retrieve，统一处理 A 型号查图、B 文本图文检索、C 附件查询。只读适配器消费第 3 节数据，物理交付可为受限视图、上游 API 或版本化清单，三者择现有交付方式实现一种。不得从 RAG 导入 MCP 模块。原 query_hardware_sql 仍经 selector 处理参数筛选及选型，检索适配器只取身份与关联，不复制选型 SQL 和打分规则。

## 3. 上游输入契约

**接口边界**。下表为逻辑消费接口。实际接入见[发布视图部署说明](published-start.md)。

**类型约定**。ID 为不透明非空字符串，str 为文本，int 为整数，enum 为受控值，T[] 为列表，? 为可选，其余必填。每条记录附 source_ref:str（文件及行、页、章节或锚点）、revision:str（源版本或交付批次）、state:enum（active/pending/retired）、scope_id:ID（访问域）。各 ID 在同源内稳定，按 ID 与 revision 唯一定位快照。关联记录同时锁定两端版本或共用一致的快照。缺权限默认拒绝，缺主键或断链隔离，过期项仅供有权历史查询。缺证据定位的记录仅作待核线索。

|逻辑记录与唯一键|字段（键均为 ID）|数量关系与缺项处理|
|---|---|---|
|产品 Product，product_id；规格 Variant，variant_id|产品 brand_id:ID、brand_raw:str、model_raw:str、category_id:ID、model_aliases:str[]?。规格 product_id:ID、source_rows:str[]、attributes:Spec[]?。Spec 含 key:str、raw:str、unit:str?|一产品对多规格。完全重复行归一规格、保留全部来源。缺变体维度不合并。冲突待核，缺参数返回“参数库未收录”|
|图片资源 Asset，asset_id|kind:enum、locator:str?（仅服务端）、sha256:str?、mime:str?、availability:enum、quality:enum、width:int?、height:int?|一条记录代表一个来源文件版本。同内容允许多资源。无定位不取图，无哈希不参加 C1。不可读与缺失分开|
|产品图映射 ProductImage，link_id|product_id:ID、variant_id:ID?、asset_id:ID、extent:enum（variant/model/series/category）、verification:enum|多对多。variant 范围须有归属正确的规格 ID。系列及品类只作示意，缺映射不得靠文件名补全|
|文档 Document，document_id|title:str、kind:enum、edition:str?、brand_ids:ID[]?、category_ids:ID[]?、intents:str[]?、model_ids:ID[]?、applicability:enum（specific/general/unknown）|一文档多片段，可覆盖多型号。通用原理与标签缺失分开，缺标签不能当品牌专属证据|
|片段 Fragment，fragment_id|document_id:ID、text:str、anchor:str、page:int?、section:str?、text_hash:str?、origin:enum（original/ocr/description）|每片段属一个文档版本。页码从 1 起，无页码用段落、标题或 HTML 锚点。缺原文不作事实引用|
|图文关联 FragmentImage，link_id|fragment_id:ID、asset_id:ID、anchor:str、caption:str?、figure_no:str?、verification:enum|多对多。无图注保留邻文和位置，缺明确对应只返回文字。OCR 与生成描述不得覆盖原文|
|案例 Case，case_id；案例关联 CaseLink，link_id|案例 title:str、document_id:ID、industry:str?、task_tags:str[]?。关联 case_id:ID、target_kind:enum（asset/product）、target_id:ID、role:enum（illustration/adopted/alternative/mentioned）、solution_revision:str?、slot_id:ID?、variant_id:ID?、evidence_ref:str|一案例多图多产品，可反向复用。实装须有采用依据、适用方案版本和时段范围；不清楚则仅作提及。无设备位不得推算数量|

资源与本体映射分两层。已验证内容可按哈希归并为逻辑 Image，保留每个 asset_id、出处和每条映射。未获文件内容时仅有引用。CaseLink 为读取投影，实际采用沿 RECORDS → HAS_STATION → USES_SLOT → SELECTS 核验，不新增本体关系。按版本、设备位去重，不按图片数计设备。

交付时核对批次、枚举、外键、来源、访问域和删除标记。索引只能发布与来源一致的完整批次，切换失败保留上一个允许使用的版本。失效、撤权立即在读取端屏蔽，不等待重建。不得跨版本拼接规格与图片。

## 4. 统一输入与输出

内部以 Pydantic 嵌套模型校验，禁用未声明的路径、URL、二进制字段。受信调用上下文独立携带已验证的主体、访问域和请求 ID，不能接受模型自报身份。

- RetrievalRequest 含 question:str、intent:enum（auto/drawing/manual/case/knowledge/upload）、brand_filter:str[]、category_ids:ID[]、model:str?、variant_id:ID?、attachment_id:ID?、mode:enum、top_k:int、min_score:float?。纯图可用空问题，但须有授权附件。模式沿用 local/global/hybrid/naive/mix，默认 hybrid，top_k 默认 8、范围 1–50。
- RetrievalResult 含 schema_version:str、request_id:ID、status:enum、question:str（安全可回显文本）、intent:enum、answer:str、products:ProductHit[]、fragments:FragmentHit[]、documents:DocRef[]、images:ImageRef[]、cases:CaseRef[]、evidence:EvidenceRef[]、warnings:str[]、missing_fields:str[]、error_code:str?。列表无结果时返回空数组。
- 每项命中附 match:enum（exact_model/variant/text/graph/linked_image/hash/ocr/visual_candidate）、evidence_ids:ID[]、score:float?、score_kind:str?。无可比较分数时留空。产品含 product_id、标准品牌 brand、原型号 model、variant_ids。片段含 fragment_id、document_id、revision、excerpt。文档含 document_id、title、revision。案例含 case_id、title、role、solution_revision?。
- 上游 ID 在同源内稳定。适配器通过来源命名空间或稳定映射生成同类对象跨来源全局唯一的公开逻辑 ID，无需改数据库主键。文档及图片资源用 ID 与 revision 定位快照。不同版本的片段和证据须使用独立 ID。
- ImageRef 在命中字段外含 resources:ImageResource[]（至少一项）和 associations:ImageAssociation[]。同内容归组保留每个来源。linked_image 至少有一条业务关联，hash 可仅命中资源，不推定型号。
- ImageResource 含 asset_id、revision、kind、availability（ready/missing/unreadable/remote_only）、quality（normal/low/unknown）、shared:bool。前端按授权 ID 取图，响应不带存储路径。
- ImageAssociation 含 link_id、asset_id、revision、target_kind、target_id、variant_id?、extent、verification（verified/pending/conflict）、evidence_ids。每条关联独立核验，须指向本组资源版本和响应内对应的 product、case 或 fragment 命中。产品适用范围为 variant/model/series/category，仅 variant 必须绑定该产品的规格。规格 ID 在产品内和跨产品均不得重复。案例、片段范围分别为 case、fragment，可不关联产品。组装时过滤不可公开的关联，不补造目标。
- EvidenceRef 含 evidence_id、document_id、revision、anchor、page?、quote?、completeness（complete/incomplete）及所支持的断言 claim。片段的每条直接证据都必须来自同一文档版本，其他来源的补充依据单独表达。CSV 作为来源文档，anchor 使用表名、行号、字段。

|整体状态|判定与输出|
|---|---|
|ok|核心问题有可核答案，共享图可正常返回并给出提示|
|clarify|品牌、型号、规格或案例范围有歧义。返回可披露候选及 missing_fields|
|no_match|检索成功但无可信命中。目录缺条目或字段用“参数库未收录”，文档无证据用“知识库未收录”，低分另作提示|
|partial|产品或文字可证，但所需图片缺失、不可读、待核或部分来源不完整。保留可用部分，warnings 至少包含一条非空降级原因|
|error|服务异常、权限拒绝或必需能力不可用。question 必须为空字符串，仅返回错误类别 error_code 及对应固定安全提示，不携带命中或证据|

单项资源状态与整体状态正交。没有可信部分且仅有残缺来源时不作肯定答复。以下为受控示例，保留公开标准型号，ID、版本及来源关联均为合成数据。示例按关联已核且允许显示的前提构造。

```json
{
  "schema_version":"1","request_id":"demo","status":"ok","intent":"drawing",
  "question":"JL-MAL-184-V1 的尺寸图","answer":"已找到该型号对应的外形尺寸图。",
  "products":[{"product_id":"p1","brand":"嘉励/jiali","model":"JL-MAL-184-V1","variant_ids":["v1"],"match":"exact_model","evidence_ids":["e1"]}],
  "documents":[{"document_id":"d1","title":"sample.csv","revision":"sample"}],
  "images":[{
    "match":"linked_image","evidence_ids":["e1"],
    "resources":[{"asset_id":"a1","revision":"sample","kind":"dimension","availability":"ready","quality":"normal","shared":false}],
    "associations":[{"link_id":"l1","asset_id":"a1","revision":"sample","target_kind":"product","target_id":"p1","extent":"model","verification":"verified","evidence_ids":["e1"]}]
  }],
  "evidence":[{"evidence_id":"e1","document_id":"d1","revision":"sample","anchor":"第2行 productmodel、dimension","claim":"型号与尺寸图的来源关联","completeness":"complete"}],
  "cases":[],"fragments":[],"warnings":[],"missing_fields":[]
}
```

**旧接口兼容**。保留 search_knowledge_graph(question, mode="hybrid", top_k=8) 和 POST /query。二者复用检索编排，由适配层保持 HTTP response、MCP answer、mode、message 及 references 数组。成功且能安全给出部分回答时旧层仍返 ok，显式提示不足；新增 retrieval_status 保真。clarify 映射 missing_fields，no_match 返回明确未命中状态与文案，原 invalid_mode、error 保留。旧 references 最多 10 条，先选支撑回答的证据再裁剪，避免悬空编号。新调用方用 /retrieve 获取完整结构，图片工具单独注册。禁止仅凭 HTTP 200 或非空回答判定命中。

## 5. 品牌只维护一份

统一按核准的品牌字典解析 14 个标准品牌，原值保留在 brand_raw，别名由同一份发布配置维护。

|方案|取舍|
|---|---|
|统一数据库字典|集中更新方便，但当前表未定，服务启动和离线测试将依赖数据库。成熟后可改为从字典单向发布同格式快照|
|构建时复制|镜像自足，但两个 Dockerfile 使用不同子目录作上下文，不能直接 COPY 上级 config。调整根上下文、构建排除和多镜像发布成本较大|
|推荐只读挂载|Compose 把同一校验过的配置文件只读挂到 lightrag 与 mcp_server 的约定位置，宿主脚本读仓库同一文件。保留独立构建上下文，代价是部署需同步挂载和重启校验|

- 输入先去首尾空白、做 Unicode NFKC 和英文 casefold。建立标准全名、中文名、英文名及已核别名到 ID 的索引。短别名须整词命中，型号内子串不触发。允许 OPT → 奥普特/OPT，核准简称“海康”才可映射海康威视/hikvision。不得将海康机器人或华睿科技自动改成另一企业。未知或歧义要求澄清，不放宽为全库，不用相似拼写作最终值。
- 启动检查恰好 14 个标准 ID、中文名/英文名格式、别名冲突及版本摘要。缺文件或版本不一致时关闭品牌相关推荐并给配置错误，禁止回退旧名单。按同版对照用例检验两个容器及宿主脚本的归一化行为。
- selector、renderer 的提示和校验、CSV 导入、RAG 的过滤均消费同一发布物。技能说明引用运行时品牌工具或由发布物生成并校验静态清单，禁止手工双写。导入前核对旧库、初始化样例和体检样例的非标准名称，交数据负责人处理，不自动改历史记录。
- 无库测试直接加载只读发布物与内存产品样本，核对 14 个标准名、简称、大小写、歧义、未知输入，以及 25 表全部原始品牌覆盖。当前阶段不创建该文件。

## 6. 文本召回、证据与排序

### 6.1 先验证版本，再选适配路径

现有 [query_kg](../../rag_service/server.py#L223) 用 aquery 后将结果转字符串，references 固定为空。后续仅在获准的隔离环境核对实际安装版本和公开方法签名，记录依赖版本及可复现实验。验证通过后再考虑约束版本。下表为探针设计，返回字段均指**项目适配后的目标**。

|待验证能力|方法与输入|通过条件|缺失时替代|
|---|---|---|---|
|结构化召回|检查公开查询入口及 QueryParam 可用字段。用两个品牌同主题、各有唯一原句的受控片段，分别测试五种模式、top_k 和引用开关|返回可追溯的片段 ID 或可唯一回查的来源、原文、可选实体边及分数。改变问题和数量能观察真实候选差异|只提供生成字符串时，不从答案正则猜引用。改查上游片段及关键词，必要时用现有 BGE-M3 对授权小候选集编码排序。无可回查片段则返回证据能力不可用|
|检索前过滤|检查是否支持限定文档、命名空间或候选 ID。让非目标品牌片段更相似，限定目标品牌并取第一条，检查进入召回的集合与调用记录|召回前已限定，非目标不占名额、不进模型|上游先取允许的片段集合，在集合内检索。仅有全局结果时按下节标明后过滤|
|来源映射|分别通过 ainsert、ainsert_custom_kg 输入带同名文件、不同版本和 source_id 的测试数据，观察返回及重启后的来源|可把内部切片或来源定位到唯一文档版本和片段|保留内部键与上游 ID 对照。只有文件级来源时回查该版本原句，歧义标不完整|
|图语义、去重与更新|同端点两谓词、反向依赖、同图多来源、重复注入、替换版本后查询|核对方向、谓词、证据集合和有效版本，重复写不增加业务命中|底层若合并事实，仅作相关实体召回，按上游断言复核方向、规格、条件和来源|
|阈值和分数|对相同、近义、无关样本调整初始化阈值与查询阈值，记录原始分数及排序|辨明度量方向、有效范围、作用阶段和模式差异|无可比分数时自算小集合文本相似度或关闭分数判断并明确告警，禁止捏造置信度|

**最小证据对照**。仅当原生来源不足时，维护可重建的 index_revision + internal_key → fragment_id[] + document_id + revision + text_hash 映射。由实际索引构建方随批次产出，RAG 读取。片段跨页或包含多来源时逐一回查。原文、文件、业务标签、产品事实及权限由上游管理，不另建知识管理平台。若无稳定内部键，直接用上游片段作为检索单位，禁止把 track_id 当片段 ID。

### 6.2 在线处理顺序

1. 校验主体和访问域，提取意图、明确品牌、品类、完整型号及用户指定范围。型号查图走 A，参数查权威表，手册和案例走 B，复合问题分路后按来源归并。
2. **前过滤**在产生候选前限定有效批次、访问域、文档类型、品牌、品类、意图。品牌比较问题按品牌分别召回。通用知识可独立补充，明确标为通用。标签未知不得满足严格品牌条件。
3. **后过滤**只在同一授权域内对已召回结果复核并有限扩召，记录过滤前后数量，候选不足时提示覆盖限制。后过滤不能保证召回率，也不能替代权限隔离。若引擎先生成且无法保证隔离，跳过该路径。
4. 先取原文、图谱邻接或术语命中的候选，再按 fragment_id、文档版本和来源位置清除重叠切片。相同内容展示一次，保留多份出处。图谱只提供线索，按本体核验谓词；CANDIDATE_WITH 不作已兼容结论，EXCLUDES 只在双方规格和工况成立时对称生效。
5. **初期重排**在各路先按精确型号、明确章节或目标词、已核图文关系和来源完整性分组。组内用已有 BGE-M3 对查询与候选原文的余弦相似度排序，跨通道只按同一重算口径比较。近似重复优先保留原始出处，按文档分散结果，同分按稳定 ID 排序，最后取 top_k。无向量时明确标注词项匹配降级。此处不改变选型权重。
6. **阈值**。COSINE_THRESHOLD 是现有初始化参数，默认 0.2，作用范围待验证。请求 min_score 目前未执行。建议只对同模型同版本的文本重排分使用 (cosine + 1) / 2，标 score_kind=normalized_cosine，范围 0–1，非概率。显式传入则以大于等于为通过，缺省采用经标注集校准的对应意图阈值。旧请求需识别字段是否显式传入，不能直接沿用未生效的 0.2。未校准只展示有据候选，不声称可信通过。显式要求阈值却不能评分时返回能力不足，精确查表、哈希不走语义阈值。
7. 回查原文、有效版本和锚点，再抽取短引文和对应图。低分或无据即不作肯定答复。优先用程序组装型号、引用、图片和单位，知识解释只在允许的模型边界内组织一次。MCP 传证据编号与不可改写的事实字段，前端直接渲染结构化事实，避免二次生成改写。模型输出不能新增证据 ID。

## 7. 五条图片查询路径

**资源基线**。分别核对目录映射、实际可读性、版本与授权。保留缺失、损坏和远程引用的区别。

|入口|检索与返回规则|
|---|---|
|A 型号查尺寸图|按标准品牌、类别和完整型号或已核别名等值查询，保留连字符、斜杠及后缀。多产品先澄清。规格对应不同图时要求补充接口、颜色等字段。全部规格共用且依据充分时可先展示图并列适用范围，不推断某一规格。共享图提示“系列通用示意，尺寸以参数表为准”。模糊命中只作建议|
|B1 技术问题查手册图|按第 6 节召回手册片段，沿 FragmentImage 取图，优先图号、图注和原文明确指向的图。邻页、相似图仅作待核线索。按用户需要区分尺寸、接线、安装和光路图。文字可用但无图时保留原文及页码|
|B2 行业问题查案例图|按场景、任务、工件和部位找案例，限定案例内章节和图片锚点。图中直接描绘须有图面、图注等依据。实际使用设备只取有据的采用版本。相似案例推荐另列候选，禁止把案例设备推为图片可见设备|
|C1 原图反查|授权读取原始字节后在服务端计算 SHA-256，按访问域查全部同哈希资源并复核可读性，再逐资源遍历来源、案例及型号关联。内容相同只证明字节匹配，多个型号并列并请求补充，不依据哈希挑选唯一型号。重编码、缩放或裁剪可能不命中|
|C2/C3 扩展|附件解析器仅接收经授权的 attachment_id，输出候选文字、候选资源 ID、方法、证据区域及可选评分。C2 铭牌和截图可用 OCR 提取型号后走 A/B，易混字符要求确认。C3 工件照片可评估本地视觉描述转文本或多模态向量，结果仅作相似候选。范围、模型和算力未批准前关闭，返回可补充的型号或文字提示|

资源规则优先于内容匹配。失效、不可读、外链未本地化、冲突图不展示；低清图不用于尺寸判读，默认仅提示；未核映射不作为确切型号图。按内容去重展示时保留所有获授权的资源 ID、来源和不同适用范围。用户文字与图片证据冲突时并列说明并澄清，不凭外观填参数。

## 8. MCP 与 LibreChat 双向接入

### 8.1 Python 返回图片

- 现有 [MCP 解析器](../../librechat/packages/api/src/mcp/parsers.ts#L369) 能收集 image 内容。第 582–597 行按 provider 分为 content 或 imageAttachments，不能保证只在界面显示。当前 FastMCP 依赖未锁版本，普通 JSON 中的 images 数组不保证触发原生图片渲染。
- 首选文本摘要和非凭据资源 ID。由获准的 client/src 结果卡片调用同源鉴权取图接口，用浏览器会话或受信代理完成权限校验。界面单独展示图注、来源和缩略图，模型上下文仅给允许披露的文本及引用。历史消息重新取图时重新鉴权。若现有工具结果不能向组件暴露结构化字段，先验证可解析的版本化文本摘要；不解析任意模型输出为资源请求。
- 可选原生路径。用无敏感信息的自制测试图检查已安装 FastMCP 是否可返回文字加标准图片内容块、MCP 线上的 MIME 和块类型、LibreChat 的实际 provider 分支、浏览器展示及后续模型请求。只在证实权限、存储、日志和模型投递均合规后启用。否则仅返回可核文字和图片可用提示。

### 8.2 LibreChat 上传图片给 Python

[现有上传](../../librechat/api/server/services/Files/process.js#L461) 可生成文件记录，[模型输入](../../librechat/api/server/controllers/agents/client.js#L2147) 可组装图片。MCP 调用只收到工具参数，Compose 第 46–47、145–147、199–200 行没有给 Python 挂载聊天上传目录，不能假定 file_id 可在容器内直接读取。

1. 优先验证现有受权文件读取接口与可信主体传递能否同时满足所有权、会话范围及原始字节要求。若成立，由服务端受信通道以当前主体换取指定附件，Python 收到短期内部引用；不得转发聊天凭据给模型。仅有共享服务密钥或用户填入的 file_id 时不开放。
2. 推荐备选为 client/src 的“仅用于资料匹配”入口。用户明确选图后，在通用缩放前把原始 File 通过已批准的同源认证代理直接提交给现有 FastAPI 的受控附件入口，不把原图附进对话模型消息。服务端验证身份并生成仅在该主体、会话、用途和有效期内可用的 attachment_id。客户端可直接调用同源检索并本地展示，MCP 若有可信主体上下文才允许带该 ID 查询。若暂不能绑定 MCP 身份，保留独立界面流程或只开放 A/B。
3. 代理路由、身份校验、跨服务授权和临时存储需团队确认；无可信代理或读接口则关闭 C。禁止通过任意路径、共享全量上传卷、公开图片目录或模型自报 user_id 解决。无需修改 LibreChat Node、SSE、认证或 MCP 协议核心。

## 9. 访问控制与审计

- 模型只能提供非凭据 ID。每次检索、取图和反查均在服务端核对访问域、主体、资源归属、版本和用途。未授权与资源不存在对外使用相同的不可用提示。哈希不能作为访问凭证，禁止向其他用户透露私有图片是否存在。
- 拒绝任意 URL、绝对路径及路径穿越。对由资源目录返回的内部定位做根目录解析和符号链接边界校验，验证文件实际类型、字节数、像素和解码上限。仅开放批准的栅格格式。到期清理临时内容，用户原图默认不入知识库、不长期缓存。共享缓存按权限域与版本隔离。
- [审计装饰器](../../mcp_server/server.py#L69) 当前会序列化 kwargs，且摘要和异常也可能含输入。新增图片工具先走专用白名单投影，再交统一 _write_audit。仅保留请求关联号、工具名、意图、匹配方式、结果数量、耗时、状态及安全错误类别。question 用安全意图摘要，清空原始方案、参数及异常文本。成功、拒绝、超时和解析失败都留脱敏事件；未进入工具的认证或请求校验失败由入口记录。
- 禁止在工具日志、访问日志、追踪、反哺、错误、模型文本中写图片字节、Base64、完整上传引用、签名链接、凭据或真实文件路径。若需短时授权仅通过受信后端或浏览器会话传递。禁记请求体和响应体，异常不回显。未获甲方许可不将图片、OCR、文档原文或描述默认发往外部模型，包括 LightRAG 内部 LLM 与对话模型。无法保证时仅本地检索及受控展示。

## 10. 后续文件划分建议

下列均为未来变更。先按需要落地，单文件不超过 400 行，单函数不超过 60 行，公共接口完整类型标注。

|路径|动作与职责|
|---|---|
|config/brands.json|新增唯一核准字典。与数据负责人共同确认|
|rag_service/contracts.py|新增输入、命中、证据、状态等 Pydantic 模型|
|rag_service/catalog.py|新增读取品牌字典及上游只读映射，按权限和批次获取产品、文档及资源。首版只实现一种上游传输|
|rag_service/retrieval.py|新增查询分流、过滤、排序、去重、证据回查与统一结果|
|rag_service/lightrag_adapter.py|新增隔离版本差异、片段键映射及经验证的降级路径|
|rag_service/images.py|新增图文关联、共享范围、授权资源解析与 C1 反查。C2/C3 留接口|
|rag_service/server.py|修改请求路由、上下文注入和 /query 兼容转换，保留生命周期管理|
|mcp_server/retrieval_client.py|新增内部 HTTP 契约适配、超时映射、安全结果投影及可选图片块。用响应样例做跨容器契约测试|
|mcp_server/server.py、selector.py|前者只注册、路由、审计并调用安全投影；后者消费字典并保留选型 SQL。与选型维护人协调|
|mcp_server/renderer.py、scripts/import_csv_template.py、skills/vision-solution-generator/SKILL.md、scripts/smoke_test.py|协同统一品牌校验、提示和样例，导入脚本归数据负责人，方案校验与公式与导出负责人协调|
|docker-compose.yml、config/init.sql|前者仅在同意后增加字典及必要资源只读挂载或代理配置。后者仅由数据负责人评估旧样例及权限需求。变更前说明影响，不以改表为前置条件|
|librechat/client/src/components/Chat/Messages/Content/KnowledgeImages.tsx、同目录 Part.tsx|仅原生能力不足且批准时新增卡片、局部接入结果展示。上传另按需在 client/src/hooks/Files/ 下新增 useKnowledgeImage.ts|
|tests/test_retrieval_contracts.py、tests/test_retrieval_images.py、tests/test_retrieval_evidence.py|新增无库契约、图片边界、来源与降级测试。运行集成测试另需授权|

embedding_service 保持文本接口。不得跨独立容器直接导入对方模块。部署字典或接口变更时同步更新测试，业务代码不生成第二份品牌常量。

## 11. 合成样例验收矩阵

|查询|预期|禁止行为|
|---|---|---|
|精确型号查图|返回对应版本的尺寸图|不得近似替换|
|多型号共图|保留有权来源并澄清|不得确定唯一型号|
|同型号多规格|分列规格与参数|不得拼接参数|
|原图反查|核验原始字节和读取权限|不得凭文件名推断|
|资源缺失或损坏|保留可信文字|不得伪造可读图片|
|案例图文|按任务和目标匹配图示|不得混用案例|
|不存在的型号|返回未命中|不得使用相近型号|
|手册图查询|核实图注及邻文锚点|不得直出外链|

补充契约测试涵盖跨用户 ID、过期授权、恶意路径、异常日志泄露、重复来源、同名跨版本、错品牌高分、阈值边界、撤权后缓存及旧工具兼容。记录准确型号命中、证据可回查率、图片关联正确率、候选 Recall@K、误配与拒答、延迟。以有依据的样图与目标 ID 配对，分开统计原图、裁剪、截图和现场照。现有评测表 88 行无图表样本，需补配对集再定阈值。

## 12. 开发顺序和待确认事项

1. **优先编码无库契约与 A 通道**。确认品牌发布物、产品与资源 ID、访问域，先写受控样本和失败断言，再实现品牌归一、等值查询、多规格消歧、图片状态与证据输出。先过矩阵中的型号和共享图测试。
2. 对接数据负责人的只读小批次，核对 Linux 路径、解码、哈希和失效规则。同步做隔离版 LightRAG 探针与 FastMCP 无敏感图探针，再决定引用提取及 UI 路径。
3. 完成权限、日志、MCP 兼容层与 A 展示闭环。接入 B 的片段召回、来源回查、过滤重排及手册和案例图片。先验文本，再验图文，最后验证图谱关联。
4. 获得可信附件通道及样图授权后验证 C1。C2/C3 仅在业务范围、样本、模型部署、数据出域与计算资源确认后评估。按批次执行回归和版本回退验证。

**开工前共同确认**。数据负责人确认数据交付方式、ID、变更批次、共享范围、缺失图片原件和治理状态。技术负责人确认索引、向量化、OCR、描述、图谱注入与资源授权的责任人。业务方确认别名、用户图片用途、保留期限、是否允许资料进入模型、验收样图及阈值。以上未决项不阻塞内存契约测试，但不得据此开启未授权数据流。
