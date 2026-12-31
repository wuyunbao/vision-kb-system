"""机器视觉纯实时参数化 2.5D 等轴测 SVG 绘图引擎（零预制静态素材，完全按硬件关系实时生成）。

输出三类离线自包含矢量图：
1. render_25d_layout_svg：多工位 2.5D 等轴测整体布局与光路/视野图（支持 1~6 工位、6 类工件、8 类光路）；
2. render_hardware_topology_svg：系统硬件配置与接口连接拓扑图（相机/镜头/光源/控制器/工控机/PLC）；
3. render_workflow_svg：按当前方案流程步骤动态生成的工作流程图（含 OK/NG 分支）。
"""

from __future__ import annotations

import html
from scene_spec import SceneSpec, StationSpec, infer_scene_spec_from_payload
from svg_assets import AssetLibraryError, inline_asset
from svg_primitives import FONT_FAMILY

COS30 = 0.8660254
SIN30 = 0.5

# 工件类型 → 素材库元件 id（素材库统一维护造型，scene_layout 只负责摆位与光路）
WORKPIECE_ASSETS = {
    "flat_plate": "workpiece_flat_plate",
    "cylinder_shaft": "workpiece_cylinder_shaft",
    "disc_ring": "workpiece_disc_ring",
    "box_pallet": "workpiece_box_pallet",
    "bin_parts": "workpiece_bin_parts",
    "film_web": "workpiece_film_web",
}
CAMERA_ASSETS = {
    "area_2d": "camera_area_2d_iso",
    "linescan": "camera_linescan_iso",
    "structured_3d": "camera_structured_3d_iso",
    "laser_3d": "camera_laser_3d_iso",
    "codereader": "camera_codereader_iso",
}
LENS_ASSETS = {"fa": "lens_fa_iso", "telecentric": "lens_telecentric_iso", "linescan": "lens_linescan_iso"}
LENS_HEIGHTS = {"telecentric": 34.0, "fa": 22.0, "linescan": 20.0}
# 光源元件 id → (安装高度 z、缩放比例)，元件自带光束多边形
LIGHT_PLACEMENT = {
    "brightfield_ring": ("light_ring_iso", 62.0, 1.0),
    "darkfield_strip": ("light_darkfield_bar_iso", 26.0, 0.92),
    "coaxial": ("light_coaxial_iso", 86.0, 0.9),
    "backlight": ("light_backlight_iso", -2.0, 0.86),
    "dome": ("light_dome_iso", 48.0, 1.0),
    "line_light": ("light_line_iso", 96.0, 0.9),
}
CONVEYOR_WORKPIECES = ("flat_plate", "disc_ring")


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
    """绘制 6 类典型工业工件：优先复用 assets/svg_2_5d 素材库元件，缺失时回退平面板件。"""
    asset_id = WORKPIECE_ASSETS.get(kind, WORKPIECE_ASSETS["flat_plate"])
    try:
        return inline_asset(asset_id, ox, oy)
    except AssetLibraryError:
        return inline_asset(WORKPIECE_ASSETS["flat_plate"], ox, oy)


def _try_asset(asset_id: str, x: float, y: float, scale: float = 1.0) -> str:
    """按需放置素材库元件；元件缺失时返回空串，由调用方决定回退绘制。"""
    try:
        return inline_asset(asset_id, x, y, scale=scale)
    except AssetLibraryError:
        return ""


def _draw_fov_zone(ox: float, oy: float, st: StationSpec) -> str:
    """在工件平面叠加 FOV 视野框与尺寸标注（虚线框，避免遮挡光路锥）。"""
    half_x, half_y = 46.0, 34.0
    corners = [
        _iso(ox, oy, -half_x, -half_y, 13),
        _iso(ox, oy, half_x, -half_y, 13),
        _iso(ox, oy, half_x, half_y, 13),
        _iso(ox, oy, -half_x, half_y, 13),
    ]
    label_pt = _iso(ox, oy, -half_x, half_y, 13)
    label = st.fov_text or "FOV 待标定"
    return (
        f'<polygon points="{_pts(corners)}" fill="none" stroke="#2563eb" stroke-width="1.1" stroke-dasharray="5 3"/>'
        f'<text x="{label_pt[0] - 6:.1f}" y="{label_pt[1] + 8:.1f}" font-size="10" fill="#1d4ed8" text-anchor="end">FOV {_esc(label, 14)}</text>'
    )


