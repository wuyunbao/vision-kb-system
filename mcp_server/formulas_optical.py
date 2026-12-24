"""光学成像、景深曝光、线扫与 ToF 公式处理器：F01~F09（补充版）与 B01~B05（原表基础公式）。

口径约定（业务确认版）：
- F04 焦距按标准档向下取档并回代实际 FOV，宽高方向分别计算时取较小焦距（保证两方向都覆盖）；
- F05/F12 像素当量内部与展示统一 6 位小数；F07/F08 景深内部 3 位、展示 2 位；
- F06 拖影三档：≤1 px 合格 / 1~3 px 警告 W-211 / >3 px 阻断 E-209；
- B03 靶面对角线 D=16/n 仅作对角线近似，宽高方向仍按 F04 分别计算。
"""

from __future__ import annotations

import math

from formula_core import (
    required_pixels, motion_pixels,
    FormulaInputError,
    FormulaResult,
    FormulaSpec,
    in_range,
    in_set,
    make_result,
    positive,
)

STANDARD_FOCAL_LADDER_MM: tuple[float, ...] = (8.0, 12.0, 16.0, 25.0, 35.0, 50.0, 75.0, 105.0)
SPEED_OF_LIGHT_M_S = 2.998e8


def f01_required_pixels(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F01 所需单边像素：N = FOV × k ÷ d_min，向上取整。"""
    fov = positive(v, "fov_mm", "视场 FOV", " mm")
    d_min = positive(v, "min_defect_mm", "最小缺陷尺寸 d_min", " mm")
    k = in_set(v, "oversampling_factor", "过采样系数 k", (3.0, 5.0, 10.0))
    if d_min > fov:
        raise FormulaInputError(
            "E-102", f"E-102【参数越界】最小缺陷尺寸 d_min={d_min:g} mm 大于视场 FOV={fov:g} mm，请复核检测需求。"
        )
    raw, pixels = required_pixels(fov, k, d_min)
    warnings: list[str] = []
    if pixels > 65535:
        warnings.append("所需单边像素超过常见单芯片物理上限 65535，建议增大 FOV、降低过采样或采用多相机拼接。")
    if pixels < 64:
        warnings.append("所需单边像素低于 64，视场与缺陷比例异常，请复核输入。")
    return make_result(
        spec,
        raw,
        extra={"raw_pixels": round(raw, 3), "oversampling_factor": k, "mode": {3: "检出", 5: "尺寸判定", 10: "能力比≥10 更严口径"}[int(k)]},
        warnings=tuple(warnings),
        message=f"所需单边像素 {pixels} px（FOV {fov:g} mm × k {k:g} ÷ d_min {d_min:g} mm），向上取整。",
        result_precision=3,
        display_precision=0,
        recommended_pixels=pixels,
    )


def f02_required_fps(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F02 所需帧率：运动法 v ÷ H_single 或节拍法 单件拍数 ÷ 节拍，选型含 20% 余量。"""
    if "line_speed_mm_s" in v and "frame_height_mm" in v:
        speed = positive(v, "line_speed_mm_s", "产线速度 v", " mm/s")
        height = positive(v, "frame_height_mm", "单帧纵向覆盖 H_single", " mm")
        fps = speed / height
        mode = "运动速度法 fps = v ÷ H_single"
        inputs: dict[str, float] = {"line_speed_mm_s": speed, "frame_height_mm": height}
    else:
        shots = positive(v, "shots_per_piece", "单件拍数", " 张")
        takt = positive(v, "takt_s", "节拍", " s/件")
        fps = shots / takt
        mode = "节拍法 fps = 单件拍数 ÷ 节拍"
        inputs = {"shots_per_piece": shots, "takt_s": takt}
    selection_fps = int(math.ceil(fps * 1.2 - 1e-9))
    extra = {**inputs, "mode": mode, "selection_fps": selection_fps, "margin_ratio": 1.2}
    message = f"所需帧率 {fps:.2f} fps，选型帧率 ≥ {selection_fps} fps（含 20% 余量）。"
    camera_max = v.get("camera_max_fps")
    if camera_max is not None:
        extra["camera_max_fps"] = camera_max
        if selection_fps > camera_max:
            msg = (
                f"E-102【参数越界】所需帧率 {fps:.2f} fps（选型 {selection_fps} fps）超过相机标称帧率 "
                f"{camera_max:g} fps；请缩小视野、改用线扫或降低节拍要求。"
            )
            return make_result(spec, fps, extra=extra, errors=(msg,), code="E-102", status="error", message=msg)
    return make_result(spec, fps, extra=extra, message=message)


def f03_interface_bandwidth(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F03 接口带宽需求：B = W × H × fps × bit ÷ 8 × 1.15，须 ≤ 接口实测带宽 × 85%。"""
    width = positive(v, "width_px", "图像宽度 W", " px")
    height = positive(v, "height_px", "图像高度 H", " px")
    fps = positive(v, "fps", "帧率 fps", " fps")
    bit = in_set(v, "bit_depth", "位深 bit", (8.0, 10.0, 12.0, 16.0))
    overhead = v.get("overhead_coefficient", 1.15)
    if overhead < 1.0 or overhead > 1.5:
        raise FormulaInputError("E-102", f"E-102【参数越界】协议开销系数={overhead:g} 超出有效范围 1.0~1.5，请修正。")
    bytes_per_s = width * height * fps * bit / 8.0 * overhead
    mb_s = bytes_per_s / 1e6
    gbit_s = bytes_per_s * 8 / 1e9
    extra = {"mbytes_per_s": round(mb_s, 1), "gbit_s": round(gbit_s, 2), "overhead_coefficient": overhead}
    message = f"带宽需求约 {mb_s:.1f} MB/s（{gbit_s:.2f} Gbit/s），须 ≤ 接口实测带宽 × 85%。"
    limit = v.get("interface_limit_gbps")
    if limit is not None:
        if limit <= 0:
            raise FormulaInputError("E-102", f"E-102【参数越界】接口标称带宽={limit:g} Gbit/s 必须大于 0，请修正。")
        usable = limit * 0.85
        extra["interface_usable_gbps"] = round(usable, 3)
        if gbit_s > usable:
            msg = (
                f"E-214【带宽超限】需求带宽 {gbit_s:.2f} Gbit/s 超过接口可用 {usable:.2f} Gbit/s"
                f"（标称 {limit:g} Gbit/s × 85%）；请改用 5GigE/10GigE/CXP 或降低位深/帧率。"
            )
            return make_result(spec, mb_s, extra=extra, errors=(msg,), code="E-214", status="error", message=msg)
    return make_result(spec, mb_s, extra=extra, message=message)


def f04_focal_length(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F04 焦距：f = WD × 靶面 ÷ FOV；按标准档向下取档后回代复核实际 FOV。"""
    wd = positive(v, "working_distance_mm", "工作距离 WD", " mm")
    sensor = positive(v, "sensor_size_mm", "靶面尺寸 S", " mm")
    fov = positive(v, "fov_mm", "视场 FOV", " mm")
    raw_f = wd * sensor / fov
    extra: dict[str, object] = {"focal_ladder_mm": list(STANDARD_FOCAL_LADDER_MM)}
    if "sensor_height_mm" in v and "fov_h_mm" in v:
        sensor_h = positive(v, "sensor_height_mm", "靶面高度 S_h", " mm")
        fov_h = positive(v, "fov_h_mm", "纵向视场 FOV_h", " mm")
        raw_f_h = wd * sensor_h / fov_h
        extra["raw_focal_width_mm"] = round(raw_f, 2)
        extra["raw_focal_height_mm"] = round(raw_f_h, 2)
        if raw_f_h < raw_f:
            raw_f, sensor, fov = raw_f_h, sensor_h, fov_h
    if raw_f < STANDARD_FOCAL_LADDER_MM[0] - 1e-9:
        raise FormulaInputError(
            "E-102",
            f"E-102【参数越界】计算焦距 {raw_f:.2f} mm 小于标准档最小焦距 {STANDARD_FOCAL_LADDER_MM[0]:g} mm；"
            "请降低工作距离、增大视场或改用广角/远心镜头。",
        )
    selected = max(item for item in STANDARD_FOCAL_LADDER_MM if item <= raw_f + 1e-9)
    actual_fov = sensor * wd / selected
    extra.update(
        {
            "raw_focal_mm": round(raw_f, 2),
            "selected_focal_mm": selected,
            "actual_fov_mm": round(actual_fov, 2),
        }
    )
    warnings: list[str] = []
    if raw_f > STANDARD_FOCAL_LADDER_MM[-1] + 1e-9:
        warnings.append(
            f"计算焦距 {raw_f:.2f} mm 超出标准档上限 {STANDARD_FOCAL_LADDER_MM[-1]:g} mm，已取 "
            f"{STANDARD_FOCAL_LADDER_MM[-1]:g} mm 档，实际 FOV {actual_fov:.2f} mm 可能小于目标 {fov:g} mm；请增大靶面或工作距离。"
        )
    if actual_fov < fov - 1e-9:
        warnings.append(f"实际 FOV {actual_fov:.2f} mm 小于目标 FOV {fov:g} mm，无法完整覆盖工件，请复核焦距档位。")
    if fov < sensor:
        warnings.append("W-202【放大倍率>1】FOV 小于靶面尺寸，为放大成像，需配显微/微距镜头，景深会显著变浅。")
    code = next((item[:5] for item in warnings if item.startswith(("W-", "E-"))), None)
    return make_result(
        spec,
        raw_f,
        extra=extra,
        warnings=tuple(warnings),
        code=code,
        message=f"计算焦距 {raw_f:.2f} mm，按标准档向下取 {selected:g} mm，回代实际 FOV {actual_fov:.2f} mm。",
    )


def f05_pixel_equivalent(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F05 像素当量：E = FOV ÷ 像素数，内部与展示统一 6 位小数。"""
    fov = positive(v, "fov_mm", "视场 FOV", " mm")
    pixels = positive(v, "pixel_count", "像素数", " px")
    value = fov / pixels
    warnings: list[str] = []
    code: str | None = None
    if value < 0.001:
        warnings.append(f"W-206【过采样】像素当量 {value:.6f} mm/px 远小于常见需求，可能浪费帧率与带宽。")
        code = "W-206"
    return make_result(
        spec,
        value,
        extra={"pixel_equivalent_mm": round(value, 6)},
        warnings=tuple(warnings),
        code=code,
        message=f"像素当量 {value:.6f} mm/px（FOV {fov:g} mm ÷ {pixels:g} px）；测量场景要求 像素当量 ≤ 公差 ÷ 10。",
    )


def f06_motion_blur(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F06 运动拖影：D = V × Texp；≤1 px 合格，1~3 px 警告 W-211，>3 px 阻断 E-209。"""
    speed = positive(v, "speed_mm_s", "物体相对速度 V", " mm/s")
    exposure_us = positive(v, "exposure_us", "曝光时间 Texp", " μs")
    blur_mm = speed * exposure_us * 1e-6
    extra: dict[str, object] = {"exposure_us": exposure_us}
    warnings: list[str] = []
    code: str | None = None
    status: str | None = None
    message = ""
    if "pixel_equivalent_mm" in v:
        pixel_eq = positive(v, "pixel_equivalent_mm", "像素当量 E", " mm/px")
        blur_px = motion_pixels(speed, exposure_us, pixel_eq)
        extra["blur_px"] = round(float(blur_px), 2)
        if blur_px > 3.0:
            msg = (
                f"E-209【严重拖影】拖影 {blur_px.normalize()} px > 3 px，图像不可用于测量；"
                "请缩短曝光、加频闪或降低线速。"
            )
            status, code, message = "error", "E-209", msg
            extra["judgement"] = "阻断（拖影 > 3 px）"
            return make_result(spec, blur_mm, extra=extra, errors=(msg,), code=code, status=status, message=message)
        if blur_px > 1.0:
            msg = f"W-211【运动模糊】拖影 {blur_px.normalize()} px 超过 1 px，边缘定位精度下降；建议缩短曝光、加频闪或降低线速。"
            warnings.append(msg)
            code = "W-211"
            extra["judgement"] = "警告（1 px < 拖影 ≤ 3 px）"
            message = msg
        else:
            extra["judgement"] = "合格（拖影 ≤ 1 px）"
            message = f"拖影 {blur_mm:.4f} mm ≈ {blur_px.normalize()} px ≤ 1 px，合格。"
    else:
        extra["judgement"] = "未判定（缺 pixel_equivalent_mm，无法折算 px）"
        message = f"拖影 {blur_mm:.4f} mm；未提供像素当量，无法按 1 px 判据判定，请补充 pixel_equivalent_mm。"
    if "min_feature_mm" in v:
        feature = positive(v, "min_feature_mm", "最小特征尺寸", " mm")
        limit_mm = feature / 3.0
        extra["feature_limit_mm"] = round(limit_mm, 4)
        if blur_mm > limit_mm and not warnings:
            msg = f"W-211【运动模糊】拖影 {blur_mm:.4f} mm 超过最小特征尺寸 1/3（{limit_mm:.4f} mm），细特征边缘会变糊。"
            warnings.append(msg)
            code = "W-211"
    return make_result(spec, blur_mm, extra=extra, warnings=tuple(warnings), code=code, status=status, message=message)


def f07_depth_of_field(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F07 普通镜头景深：DOF ≈ 2 × N × c × (1 + m) ÷ m²，内部 3 位、展示 2 位。"""
    magnification = positive(v, "magnification", "放大倍率 m", "×")
    if magnification <= 0.05:
        raise FormulaInputError(
            "E-102",
            f"E-102【参数越界】放大率 m={magnification:g} 过小（≤0.05），放大率近似式不适用；"
            "请改用远心/微距镜头厂家 DOF 数据。",
        )
    f_number = positive(v, "f_number", "光圈 F 数 N")
    circle = positive(v, "circle_of_confusion_mm", "允许弥散圆 c", " mm")
    dof = 2.0 * f_number * circle * (1.0 + magnification) / (magnification * magnification)
    extra = {
        "dof_internal_3dp": round(dof, 3),
        "magnification": magnification,
        "f_number": f_number,
        "circle_of_confusion_mm": circle,
    }
    return make_result(
        spec,
        dof,
        extra=extra,
        message=f"景深约 {dof:.3f} mm（内部 3 位精度，展示 2 位）；缩小光圈可增大景深但会降低亮度并受衍射限制。",
    )


def f08_telecentric_dof(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F08 远心镜头景深：DOF_tele ≈ 2 × N × c ÷ m²（无 (1+m) 项），内部 3 位、展示 2 位。"""
    magnification = positive(v, "magnification", "放大倍率 m", "×")
    f_number = positive(v, "f_number", "光圈 F 数 N")
    circle = positive(v, "circle_of_confusion_mm", "允许弥散圆 c", " mm")
    dof = 2.0 * f_number * circle / (magnification * magnification)
    extra = {
        "dof_internal_3dp": round(dof, 3),
        "magnification": magnification,
        "f_number": f_number,
        "circle_of_confusion_mm": circle,
        "fov_from_sensor_formula": "FOV = 靶面尺寸 ÷ m（工作距离由镜头规格确定）",
    }
    return make_result(
        spec,
        dof,
        extra=extra,
        message=f"远心景深约 {dof:.3f} mm（内部 3 位精度，展示 2 位）；优先使用镜头厂商给出的 DOF 参数。",
    )


def f09_distortion_margin(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """F09 畸变校正视野余量：FOV_need = FOV × (1 + |distortion| ÷ 100)，含 5% 安装余量。"""
    fov = positive(v, "fov_mm", "视场 FOV", " mm")
    distortion = v["distortion_percent"]
    if abs(distortion) >= 100.0:
        raise FormulaInputError("E-102", f"E-102【参数越界】畸变={distortion:g}% 超出有效范围（绝对值须 < 100%），请修正。")
    need = fov * (1.0 + abs(distortion) / 100.0)
    margin = need * 1.05
    extra = {"distortion_abs_percent": abs(distortion), "margin_5pct_mm": round(margin, 2)}
    return make_result(
        spec,
        need,
        extra=extra,
        message=f"畸变校正后需 FOV {need:.2f} mm，含 5% 安装余量建议 FOV ≥ {margin:.2f} mm。",
    )


def b01_forward_fov(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """B01 正向视场：FOV = S × WD ÷ f（宽高方向分别计算，取较小者为有效视场）。"""
    sensor = positive(v, "sensor_size_mm", "靶面尺寸 S", " mm")
    wd = positive(v, "working_distance_mm", "工作距离 WD", " mm")
    focal = positive(v, "focal_length_mm", "焦距 f", " mm")
    fov = sensor * wd / focal
    warnings: list[str] = []
    code: str | None = None
    if fov < sensor:
        warnings.append("W-202【放大倍率>1】FOV 小于靶面尺寸，为放大成像，需配显微/微距镜头，景深会显著变浅。")
        code = "W-202"
    return make_result(
        spec,
        fov,
        extra={"sensor_size_mm": sensor, "working_distance_mm": wd, "focal_length_mm": focal},
        warnings=tuple(warnings),
        code=code,
        message=f"实际视场 {fov:.3f} mm；宽、高方向分别计算后取较小者作为有效视场。",
    )


def b02_telecentric_fov(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """B02 远心镜头视场：FOV = S ÷ β，与工作距离无关。"""
    sensor = positive(v, "sensor_size_mm", "靶面尺寸 S", " mm")
    magnification = positive(v, "magnification", "标称放大倍率 β", "×")
    fov = sensor / magnification
    warnings: list[str] = []
    code: str | None = None
    if magnification > 1.0:
        warnings.append("W-202【放大倍率>1】β > 1 请确认镜头为放大型远心，并核对工作距离是否在标称 ±3% 内。")
        code = "W-202"
    return make_result(
        spec,
        fov,
        extra={"sensor_size_mm": sensor, "magnification": magnification},
        warnings=tuple(warnings),
        code=code,
        message=f"远心视场 {fov:.3f} mm（S ÷ β，与 WD 无关）；宽、高方向分别计算后取较小者。",
    )


def b03_sensor_diagonal(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """B03 靶面对角线速算：D = 16 ÷ n（仅对角线近似，宽高须查数据手册）。"""
    denominator = in_range(v, "sensor_inch_denominator", "靶面英寸分母 n", 0.5, 4.0)
    diagonal = 16.0 / denominator
    return make_result(
        spec,
        diagonal,
        extra={"sensor_inch_denominator": denominator, "approximation_only": True},
        message=f"对角线近似 {diagonal:.3f} mm（D = 16 ÷ {denominator:g}）；仅作估算，宽高方向须按 F04 分别计算并查数据手册。",
    )


def b04_linescan_rate(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """B04 线扫行频：f_L = v ÷ k_y；超相机最大行频时按 E-211 阻断。"""
    speed = positive(v, "line_speed_mm_s", "产线速度 v", " mm/s")
    pixel_y = positive(v, "pixel_equivalent_y_mm", "纵向像素当量 k_y", " mm/px")
    rate = speed / pixel_y
    setting = int(math.ceil(rate - 1e-9))
    extra: dict[str, object] = {"line_rate_required_hz": round(rate, 2), "line_rate_setting_hz": setting}
    message = f"所需行频 {rate:.2f} Hz（按整档配置取 {setting} Hz，余量 ≤5%）；纵横向当量须按同一 k 设计。"
    max_rate = v.get("camera_max_line_rate_hz")
    if max_rate is not None:
        if max_rate <= 0:
            raise FormulaInputError("E-102", f"E-102【参数越界】相机最大行频={max_rate:g} Hz 必须大于 0，请修正。")
        extra["camera_max_line_rate_hz"] = max_rate
        if rate > max_rate:
            msg = f"E-211【行频超限】所需 {rate:.2f} Hz 超过相机最大行频 {max_rate:g} Hz；请降低线速或提高纵向当量。"
            return make_result(spec, rate, extra=extra, errors=(msg,), code="E-211", status="error", message=msg)
    return make_result(spec, rate, extra=extra, message=message)


def b05_tof_distance(spec: FormulaSpec, v: dict[str, float]) -> FormulaResult:
    """B05 ToF 测距：d = c × t ÷ 2（光速取原表 2.998e8 m/s，t 输入单位 ns）。"""
    time_ns = positive(v, "flight_time_ns", "飞行时间 t", " ns")
    distance_m = SPEED_OF_LIGHT_M_S * time_ns * 1e-9 / 2.0
    extra: dict[str, object] = {"flight_time_ns": time_ns, "distance_mm": round(distance_m * 1000.0, 3)}
    warnings: list[str] = []
    code: str | None = None
    if distance_m > 10.0:
        warnings.append(f"W-222【超量程】{distance_m:.3f} m 超出 ToF 典型量程 0.1~10 m，结果不可靠。")
        code = "W-222"
    return make_result(
        spec,
        distance_m,
        extra=extra,
        warnings=tuple(warnings),
        code=code,
        message=f"距离 {distance_m:.3f} m（t 每 6.67 ns 约对应 1 m，这是 ToF 的刻度基准）。",
    )
