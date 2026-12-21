# 机器视觉技能库（Skills-as-Code）

本目录以 Git 版本化管理机器视觉系统的 **持久化 Skill 套件**，既可直接同步至 LibreChat（`config/librechat.yaml` 的 `modelSpecs` 与左侧「技能」面板），也可直接加载到 **Workbuddy** 等外部 MCP Agent 平台，保证在不同模型/客户端下具备一致的方案生成质量与红线约束。

## 技能清单

| 技能目录 | 定位 | 核心覆盖能力 |
|---|---|---|
| `vision-solution-generator/SKILL.md` | **主控总 SOP（v2.0）** | 四类超范围拒答、10 类缺参精准反问、14 品牌/无单价/空值红线、F01~F16 计算口径、01~06 标准方案报告与树状逻辑流程 |
| `vision-detection-skill/SKILL.md` | **检测类专业技能** | 表面缺陷/外观/有无检测、光源打光决策表、多缺陷组合光源、拖影与控制器三硬规则 |
| `vision-location-measurement-skill/SKILL.md` | **定位与测量类技能** | 2D/3D 形态判定、F04 焦距向下取档反算、远心景深、F10 能力比三档判定、F13 3D 量程校验 |
| `vision-recognition-skill/SKILL.md` | **识别类专业技能** | 固定读码器/DPM/OCR、康耐视/基恩士库外拦截、WD 空值与 `readspeed` 单位严守红线 |
| `vision-25d-diagram-skill/SKILL.md` | **2.5D 示意图实时生成技能** | Schema 驱动 `scene_spec` 拓扑契约，实时生成多工位 2.5D 布局图、硬件连接拓扑与工作流程图 |
| `vision-fault-diagnosis/SKILL.md` | **现场故障排查技能** | 丢帧、过曝反光、拖影、暗角、通信断连等因果链排查 |

## 质量保障与回归评测

每次修改 Skill 提示词或公式/参数库口径后，运行自动化基准评测脚本（基于 `.env` 中的 `LLM_API_KEY` 与 `deepseek-flash`，对照甲方《评测基准集.xlsx》验收口径打分）：

```bash
python3 scripts/eval_vision_skill.py
```

## 职责边界

- **Skill（本目录）**：固化领域拒答闸门、缺参反问策略、公式口径、多任务/多工位拆分与 01~06 方案报告结构；
- **Python MCP（`mcp_server/`）**：提供确定性光学计算（`calc_vision_formula`）、PostgreSQL 真实型号查询（`query_hardware_sql`）、LightRAG 图谱检索（`search_knowledge_graph`）与离线多格式渲染导出（`render_and_export_solution`）。
