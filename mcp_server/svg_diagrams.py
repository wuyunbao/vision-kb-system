"""机器视觉纯实时参数化 2.5D 等轴测 SVG 绘图引擎（零预制静态素材，完全按硬件关系实时生成）。

输出三类离线自包含矢量图：
1. render_25d_layout_svg：多工位 2.5D 等轴测整体布局与光路/视野图（支持 1~4 工位、6 类工件、8 类光路）；
2. render_hardware_topology_svg：系统硬件配置与接口连接拓扑图（相机/镜头/光源/控制器/工控机/PLC）；
3. render_workflow_svg：按当前方案流程步骤动态生成的工作流程图（含 OK/NG 分支）。
"""

from __future__ import annotations

import html
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

COS30 = 0.8660254
SIN30 = 0.5


class StationSpec(BaseModel):
    """单个视觉工位的硬件与空间几何关系描述。"""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(default="工位 1", description="工位名称，如 工位1：端面定位与测量")
    camera_type: Literal["area_2d", "linescan", "structured_3d", "laser_3d", "codereader"] = "area_2d"
    camera_label: str = Field(default="工业相机", description="相机品牌与型号")
    lens_type: Literal["fa", "telecentric", "linescan", "none"] = "fa"
    lens_label: str = Field(default="", description="镜头型号")
    lighting: Literal[
        "brightfield_ring",
        "darkfield_strip",
        "coaxial",
        "backlight",
        "dome",
        "line_light",
        "laser_3d",
        "structured_3d",
        "none",
    ] = "brightfield_ring"
    light_label: str = Field(default="", description="光源型号或类型")
    mount: Literal["overhead_gantry", "eye_to_hand_robot", "rotary_axis", "side_angle"] = "overhead_gantry"
    workpiece: Literal["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"] = "flat_plate"
    workpiece_label: str = Field(default="待测工件", description="工件简称")
    wd_mm: float | None = Field(default=None, description="工作距离 WD (mm)")
    fov_text: str = Field(default="", description="视野尺寸标注，如 120×80 mm")
    interface: str = Field(default="GigE", description="相机通信接口，如 GigE/5GigE/USB3.0")


class SceneSpec(BaseModel):
    """完整视觉方案的实时 2.5D 渲染拓扑契约。"""

    model_config = ConfigDict(extra="ignore")

    title: str = "机器视觉系统布局与光路示意"
    stations: list[StationSpec] = Field(default_factory=list)
    controller_label: str = "光源控制器（待确认/未收录）"
    ipc_label: str = "工控机 / 视觉软件"
    downstream_label: str = "PLC / 机器人 / 剔除机构"
    workflow_steps: list[str] = Field(default_factory=list)


def _esc(text: str, max_len: int = 28) -> str:
    cleaned = text.strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1] + "…"
    return html.escape(cleaned, quote=True)


def _iso(ox: float, oy: float, x: float, y: float, z: float) -> tuple[float, float]:
    """标准 2.5D 等轴测投影：x 右前、y 左前、z 垂直向上。"""
    return ox + (x - y) * COS30, oy + (x + y) * SIN30 - z


def _pts(coords: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)


def _iso_box(
    ox: float,
    oy: float,
    x: float,
    y: float,
    z: float,
    dx: float,
    dy: float,
    dz: float,
    top_fill: str,
    left_fill: str,
    right_fill: str,
    stroke: str = "#334e68",
) -> str:
    """绘制 2.5D 等轴测长方体（顶/左/右三面明暗着色）。"""
    p001 = _iso(ox, oy, x, y, z + dz)
    p101 = _iso(ox, oy, x + dx, y, z + dz)
    p111 = _iso(ox, oy, x + dx, y + dy, z + dz)
    p011 = _iso(ox, oy, x, y + dy, z + dz)
    p100 = _iso(ox, oy, x + dx, y, z)
    p110 = _iso(ox, oy, x + dx, y + dy, z)
    p010 = _iso(ox, oy, x, y + dy, z)
    return (
        f'<polygon points="{_pts([p001, p101, p111, p011])}" fill="{top_fill}" stroke="{stroke}" stroke-width="1"/>'
        f'<polygon points="{_pts([p011, p111, p110, p010])}" fill="{left_fill}" stroke="{stroke}" stroke-width="1"/>'
        f'<polygon points="{_pts([p101, p111, p110, p100])}" fill="{right_fill}" stroke="{stroke}" stroke-width="1"/>'
    )


