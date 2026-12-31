export type VisionSceneMode = '2d_area' | 'linescan' | '3d_profile' | 'multi_station';

export interface QuickScenario {
  label: string;
  tag: string;
  prompt: string;
}

export const VISION_QUICK_SCENARIOS: QuickScenario[] = [
  {
    label: '2D 表面缺陷选型',
    tag: '2D 面阵',
    prompt:
      '需要设计一套 2D 金属外壳表面划痕检测方案：视场 FOV=120mm，最小缺陷 0.15mm，工作距离约 300mm，节拍 1.5 秒/件，主流价格档位，请计算光学参数、推荐相机/镜头/光源并生成方案书。',
  },
  {
    label: '刹车盘多工位复合方案',
    tag: '多工位',
    prompt:
      '针对汽车刹车盘检测：端面需要定位+表面缺陷检测+孔位位置度测量（公差 0.05mm，采用图像亚像素拟合避免分辨率虚高），圆周侧面需要旋转线扫检测划痕。请输出多工位复合选型方案与总 BOM。',
  },
  {
    label: '轴棒旋转线扫选型',
    tag: '线阵旋转',
    prompt:
      '电机金属轴棒圆柱外表面缺陷检测（直径 40mm、长度 120mm，最小缺陷 0.1mm），拟采用旋转机构+线阵相机+线光源方案，请完成光学计算与硬件选型推荐。',
  },
  {
    label: '常见视觉故障排查',
    tag: '故障诊断',
    prompt:
      '海康威视 GigE 面阵工业相机在产线运行中偶发丢帧，且金属表面反光导致划痕对比度不足，请结合知识库给出排查步骤与打光改进建议。',
  },
];

export const MODE_OPTIONS: Array<{ value: VisionSceneMode; label: string }> = [
  { value: '2d_area', label: '2D 面阵检测/测量' },
  { value: 'linescan', label: '线阵/旋转线扫' },
  { value: '3d_profile', label: '3D 轮廓与定位' },
  { value: 'multi_station', label: '多工位复合方案' },
];

export const TASK_CATEGORY_OPTIONS = [
  '表面缺陷检测',
  '尺寸测量',
  '定位引导',
  '有无判断',
  '读码识别',
] as const;

export const GEOMETRY_OPTIONS = [
  { value: 'flat', label: '平面/板材/PCB' },
  { value: 'cylinder_shaft', label: '轴棒/圆柱类（旋转线扫）' },
  { value: 'disc_ring_hybrid', label: '盘环/刹车盘类（端面面阵+圆周线阵）' },
  { value: 'multi_face_box', label: '多面箱体/壳体（多相机正交）' },
  { value: 'continuous_web', label: '大幅面连续卷材/薄膜' },
  { value: 'deep_bin_3d', label: '深筐散乱/3D 高度工件' },
];

export const MATERIAL_OPTIONS = [
  { value: 'diffuse_metal', label: '漫反射金属/铸件' },
  { value: 'specular_metal', label: '高反光/镜面金属' },
  { value: 'glass_transparent', label: '玻璃/透明件' },
  { value: 'plastic_rubber', label: '塑料/橡胶件' },
  { value: 'carton_film', label: '纸箱/麻袋/薄膜织物' },
];

export const BRAND_OPTIONS = [
  '不限',
  '海康威视/hikvision',
  '奥普特/OPT',
  '大华/dahua',
  '巴斯勒/Basler',
  '大恒/Daheng',
  '深视/SSZN',
  '梅卡曼德/MechMind',
  '艾睿/Raythink',
  '纬朗/VLight',
  '嘉励/jiali',
  '灿锐/canrill',
  '长步道/CHIOPT',
  '视清/coolens',
  '奥陶纪/ordovision',
];

export const TIER_OPTIONS = ['不限', '经济', '主流', '高端'];

