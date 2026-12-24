# 视觉数据清洗与核验

程序在本地读取指定格式的资料包，生成供 [PostgreSQL 16 导入器](../vision_db/README.md) 使用的 26 个 CSV 和 7 个 JSONL。仓库只提供程序、字典、模板和模拟数据生成器。没有原件时，请先运行数据库文档中的合成测试。

## 持有授权资料包时

使用 Python 3.11+ 和 LibreOffice。把环境变量 VISION_SOURCE 设为原件目录，VISION_OUTPUT 设为仓库外的独立空目录。源目录应包含产品csv、_尺寸图、手册、SDK、案例、补充资料和简称术语.xls。清洗程序依赖本批源表字段、目录与文档格式。字段变化时先复核 [映射清单](../vision_db/reference/source_mapping_517.csv)。

```bash
set -e
: "${VISION_SOURCE:?请指定原件目录}" "${VISION_OUTPUT:?请指定独立输出目录}"
python3 -m pip install -r clean_v1/scripts/requirements.txt -r vision_db/requirements.txt
python3 clean_v1/scripts/run.py --source "$VISION_SOURCE" --output "$VISION_OUTPUT"
python3 clean_v1/scripts/verify.py "$VISION_OUTPUT" --source "$VISION_SOURCE"
# 仅对已完成 01 和 04 的空白验证库执行，默认回滚
python3 vision_db/import_data.py "$VISION_OUTPUT"
```

- soffice 不在 PATH 时给 run.py 传 --soffice。只核对产品时可在独立目录使用 --products-only，完整批次核验脚本要求同时有文档和案例。
- --case-rules 可传入私有 JSON，键为脱敏后的完整案例标题。tasks 每项由任务类型、名称、参数对象组成，components 将部件名映射到从零开始的任务序号，review 记录待复核事项。未提供时按原文提取，不补写人工划分的工位参数。多任务关联应由业务人员复核。
- 每次运行都要使用专用输出目录。脚本会重写同名文件。尺寸图按 storage_key 在输出目录的父目录或原件目录内定位。部署时保持相对路径，并在提供文件前核验授权。
- 源行、字段原值、未审图片、案例、价格、原始链接和清洗日志留在受限环境。脱敏规则不能代替人工复核。请勿提交输出目录、原始资料、私有规则或日志。

## 首批质量核对摘要

| 项目 | 本地核对结果 |
| --- | --- |
| 输入 | 25 张源表，14 个品牌，517 项源字段映射 |
| 原始记录 | 8,488 行，其中 8 行完全重复，保留来源追溯 |
| 产品与规格 | 4,506 个产品，8,480 个候选规格，均待审核且不可订购 |
| 尺寸图 | 2,524 张通过展示条件与文件校验，仍受产品发布状态约束 |
| 案例 | 69 个，未自动发布 |
| 价格 | 两个价格模板为空，缺价保持未知 |

本批使用私有复核规则时共 287,965 行，未使用时为 287,957 行。差异是 4 条任务、3 条 BOM 与任务关联、1 条复核提示。核对脚本按首批资料规模检查，换批前需更新基线。不要将统计行数视为已发布或可下单的产品数量。