def _draw_workpiece(ox: float, oy: float, kind: str) -> str:
    """绘制 6 类典型工业工件的 2.5D 立体模型。"""
    if kind == "cylinder_shaft":
        cx1, cy1 = _iso(ox, oy, -38, 0, 14)
        cx2, cy2 = _iso(ox, oy, 38, 0, 14)
        return (
            _iso_box(ox, oy, -52, -26, 0, 104, 52, 8, "#cbd5e1", "#94a3b8", "#64748b")
            + f'<line x1="{cx1:.1f}" y1="{cy1:.1f}" x2="{cx2:.1f}" y2="{cy2:.1f}" '
            f'stroke="#64748b" stroke-width="22" stroke-linecap="round"/>'
            + f'<line x1="{cx1:.1f}" y1="{cy1 - 3:.1f}" x2="{cx2:.1f}" y2="{cy2 - 3:.1f}" '
            f'stroke="#e2e8f0" stroke-width="8" stroke-linecap="round"/>'
            + f'<ellipse cx="{cx2:.1f}" cy="{cy2:.1f}" rx="8" ry="11" fill="#94a3b8" stroke="#334e68"/>'
        )
    if kind == "disc_ring":
        cx, cy = _iso(ox, oy, 0, 0, 12)
        return (
            f'<ellipse cx="{cx:.1f}" cy="{cy + 6:.1f}" rx="40" ry="20" fill="#64748b" stroke="#334e68"/>'
            + f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="40" ry="20" fill="#cbd5e1" stroke="#334e68"/>'
            + f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="15" ry="7.5" fill="#475569" stroke="#334e68"/>'
        )
    if kind == "box_pallet":
        return (
            _iso_box(ox, oy, -48, -36, 0, 96, 72, 10, "#d6b28d", "#b5895a", "#8f653b", "#6b4423")
            + _iso_box(ox, oy, -38, -28, 10, 36, 26, 22, "#f3d5a5", "#deb274", "#c49250", "#7c5329")
            + _iso_box(ox, oy, 2, -28, 10, 36, 26, 22, "#f3d5a5", "#deb274", "#c49250", "#7c5329")
            + _iso_box(ox, oy, -18, 2, 10, 38, 26, 22, "#f3d5a5", "#deb274", "#c49250", "#7c5329")
        )
    if kind == "bin_parts":
        return (
            _iso_box(ox, oy, -44, -32, 0, 88, 64, 28, "#bfdbfe", "#60a5fa", "#3b82f6", "#1d4ed8")
            + _iso_box(ox, oy, -32, -20, 10, 22, 18, 12, "#94a3b8", "#64748b", "#475569")
            + _iso_box(ox, oy, 4, -14, 12, 24, 18, 12, "#cbd5e1", "#94a3b8", "#64748b")
        )
    if kind == "film_web":
        return _iso_box(ox, oy, -64, -34, 4, 128, 68, 3, "#e0f2fe", "#bae6fd", "#7dd3fc", "#0284c7")
    return _iso_box(ox, oy, -36, -26, 2, 72, 52, 10, "#cbd5e1", "#94a3b8", "#64748b")


