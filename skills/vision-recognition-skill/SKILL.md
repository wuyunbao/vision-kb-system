---
name: vision-recognition-skill
description: 工业视觉条码/二维码/DPM 读码与 OCR 字符识别专业技能（codereader 选型、模块宽度核算与特殊打光）
---

# 读码与字符识别专业技能（Recognition / OCR SOP）

## 1. 参数核对与选型路径
1. 调用 `evaluate_requirement_feasibility` 时设 `scene_mode="code_reading"`、`task_type="recognition"`（读码类可免强制追问常规材质，重点核对：条码类型 1D/2D/DPM、最小模块宽度 `mil / mm`、视场/景深范围、工件运动速度与通讯协议）。
2. 单位换算防呆：`1 mil = 0.0254 mm`；通常要求每最小条码模块覆盖 **≥ 3 px**（DPM 金属低对比度建议 **≥ 4～5 px**）。
3. 硬件查询直查 `category="codereader"`（智能读码器，如 `海康威视/hikvision`、`大华/dahua`、`奥普特/OPT`），超视野或超高速 OCR 场景可改用面阵/线阵相机 + 镜头 + 光源组合。

## 2. 字段诚实铁律（读码器专属红线）
- 参数库中的 `readspeed` 字段**未标注单位**，输出时必须原样保留数值并显式声明「参数库未标单位，需以厂商规格书为准」，严禁擅自补写成“码/秒”或“个/分”；
- `workdistance` 为空的机型（如部分微型固定读码器）必须声明「工作距离参数库未收录，需查规格书」；
- 协议支持按数据库 `communication` 与 `symbologies` 原样列出，严禁凭系列经验编造 Profinet / Ethernet/IP 支持情况。

## 3. 典型打光建议
- **纸质标签 / 物流面单**：读码器自带红/白 LED 照明即可，注意避开塑封膜镜面反光（倾斜 10°～15° 安装）。
- **金属激光镭雕 / 针打 DPM 码**：采用低角度暗场环光或分时多角度偏振照明抑制金属高反光。
