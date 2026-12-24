import React, { memo, useState } from 'react';
import { SlidersHorizontal, X } from 'lucide-react';
import { Dialog, DialogPanel, DialogTitle, Transition, TransitionChild } from '@headlessui/react';
import { Button, TooltipAnchor, DIALOG_SCRIM_CLASS } from '@librechat/client';
import { useChatFormContext } from '~/Providers';
import { cn } from '~/utils';
import {
  BRAND_OPTIONS,
  EMPTY_FORM_STATE,
  EXAMPLE_2D_STATE,
  GEOMETRY_OPTIONS,
  MATERIAL_OPTIONS,
  MODE_OPTIONS,
  TASK_CATEGORY_OPTIONS,
  TIER_OPTIONS,
  VISION_QUICK_SCENARIOS,
  type QuickScenario,
  type VisionFormState,
  type VisionSceneMode,
  validateVisionForm,
} from './constants';

export { VISION_QUICK_SCENARIOS, type QuickScenario, type VisionSceneMode };

function buildPromptLines(state: VisionFormState): string[] {
  const modeLabel = MODE_OPTIONS.find((item) => item.value === state.mode)?.label ?? state.mode;
  const geomLabel = GEOMETRY_OPTIONS.find((item) => item.value === state.geometry)?.label ?? state.geometry;
  const matLabel = MATERIAL_OPTIONS.find((item) => item.value === state.material)?.label ?? state.material;
  const is3d = state.mode === '3d_profile';

  return [
    '请为以下机器视觉需求进行参数核对（如有缺项请先向我追问）、光学参数计算、14 品牌库内选型并生成离线视觉方案书：',
    `- 方案形态：${modeLabel}`,
    `- 检测任务类型：${state.categories.join('、')}`,
    `- 工件几何外形：${geomLabel}`,
    `- 产品材质与表面状态：${matLabel}${state.isMirror ? '（存在镜面反光效果）' : ''}`,
    state.color.trim() ? `- 工件颜色：${state.color.trim()}` : '',
    state.dimensionsMm.trim()
      ? `- ${is3d ? '搜索范围/产品尺寸 (长×宽×高 mm)' : '视野/检测区域 (长×宽 mm)'}：${state.dimensionsMm.trim()}`
      : '',
    state.accuracyMm.trim()
      ? `- ${state.useSubpixel ? '定位/测量精度要求（启用图像亚像素拟合）' : is3d ? '定位/测量精度要求' : '最小缺陷/精度要求'}：${state.accuracyMm.trim()} mm`
      : '',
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

function VisionParamModal() {
  const methods = useChatFormContext();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<VisionFormState>(EMPTY_FORM_STATE);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const updateField = <K extends keyof VisionFormState>(key: K, value: VisionFormState[K]) => {
    setErrorMsg(null);
    setForm((prev) => ({ ...prev, [key]: value }));
  };

  const toggleCategory = (cat: string) => {
    setErrorMsg(null);
    setForm((prev) => {
      const exists = prev.categories.includes(cat);
      const next = exists
        ? prev.categories.filter((c) => c !== cat)
        : [...prev.categories, cat];
      return { ...prev, categories: next };
    });
  };

  const handleApply = () => {
    const err = validateVisionForm(form);
    if (err) {
      setErrorMsg(err);
      return;
    }
    const lines = buildPromptLines(form);
    methods.setValue('text', lines.join('\n'), { shouldValidate: true, shouldDirty: true });
    setOpen(false);
    requestAnimationFrame(() => {
      const textarea = document.getElementById('prompt-textarea') as HTMLTextAreaElement | null;
      textarea?.focus();
    });
  };

  const is3d = form.mode === '3d_profile';

  return (
    <>
      <TooltipAnchor
        description="快速录入 2D/3D 视觉选型参数"
        render={
          <button
            type="button"
            onClick={() => setOpen(true)}
            data-testid="vision-param-modal-trigger"
            className="border-border-light bg-surface-secondary text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            <span>参数录入</span>
          </button>
        }
      />

      <Transition appear show={open}>
        <Dialog as="div" className="relative z-[140]" onClose={() => setOpen(false)}>
          <TransitionChild
            enter="ease-out duration-200"
            enterFrom="opacity-0"
            enterTo="opacity-100"
            leave="ease-in duration-150"
            leaveFrom="opacity-100"
            leaveTo="opacity-0"
          >
            <div className={cn('fixed inset-0', DIALOG_SCRIM_CLASS)} aria-hidden="true" />
          </TransitionChild>
          <div className="fixed inset-0 flex items-center justify-center p-4">
            <TransitionChild
              enter="ease-out duration-200"
              enterFrom="opacity-0 scale-95"
              enterTo="opacity-100 scale-100"
              leave="ease-in duration-150"
              leaveFrom="opacity-100 scale-100"
              leaveTo="opacity-0 scale-95"
            >
              <DialogPanel className="bg-surface-dialog border-border-light text-text-primary max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border p-5 shadow-2xl">
                <div className="border-border-light mb-4 flex items-center justify-between border-b pb-3">
                  <div>
                    <DialogTitle className="text-base font-semibold">
                      2D / 3D 机器视觉需求参数录入
                    </DialogTitle>
                    <p className="text-text-secondary mt-0.5 text-xs">
                      未填写的参数留空即可，助手会在对话中向您追问确认；严禁自动填充默认值。
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setOpen(false)}
                    aria-label="关闭"
                    className="text-text-secondary hover:bg-surface-hover rounded-lg p-1"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div className="space-y-3.5 text-sm">
                  <div>
                    <label className="text-text-secondary mb-1.5 block text-xs font-medium">
                      方案形态
                    </label>
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                      {MODE_OPTIONS.map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => updateField('mode', opt.value)}
                          className={cn(
                            'rounded-lg border px-2.5 py-1.5 text-center text-xs font-medium transition-colors',
                            form.mode === opt.value
                              ? 'border-blue-500 bg-blue-500/10 text-blue-600 dark:text-blue-400'
                              : 'border-border-light bg-surface-secondary text-text-primary hover:bg-surface-hover',
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="text-text-secondary mb-1.5 block text-xs font-medium">
                      检测任务类型（可多选，用于组合调用技能）
                    </label>
                    <div className="flex flex-wrap gap-2">
                      {TASK_CATEGORY_OPTIONS.map((cat) => {
                        const active = form.categories.includes(cat);
                        return (
                          <button
                            key={cat}
                            type="button"
                            onClick={() => toggleCategory(cat)}
                            className={cn(
                              'rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors',
                              active
                                ? 'border-blue-500 bg-blue-500/10 text-blue-600 dark:text-blue-400'
                                : 'border-border-light bg-surface-secondary text-text-secondary hover:bg-surface-hover',
                            )}
                          >
                            {cat}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        工件几何外形
                      </label>
                      <select
                        value={form.geometry}
                        onChange={(e) => updateField('geometry', e.target.value)}
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      >
                        {GEOMETRY_OPTIONS.map((item) => (
                          <option key={item.value} value={item.value}>
                            {item.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        产品材质
                      </label>
                      <select
                        value={form.material}
                        onChange={(e) => updateField('material', e.target.value)}
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      >
                        {MATERIAL_OPTIONS.map((item) => (
                          <option key={item.value} value={item.value}>
                            {item.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        工件颜色（影响光源波长）
                      </label>
                      <input
                        type="text"
                        value={form.color}
                        onChange={(e) => updateField('color', e.target.value)}
                        placeholder="如 银白 / 黑色 / 透明"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        {is3d ? '搜索范围 / 产品尺寸 (长×宽×高 mm)' : '视野 / 检测区域 (长×宽 mm)'}
                      </label>
                      <input
                        type="text"
                        value={form.dimensionsMm}
                        onChange={(e) => updateField('dimensionsMm', e.target.value)}
                        placeholder={is3d ? '如 300 × 200 × 100' : '如 120 × 80 或 120'}
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        {form.useSubpixel
                          ? '定位/测量公差 (mm，支持 ±0.05)'
                          : is3d
                            ? '定位/测量精度要求 (mm)'
                            : '最小缺陷 / 特征分辨要求 (mm)'}
                      </label>
                      <input
                        type="text"
                        value={form.accuracyMm}
                        onChange={(e) => updateField('accuracyMm', e.target.value)}
                        placeholder="如 0.15 或 ±0.05"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        检测时工件运动速度 (m/s，静止填 0)
                      </label>
                      <input
                        type="text"
                        value={form.motionSpeedMs}
                        onChange={(e) => updateField('motionSpeedMs', e.target.value)}
                        placeholder="如 0（静止）或 0.5（运动）"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        工作 / 检测节拍
                      </label>
                      <input
                        type="text"
                        value={form.taktRate}
                        onChange={(e) => updateField('taktRate', e.target.value)}
                        placeholder="如 40 pcs/min 或 1.5 秒/件"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        避让距离 / 最小安装高度 (mm)
                      </label>
                      <input
                        type="text"
                        value={form.minClearanceMm}
                        onChange={(e) => updateField('minClearanceMm', e.target.value)}
                        placeholder="不限留空或填 -1，如 150"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-text-secondary mb-1 block text-xs font-medium">
                        最大工作距离限制 (mm)
                      </label>
                      <input
                        type="text"
                        value={form.maxWdMm}
                        onChange={(e) => updateField('maxWdMm', e.target.value)}
                        placeholder="不限留空或填 -1，如 400"
                        className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <div className="flex flex-wrap items-center gap-4">
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs">
                        <input
                          type="checkbox"
                          checked={form.isMirror}
                          onChange={(e) => updateField('isMirror', e.target.checked)}
                          className="rounded"
                        />
                        <span>存在镜面/高反光</span>
                      </label>
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs">
                        <input
                          type="checkbox"
                          checked={form.useSubpixel}
                          onChange={(e) => updateField('useSubpixel', e.target.checked)}
                          className="rounded"
                        />
                        <span>亚像素边缘/圆心拟合</span>
                      </label>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-text-secondary text-xs">品牌：</span>
                      <select
                        value={form.brand}
                        onChange={(e) => updateField('brand', e.target.value)}
                        className="border-border-light bg-surface-secondary text-text-primary rounded-md border px-2 py-0.5 text-xs"
                      >
                        {BRAND_OPTIONS.map((b) => (
                          <option key={b} value={b}>
                            {b}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <span className="text-text-secondary text-xs">价格档位：</span>
                    {TIER_OPTIONS.map((tier) => (
                      <button
                        key={tier}
                        type="button"
                        onClick={() => updateField('priceTier', tier)}
                        className={cn(
                          'rounded-md border px-2 py-0.5 text-xs transition-colors',
                          form.priceTier === tier
                            ? 'border-blue-500 bg-blue-500/10 text-blue-600 dark:text-blue-400'
                            : 'border-border-light bg-surface-secondary text-text-secondary',
                        )}
                      >
                        {tier}
                      </button>
                    ))}
                  </div>

                  <div>
                    <label className="text-text-secondary mb-1 block text-xs font-medium">
                      补充说明（可选：多工位要求、防护等级、环境光等）
                    </label>
                    <textarea
                      rows={2}
                      value={form.extraNotes}
                      onChange={(e) => updateField('extraNotes', e.target.value)}
                      placeholder="例如：需同时输出端面定位与圆周划痕检测方案"
                      className="border-border-light bg-surface-secondary text-text-primary w-full rounded-lg border px-3 py-1.5 text-xs"
                    />
                  </div>

                  {errorMsg && (
                    <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400">
                      {errorMsg}
                    </div>
                  )}
                </div>

                <div className="mt-5 flex items-center justify-between gap-2">
                  <div className="flex gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setErrorMsg(null);
                        setForm(EXAMPLE_2D_STATE);
                      }}
                    >
                      填入示例
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setErrorMsg(null);
                        setForm(EMPTY_FORM_STATE);
                      }}
                    >
                      清空
                    </Button>
                  </div>
                  <div className="flex gap-2">
                    <Button variant="outline" size="sm" onClick={() => setOpen(false)}>
                      取消
                    </Button>
                    <Button variant="default" size="sm" onClick={handleApply}>
                      一键填入提问
                    </Button>
                  </div>
                </div>
              </DialogPanel>
            </TransitionChild>
          </div>
        </Dialog>
      </Transition>
    </>
  );
}

export default memo(VisionParamModal);