def _draw_lighting(ox: float, oy: float, kind: str) -> str:
    """按打光方式动态绘制 2.5D 光源与光束。"""
    if kind == "none":
        return ""
    if kind == "backlight":
        b = _iso_box(ox, oy, -48, -34, -12, 96, 68, 10, "#ecfeff", "#a5f3fc", "#67e8f9", "#0891b2")
        p1, p2 = _iso(ox, oy, -34, -22, -2), _iso(ox, oy, 34, 22, -2)
        p3, p4 = _iso(ox, oy, -14, -10, 118), _iso(ox, oy, 14, 10, 118)
        return b + f'<polygon points="{_pts([p1, p2, p4, p3])}" fill="#22d3ee" fill-opacity="0.16"/>'
    if kind == "darkfield_strip":
        l1 = _iso_box(ox, oy, -62, -24, 26, 12, 48, 12, "#fef3c7", "#fcd34d", "#f59e0b", "#b45309")
        l2 = _iso_box(ox, oy, 50, -24, 26, 12, 48, 12, "#fef3c7", "#fcd34d", "#f59e0b", "#b45309")
        a1, a2 = _iso(ox, oy, -50, 0, 30), _iso(ox, oy, 0, 0, 12)
        b1, b2 = _iso(ox, oy, 50, 0, 30), _iso(ox, oy, 0, 0, 12)
        rays = (
            f'<line x1="{a1[0]:.1f}" y1="{a1[1]:.1f}" x2="{a2[0]:.1f}" y2="{a2[1]:.1f}" stroke="#f59e0b" stroke-width="2" stroke-dasharray="5 3"/>'
            f'<line x1="{b1[0]:.1f}" y1="{b1[1]:.1f}" x2="{b2[0]:.1f}" y2="{b2[1]:.1f}" stroke="#f59e0b" stroke-width="2" stroke-dasharray="5 3"/>'
        )
        return l1 + l2 + rays
    if kind == "coaxial":
        cube = _iso_box(ox, oy, -18, -18, 72, 36, 36, 26, "#fef9c3", "#fde047", "#eab308", "#a16207")
        side = _iso_box(ox, oy, 18, -12, 76, 24, 24, 16, "#fde68a", "#fbbf24", "#d97706", "#92400e")
        c1, c2 = _iso(ox, oy, -14, 0, 72), _iso(ox, oy, 14, 0, 72)
        w1, w2 = _iso(ox, oy, -26, 0, 12), _iso(ox, oy, 26, 0, 12)
        return cube + side + f'<polygon points="{_pts([c1, c2, w2, w1])}" fill="#facc15" fill-opacity="0.22"/>'
    if kind in ("laser_3d", "line_light"):
        bar = _iso_box(ox, oy, -44, 26, 86, 88, 12, 12, "#dbeafe", "#60a5fa", "#2563eb", "#1d4ed8")
        t1, t2 = _iso(ox, oy, -38, 30, 86), _iso(ox, oy, 38, 30, 86)
        b1, b2 = _iso(ox, oy, -42, 0, 12), _iso(ox, oy, 42, 0, 12)
        color = "#3b82f6" if kind == "laser_3d" else "#f59e0b"
        return bar + f'<polygon points="{_pts([t1, t2, b2, b1])}" fill="{color}" fill-opacity="0.22" stroke="{color}" stroke-width="1"/>'
    if kind == "structured_3d":
        t1, t2 = _iso(ox, oy, -24, 0, 130), _iso(ox, oy, 24, 0, 130)
        b1, b2 = _iso(ox, oy, -48, 0, 16), _iso(ox, oy, 48, 0, 16)
        return f'<polygon points="{_pts([t1, t2, b2, b1])}" fill="#6366f1" fill-opacity="0.18" stroke="#4f46e5" stroke-dasharray="4 3"/>'
    if kind == "dome":
        cx, cy = _iso(ox, oy, 0, 0, 48)
        return f'<path d="M {cx-38:.1f},{cy+10:.1f} A 38,26 0 0,1 {cx+38:.1f},{cy+10:.1f} Z" fill="#fef3c7" fill-opacity="0.7" stroke="#d97706" stroke-width="1.5"/>'
    # 默认：环形光 brightfield_ring
    cx, cy = _iso(ox, oy, 0, 0, 62)
    b1, b2 = _iso(ox, oy, -34, 0, 12), _iso(ox, oy, 34, 0, 12)
    return (
        f'<polygon points="{cx-26:.1f},{cy:.1f} {cx+26:.1f},{cy:.1f} {b2[0]:.1f},{b2[1]:.1f} {b1[0]:.1f},{b1[1]:.1f}" fill="#fde047" fill-opacity="0.20"/>'
        f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="30" ry="13" fill="#fde68a" stroke="#d97706" stroke-width="1.5"/>'
        f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="14" ry="6" fill="#fbfdff" stroke="#d97706" stroke-width="1"/>'
    )


