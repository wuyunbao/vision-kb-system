# PostgreSQL 16 产品参数库与只读接口 v1.1

`vision` 是单独的数据库命名空间。现有 `config/init.sql`、`hardware_cameras`、选型服务和管理后台没有改动。部署由库管理员显式执行，合并代码不会自动建表、导入或批准产品。

[字段手册](字段手册.md) · [33 表契约](contract.json) · [空模板](templates/) · [品牌字典](reference/brand.csv) · [清洗与验收](../clean_v1/README.md)

## 在空白测试库验证

使用 Python 3.11+、PostgreSQL 16 和 psql。以下命令从仓库根目录运行。先确认 PGHOST、PGPORT、PGUSER 指向隔离测试实例，认证使用本机 libpq 配置。**只在新建的空测试库提交合成数据**。测试会在 vision_db/example 生成 73 行虚构记录，覆盖六类规格和 33 个文件。

```bash
set -e
python3 -m pip install -r vision_db/requirements.txt pytest
python3 -m pytest -q tests/test_vision_data.py
export PGDATABASE=vision_contract_test
createdb "$PGDATABASE"
psql -X -v ON_ERROR_STOP=1 -f vision_db/01_schema.sql -f vision_db/04_readonly_v11.sql
python3 vision_db/tests/make_example.py
python3 vision_db/import_data.py vision_db/example --commit
python3 vision_db/import_data.py vision_db/example --commit
python3 vision_db/tests/check.py
psql -X -v ON_ERROR_STOP=1 -f vision_db/02_checks.sql -f vision_db/03_queries.sql
```

第二次导入每张表的新增行数应为 0。检查脚本覆盖约束、审核过滤、金额缺失、价格区间重叠、相同主键内容变化和事务回滚。不要使用 Python 的 -O 选项运行检查。

## 部署与升级

1. 新库按顺序执行 01、04。01 在已有 vision 命名空间上会停止并回滚。已有 v1.0 库只执行 [04](04_readonly_v11.sql)，支持重复执行。该脚本新增或更新视图与索引，并将旧版普通共图提示从 conflict_note 移到展示层，保留实际冲突。先备份并在副本验证。
2. 按 [清洗说明](../clean_v1/README.md) 在独立环境生成、核对导入包。导入器默认回滚。只有数据负责人确认后才对目标库使用 --commit。相同主键且内容一致的记录可重放，内容变化时整批回滚。切换清洗版本或规则会改变批次标识，存量库需先审核差异并设计迁移，禁止直接覆盖。
3. 管理员为已存在、无额外继承权限的专用只读角色执行下面的授权命令，替换示例角色名。05 只增授视图权限，不创建角色，不回收已有权限。使用只读账号执行 06。02、03 包含内部核查或价格查询，仅供授权人员使用。

```bash
psql -X -v ON_ERROR_STOP=1 -v reader=vision_search -f vision_db/05_grant_reader.psql
psql -X -v ON_ERROR_STOP=1 -U vision_search -f vision_db/06_reader_queries.sql
```

## 选型与检索接入

| 用途 | 只读视图 | 连接方式 |
| --- | --- | --- |
| 产品、规格、接口 | v_catalog、v_specs、v_interfaces | 按 variant_id 关联。品牌用 brand_id，显示名由 name_zh 和 name_en 组合 |
| 尺寸图 | v_dimensions、v_image_info | 按 asset_id 关联。共用图显示 notice，真实冲突留待审核 |
| 文档与配图 | v_chunks、v_chunk_sources、v_chunk_image_sources | 按 chunk_id 追溯版本、页码和锚点 |
| 方案与证据 | v_cases、v_case_chunks、v_case_image_sources | 按 case_id 查切片并按 seq 排序，避免把同一合集的全部段落分配给每个案例 |
| 配件与规则 | v_verified_accessories、v_active_rules | 只读取已核准关系和规则 |

v_catalog 要求规格已通过审核、可订购且为精确型号。待审核导入包的正式结果为空属于预期。应用应对缺项提示“参数库未收录”，保留 NULL，不能将其折算为零。价格表、源行、未审案例关联和内部审计记录不得向检索账号开放。应用仍需独立校验用户身份和资源归属。
