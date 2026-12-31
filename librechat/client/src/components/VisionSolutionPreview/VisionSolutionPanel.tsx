import { useLocalize } from '~/hooks';
import QuoteDetails from './QuoteDetails';
import { ExportButton, ExportPreview } from './ProtectedExport';
import { memo, useState } from 'react';
import { useAtom } from 'jotai';
import {
  Code2,
  Download,
  ExternalLink,
  FileDown,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  X,
} from 'lucide-react';
import {
  activeVisionSolutionAtom,
  downloadInlinePreview,
  openInlinePreviewInNewTab,
} from './state';

const VisionSolutionPanel = memo(() => {
  const localize = useLocalize();
  const [solution, setSolution] = useAtom(activeVisionSolutionAtom);
  const [reloadKey, setReloadKey] = useState(0);

  if (!solution) {
    return null;
  }

  const isInline = solution.kind !== 'solution';
  const isSvg = solution.kind === 'svg';

  const PreviewIcon = { solution: FileText, svg: ImageIcon, html: Code2 }[solution.kind];
  const timestamp = solution.generated_at ? ' · ' + solution.generated_at : '';
  const subtitle = isInline
    ? solution.kind.toUpperCase() + ' 实时预览'
    : '离线方案书实时预览' + timestamp;

  return (
    <div
      className="border-border-medium bg-surface-primary flex h-full w-full flex-col overflow-hidden border-l"
      data-testid="vision-solution-panel"
    >
      <div className="border-border-medium bg-surface-secondary/70 flex shrink-0 items-center justify-between gap-2 border-b px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <div className="bg-link/10 text-link flex size-7 shrink-0 items-center justify-center rounded-md">
            <PreviewIcon className="size-4" />
          </div>
          <div className="min-w-0">
            <h2 className="text-text-primary truncate text-sm font-semibold" title={solution.title}>
              {solution.title}
            </h2>
            <p className="text-text-secondary text-2xs truncate">{subtitle}</p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {solution.exportWarning && (
            <span role="status" className="text-xs">
              {solution.exportWarning}
            </span>
          )}
          {!isInline && solution.pptx_url && (
            <ExportButton
              href={solution.pptx_url}
              title="下载 PPT 方案书 (.pptx)"
              className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors"
            >
              <FileDown className="size-3.5" />
              <span className="hidden sm:inline">PPT</span>
            </ExportButton>
          )}
          {!isInline && solution.docx_url && (
            <ExportButton
              href={solution.docx_url}
              title="下载 Word 方案书 (.docx)"
              className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors"
            >
              <FileDown className="size-3.5" />
              <span className="hidden sm:inline">{localize('com_vision_word_name')}</span>
            </ExportButton>
          )}

          {!isInline && solution.xlsx_url && (
            <ExportButton
              href={solution.xlsx_url}
              title="下载 Excel BOM 表 (.xlsx)"
              className="border-status-success/30 bg-status-success/10 text-status-success hover:bg-status-success/20 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors"
            >
              <FileSpreadsheet className="size-3.5" />
              <span className="hidden sm:inline">BOM</span>
            </ExportButton>
          )}

          {isInline && (
            <button
              type="button"
              onClick={() => downloadInlinePreview(solution)}
              title={isSvg ? '下载 SVG (.svg)' : '下载 HTML (.html)'}
              className="border-link/30 bg-link/10 text-link hover:bg-link/20 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors"
            >
              <Download className="size-3.5" />
              <span className="hidden sm:inline">{isSvg ? 'SVG' : 'HTML'}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => setReloadKey((count) => count + 1)}
            title="刷新预览"
            aria-label="刷新预览"
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex size-7 items-center justify-center rounded-md transition-colors"
          >
            <RefreshCw className="size-3.5" />
          </button>

          {!isInline && solution.html_url ? (
            <ExportButton
              href={solution.html_url}
              title="下载 HTML 方案书"
              aria-label="下载 HTML 方案书"
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex size-7 items-center justify-center rounded-md transition-colors"
            >
              <ExternalLink className="size-3.5" />
            </ExportButton>
          ) : (
            <button
              type="button"
              onClick={() => openInlinePreviewInNewTab(solution)}
              title="在新窗口中打开预览"
              aria-label="在新窗口中打开预览"
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex size-7 items-center justify-center rounded-md transition-colors"
            >
              <ExternalLink className="size-3.5" />
            </button>
          )}

          <button
            type="button"
            onClick={() => setSolution(null)}
            title="关闭右侧预览栏"
            aria-label="关闭右侧预览栏"
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex size-7 items-center justify-center rounded-md transition-colors"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      {!isInline && <QuoteDetails file={solution.html_url} />}
      <div className="relative flex-1 overflow-hidden bg-white">
        {isInline && solution.inlineHtml ? (
          <iframe
            key={`${solution.id}-${reloadKey}`}
            srcDoc={solution.inlineHtml}
            title={solution.title}
            sandbox="allow-scripts"
            className="h-full w-full border-0 bg-white"
          />
        ) : (
          <ExportPreview
            key={`${solution.html_url}-${reloadKey}`}
            src={solution.html_url}
            title={solution.title}
          />
        )}
      </div>
    </div>
  );
});

VisionSolutionPanel.displayName = 'VisionSolutionPanel';

export default VisionSolutionPanel;