def _draw_camera_unit(ox: float, oy: float, st: StationSpec) -> str:
    """绘制 2.5D 相机机身、镜头与视野光锥。"""
    parts: list[str] = []
    # 视场光锥
    top_pt = _iso(ox, oy, 0, 0, 118)
    f1 = _iso(ox, oy, -34, -22, 12)
    f2 = _iso(ox, oy, 34, -22, 12)
    f3 = _iso(ox, oy, 34, 22, 12)
    f4 = _iso(ox, oy, -34, 22, 12)
    parts.append(
        f'<polygon points="{_pts([top_pt, f1, f4])}" fill="#3b82f6" fill-opacity="0.08"/>'
        f'<polygon points="{_pts([top_pt, f4, f3])}" fill="#3b82f6" fill-opacity="0.12"/>'
        f'<polygon points="{_pts([f1, f2, f3, f4])}" fill="none" stroke="#2563eb" stroke-width="1.2" stroke-dasharray="4 3"/>'
    )
    # 镜头
    if st.lens_type != "none":
        lens_h = 34 if st.lens_type == "telecentric" else 20
        parts.append(_iso_box(ox, oy, -10, -10, 118, 20, 20, lens_h, "#94a3b8", "#64748b", "#475569"))
        cam_z = 118 + lens_h
    else:
        cam_z = 128

    # 相机机身（按 3D/线阵/面阵区分宽扁造型）
    if st.camera_type == "structured_3d":
        parts.append(_iso_box(ox, oy, -34, -14, cam_z, 68, 28, 22, "#93c5fd", "#3b82f6", "#1d4ed8", "#1e3a8a"))
    elif st.camera_type in ("linescan", "laser_3d"):
        parts.append(_iso_box(ox, oy, -24, -14, cam_z, 48, 28, 24, "#a5b4fc", "#6366f1", "#4338ca", "#312e81"))
    else:
        parts.append(_iso_box(ox, oy, -18, -16, cam_z, 36, 32, 28, "#bfdbfe", "#3b82f6", "#2563eb", "#1e3a8a"))

    # 龙门支架 / 机械臂标识
    if st.mount == "eye_to_hand_robot":
        rx, ry = _iso(ox, oy, 54, -20, 40)
        parts.append(f'<text x="{rx:.1f}" y="{ry:.1f}" font-size="10" fill="#475569">眼在手外(机械臂)</text>')
    else:
        parts.append(_iso_box(ox, oy, -6, -54, 0, 12, 12, cam_z + 30, "#e2e8f0", "#cbd5e1", "#94a3b8"))
        parts.append(_iso_box(ox, oy, -6, -54, cam_z + 24, 12, 54, 8, "#e2e8f0", "#cbd5e1", "#94a3b8"))

    # WD 垂直标尺
    wd_top = _iso(ox, oy, 58, 0, 118)
    wd_bot = _iso(ox, oy, 58, 0, 12)
    wd_label = f"WD={st.wd_mm:g}mm" if st.wd_mm is not None else "WD 待定"
    parts.append(
        f'<line x1="{wd_top[0]:.1f}" y1="{wd_top[1]:.1f}" x2="{wd_bot[0]:.1f}" y2="{wd_bot[1]:.1f}" '
        f'stroke="#0f766e" stroke-width="1.3" marker-start="url(#iso-arrow)" marker-end="url(#iso-arrow)"/>'
        f'<text x="{wd_top[0] + 6:.1f}" y="{(wd_top[1] + wd_bot[1]) / 2:.1f}" font-size="10.5" fill="#0f766e" font-weight="600">{_esc(wd_label, 18)}</text>'
    )
    return "".join(parts)


