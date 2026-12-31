import { ContentTypes } from 'librechat-data-provider';
import type { Agents, TMessageContentParts } from 'librechat-data-provider';
import { parseToolOutput } from './state';

export interface VisionFollowUpPrompt {
  id: string;
  toolName: string;
  title: string;
  reasons: string[];
  missingFields: string[];
  questions: string[];
  /** 是否顺带展示过采样系数 k 与工作距离 WD 快捷项，减少二次追问 */
  includeQuickExtras: boolean;
}

export type ExportFormatKey = 'html' | 'pptx' | 'docx' | 'xlsx';

export interface FollowUpFormValues {
  fovX: string;
  fovY: string;
  minDefect: string;
  tolerance: string;
  motionMode: '' | 'static' | 'moving';
  motionSpeed: string;
  taktS: string;
  material: string;
  wdMm: string;
  oversampling: '' | '3' | '5' | '10';
  exportFormats: ExportFormatKey[];
  extraNotes: string;
  dynamicFields: Record<string, string>;
}

export const EMPTY_FOLLOW_UP_VALUES: FollowUpFormValues = {
  fovX: '',
  fovY: '',
  minDefect: '',
  tolerance: '',
  motionMode: '',
  motionSpeed: '',
  taktS: '',
  material: '',
  wdMm: '',
  oversampling: '',
  exportFormats: ['html'],
  extraNotes: '',
  dynamicFields: {},
};

const CORE_REQUIREMENT_FIELDS = [
  'fov_x_mm',
  'min_defect_mm',
  'motion_speed_or_takt',
  'material',
  'oversampling_factor',
];

const KNOWN_FIELD_KEYS = new Set([
  'fov_x_mm',
  'fov_y_mm',
  'min_defect_mm',
  'tolerance_mm',
  'motion_speed_or_takt',
  'material',
  'wd_mm',
  'oversampling_factor',
  'requirement',
]);

export const EXTRA_FIELD_LABELS: Record<string, { label: string; placeholder: string }> = {
  fov_mm: { label: '目标视野 FOV (mm)', placeholder: '例如 120' },
  working_distance_mm: { label: '工作距离 WD (mm)', placeholder: '例如 300' },
  sensor_size_mm: { label: '相机靶面尺寸 (mm)', placeholder: '例如 8.8' },
  focal_length_mm: { label: '镜头焦距 (mm)', placeholder: '例如 16' },
  pixel_size_um: { label: '相机像元尺寸 (μm)', placeholder: '例如 3.45' },
  line_speed_mm_s: { label: '线扫运动速度 (mm/s)', placeholder: '例如 500' },
  exposure_us: { label: '曝光时间 (μs)', placeholder: '例如 100' },
};

const SELECTION_TOOL_HINTS = [
  'evaluate_requirement_feasibility',
  'query_hardware_sql',
  'render_and_export_solution',
  'calc_vision_formula',
];

function isSelectionTool(name: string): boolean {
  return SELECTION_TOOL_HINTS.some((hint) => name.includes(hint));
}

function toStringArray(raw: unknown): string[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter((item) => item.length > 0);
}

/**
 * 从单条助手消息的 MCP 工具调用记录中提取“缺失参数主动追问”上下文。
 * 若同一消息内后续已通过选型门禁或成功生成方案书，则不再展示补参卡片。
 */
export function extractVisionFollowUp(
  content?: Array<TMessageContentParts | undefined>,
): VisionFollowUpPrompt | null {
  if (!Array.isArray(content) || content.length === 0) {
    return null;
  }

  let latestPending: VisionFollowUpPrompt | null = null;

  for (const part of content) {
    if (!part || part.type !== ContentTypes.TOOL_CALL) {
      continue;
    }
    const toolCall = part[ContentTypes.TOOL_CALL] as
      | (Agents.ToolCall & { output?: unknown })
      | undefined;
    const toolName = toolCall?.name ?? '';
    if (!toolName || !isSelectionTool(toolName)) {
      continue;
    }
    const data = parseToolOutput(toolCall?.output);
    if (!data) {
      continue;
    }

    const status = typeof data.status === 'string' ? data.status : '';
    const verdict = typeof data.verdict === 'string' ? data.verdict : '';
    const allowSelection = data.allow_selection === true;

    // 同一消息中后续工具调用已放行或成功导出方案，清空前置缺参状态
    if (
      (toolName.includes('render_and_export_solution') &&
        (status === 'ok' || status === 'partial')) ||
      (toolName.includes('evaluate_requirement_feasibility') && allowSelection) ||
      (toolName.includes('query_hardware_sql') && status === 'ok')
    ) {
      latestPending = null;
      continue;
    }

    // 物理不可行或无关拒答不展示补参卡片
    if (verdict === 'infeasible' || verdict === 'out_of_scope') {
      continue;
    }

    const rawMissing = toStringArray(data.missing_fields);
    const isMissingGate =
      verdict === 'missing_params' ||
      status === 'missing_params' ||
      status === 'missing_fields' ||
      (status === 'rejected' && rawMissing.length > 0);

    if (!isMissingGate || rawMissing.length === 0) {
      continue;
    }

    const expanded: string[] = [];
    for (const key of rawMissing) {
      if (key === 'requirement') {
        for (const coreKey of CORE_REQUIREMENT_FIELDS) {
          if (!expanded.includes(coreKey)) {
            expanded.push(coreKey);
          }
        }
      } else if (!expanded.includes(key)) {
        expanded.push(key);
      }
    }

    const hasCoreSelectionField =
      expanded.includes('fov_x_mm') ||
      expanded.includes('min_defect_mm') ||
      expanded.includes('tolerance_mm') ||
      expanded.includes('motion_speed_or_takt');

    // 当追问核心光学参数时，主动补充过采样系数 k 选项，避免用户提交后再被二次追问
    if (hasCoreSelectionField && !expanded.includes('oversampling_factor')) {
      expanded.push('oversampling_factor');
    }

    const title =
      (typeof data.title === 'string' && data.title.trim()) ||
      '补充核心视觉选型参数';
    const reasons = toStringArray(data.reasons);
    const questions = toStringArray(data.follow_up_questions);

    latestPending = {
      id: toolCall?.id || `followup-${expanded.join('-')}`,
      toolName,
      title,
      reasons,
      missingFields: expanded,
      questions,
      includeQuickExtras: hasCoreSelectionField,
    };
  }

  return latestPending;
}