export interface VisionFormState {
  mode: VisionSceneMode;
  categories: string[];
  geometry: string;
  material: string;
  isMirror: boolean;
  color: string;
  dimensionsMm: string;
  accuracyMm: string;
  wdMm: string;
  motionSpeedMs: string;
  taktRate: string;
  minClearanceMm: string;
  maxWdMm: string;
  brand: string;
  priceTier: string;
  useSubpixel: boolean;
  extraNotes: string;
}

export const EMPTY_FORM_STATE: VisionFormState = {
  mode: '2d_area',
  categories: ['表面缺陷检测'],
  geometry: 'flat',
  material: 'diffuse_metal',
  isMirror: false,
  color: '',
  dimensionsMm: '',
  accuracyMm: '',
  wdMm: '',
  motionSpeedMs: '',
  taktRate: '',
  minClearanceMm: '',
  maxWdMm: '',
  brand: '不限',
  priceTier: '不限',
  useSubpixel: false,
  extraNotes: '',
};

export const EXAMPLE_2D_STATE: VisionFormState = {
  mode: '2d_area',
  categories: ['表面缺陷检测', '尺寸测量'],
  geometry: 'flat',
  material: 'specular_metal',
  isMirror: true,
  color: '银白色',
  dimensionsMm: '120 × 80',
  accuracyMm: '0.15',
  wdMm: '250',
  motionSpeedMs: '0',
  taktRate: '40 pcs/min',
  minClearanceMm: '150',
  maxWdMm: '400',
  brand: '不限',
  priceTier: '主流',
  useSubpixel: false,
  extraNotes: '',
};

export function parseDimensions(raw: string): number[] | null {
  const cleaned = raw.trim();
  if (!cleaned) {
    return [];
  }
  const parts = cleaned.split(/[*×xX,\s]+/).filter(Boolean);
  if (parts.length === 0) {
    return null;
  }
  const nums = parts.map((p) => Number(p));
  if (nums.some((n) => !Number.isFinite(n) || n <= 0)) {
    return null;
  }
  return nums;
}

export function parseAccuracy(raw: string): number | null {
  const cleaned = raw.trim().replace(/^±\s*/, '').replace(/mm$/i, '').trim();
  if (!cleaned) {
    return 0;
  }
  const num = Number(cleaned);
  if (!Number.isFinite(num) || num <= 0) {
    return null;
  }
  return raw.trim().startsWith('±') ? num * 2 : num;
}

export function validateVisionForm(state: VisionFormState): string | null {
  if (state.categories.length === 0) {
    return '请至少选择 1 项检测任务类型（检测/测量/定位/有无/读码）。';
  }
  const dims = parseDimensions(state.dimensionsMm);
  if (dims === null) {
    return '视野/产品尺寸格式无效：请输入正数，多维请用 × 或 * 分隔（如 120 × 80）。';
  }
  if (state.mode === '3d_profile' && dims.length > 0 && dims.length < 3) {
    return '3D 模式下请输入三维尺寸（长 × 宽 × 高 mm，如 300 × 200 × 100）。';
  }
  const acc = parseAccuracy(state.accuracyMm);
  if (acc === null) {
    return '缺陷/精度要求必须为正数（支持 ±0.05 公差写法）。';
  }
  if (dims.length > 0 && acc > 0 && acc > Math.min(...dims)) {
    return '最小缺陷/精度要求不得大于视野最小边，请核对输入单位（mm）。';
  }
  if (state.motionSpeedMs.trim()) {
    const speed = Number(state.motionSpeedMs.trim());
    if (!Number.isFinite(speed) || speed < 0) {
      return '工件运动速度必须为大于等于 0 的数值（静止工况请填 0）。';
    }
  }
  const wd = state.wdMm.trim() ? Number(state.wdMm.trim()) : null;
  if (wd !== null && (!Number.isFinite(wd) || wd <= 0)) {
    return '目标工作距离 WD 必须为正数（mm）。';
  }
  const minH = state.minClearanceMm.trim() ? Number(state.minClearanceMm.trim()) : null;
  const maxH = state.maxWdMm.trim() ? Number(state.maxWdMm.trim()) : null;
  if (minH !== null && (!Number.isFinite(minH) || (minH < 0 && minH !== -1))) {
    return '避让距离（最小安装高度）必须为正数，不限制请留空或填 -1。';
  }
  if (maxH !== null && (!Number.isFinite(maxH) || (maxH < 0 && maxH !== -1))) {
    return '最大工作距离限制必须为正数，不限制请留空或填 -1。';
  }
  if (minH !== null && maxH !== null && minH > 0 && maxH > 0 && minH > maxH) {
    return '避让距离（最小高度）不得大于最大工作距离限制。';
  }
  if (wd !== null && minH !== null && minH > 0 && wd < minH) {
    return '目标工作距离 WD 不得小于最小避让距离。';
  }
  if (wd !== null && maxH !== null && maxH > 0 && wd > maxH) {
    return '目标工作距离 WD 不得大于最大工作距离限制。';
  }
  return null;
}