def render_25d_layout_svg(spec: SceneSpec) -> str:
    """实时生成多工位 2.5D 等轴测整体布局与光路/视野图 SVG。"""
    stations = spec.stations[:4] if spec.stations else [StationSpec()]
    n = len(stations)
    col_w = 340 if n > 1 else 520
    width = max(620, col_w * n + 40)
    height = 380

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="{_esc(spec.title, 40)}">',
        '<defs><marker id="iso-arrow" markerWidth="6" markerHeight="6" refX="3" refY="3" orient="auto">'
        '<path d="M0,0 L6,3 L0,6 z" fill="#0f766e"/></marker></defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="8" fill="#f8fafc" stroke="#cbd5e1"/>',
        f'<text x="18" y="26" font-size="14" font-weight="700" fill="#102a43">{_esc(spec.title, 56)}（实时 2.5D 参数化生成 · 共 {n} 工位）</text>',
    ]

    for idx, st in enumerate(stations):
        ox = 20 + col_w * idx + col_w * 0.46
        oy = 278.0
        # 工位底板（输送台/检测台）
        elems.append(_iso_box(ox, oy, -72, -52, -16, 144, 104, 16, "#e2e8f0", "#cbd5e1", "#94a3b8", "#64748b"))
        elems.append(_draw_workpiece(ox, oy, st.workpiece))
        elems.append(_draw_lighting(ox, oy, st.lighting))
        elems.append(_draw_camera_unit(ox, oy, st))

        # 工位文字标注卡片
        box_x = 20 + col_w * idx + 8
        elems.append(
            f'<rect x="{box_x}" y="312" width="{col_w - 16}" height="58" rx="6" fill="#ffffff" stroke="#dbeafe"/>'
            f'<text x="{box_x + 10}" y="328" font-size="11.5" font-weight="700" fill="#1e3a8a">{_esc(st.name, 26)}</text>'
            f'<text x="{box_x + 10}" y="344" font-size="10.5" fill="#334e68">相机：{_esc(st.camera_label, 30)}</text>'
            f'<text x="{box_x + 10}" y="360" font-size="10.5" fill="#475569">光路：{_esc(st.light_label or st.lighting, 18)} ｜ 视野：{_esc(st.fov_text or "待标定", 16)}</text>'
        )

    elems.append("</svg>")
    return "".join(elems)


