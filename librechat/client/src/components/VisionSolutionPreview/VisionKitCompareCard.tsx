import { memo, useContext, useMemo, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  ShieldCheck,
  Sparkles,
  Wrench,
} from 'lucide-react';
import { ContentTypes } from 'librechat-data-provider';
import type { Agents, TMessageContentParts } from 'librechat-data-provider';
import { ChatContext } from '~/Providers';
import { cn } from '~/utils';

interface KitComponent {
  role: string;
  brand: string;
  model: string;
  category: string;
  lens_mount?: string;
  data_interface?: string;
  key_specs?: string;
  price_tier?: string;
}

interface KitOption {
  tier: string;
  label: string;
  price_tier: string;
  tagline: string;
  recommended?: boolean;
  compat_verdict: 'pass' | 'warn' | 'block' | string;
  compat_summary: string;
  camera?: KitComponent | null;
  lens?: KitComponent | null;
  light?: KitComponent | null;
  controller?: KitComponent | null;
  accessories?: Array<{ relation_type?: string; target_raw?: string; target_model?: string }>;
}

interface SimilarCase {
  case_id: string;
  title: string;
  industry: string;
  workpiece: string;
  material: string;
  architecture: string;
}

interface KitPayload {
  required_pixels_x?: number;
  price_visibility?: string;
  kits: KitOption[];
  similar_cases: SimilarCase[];
}

function parseToolJson(output: unknown): Record<string, unknown> | null {
  if (!output) {
    return null;
  }
  if (typeof output === 'object' && !Array.isArray(output)) {
    return output as Record<string, unknown>;
  }
  if (typeof output === 'string') {
    try {
      const parsed = JSON.parse(output);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>;
      }
    } catch {
      return null;
    }
  }
  if (Array.isArray(output)) {
    for (const entry of output) {
      if (entry && typeof entry === 'object' && typeof (entry as { text?: unknown }).text === 'string') {
        const res = parseToolJson((entry as { text: string }).text);
        if (res) {
          return res;
        }
      }
    }
  }
  return null;
}

function extractKitPayload(content?: Array<TMessageContentParts | undefined>): KitPayload | null {
  if (!Array.isArray(content)) {
    return null;
  }
  for (let i = content.length - 1; i >= 0; i -= 1) {
    const part = content[i];
    if (!part || part.type !== ContentTypes.TOOL_CALL) {
      continue;
    }
    const call = part[ContentTypes.TOOL_CALL] as (Agents.ToolCall & { output?: unknown }) | undefined;
    if (!call?.name?.includes('select_compatible_kit')) {
      continue;
    }
    const parsed = parseToolJson(call.output);
    if (!parsed || parsed.status !== 'ok' || !Array.isArray(parsed.kits) || parsed.kits.length === 0) {
      continue;
    }
    return {
      required_pixels_x: typeof parsed.required_pixels_x === 'number' ? parsed.required_pixels_x : undefined,
      price_visibility: typeof parsed.price_visibility === 'string' ? parsed.price_visibility : 'tier_only',
      kits: parsed.kits as KitOption[],
      similar_cases: Array.isArray(parsed.similar_cases) ? (parsed.similar_cases as SimilarCase[]) : [],
    };
  }
  return null;
}

const COMP_ROWS: Array<{ key: 'camera' | 'lens' | 'light' | 'controller'; label: string }> = [
  { key: 'camera', label: '相机' },
  { key: 'lens', label: '镜头' },
  { key: 'light', label: '光源' },
  { key: 'controller', label: '控制器' },
];