export function buildPromptLines(state: VisionFormState): string[] {
  const modeLabel = MODE_OPTIONS.find((item) => item.value === state.mode)?.label ?? state.mode;
  const geomLabel = GEOMETRY_OPTIONS.find((item) => item.value === state.geometry)?.label ?? state.geometry;
  const matLabel = MATERIAL_OPTIONS.find((item) => item.value === state.material)?.label ?? state.material;
  const is3d = state.mode === '3d_profile';
  const isMeasure = state.categories.includes('尺寸测量') || state.useSubpixel;
  const parsedAcc = parseAccuracy(state.accuracyMm);
  const kFactor = isMeasure ? 5 : 3;

  return [
    '请为以下机器视觉需求进行参数核对（如有缺项请先向我追问）、确定性光学参数计算、14 品牌库内联合兼容选型并生成离线视觉方案书：',
    `- 方案形态：${modeLabel}`,
    `- 检测任务类型：${state.categories.join('、')}`,
    `- 工件几何外形：${geomLabel}`,
    `- 产品材质与表面状态：${matLabel}${state.isMirror ? '（存在镜面反光效果）' : ''}`,
    state.color.trim() ? `- 工件颜色：${state.color.trim()}` : '',
    state.dimensionsMm.trim()
      ? `- ${is3d ? '搜索范围/产品尺寸 (长×宽×高 mm)' : '视野/检测区域 FOV (长×宽 mm)'}：${state.dimensionsMm.trim()}`
      : '',
    state.accuracyMm.trim()
      ? isMeasure
        ? `- 尺寸公差带全宽 T (tolerance_mm)：${parsedAcc || state.accuracyMm.trim()} mm（原始输入 ${state.accuracyMm.trim()}）`
        : `- ${is3d ? '定位精度要求' : '最小缺陷/特征尺寸 (min_defect_mm)'}：${state.accuracyMm.trim()} mm`
      : '',
    `- 过采样系数 (oversampling_factor)：k=${kFactor}${state.useSubpixel ? '（启用亚像素边缘/圆心拟合）' : ''}`,
    state.wdMm.trim() ? `- 目标工作距离 WD (wd_mm)：${state.wdMm.trim()} mm` : '',
    state.motionSpeedMs.trim()
      ? `- 检测时工件运动速度：${state.motionSpeedMs.trim()} m/s${state.motionSpeedMs.trim() === '0' ? '（静止工况）' : ''}`
      : '',
    state.taktRate.trim() ? `- 检测/工作节拍：${state.taktRate.trim()}` : '',
    state.minClearanceMm.trim() ? `- 避让距离（最小安装高度）：${state.minClearanceMm.trim()} mm` : '',
    state.maxWdMm.trim() ? `- 最大工作距离限制：${state.maxWdMm.trim()} mm` : '',
    state.brand !== '不限' ? `- 品牌偏好：${state.brand}` : '',
    state.priceTier !== '不限' ? `- 价格档位偏好：${state.priceTier}` : '',
    state.extraNotes.trim() ? `- 补充要求：${state.extraNotes.trim()}` : '',
  ].filter(Boolean);
}