def render_hardware_topology_svg(spec: SceneSpec) -> str:
    """根据本次选型硬件与工位关系，实时生成系统硬件连接拓扑图 SVG。"""
    stations = spec.stations[:4] if spec.stations else [StationSpec()]
    row_h = 74
    height = max(210, 76 + len(stations) * row_h)
    width = 900

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="系统硬件配置连接拓扑图">',
        '<defs><marker id="topo-arr" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">'
        '<path d="M0,0 L6,3 L0,6 z" fill="#475569"/></marker></defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="8" fill="#fbfdff" stroke="#cbd5e1"/>',
        '<text x="18" y="26" font-size="14" font-weight="700" fill="#102a43">系统硬件配置与信号连接拓扑（按本次选型实时生成）</text>',
    ]

    mid_y = 50 + (len(stations) * row_h) / 2
    # 工控机 & 下游 PLC 节点
    ipc_x, ipc_y = 500, mid_y - 34
    plc_x, plc_y = 720, mid_y - 34
    ctrl_x, ctrl_y = 290, height - 62

    elems.append(
        f'<rect x="{ipc_x}" y="{ipc_y:.1f}" width="160" height="68" rx="8" fill="#dbeafe" stroke="#1d4ed8" stroke-width="1.5"/>'
        f'<text x="{ipc_x + 80}" y="{ipc_y + 28:.1f}" text-anchor="middle" font-size="12" font-weight="700" fill="#1e3a8a">视觉主机 / 软件</text>'
        f'<text x="{ipc_x + 80}" y="{ipc_y + 48:.1f}" text-anchor="middle" font-size="10.5" fill="#334e68">{_esc(spec.ipc_label, 22)}</text>'
    )
    elems.append(
        f'<rect x="{plc_x}" y="{plc_y:.1f}" width="155" height="68" rx="8" fill="#dcfce7" stroke="#15803d" stroke-width="1.5"/>'
        f'<text x="{plc_x + 77}" y="{plc_y + 28:.1f}" text-anchor="middle" font-size="12" font-weight="700" fill="#166534">执行与控制端</text>'
        f'<text x="{plc_x + 77}" y="{plc_y + 48:.1f}" text-anchor="middle" font-size="10.5" fill="#334e68">{_esc(spec.downstream_label, 22)}</text>'
    )
    elems.append(
        f'<line x1="{ipc_x + 160}" y1="{mid_y:.1f}" x2="{plc_x - 4}" y2="{mid_y:.1f}" stroke="#15803d" stroke-width="1.8" marker-end="url(#topo-arr)"/>'
        f'<text x="{ipc_x + 188}" y="{mid_y - 8:.1f}" font-size="10" fill="#166534">TCP/IO</text>'
    )
    elems.append(
        f'<rect x="{ctrl_x}" y="{ctrl_y}" width="175" height="44" rx="6" fill="#fef3c7" stroke="#d97706" stroke-width="1.2"/>'
        f'<text x="{ctrl_x + 87}" y="{ctrl_y + 26}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#92400e">{_esc(spec.controller_label, 24)}</text>'
    )
    elems.append(
        f'<line x1="{ctrl_x + 175}" y1="{ctrl_y + 22}" x2="{ipc_x + 40}" y2="{ipc_y + 68:.1f}" stroke="#d97706" stroke-width="1.3" stroke-dasharray="4 3" marker-end="url(#topo-arr)"/>'
    )

    for idx, st in enumerate(stations):
        y = 48 + idx * row_h
        elems.append(
            f'<rect x="20" y="{y}" width="225" height="54" rx="6" fill="#eff6ff" stroke="#3b82f6"/>'
            f'<text x="30" y="{y + 18}" font-size="11" font-weight="700" fill="#1e40af">{_esc(st.name, 22)}</text>'
            f'<text x="30" y="{y + 34}" font-size="10" fill="#334e68">{_esc(st.camera_label, 26)}</text>'
            f'<text x="30" y="{y + 48}" font-size="9.5" fill="#64748b">镜头：{_esc(st.lens_label or st.lens_type, 24)}</text>'
        )
        elems.append(
            f'<line x1="245" y1="{y + 22}" x2="{ipc_x - 4}" y2="{mid_y:.1f}" stroke="#2563eb" stroke-width="1.5" marker-end="url(#topo-arr)"/>'
            f'<text x="300" y="{y + 18}" font-size="10" fill="#1d4ed8">{_esc(st.interface, 14)}</text>'
        )
        if st.lighting != "none":
            elems.append(
                f'<line x1="245" y1="{y + 42}" x2="{ctrl_x - 4}" y2="{ctrl_y + 22}" stroke="#d97706" stroke-width="1.2" stroke-dasharray="4 2" marker-end="url(#topo-arr)"/>'
            )

    elems.append("</svg>")
    return "".join(elems)


