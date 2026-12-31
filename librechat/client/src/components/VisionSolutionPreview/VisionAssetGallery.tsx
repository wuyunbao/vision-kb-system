import { memo, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, BookOpen, Image as ImageIcon, Maximize2, X } from 'lucide-react';
import { ContentTypes } from 'librechat-data-provider';
import type { Agents, TMessageContentParts } from 'librechat-data-provider';
import { useAuthContext } from '~/hooks';
import { parseToolOutput } from './state';

interface VisualAssetItem {
  asset_id: string;
  caption: string;
  brand?: string;
  model?: string;
  notice?: string;
  image_url: string;
  width_px?: number;
  height_px?: number;
}

interface RiskAlertItem {
  model: string;
  quality: string;
  advice: string;
}

interface RagReferenceItem {
  reference_id: string;
  file_path: string;
  snippet?: string;
}

function extractVisualsAndRefs(content?: Array<TMessageContentParts | undefined>): {
  assets: VisualAssetItem[];
  risks: RiskAlertItem[];
  refs: RagReferenceItem[];
} {
  const assets: VisualAssetItem[] = [];
  const risks: RiskAlertItem[] = [];
  const refs: RagReferenceItem[] = [];
  const seenAssets = new Set<string>();
  const seenRefs = new Set<string>();

  for (const part of content ?? []) {
    if (!part || part.type !== ContentTypes.TOOL_CALL) continue;
    const tc = part[ContentTypes.TOOL_CALL] as (Agents.ToolCall & { output?: unknown }) | undefined;
    const name = tc?.name ?? '';
    const data = parseToolOutput(tc?.output);
    if (!data) continue;

    if (name.includes('search_visual_assets')) {
      const rawAssets = Array.isArray(data.assets) ? data.assets : [];
      for (const item of rawAssets) {
        if (!item || typeof item !== 'object') continue;
        const obj = item as Record<string, unknown>;
        const aid = String(obj.asset_id || '');
        const url = '/api/v1/vision/assets/' + encodeURIComponent(aid);
        if (!aid || !url || seenAssets.has(aid) || obj.file_available === false) continue;
        seenAssets.add(aid);
        assets.push({
          asset_id: aid,
          caption: String(obj.caption || obj.model || '厂商尺寸图'),
          brand: obj.brand ? String(obj.brand) : undefined,
          model: obj.model ? String(obj.model) : undefined,
          notice: obj.notice ? String(obj.notice) : undefined,
          image_url: url,
          width_px: typeof obj.width_px === 'number' ? obj.width_px : undefined,
          height_px: typeof obj.height_px === 'number' ? obj.height_px : undefined,
        });
      }
      const rawRisks = Array.isArray(data.risk_alerts) ? data.risk_alerts : [];
      for (const r of rawRisks) {
        if (r && typeof r === 'object') {
          const ro = r as Record<string, unknown>;
          risks.push({
            model: String(ro.model || ''),
            quality: String(ro.quality || ''),
            advice: String(ro.advice || ''),
          });
        }
      }
    }

    if (name.includes('search_knowledge_graph') && Array.isArray(data.references)) {
      for (const ref of data.references) {
        if (!ref || typeof ref !== 'object') continue;
        const ro = ref as Record<string, unknown>;
        const fp = String(ro.file_path || '').trim();
        if (!fp || seenRefs.has(fp)) continue;
        seenRefs.add(fp);
        refs.push({
          reference_id: String(ro.reference_id || refs.length + 1),
          file_path: fp,
          snippet: ro.snippet ? String(ro.snippet) : undefined,
        });
      }
    }
  }
  return { assets: assets.slice(0, 6), risks: risks.slice(0, 4), refs: refs.slice(0, 8) };
}

