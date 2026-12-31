import { atom } from 'jotai';
import { ContentTypes } from 'librechat-data-provider';
import type { Agents, TMessageContentParts } from 'librechat-data-provider';

export type VisionPreviewKind = 'solution' | 'svg' | 'html';

export interface VisionSolutionExport {
  id: string;
  kind: VisionPreviewKind;
  title: string;
  generated_at?: string;
  /** MCP 导出的离线方案书 URL（kind === 'solution' 时使用） */
  html_url?: string;
  docx_url?: string;
  xlsx_url?: string;
  pptx_url?: string;
  exportWarning?: string;
  /** 模型直接输出的 SVG / HTML 源码，用于 iframe srcDoc 实时渲染 */
  inlineHtml?: string;
  /** 原始源码（用于 SVG / HTML 一键本地下载） */
  rawSource?: string;
  conversationId?: string | null;
}

/** 当前在右侧预览栏展示的方案书或 SVG/HTML 预览（null 表示收起右侧预览栏） */
export const activeVisionSolutionAtom = atom<VisionSolutionExport | null>(null);

/** 仅接受正式导出路径。绝对链接也只取路径，不能决定携带凭据的目标站点。 */
export function exportPath(url: string): string {
  try {
    const parsed = url.startsWith('/') ? null : new URL(url);
    if (parsed && !['http:', 'https:'].includes(parsed.protocol)) {
      return '';
    }
    const path = parsed?.pathname ?? url;
    return /^\/exports\/[\w-]+\.(html|docx|xlsx|pptx)$/.test(path) ? path : '';
  } catch {
    return '';
  }
}

/**
 * 若后端导出的链接使用 localhost / 127.0.0.1，但浏览器正通过局域网 HOST_IP 访问，
 * 自动将链接主机名对齐到当前页面主机名，确保内网终端均可直接预览与下载。
 */
export function normalizeExportUrl(rawUrl?: string): string {
  if (!rawUrl || typeof rawUrl !== 'string') {
    return '';
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return '';
  }
  if (typeof window === 'undefined') {
    return trimmed;
  }
  try {
    const parsed = new URL(trimmed, window.location.origin);
    const currentHost = window.location.hostname;
    if (
      (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1') &&
      currentHost &&
      currentHost !== 'localhost' &&
      currentHost !== '127.0.0.1'
    ) {
      parsed.hostname = currentHost;
      return parsed.toString();
    }
    return parsed.toString();
  } catch {
    return trimmed;
  }
}

function checkedExport(value: unknown, suffix: string): string {
  if (typeof value !== 'string' || !exportPath(value.trim()).endsWith(suffix)) {
    return '';
  }
  return normalizeExportUrl(value);
}

function stableHash(input: string): string {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i++) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(36);
}