export function getUnknownMissingFields(missingFields: string[]): string[] {
  return missingFields.filter((field) => !KNOWN_FIELD_KEYS.has(field));
}

/**
 * 将用户实际填写的卡片字段组装为清晰、无默认编造的结构化回复文本。
 */
export function buildFollowUpReplyText(
  values: FollowUpFormValues,
  prompt: VisionFollowUpPrompt,
): string {
  const lines: string[] = [];
  const fields = new Set(prompt.missingFields);

  const fovX = values.fovX.trim();
  const fovY = values.fovY.trim();
  if (fovX && fovY) {
    lines.push(`- 检测视野 FOV：${fovX} × ${fovY} mm`);
  } else if (fovX) {
    lines.push(`- 水平检测视野 FOV_X：${fovX} mm`);
  } else if (fovY) {
    lines.push(`- 垂直检测视野 FOV_Y：${fovY} mm`);
  }

  if (values.minDefect.trim()) {
    lines.push(`- 最小缺陷/特征尺寸：${values.minDefect.trim()} mm`);
  }

  if (values.tolerance.trim()) {
    lines.push(`- 尺寸公差带全宽 T：${values.tolerance.trim()} mm`);
  }

  if (values.motionMode === 'static') {
    lines.push('- 工件运动状态：静态停拍（运动速度 0 mm/s）');
  } else if (values.motionMode === 'moving') {
    const parts: string[] = [];
    if (values.motionSpeed.trim()) {
      parts.push(`运动速度 ${values.motionSpeed.trim()} mm/s`);
    }
    if (values.taktS.trim()) {
      parts.push(`生产节拍 ${values.taktS.trim()} 秒/件`);
    }
    if (parts.length > 0) {
      lines.push(`- 工件运动状态：运动飞拍（${parts.join('，')}）`);
    }
  }

  if (values.material.trim()) {
    lines.push(`- 工件材质与表面状态：${values.material.trim()}`);
  }

  if (values.wdMm.trim()) {
    lines.push(`- 目标工作距离 WD：${values.wdMm.trim()} mm`);
  }

  if (values.oversampling) {
    const descMap: Record<string, string> = {
      '3': '3（常规缺陷检出）',
      '5': '5（精密尺寸测量/定位）',
      '10': '10（超高精度严苛公差）',
    };
    lines.push(`- 过采样系数 k：${descMap[values.oversampling] ?? values.oversampling}`);
  }

  for (const key of getUnknownMissingFields(Array.from(fields))) {
    const val = (values.dynamicFields[key] ?? '').trim();
    if (val) {
      const label = EXTRA_FIELD_LABELS[key]?.label ?? key;
      lines.push(`- ${label}：${val}`);
    }
  }

  if (values.extraNotes.trim()) {
    lines.push(`- 补充说明：${values.extraNotes.trim()}`);
  }

  if (lines.length === 0) {
    return '';
  }

  const fmtList = values.exportFormats.length > 0 ? values.exportFormats : (['html'] as ExportFormatKey[]);
  const fmtNames: Record<ExportFormatKey, string> = {
    html: 'HTML 在线预览',
    pptx: 'PPT (.pptx)',
    docx: 'Word (.docx)',
    xlsx: 'Excel BOM (.xlsx)',
  };
  lines.push(
    `- 期望交付格式：${fmtList.map((k) => fmtNames[k]).join('、')}（导出时 formats 仅传 ${JSON.stringify(fmtList)}）`,
  );

  return [
    '补充机器视觉选型参数如下：',
    ...lines,
    '请基于以上完整参数继续核验物理可行性、开展硬件选型并按所选格式生成方案。',
  ].join('\n');
}