const AuthAssetImage = memo(
  ({
    asset,
    token,
    onZoom,
  }: {
    asset: VisualAssetItem;
    token: string | undefined;
    onZoom: (src: string, asset: VisualAssetItem) => void;
  }) => {
    const [blobUrl, setBlobUrl] = useState<string | null>(null);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
      if (!token || !asset.image_url) return;
      let active = true;
      let objectUrl = '';
      void fetch(asset.image_url, { headers: { Authorization: `Bearer ${token}` } })
        .then((res) => (res.ok ? res.blob() : Promise.reject(new Error('HTTP ' + res.status))))
        .then((blob) => {
          if (!active) return;
          objectUrl = URL.createObjectURL(blob);
          setBlobUrl(objectUrl);
        })
        .catch(() => {
          if (active) setFailed(true);
        });
      return () => {
        active = false;
        if (objectUrl) URL.revokeObjectURL(objectUrl);
      };
    }, [asset.image_url, token]);

    if (failed) return null;

    return (
      <div className="border-border-light bg-surface-primary flex flex-col overflow-hidden rounded-lg border">
        <div className="bg-surface-secondary relative flex h-32 items-center justify-center overflow-hidden p-1.5">
          {blobUrl ? (
            <>
              <img
                src={blobUrl}
                alt={asset.caption}
                className="max-h-full max-w-full cursor-pointer object-contain"
                onClick={() => onZoom(blobUrl, asset)}
              />
              <button
                type="button"
                aria-label="放大查看尺寸图"
                onClick={() => onZoom(blobUrl, asset)}
                className="bg-surface-primary/80 text-text-primary hover:bg-surface-hover absolute top-1.5 right-1.5 rounded-md p-1 shadow-xs"
              >
                <Maximize2 className="size-3" />
              </button>
            </>
          ) : (
            <span className="text-text-tertiary text-[11px]">加载尺寸图中...</span>
          )}
        </div>
        <div className="px-2.5 py-1.5">
          <div className="text-text-primary truncate text-xs font-medium" title={asset.caption}>
            {asset.caption}
          </div>
          {asset.notice && (
            <div className="mt-0.5 text-[10px] text-amber-600 dark:text-amber-400">
              {asset.notice}
            </div>
          )}
        </div>
      </div>
    );
  },
);
AuthAssetImage.displayName = 'AuthAssetImage';

const VisionAssetGallery = memo(({ content }: { content?: Array<TMessageContentParts | undefined> }) => {
  const { token } = useAuthContext();
  const { assets, risks, refs } = useMemo(() => extractVisualsAndRefs(content), [content]);
  const [zoomed, setZoomed] = useState<{ src: string; asset: VisualAssetItem } | null>(null);

  if (assets.length === 0 && risks.length === 0 && refs.length === 0) {
    return null;
  }

  return (
    <div className="mt-2.5 flex flex-col gap-2" data-testid="vision-asset-gallery">
      {assets.length > 0 && (
        <div className="border-border-medium bg-surface-secondary/60 rounded-xl border p-3">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold">
            <ImageIcon className="text-link size-3.5" />
            <span>匹配的官方尺寸图 / 案例样图（{assets.length} 张）</span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {assets.map((item) => (
              <AuthAssetImage
                key={item.asset_id}
                asset={item}
                token={token}
                onZoom={(src, a) => setZoomed({ src, asset: a })}
              />
            ))}
          </div>
        </div>
      )}

      {risks.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
          <div className="mb-1 flex items-center gap-1.5 font-semibold">
            <AlertTriangle className="size-3.5" />
            <span>图表风险提示（严禁据图猜测尺寸）</span>
          </div>
          {risks.map((r, i) => (
            <div key={i} className="text-[11px]">
              · {r.model}：{r.advice}
            </div>
          ))}
        </div>
      )}

      {refs.length > 0 && (
        <div className="border-border-light bg-surface-secondary/40 rounded-xl border px-3 py-2 text-xs">
          <div className="text-text-secondary mb-1 flex items-center gap-1.5 text-[11px] font-medium">
            <BookOpen className="size-3.5" />
            <span>知识图谱引用出处</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {refs.map((ref) => (
              <span
                key={ref.file_path}
                title={ref.snippet || ref.file_path}
                className="border-border-light bg-surface-primary text-text-secondary rounded-md border px-2 py-0.5 text-[11px]"
              >
                [{ref.reference_id}] {ref.file_path}
              </span>
            ))}
          </div>
        </div>
      )}

      {zoomed && (
        <div
          className="fixed inset-0 z-[220] flex items-center justify-center bg-black/75 p-4"
          onClick={() => setZoomed(null)}
        >
          <div
            className="bg-surface-dialog border-border-medium relative max-h-[90vh] max-w-4xl overflow-auto rounded-2xl border p-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-2 flex items-center justify-between gap-4">
              <div className="text-text-primary text-sm font-semibold">{zoomed.asset.caption}</div>
              <button
                type="button"
                aria-label="关闭预览"
                onClick={() => setZoomed(null)}
                className="text-text-secondary hover:bg-surface-hover rounded-lg p-1"
              >
                <X className="size-4" />
              </button>
            </div>
            <img src={zoomed.src} alt={zoomed.asset.caption} className="max-h-[75vh] w-auto rounded-lg bg-white" />
            {zoomed.asset.notice && (
              <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">{zoomed.asset.notice}</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
});

VisionAssetGallery.displayName = 'VisionAssetGallery';

export default VisionAssetGallery;
