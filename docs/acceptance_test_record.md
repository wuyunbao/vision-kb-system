# W8 验收核对与三项专项改进测试记录

## 一、专项 1：优化前后方案生成总用时对比记录（`deepseek-flash` 实测）

| 测试用例 | 优化前 Round 1（含冗长 LaTeX） | 优化后 Round 2/3（精炼 SOP + 实时 2.5D 拓扑） | 耗时降幅 | 状态 |
|---|---:|---:|---:|---|
| `SOL-2D`（2D 精密垫片尺寸测量） | 152.20 s | **42.89 s** | **-71.8%** | PASS（含实时 2.5D SVG） |
| `SOL-3D`（3D 纸箱托盘拆垛定位） | 76.00 s | **54.67 s ~ 59.24 s** | **-22%~28%** | PASS（含实时 2.5D SVG） |
| `SOL-MULTI`（刹车盘双工位复合） | —（新增） | **86.94 s** | — | PASS（2 工位实时 2.5D SVG） |
| 19 题全集平均耗时（含拒答/反问/公式） | 20.82 s | **16.19 s ~ 17.47 s** | **-16%~22%** | **19/19 (100%)** |

> 回归命令：`python3 scripts/eval_vision_skill.py --model deepseek-flash`

## 二、专项 2：不同非标需求下方案与 2.5D 图示动态调整核对

| 非标场景 | 工件模型 | 实时生成工位数 | 光路形态 | 核对结果 |
|---|---|---|---|---|
| 2D 精密垫片透射测量 | `disc_ring` | 1 工位 | `backlight` + 远心镜头 | 通过（`tests/test_svg_diagrams.py`） |
| 3D 纸箱托盘拆垛 | `box_pallet` | 1 工位（眼在手外） | `structured_3d` 投射光锥 | 通过（`tests/test_svg_diagrams.py`） |
| 汽车刹车盘双工位复合 | `disc_ring` + `cylinder_shaft` | **2 工位动态排布** | 端面面阵 + 圆周旋转线扫 | 通过（实测生成合法双工位 SVG + 拓扑图） |

## 三、专项 3：已知样图 RAG 匹配与全链路自动化体检

| 检查项 | 执行命令 / 入口 | 实测结果 |
|---|---|---|
| 全栈 12 项端到端体检 | `python3 scripts/smoke_test.py` | **12/12 PASS（失败 0 项）** |
| LightRAG 知识图谱混合检索 | `MCP search_knowledge_graph` | PASS（`status=ok`, `answer_len=532`） |
| 确定性公式与 2.5D SVG 单元测试 | `pytest tests/test_formulas.py tests/test_svg_diagrams.py` | **13/13 PASS** |
| 已知产品尺寸图/样图 RAG 匹配 | 待 3 号完成 `_尺寸图/` 与手册全量导入后执行最终复核 | 待全量入库后勾选 |
