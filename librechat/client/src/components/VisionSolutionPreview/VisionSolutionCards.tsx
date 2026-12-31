import { useLocalize } from '~/hooks';
import { ExportButton } from './ProtectedExport';
import VisionSolutionFeedbackBar from './VisionSolutionFeedbackBar';
import { memo, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useAtom } from 'jotai';
import {
  CheckCircle2,
  Code2,
  Download,
  ExternalLink,
  FileDown,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  PanelRightOpen,
  Plus,
} from 'lucide-react';
import type { TMessageContentParts } from 'librechat-data-provider';
import { ChatContext } from '~/Providers';
import {
  activeVisionSolutionAtom,
  downloadInlinePreview,
  extractVisionSolutions,
  openInlinePreviewInNewTab,
  type VisionSolutionExport,
} from './state';
import { cn } from '~/utils';

interface VisionSolutionCardsProps {
  restored?: boolean;
  content?: Array<TMessageContentParts | undefined>;
  isSubmitting?: boolean;
  conversationId?: string | null;
}

const ON_DEMAND_FORMATS: Array<{ key: 'pptx' | 'docx' | 'xlsx'; field: 'pptx_url' | 'docx_url' | 'xlsx_url'; label: string }> = [
  { key: 'pptx', field: 'pptx_url', label: '生成 PPT' },
  { key: 'docx', field: 'docx_url', label: '生成 Word' },
  { key: 'xlsx', field: 'xlsx_url', label: '生成 Excel BOM' },
];

const VisionSolutionCardItem = memo(
  ({
    solution,
    isActive,
    onPreview,
  }: {
    solution: VisionSolutionExport;
    isActive: boolean;
    onPreview: (sol: VisionSolutionExport) => void;
  }) => {
    const isInline = solution.kind !== 'solution';
    const isSvg = solution.kind === 'svg';
    const canPreview = isInline || Boolean(solution.html_url);
    const chatContext = useContext(ChatContext);
    const [requestedKeys, setRequestedKeys] = useState<string[]>([]);

    const localize = useLocalize();
    const PreviewIcon = { solution: FileText, svg: ImageIcon, html: Code2 }[solution.kind];
    const badgeText = isInline ? solution.kind.toUpperCase() + ' 实时可预览' : '方案已生成';
    const previewLabel = isInline ? '右侧实时预览' : '右侧预览方案书';
    const timestamp = solution.generated_at ? ' · ' + solution.generated_at : '';
    const subtitle = isInline
      ? '支持右侧实时预览与本地下载'
      : (canPreview ? '支持右侧预览，可按需导出其他格式文件' : '已按需生成所选交付文件') + timestamp;

    const missingExtras = useMemo(
      () => (isInline ? [] : ON_DEMAND_FORMATS.filter((item) => !solution[item.field])),
      [isInline, solution],
    );

    const handleRequestFormat = useCallback(
      (fmt: 'pptx' | 'docx' | 'xlsx', label: string) => {
        if (!chatContext?.ask || requestedKeys.includes(fmt)) {
          return;
        }
        const prompt = `请基于上述已确认方案「${solution.title}」，仅补充导出 ${label.replace('生成 ', '')}（调用 render_and_export_solution 时 formats 仅传 ["${fmt}"]）。`;
        if (chatContext.ask({ text: prompt }) !== false) {
          setRequestedKeys((prev) => [...prev, fmt]);
        }
      },
      [chatContext, requestedKeys, solution.title],
    );

    return (
      <div
        className={cn(
          'mt-3 rounded-xl border p-3.5 transition-all',
          isActive
            ? 'border-blue-500/50 bg-blue-500/[0.06] ring-1 ring-blue-500/20 shadow-sm'
            : 'border-border-medium bg-surface-secondary/70 hover:border-border-heavy',
        )}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex min-w-0 items-start gap-2.5">
            <div className="bg-link/10 text-link mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-lg">
              <PreviewIcon className="size-4.5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-text-primary truncate text-sm font-semibold">
                  {solution.title}
                </span>
                <span className="bg-status-success/10 text-2xs text-status-success inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-medium">
                  <CheckCircle2 className="size-3" />
                  {badgeText}
                </span>
              </div>
              <p className="text-text-secondary mt-0.5 text-xs">{subtitle}</p>
            </div>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {canPreview && (
            <button
              type="button"
              onClick={() => onPreview(solution)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors',
                isActive
                  ? 'bg-surface-inverted text-text-inverted hover:opacity-90'
                  : 'border-border-medium bg-surface-primary text-text-primary hover:bg-surface-hover border',
              )}
            >
              <PanelRightOpen className="size-3.5" />
              {isActive ? '正在右侧预览' : previewLabel}
            </button>
          )}

          {solution.exportWarning && (
            <span role="status" className="text-xs">
              {solution.exportWarning}
            </span>
          )}
          {!isInline && solution.pptx_url && (
            <ExportButton
              href={solution.pptx_url}
              className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
            >
              <FileDown className="size-3.5" />
              {localize('com_vision_ppt')}
            </ExportButton>
          )}
          {!isInline && solution.docx_url && (
            <ExportButton
              href={solution.docx_url}
              className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
            >
              <FileDown className="size-3.5" />
              {localize('com_vision_word')}
            </ExportButton>
          )}

          {!isInline && solution.xlsx_url && (
            <ExportButton
              href={solution.xlsx_url}
              className="border-status-success/30 bg-status-success/10 text-status-success hover:bg-status-success/20 inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
            >
              <FileSpreadsheet className="size-3.5" />
              {localize('com_vision_bom')}
            </ExportButton>
          )}

          {!isInline && solution.html_url && (
            <ExportButton
              href={solution.html_url}
              className="border-border-medium bg-surface-primary text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
            >
              <ExternalLink className="size-3.5" />
              {localize('com_vision_html')}
            </ExportButton>
          )}

          {isInline && (
            <>
              <button
                type="button"
                onClick={() => downloadInlinePreview(solution)}
                className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
              >
                <Download className="size-3.5" />
                {isSvg ? '下载 SVG (.svg)' : '下载 HTML (.html)'}
              </button>
              <button
                type="button"
                onClick={() => openInlinePreviewInNewTab(solution)}
                className="border-border-medium bg-surface-primary text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
              >
                <ExternalLink className="size-3.5" />
                {localize('com_vision_open')}
              </button>
            </>
          )}
        </div>

        {!isInline && missingExtras.length > 0 && chatContext?.ask && (
          <div className="border-border-light mt-2.5 flex flex-wrap items-center gap-1.5 border-t pt-2.5">
            <span className="text-text-tertiary text-[11px]">按需补充导出：</span>
            {missingExtras.map((item) => {
              const sent = requestedKeys.includes(item.key);
              return (
                <button
                  key={item.key}
                  type="button"
                  disabled={sent}
                  onClick={() => handleRequestFormat(item.key, item.label)}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors',
                    sent
                      ? 'border-border-light bg-surface-primary text-text-tertiary cursor-default'
                      : 'border-border-medium bg-surface-primary text-text-secondary hover:border-link hover:text-link',
                  )}
                >
                  <Plus className="size-3" />
                  {sent ? `已请求${item.label}` : item.label}
                </button>
              );
            })}
          </div>
        )}

        {!isInline && (
          <VisionSolutionFeedbackBar
            solutionTitle={solution.title}
            conversationId={solution.conversationId}
          />
        )}
      </div>
    );
  },
);

