import { memo } from 'react';
import { cn } from '~/utils';
import {
  EXTRA_FIELD_LABELS,
  type ExportFormatKey,
  type FollowUpFormValues,
  type VisionFollowUpPrompt,
} from './followUp';

interface VisionFollowUpFieldsProps {
  prompt: VisionFollowUpPrompt;
  fields: Set<string>;
  unknownFields: string[];
  values: FollowUpFormValues;
  onFieldChange: <K extends keyof FollowUpFormValues>(key: K, value: FollowUpFormValues[K]) => void;
  onFovPreset: (x: string, y: string) => void;
  onDynamicFieldChange: (key: string, value: string) => void;
}

const FOV_PRESETS = [
  { label: '50×40', x: '50', y: '40' },
  { label: '120×90', x: '120', y: '90' },
  { label: '200×150', x: '200', y: '150' },
  { label: '300×200', x: '300', y: '200' },
];
const DEFECT_PRESETS = ['0.05', '0.1', '0.2', '0.5'];
const TOLERANCE_PRESETS = [
  { label: '0.02 (±0.01)', val: '0.02' },
  { label: '0.05 (±0.025)', val: '0.05' },
  { label: '0.10 (±0.05)', val: '0.10' },
  { label: '0.20 (±0.10)', val: '0.20' },
];
const WD_PRESETS = ['150', '300', '500'];
const MATERIAL_PRESETS = [
  '漫反射金属',
  '镜面/高反光金属',
  '塑料/橡胶',
  '玻璃/透明件',
  'PCB/电子件',
  '纸箱/包装',
];
const OVERSAMPLING_PRESETS: Array<{ val: '3' | '5' | '10'; label: string; hint: string }> = [
  { val: '3', label: 'k = 3', hint: '常规缺陷检出' },
  { val: '5', label: 'k = 5', hint: '精密测量定位' },
  { val: '10', label: 'k = 10', hint: '严苛超高精度' },
];

const EXPORT_FORMAT_OPTIONS: Array<{ key: ExportFormatKey; label: string }> = [
  { key: 'html', label: 'HTML 在线预览' },
  { key: 'pptx', label: 'PPT (.pptx)' },
  { key: 'docx', label: 'Word (.docx)' },
  { key: 'xlsx', label: 'Excel BOM (.xlsx)' },
];

const chipBase =
  'rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer';
const chipIdle =
  'border-border-light bg-surface-primary text-text-secondary hover:bg-surface-hover hover:text-text-primary';
const chipActive = 'border-link bg-link/15 text-link';
const inputBase =
  'border-border-medium bg-surface-primary text-text-primary placeholder:text-text-tertiary focus:border-link w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none transition-colors';