def render_workflow_svg(steps: list[str] | None = None) -> str:
    """动态生成视觉工作流程图 SVG（含 OK/NG 分支）。"""
    items = [s.strip() for s in (steps or []) if s and s.strip()][:6]
    if not items:
        items = ["上料触发到位", "同步频闪采图", "图像/点云预处理", "核心定位/检测算法", "公差/良率判定", "通信输出与追溯"]
    n = len(items)
    box_w, gap = 124, 24
    width = max(780, 40 + n * box_w + (n - 1) * gap)
    height = 170

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="视觉工作流程图">',
        '<defs><marker id="wf-arr" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">'
        '<path d="M0,0 L6,3 L0,6 z" fill="#2563eb"/></marker></defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="8" fill="#fbfdff" stroke="#cbd5e1"/>',
        '<text x="18" y="24" font-size="13.5" font-weight="700" fill="#102a43">04 视觉系统工作流程图</text>',
    ]
    for idx, label in enumerate(items):
        x = 20 + idx * (box_w + gap)
        y = 44
        elems.append(
            f'<rect x="{x}" y="{y}" width="{box_w}" height="48" rx="8" fill="#eff6ff" stroke="#2563eb" stroke-width="1.3"/>'
            f'<text x="{x + box_w / 2:.1f}" y="{y + 20}" text-anchor="middle" font-size="10" fill="#1d4ed8" font-weight="700">Step {idx + 1}</text>'
            f'<text x="{x + box_w / 2:.1f}" y="{y + 37}" text-anchor="middle" font-size="10.5" fill="#102a43">{_esc(label, 12)}</text>'
        )
        if idx < n - 1:
            elems.append(
                f'<line x1="{x + box_w}" y1="{y + 24}" x2="{x + box_w + gap - 4}" y2="{y + 24}" stroke="#2563eb" stroke-width="1.5" marker-end="url(#wf-arr)"/>'
            )

    # OK / NG 分支标注
    judge_x = 20 + max(0, n - 2) * (box_w + gap) + box_w / 2
    elems.append(
        f'<line x1="{judge_x:.1f}" y1="92" x2="{judge_x - 56:.1f}" y2="122" stroke="#16a34a" stroke-width="1.5"/>'
        f'<rect x="{judge_x - 110:.1f}" y="122" width="104" height="28" rx="6" fill="#dcfce7" stroke="#16a34a"/>'
        f'<text x="{judge_x - 58:.1f}" y="140" text-anchor="middle" font-size="10.5" font-weight="600" fill="#166534">OK：放行 / 抓取</text>'
        f'<line x1="{judge_x:.1f}" y1="92" x2="{judge_x + 56:.1f}" y2="122" stroke="#dc2626" stroke-width="1.5"/>'
        f'<rect x="{judge_x + 6:.1f}" y="122" width="114" height="28" rx="6" fill="#fee2e2" stroke="#dc2626"/>'
        f'<text x="{judge_x + 63:.1f}" y="140" text-anchor="middle" font-size="10.5" font-weight="600" fill="#991b1b">NG：剔除 / 存图告警</text>'
    )
    elems.append("</svg>")
    return "".join(elems)


