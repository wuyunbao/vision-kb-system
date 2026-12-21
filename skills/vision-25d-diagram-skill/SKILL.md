---
name: vision-25d-diagram-skill
description: 非标机器视觉方案 2.5D 布局图、光路图、硬件拓扑图与工作流程图实时生成技能（Schema 驱动参数化绘制，零静态图库依赖）。
version: 1.0
---

# 2.5D 方案示意图实时生成规范（Schema 驱动）

## 核心原则
- **严禁使用预制静态整图**，也不应在对话中手写易错位的原始 SVG 代码；
- 调用 `render_and_export_solution` 时，由模型依据本次非标方案的实际硬件选型与工位关系，填充结构化 `scene_spec` 字段，交由 `mcp_server/svg_diagrams.py` 现场实时计算 2.5D 等轴测坐标与连线，一次性输出三张矢量图：
  1. **2.5D 等轴测多工位布局与光路/视野图**（支持 1~4 个非标工位动态排布）；
  2. **系统硬件配置与信号连接拓扑图**（按本次真实硬件型号与接口动态连线）；
  3. **04 视觉工作流程图**（按本次任务定制步骤 + OK/NG 分支）。

## `scene_spec` 填写契约
```json
{
  "title": "刹车盘端面+圆周双工位视觉检测方案",
  "stations": [
    {
      "name": "工位1：端面定位与孔位测量",
      "camera_type": "area_2d",
      "camera_label": "巴斯勒/Basler a2A2440-98g5m",
      "lens_type": "telecentric",
      "lens_label": "长步道/CHIOPT MV65031A",
      "lighting": "backlight",
      "light_label": "嘉励/jiali JL-PCO-60x60 平行背光",
      "mount": "overhead_gantry",
      "workpiece": "disc_ring",
      "wd_mm": 65,
      "fov_text": "29.3×22.0 mm",
      "interface": "5GigE"
    }
  ],
  "controller_label": "参数库未收录（待补录）",
  "ipc_label": "工控机（参数库未收录）",
  "downstream_label": "PLC / 剔除机构",
  "workflow_steps": ["上料到位触发", "同步频闪采图", "畸变校正与ROI", "亚像素边缘拟合", "公差R≥10判定", "PLC输出OK/NG"]
}
```

### 枚举对照
- `camera_type`：`area_2d` | `linescan` | `structured_3d` | `laser_3d` | `codereader`
- `lens_type`：`fa` | `telecentric` | `linescan` | `none`
- `lighting`：`brightfield_ring` | `darkfield_strip` | `coaxial` | `backlight` | `dome` | `line_light` | `laser_3d` | `structured_3d` | `none`
- `workpiece`：`flat_plate` | `cylinder_shaft` | `disc_ring` | `box_pallet` | `bin_parts` | `film_web`
- `mount`：`overhead_gantry` | `eye_to_hand_robot` | `rotary_axis` | `side_angle`