function wrapSvgForPreview(svgCode: string, title: string): string {
  const safeTitle = title.replace(/[<>&"]/g, '');
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${safeTitle}</title>
<style>
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    min-height: 100vh;
    background: #f8fafc;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: auto;
  }
  .stage {
    width: 100%;
    min-height: 100vh;
    padding: 20px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  svg {
    max-width: 100%;
    max-height: calc(100vh - 40px);
    width: auto;
    height: auto;
    border-radius: 12px;
    background: #ffffff;
    box-shadow: 0 4px 20px rgba(15, 23, 42, 0.08);
  }
</style>
</head>
<body>
  <div class="stage">${svgCode}</div>
</body>
</html>`;
}

function extractSvgTitle(svgCode: string): string {
  const titleMatch = svgCode.match(/<title[^>]*>([^<]{1,60})<\/title>/i);
  if (titleMatch?.[1]?.trim()) {
    return titleMatch[1].trim();
  }
  const ariaMatch = svgCode.match(/aria-label=["']([^"']{1,60})["']/i);
  if (ariaMatch?.[1]?.trim()) {
    return ariaMatch[1].trim();
  }
  return 'SVG 矢量图形预览';
}

function extractHtmlTitle(htmlCode: string): string {
  const titleMatch = htmlCode.match(/<title[^>]*>([^<]{1,60})<\/title>/i);
  if (titleMatch?.[1]?.trim()) {
    return titleMatch[1].trim();
  }
  return 'HTML 页面预览';
}

export function parseToolOutput(rawOutput: unknown): Record<string, unknown> | null {
  if (!rawOutput) {
    return null;
  }
  if (typeof rawOutput === 'string') {
    const trimmed = rawOutput.trim();
    if (!trimmed) {
      return null;
    }
    try {
      const parsed = JSON.parse(trimmed);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>;
      }
      if (Array.isArray(parsed)) {
        return parseToolOutput(parsed);
      }
    } catch {
      return null;
    }
    return null;
  }
  if (Array.isArray(rawOutput)) {
    for (const item of rawOutput) {
      if (item && typeof item === 'object' && 'text' in item) {
        const nested = parseToolOutput((item as { text?: unknown }).text);
        if (nested) {
          return nested;
        }
      }
    }
    return null;
  }
  if (typeof rawOutput === 'object') {
    return rawOutput as Record<string, unknown>;
  }
  return null;
}

function getPartText(part: TMessageContentParts): string {
  if (part.type !== ContentTypes.TEXT) {
    return '';
  }
  const raw = (part as { text?: string | { value?: string } }).text;
  if (typeof raw === 'string') {
    return raw;
  }
  if (raw && typeof raw === 'object' && typeof raw.value === 'string') {
    return raw.value;
  }
  return '';
}

function extractInlineCodePreviews(
  content: Array<TMessageContentParts | undefined>,
  conversationId?: string | null,
): VisionSolutionExport[] {
  const results: VisionSolutionExport[] = [];
  const seen = new Set<string>();
  const fenceRegex = /```(svg|xml|html)\s*\r?\n([\s\S]*?)```/gi;

  for (const part of content) {
    if (!part || part.type !== ContentTypes.TEXT) {
      continue;
    }
    const rawText = getPartText(part);
    if (!rawText || !rawText.includes('```')) {
      continue;
    }
    // 跳过原生 :::artifact 块，避免与 LibreChat 原生 Artifacts 重复渲染
    const sanitized = rawText.replace(/:::artifact\{[\s\S]*?:::/g, '');

    let match: RegExpExecArray | null;
    fenceRegex.lastIndex = 0;
    while ((match = fenceRegex.exec(sanitized)) !== null) {
      const lang = (match[1] || '').toLowerCase();
      const body = (match[2] || '').trim();
      if (!body) {
        continue;
      }

      const isSvg =
        (lang === 'svg' || lang === 'xml') && /<svg[\s>]/i.test(body) && /<\/svg>/i.test(body);

      const isStandaloneHtml =
        lang === 'html' &&
        body.length >= 120 &&
        /(<!doctype\s+html|<html[\s>]|<style[\s>]|<svg[\s>]|<canvas[\s>]|<table[\s>])/i.test(body);

      if (!isSvg && !isStandaloneHtml) {
        continue;
      }

      const kind: VisionPreviewKind = isSvg ? 'svg' : 'html';
      const id = `inline-${kind}-${stableHash(body)}`;
      if (seen.has(id)) {
        continue;
      }
      seen.add(id);

      const title = isSvg ? extractSvgTitle(body) : extractHtmlTitle(body);
      results.push({
        id,
        kind,
        title,
        inlineHtml: isSvg ? wrapSvgForPreview(body, title) : body,
        rawSource: body,
        conversationId: conversationId ?? null,
      });
    }
  }

  return results;
}

/**
 * 从单条消息的 content parts 中提取：
 * 1. 所有成功的 MCP render_and_export_solution 离线方案书（HTML/Word/Excel）；
 * 2. 模型直接输出的普通 ```svg / ```html 代码块（兜底自动实时渲染，无需依赖 :::artifact 标签）。
 */
export function extractVisionSolutions(
  content?: Array<TMessageContentParts | undefined>,
  conversationId?: string | null,
): VisionSolutionExport[] {
  if (!Array.isArray(content) || content.length === 0) {
    return [];
  }
  const seenUrls = new Set<string>();
  const latestSolutionByTitle = new Map<string, VisionSolutionExport>();

  for (const part of content) {
    if (!part || part.type !== ContentTypes.TOOL_CALL) {
      continue;
    }
    const toolCall = part[ContentTypes.TOOL_CALL] as
      | (Agents.ToolCall & { output?: unknown })
      | undefined;
    const toolName = toolCall?.name ?? '';
    if (!toolName.includes('render_and_export_solution')) {
      continue;
    }
    const data = parseToolOutput(toolCall?.output);
    if (!data || (data.status !== 'ok' && data.status !== 'partial')) {
      continue;
    }
    const htmlUrl = checkedExport(data.html_url, '.html');
    const docxUrl = checkedExport(data.docx_url, '.docx');
    const pptxUrl = checkedExport(data.pptx_url, '.pptx');
    const xlsxUrl = checkedExport(data.xlsx_url, '.xlsx');
    const primaryKey = htmlUrl || pptxUrl || docxUrl || xlsxUrl;
    if (!primaryKey || seenUrls.has(primaryKey)) {
      continue;
    }
    seenUrls.add(primaryKey);

    const nestedSolution =
      data.solution && typeof data.solution === 'object'
        ? (data.solution as Record<string, unknown>)
        : null;
    const rawTitle =
      (typeof data.title === 'string' && data.title.trim()) ||
      (nestedSolution && typeof nestedSolution.title === 'string' && nestedSolution.title.trim()) ||
      '机器视觉选型方案书';

    // 同条消息内若模型重复导出同名方案，仅保留最新一份，避免出现重复双卡片
    latestSolutionByTitle.set(rawTitle, {
      id: toolCall?.id || primaryKey,
      kind: 'solution',
      title: rawTitle,
      generated_at: typeof data.generated_at === 'string' ? data.generated_at : undefined,
      html_url: htmlUrl || undefined,
      docx_url: docxUrl || undefined,
      pptx_url: pptxUrl || undefined,
      exportWarning: data.status === 'partial' ? String(data.message ?? 'PPT 生成失败') : undefined,
      xlsx_url: xlsxUrl || undefined,
      conversationId: conversationId ?? null,
    });
  }

  const results: VisionSolutionExport[] = Array.from(latestSolutionByTitle.values());

  for (const inlinePreview of extractInlineCodePreviews(content, conversationId)) {
    results.push(inlinePreview);
  }

  return results;
}

export function downloadInlinePreview(solution: VisionSolutionExport): void {
  const source = solution.rawSource ?? solution.inlineHtml;
  if (!source || typeof window === 'undefined') {
    return;
  }
  const isSvg = solution.kind === 'svg';
  const mime = isSvg ? 'image/svg+xml;charset=utf-8' : 'text/html;charset=utf-8';
  const ext = isSvg ? 'svg' : 'html';
  const safeName = (solution.title || 'preview').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 48);
  const blob = new Blob([source], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${safeName}.${ext}`;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function openInlinePreviewInNewTab(solution: VisionSolutionExport): void {
  const html = solution.inlineHtml;
  if (!html || typeof window === 'undefined') {
    return;
  }
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  window.open(url, '_blank', 'noopener,noreferrer');
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