def infer_scene_spec_from_payload(payload_dict: dict[str, Any]) -> SceneSpec:
    """当未显式传入 scene_spec 时，根据方案标题、硬件与光学布局自动推导实时拓扑。"""
    raw_spec = payload_dict.get("scene_spec")
    if isinstance(raw_spec, dict) and raw_spec.get("stations"):
        return SceneSpec.model_validate(raw_spec)

    title = str(payload_dict.get("title") or "机器视觉方案")
    layout = payload_dict.get("layout") if isinstance(payload_dict.get("layout"), dict) else {}
    hw_list = payload_dict.get("selected_hardware") or payload_dict.get("bom") or []
    blob = title + " " + str(payload_dict.get("summary") or "") + " " + str(layout.get("notes") or "")

    cam_label = "工业相机"
    lens_label = ""
    light_label = ""
    ctrl_label = "光源控制器（参数库未收录）"
    for item in hw_list:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "")
        desc = f"{item.get('brand') or ''} {item.get('model') or ''}".strip()
        if "相机" in cat or "读码" in cat:
            cam_label = desc or cam_label
        elif "镜头" in cat:
            lens_label = desc
        elif "光源" in cat and "控制" not in cat:
            light_label = desc
        elif "控制" in cat:
            ctrl_label = desc

    camera_type: Literal["area_2d", "linescan", "structured_3d", "laser_3d", "codereader"] = "area_2d"
    if "结构光" in blob or ("3D" in blob and "线激光" not in blob):
        camera_type = "structured_3d"
    elif "线激光" in blob or "轮廓" in blob:
        camera_type = "laser_3d"
    elif "线扫" in blob or "线阵" in blob:
        camera_type = "linescan"
    elif "读码" in blob:
        camera_type = "codereader"

    lighting: Literal[
        "brightfield_ring", "darkfield_strip", "coaxial", "backlight", "dome", "line_light", "laser_3d", "structured_3d", "none"
    ] = "brightfield_ring"
    if camera_type == "structured_3d":
        lighting = "structured_3d"
    elif camera_type == "laser_3d":
        lighting = "laser_3d"
    elif "背光" in blob or "背光" in light_label:
        lighting = "backlight"
    elif "同轴" in blob or "同轴" in light_label:
        lighting = "coaxial"
    elif "暗场" in blob or "条形" in blob or "划痕" in blob:
        lighting = "darkfield_strip"
    elif "圆顶" in blob or "穹顶" in blob:
        lighting = "dome"
    elif "线光" in blob or camera_type == "linescan":
        lighting = "line_light"

    workpiece: Literal["flat_plate", "cylinder_shaft", "disc_ring", "box_pallet", "bin_parts", "film_web"] = "flat_plate"
    if "纸箱" in blob or "托盘" in blob or "麻袋" in blob or "拆垛" in blob:
        workpiece = "box_pallet"
    elif "深筐" in blob or "料框" in blob or "散乱" in blob:
        workpiece = "bin_parts"
    elif "轴" in blob or "圆柱" in blob:
        workpiece = "cylinder_shaft"
    elif "刹车盘" in blob or "垫片" in blob or "圆盘" in blob or "盘环" in blob or "圆环" in blob:
        workpiece = "disc_ring"
    elif "薄膜" in blob or "卷材" in blob:
        workpiece = "film_web"

    fov = layout.get("fov_mm")
    fov_text = f"{fov} mm" if fov is not None else "见参数表"
    lens_type: Literal["fa", "telecentric", "linescan", "none"] = (
        "telecentric" if ("远心" in blob or "远心" in lens_label) else ("none" if camera_type in ("structured_3d", "laser_3d") else "fa")
    )

    stations = [
        StationSpec(
            name="工位 1（主检测/定位工位）",
            camera_type=camera_type,
            camera_label=cam_label,
            lens_type=lens_type,
            lens_label=lens_label,
            lighting=lighting,
            light_label=light_label or lighting,
            mount="eye_to_hand_robot" if ("拆垛" in blob or "眼在手外" in blob or "抓取" in blob) else "overhead_gantry",
            workpiece=workpiece,
            wd_mm=layout.get("working_distance_mm"),
            fov_text=fov_text,
        )
    ]
    if "多工位" in blob or "刹车盘" in blob or "双工位" in blob:
        stations[0].name = "工位 1：端面面阵检测/定位"
        stations.append(
            StationSpec(
                name="工位 2：圆周旋转线扫检测",
                camera_type="linescan",
                camera_label="线阵相机（待选/库内匹配）",
                lens_type="linescan",
                lens_label="线扫定焦镜头",
                lighting="line_light",
                light_label="高亮度线光源",
                mount="rotary_axis",
                workpiece="cylinder_shaft",
                wd_mm=layout.get("working_distance_mm"),
                fov_text="圆周展开视场",
            )
        )

    return SceneSpec(
        title=title,
        stations=stations,
        controller_label=ctrl_label,
    )