const VisionKitCompareCard = memo(({ content }: { content?: Array<TMessageContentParts | undefined> }) => {
  const payload = useMemo(() => extractKitPayload(content), [content]);
  const chatContext = useContext(ChatContext);
  const [selectedTier, setSelectedTier] = useState<string | null>(null);
  const [casesOpen, setCasesOpen] = useState(false);

  if (!payload) {
    return null;
  }

  const handleAdopt = (kit: KitOption) => {
    if (!chatContext?.ask || selectedTier) {
      return;
    }
    const parts = COMP_ROWS.map(({ key, label }) => {
      const comp = kit[key];
      return comp ? `${label}：${comp.brand} ${comp.model}` : null;
    }).filter(Boolean);
    const prompt = `请采用【${kit.label}】（${parts.join('；')}）直接生成完整 01～06 机器视觉选型方案书，默认先输出右侧 HTML 在线预览。`;
    if (chatContext.ask({ text: prompt }) !== false) {
      setSelectedTier(kit.tier);
    }
  };

  return (
    <div
      className="border-border-medium bg-surface-secondary/60 my-3 overflow-hidden rounded-xl border shadow-sm"
      data-testid="vision-kit-compare-card"
    >
      <div className="border-border-light bg-surface-primary/80 flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
        <div className="flex items-center gap-2">
          <div className="flex size-7 items-center justify-center rounded-lg bg-blue-500/12 text-blue-600 dark:text-blue-400">
            <Cpu className="size-4" />
          </div>
          <div>
            <div className="text-text-primary text-xs font-semibold">
              成套联合兼容选型比选（零冲突校验通过）
            </div>
            <div className="text-text-secondary text-[11px]">
              {payload.required_pixels_x ? `F01 需求水平像素 ≥ ${payload.required_pixels_x} px · ` : ''}
              自动联动卡口/像面/解析力/电压功率规则
            </div>
          </div>
        </div>
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
          <ShieldCheck className="size-3" />
          {payload.price_visibility === 'admin_full' ? '管理员核价视图' : '单价已按 RBAC 脱敏'}
        </span>
      </div>

      <div
        className={cn(
          'grid gap-3 p-3.5',
          payload.kits.length >= 3
            ? 'grid-cols-1 lg:grid-cols-3'
            : payload.kits.length === 2
              ? 'grid-cols-1 md:grid-cols-2'
              : 'grid-cols-1',
        )}
      >
        {payload.kits.map((kit) => {
          const isRec = Boolean(kit.recommended);
          const isPass = kit.compat_verdict === 'pass';
          const isChosen = selectedTier === kit.tier;
          return (
            <div
              key={kit.tier}
              className={cn(
                'bg-surface-primary flex flex-col justify-between rounded-xl border p-3.5 transition-all',
                isRec
                  ? 'border-blue-500/50 ring-1 ring-blue-500/20 shadow-sm'
                  : 'border-border-light hover:border-border-heavy',
              )}
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-1.5">
                      <span className="text-text-primary text-sm font-semibold">{kit.label}</span>
                      {isRec && (
                        <span className="inline-flex items-center gap-0.5 rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white">
                          <Sparkles className="size-2.5" />
                          推荐
                        </span>
                      )}
                    </div>
                    <p className="text-text-secondary mt-0.5 text-[11px]">{kit.tagline}</p>
                  </div>
                  <span className="border-border-medium bg-surface-secondary text-text-secondary shrink-0 rounded-md border px-2 py-0.5 text-[11px] font-medium">
                    {kit.price_tier}档
                  </span>
                </div>

                <div className="mt-2.5 flex items-center gap-1.5">
                  {isPass ? (
                    <span className="inline-flex items-center gap-1 rounded-md bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                      <CheckCircle2 className="size-3" />
                      全项兼容通过
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-md bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                      <AlertTriangle className="size-3" />
                      无硬冲突 · 含临界提示
                    </span>
                  )}
                </div>

                <div className="divide-border-light mt-3 divide-y text-xs">
                  {COMP_ROWS.map(({ key, label }) => {
                    const comp = kit[key];
                    return (
                      <div key={key} className="py-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-text-tertiary shrink-0 text-[11px]">{label}</span>
                          {comp ? (
                            <span className="text-text-primary truncate font-mono text-[11px] font-semibold" title={`${comp.brand} ${comp.model}`}>
                              {comp.model}
                            </span>
                          ) : (
                            <span className="text-text-tertiary text-[11px]">无需外配 / 未收录</span>
                          )}
                        </div>
                        {comp && (
                          <div className="text-text-secondary mt-0.5 flex items-center justify-between gap-2 text-[10px]">
                            <span className="truncate">{comp.brand}</span>
                            <span className="truncate">{comp.key_specs}</span>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {kit.accessories && kit.accessories.length > 0 && (
                  <div className="text-text-secondary mt-2 flex items-center gap-1 text-[11px]">
                    <Wrench className="size-3 shrink-0" />
                    <span className="truncate">
                      联动配套：{kit.accessories.slice(0, 2).map((a) => a.target_model || a.target_raw).join(' / ')}
                    </span>
                  </div>
                )}
              </div>

              {chatContext?.ask && (
                <button
                  type="button"
                  disabled={Boolean(selectedTier)}
                  onClick={() => handleAdopt(kit)}
                  className={cn(
                    'mt-3 w-full rounded-lg px-3 py-2 text-xs font-semibold transition-all',
                    isChosen
                      ? 'bg-emerald-600 text-white'
                      : isRec
                        ? 'bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50'
                        : 'border-border-medium bg-surface-secondary text-text-primary hover:bg-surface-hover border disabled:opacity-50',
                  )}
                >
                  {isChosen ? '已选用，正在生成完整方案...' : `选用${kit.label}生成 01～06 方案`}
                </button>
              )}
            </div>
          );
        })}
      </div>

      {payload.similar_cases.length > 0 && (
        <div className="border-border-light border-t px-4 py-2">
          <button
            type="button"
            onClick={() => setCasesOpen((v) => !v)}
            className="text-text-secondary hover:text-text-primary flex w-full items-center justify-between text-xs font-medium"
          >
            <span className="inline-flex items-center gap-1.5">
              <BookOpen className="size-3.5 text-blue-600 dark:text-blue-400" />
              历史相似已落地参考案例（共命中 {payload.similar_cases.length} 例）
            </span>
            {casesOpen ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
          </button>
          {casesOpen && (
            <div className="mt-2 grid grid-cols-1 gap-2 pb-1 md:grid-cols-3">
              {payload.similar_cases.map((c) => (
                <div key={c.case_id} className="border-border-light bg-surface-primary rounded-lg border p-2.5 text-[11px]">
                  <div className="text-text-primary font-semibold">{c.title}</div>
                  <div className="text-text-tertiary mt-0.5">{c.industry} · {c.workpiece}</div>
                  <p className="text-text-secondary mt-1 line-clamp-3 leading-relaxed">{c.architecture}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
});

VisionKitCompareCard.displayName = 'VisionKitCompareCard';

export default VisionKitCompareCard;