VisionSolutionCardItem.displayName = 'VisionSolutionCardItem';

/** 记录最近处于流式生成中的会话时间戳，防止 final 事件导致消息重挂载时漏掉自动弹出右侧预览 */
const RECENT_SUBMIT_TTL_MS = 6000;
const recentSubmitByConvo = new Map<string, number>();
const autoOpenedIds = new Set<string>();

function isRecentlySubmitting(conversationId?: string | null): boolean {
  const key = conversationId || 'new';
  const last = recentSubmitByConvo.get(key) ?? recentSubmitByConvo.get('new');
  return last != null && Date.now() - last <= RECENT_SUBMIT_TTL_MS;
}

const VisionSolutionCards = memo(
  ({ content, isSubmitting = false, conversationId, restored }: VisionSolutionCardsProps) => {
    const [activeSolution, setActiveSolution] = useAtom(activeVisionSolutionAtom);
    const solutions = useMemo(
      () => extractVisionSolutions(content, conversationId),
      [content, conversationId],
    );

    const seenIdsRef = useRef<Set<string> | null>(null);
    const wasSubmittingRef = useRef<boolean>(isSubmitting);

    useEffect(() => {
      if (restored) {
        return;
      }
      const convoKey = conversationId || 'new';
      if (isSubmitting) {
        recentSubmitByConvo.set(convoKey, Date.now());
      }

      const liveTurn =
        isSubmitting || wasSubmittingRef.current || isRecentlySubmitting(conversationId);

      if (seenIdsRef.current === null) {
        seenIdsRef.current = new Set(solutions.map((item) => item.id));
        const previewable = solutions.filter((item) => item.kind !== 'solution' || Boolean(item.html_url));
        if (liveTurn && previewable.length > 0) {
          const latest = previewable[previewable.length - 1];
          if (!autoOpenedIds.has(latest.id)) {
            autoOpenedIds.add(latest.id);
            setActiveSolution(latest);
          }
        }
        wasSubmittingRef.current = isSubmitting;
        return;
      }

      const newlyArrived = solutions.filter((item) => !seenIdsRef.current?.has(item.id));
      for (const item of newlyArrived) {
        seenIdsRef.current.add(item.id);
      }

      const newlyPreviewable = newlyArrived.filter(
        (item) => item.kind !== 'solution' || Boolean(item.html_url),
      );
      if (newlyPreviewable.length > 0 && liveTurn) {
        const latest = newlyPreviewable[newlyPreviewable.length - 1];
        if (!autoOpenedIds.has(latest.id)) {
          autoOpenedIds.add(latest.id);
          setActiveSolution(latest);
        }
      }

      wasSubmittingRef.current = isSubmitting;
    }, [solutions, isSubmitting, conversationId, setActiveSolution, restored]);

    if (solutions.length === 0) {
      return null;
    }

    return (
      <div className="my-2 flex flex-col gap-2" data-testid="vision-solution-cards">
        {solutions.map((solution) => (
          <VisionSolutionCardItem
            key={solution.id}
            solution={solution}
            isActive={activeSolution?.id === solution.id}
            onPreview={setActiveSolution}
          />
        ))}
      </div>
    );
  },
);

VisionSolutionCards.displayName = 'VisionSolutionCards';

export default VisionSolutionCards;