const VisionFollowUpFields = memo(
  ({
    prompt,
    fields,
    unknownFields,
    values,
    onFieldChange,
    onFovPreset,
    onDynamicFieldChange,
  }: VisionFollowUpFieldsProps) => {
    const showFov = fields.has('fov_x_mm') || fields.has('fov_y_mm');
    const showMinDefect = fields.has('min_defect_mm');
    const showTolerance = fields.has('tolerance_mm');
    const showMotion = fields.has('motion_speed_or_takt');
    const showMaterial = fields.has('material');
    const showWd = fields.has('wd_mm') || prompt.includeQuickExtras;
    const showOversampling = fields.has('oversampling_factor');

    return (
      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        {showFov && (
          <div className="space-y-1.5">
            <label className="text-text-secondary block text-xs font-medium">
              检测视野 FOV（宽 × 高 mm）
            </label>
            <div className="flex items-center gap-1.5">
              <input
                type="number"
                min="0"
                step="any"
                value={values.fovX}
                onChange={(e) => onFieldChange('fovX', e.target.value)}
                placeholder="宽 FOV_X"
                className={inputBase}
              />
              <span className="text-text-tertiary text-xs">×</span>
              <input
                type="number"
                min="0"
                step="any"
                value={values.fovY}
                onChange={(e) => onFieldChange('fovY', e.target.value)}
                placeholder="高 FOV_Y (可选)"
                className={inputBase}
              />
            </div>
            <div className="flex flex-wrap gap-1">
              {FOV_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => onFovPreset(p.x, p.y)}
                  className={cn(
                    chipBase,
                    values.fovX === p.x && values.fovY === p.y ? chipActive : chipIdle,
                  )}
                >
                  {p.label} mm
                </button>
              ))}
            </div>
          </div>
        )}

        {showMinDefect && (
          <div className="space-y-1.5">
            <label className="text-text-secondary block text-xs font-medium">
              最小缺陷 / 特征尺寸（mm）
            </label>
            <input
              type="number"
              min="0"
              step="any"
              value={values.minDefect}
              onChange={(e) => onFieldChange('minDefect', e.target.value)}
              placeholder="例如 0.2（100μm 请填 0.1）"
              className={inputBase}
            />
            <div className="flex flex-wrap gap-1">
              {DEFECT_PRESETS.map((val) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => onFieldChange('minDefect', val)}
                  className={cn(chipBase, values.minDefect === val ? chipActive : chipIdle)}
                >
                  {val} mm
                </button>
              ))}
            </div>
          </div>
        )}

        {showTolerance && (
          <div className="space-y-1.5">
            <label className="text-text-secondary block text-xs font-medium">
              尺寸公差带全宽 T（mm）
            </label>
            <input
              type="number"
              min="0"
              step="any"
              value={values.tolerance}
              onChange={(e) => onFieldChange('tolerance', e.target.value)}
              placeholder="例如 ±0.05mm 请填 0.10"
              className={inputBase}
            />
            <div className="flex flex-wrap gap-1">
              {TOLERANCE_PRESETS.map((item) => (
                <button
                  key={item.val}
                  type="button"
                  onClick={() => onFieldChange('tolerance', item.val)}
                  className={cn(chipBase, values.tolerance === item.val ? chipActive : chipIdle)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        )}

        {showWd && (
          <div className="space-y-1.5">
            <label className="text-text-secondary block text-xs font-medium">
              工作距离 WD（mm{fields.has('wd_mm') ? '' : ' · 可选'}）
            </label>
            <input
              type="number"
              min="0"
              step="any"
              value={values.wdMm}
              onChange={(e) => onFieldChange('wdMm', e.target.value)}
              placeholder="镜头到工件距离，如 300"
              className={inputBase}
            />
            <div className="flex flex-wrap gap-1">
              {WD_PRESETS.map((val) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => onFieldChange('wdMm', val)}
                  className={cn(chipBase, values.wdMm === val ? chipActive : chipIdle)}
                >
                  {val} mm
                </button>
              ))}
            </div>
          </div>
        )}

        {showMotion && (
          <div className="space-y-1.5 sm:col-span-2">
            <label className="text-text-secondary block text-xs font-medium">
              拍摄时工件运动状态
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => onFieldChange('motionMode', 'static')}
                className={cn(
                  chipBase,
                  'px-3 py-1 text-xs',
                  values.motionMode === 'static' ? chipActive : chipIdle,
                )}
              >
                静态停拍（0 mm/s）
              </button>
              <button
                type="button"
                onClick={() => onFieldChange('motionMode', 'moving')}
                className={cn(
                  chipBase,
                  'px-3 py-1 text-xs',
                  values.motionMode === 'moving' ? chipActive : chipIdle,
                )}
              >
                流水线运动飞拍
              </button>
              {values.motionMode === 'moving' && (
                <div className="flex flex-1 flex-wrap items-center gap-1.5 sm:min-w-[260px]">
                  <input
                    type="number"
                    min="0"
                    step="any"
                    value={values.motionSpeed}
                    onChange={(e) => onFieldChange('motionSpeed', e.target.value)}
                    placeholder="速度 (mm/s)，如 500"
                    className={cn(inputBase, 'min-w-[130px] flex-1')}
                  />
                  <input
                    type="number"
                    min="0"
                    step="any"
                    value={values.taktS}
                    onChange={(e) => onFieldChange('taktS', e.target.value)}
                    placeholder="节拍 (秒/件)，可选"
                    className={cn(inputBase, 'min-w-[120px] flex-1')}
                  />
                </div>
              )}
            </div>
          </div>
        )}

        {showMaterial && (
          <div className="space-y-1.5 sm:col-span-2">
            <label className="text-text-secondary block text-xs font-medium">
              被测工件材质与表面状态
            </label>
            <div className="flex flex-wrap gap-1.5">
              {MATERIAL_PRESETS.map((mat) => (
                <button
                  key={mat}
                  type="button"
                  onClick={() => onFieldChange('material', mat)}
                  className={cn(
                    chipBase,
                    'px-2.5 py-1 text-xs',
                    values.material === mat ? chipActive : chipIdle,
                  )}
                >
                  {mat}
                </button>
              ))}
            </div>
            <input
              type="text"
              value={values.material}
              onChange={(e) => onFieldChange('material', e.target.value)}
              placeholder="或手动输入具体材质（如拉丝铝合金、阳极氧化黑铝等）"
              className={inputBase}
            />
          </div>
        )}

        {showOversampling && (
          <div className="space-y-1.5 sm:col-span-2">
            <label className="text-text-secondary block text-xs font-medium">
              过采样系数 k（单特征覆盖像素数）
            </label>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
              {OVERSAMPLING_PRESETS.map((item) => (
                <button
                  key={item.val}
                  type="button"
                  onClick={() => onFieldChange('oversampling', item.val)}
                  className={cn(
                    'flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors',
                    values.oversampling === item.val ? chipActive : chipIdle,
                  )}
                >
                  <span className="font-semibold">{item.label}</span>
                  <span className="text-[11px] opacity-80">{item.hint}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {unknownFields.map((key) => {
          const meta = EXTRA_FIELD_LABELS[key] ?? { label: key, placeholder: `请输入 ${key}` };
          return (
            <div key={key} className="space-y-1.5">
              <label className="text-text-secondary block text-xs font-medium">{meta.label}</label>
              <input
                type="text"
                value={values.dynamicFields[key] ?? ''}
                onChange={(e) => onDynamicFieldChange(key, e.target.value)}
                placeholder={meta.placeholder}
                className={inputBase}
              />
            </div>
          );
        })}

        <div className="space-y-1.5 sm:col-span-2">
          <label className="text-text-secondary block text-xs font-medium">
            交付格式（按需多选，默认仅生成 HTML 在线预览）
          </label>
          <div className="flex flex-wrap gap-1.5">
            {EXPORT_FORMAT_OPTIONS.map((opt) => {
              const active = values.exportFormats.includes(opt.key);
              const toggle = () => {
                const next = active
                  ? values.exportFormats.filter((k) => k !== opt.key)
                  : [...values.exportFormats, opt.key];
                onFieldChange('exportFormats', next.length > 0 ? next : ['html']);
              };
              return (
                <button
                  key={opt.key}
                  type="button"
                  onClick={toggle}
                  className={cn(chipBase, 'px-2.5 py-1 text-xs', active ? chipActive : chipIdle)}
                >
                  {active ? '✓ ' : '+ '}
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-1 sm:col-span-2">
          <input
            type="text"
            value={values.extraNotes}
            onChange={(e) => onFieldChange('extraNotes', e.target.value)}
            placeholder="补充说明（可选，例如：优先海康/巴斯勒、需要网口、安装空间受限等）"
            className={inputBase}
          />
        </div>
      </div>
    );
  },
);

VisionFollowUpFields.displayName = 'VisionFollowUpFields';

export default VisionFollowUpFields;