def _draw_lighting(ox: float, oy: float, kind: str) -> str:
    """按打光方式复用素材库光源元件（自带光束）；3D 结构光/线激光与缺失元件走参数化回退。"""
    if kind == "none":
        return ""
    placement = LIGHT_PLACEMENT.get(kind)
    if placement is not None:
        asset_id, z, scale = placement
        px, py = _iso(ox, oy, 0, 0, z)
        svg = _try_asset(asset_id, px, py, scale)
        if svg:
            return svg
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
    """绘制 2.5D 相机、镜头、视野光锥与安装机构：优先复用素材库元件，缺失时回退参数化造型。"""
    parts: list[str] = []
    top_pt = _iso(ox, oy, 0, 0, 118)
    f1, f2 = _iso(ox, oy, -34, -22, 12), _iso(ox, oy, 34, -22, 12)
    f3, f4 = _iso(ox, oy, 34, 22, 12), _iso(ox, oy, -34, 22, 12)
    parts.append(
        f'<polygon points="{_pts([top_pt, f1, f4])}" fill="#3b82f6" fill-opacity="0.08"/>'
        f'<polygon points="{_pts([top_pt, f4, f3])}" fill="#3b82f6" fill-opacity="0.12"/>'
        f'<polygon points="{_pts([f1, f2, f3, f4])}" fill="none" stroke="#2563eb" stroke-width="1.2" stroke-dasharray="4 3"/>'
    )
    lens_h = 10.0
    if st.lens_type != "none":
        lens_h = LENS_HEIGHTS.get(st.lens_type, 20.0)
        bottom_y = _iso(ox, oy, 0, 0, 118)[1]
        lens_scale = 0.85 if st.lens_type == "telecentric" else 0.8
        lens_svg = _try_asset(LENS_ASSETS.get(st.lens_type, "lens_fa_iso"), ox, bottom_y - 4 * lens_scale, lens_scale)
        parts.append(lens_svg or _iso_box(ox, oy, -10, -10, 118, 20, 20, lens_h, "#94a3b8", "#64748b", "#475569"))
    cam_z = 118 + lens_h
    mount_pt = _iso(ox, oy, 0, 0, cam_z)
    cam_svg = _try_asset(CAMERA_ASSETS.get(st.camera_type, "camera_area_2d_iso"), mount_pt[0], mount_pt[1], 0.9)
    if cam_svg:
        parts.append(cam_svg)
    elif st.camera_type == "structured_3d":
        parts.append(_iso_box(ox, oy, -34, -14, cam_z, 68, 28, 22, "#93c5fd", "#3b82f6", "#1d4ed8", "#1e3a8a"))
    elif st.camera_type in ("linescan", "laser_3d"):
        parts.append(_iso_box(ox, oy, -24, -14, cam_z, 48, 28, 24, "#a5b4fc", "#6366f1", "#4338ca", "#312e81"))
    else:
        parts.append(_iso_box(ox, oy, -18, -16, cam_z, 36, 32, 28, "#bfdbfe", "#3b82f6", "#2563eb", "#1e3a8a"))

    if st.mount == "eye_to_hand_robot":
        robot = _try_asset("mount_robot_arm_iso", ox + 128, oy + 6, 0.82)
        if robot:
            parts.append(robot)
        parts.append(f'<text x="{ox + 104:.1f}" y="{oy - 46:.1f}" font-size="10" fill="#475569">眼在手外(机械臂)</text>')
    elif st.mount == "rotary_axis":
        parts.append(_try_asset("mount_rotary_axis_iso", ox, oy + 4, 0.9))
        parts.append(f'<text x="{ox - 132:.1f}" y="{oy + 16:.1f}" font-size="10" fill="#0f766e">旋转轴 / 分度盘</text>')
    elif st.mount == "side_angle":
        parts.append(_iso_box(ox, oy, 42, -12, 0, 12, 12, cam_z + 18, "#e2e8f0", "#cbd5e1", "#94a3b8"))
        parts.append(_iso_box(ox, oy, 30, -12, cam_z + 12, 24, 12, 8, "#e2e8f0", "#cbd5e1", "#94a3b8"))
        parts.append(f'<text x="{ox - 132:.1f}" y="{oy + 16:.1f}" font-size="10" fill="#475569">侧向安装</text>')
    else:
        gantry = _try_asset("mount_gantry_iso", ox - 68, oy - 2, 1.0)
        parts.append(gantry or (
            _iso_box(ox, oy, -6, -54, 0, 12, 12, cam_z + 30, "#e2e8f0", "#cbd5e1", "#94a3b8")
            + _iso_box(ox, oy, -6, -54, cam_z + 24, 12, 54, 8, "#e2e8f0", "#cbd5e1", "#94a3b8")
        ))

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
    stations = spec.stations if spec.stations else [StationSpec()]
    n = len(stations)
    unit = "组采集设备" if spec.physical_station_count is not None else "工位"
    col_w = 340 if n > 1 else 520
    width = max(620, col_w * n + 40)
    height = 380

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" font-family="{FONT_FAMILY}" role="img" aria-label="{_esc(spec.title, 40)}">',
        '<defs><marker id="iso-arrow" markerWidth="6" markerHeight="6" refX="3" refY="3" orient="auto">'
        '<path d="M0,0 L6,3 L0,6 z" fill="#0f766e"/></marker></defs>',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="8" fill="#f8fafc" stroke="#cbd5e1"/>',
        f'<text x="18" y="26" font-size="14" font-weight="700" fill="#102a43">{_esc(spec.title, 56)}（实时 2.5D 参数化生成 · 共 {n} {unit}）</text>',
    ]

    for idx, st in enumerate(stations):
        ox = 20 + col_w * idx + col_w * 0.46
        oy = 278.0
        # 工位底板（输送带元件 / 通用检测台）与背光源需先于工件绘制，避免遮挡
        base_svg = _try_asset("conveyor_belt_iso", ox, oy + 2, 0.92) if st.workpiece in CONVEYOR_WORKPIECES else ""
        elems.append(base_svg or _iso_box(ox, oy, -72, -52, -16, 144, 104, 16, "#e2e8f0", "#cbd5e1", "#94a3b8", "#64748b"))
        if st.lighting == "backlight":
            elems.append(_draw_lighting(ox, oy, st.lighting))
        elems.append(_draw_workpiece(ox, oy, st.workpiece))
        elems.append(_draw_fov_zone(ox, oy, st))
        if st.lighting != "backlight":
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
    stations = spec.stations if spec.stations else [StationSpec()]
    row_h = 74
    height = max(210, 76 + len(stations) * row_h)
    width = 900

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" font-family="{FONT_FAMILY}" role="img" aria-label="系统硬件配置连接拓扑图">',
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
    items = [s.strip() for s in (steps or []) if s and s.strip()][:7]
    if not items:
        items = ["上料触发到位", "同步频闪采图", "图像/点云预处理", "核心定位/检测算法", "公差/良率判定", "通信输出与追溯"]
    n = len(items)
    box_w, gap = 124, 24
    width = max(780, 40 + n * box_w + (n - 1) * gap)
    height = 170

    elems: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" font-family="{FONT_FAMILY}" role="img" aria-label="视觉工作流程图">',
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
