import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { useMessagePartsHost } from '~/Providers/MessagePartsHostContext';
import { parseVisionImages } from './parse';
import type { ImageReference } from './parse';
import { ImageFailure, readImage, schedule } from './read';

// 仅在同源代理已部署并完成登录联调后启用。
export const visionImagesEnabled =
  typeof document !== 'undefined' &&
  document.head.querySelector('meta[name="vision-images"]')?.getAttribute('content') === 'enabled';

const labels = {
  dimension: '产品尺寸图',
  manual: '手册图片',
  installation: '安装示意图',
  wiring: '接线图',
  optical: '光路图',
  case: '行业案例图',
  other: '相关图片',
};

type Loaded = { url: string; quality: ImageReference['quality'] };

function notes(image: ImageReference, quality?: Loaded['quality']) {
  const qualities = [image.quality, quality];
  return [
    image.shared && '共享图片，不能单凭图片确定唯一型号。',
    image.multiple_specs && '多个规格共用此图，具体规格请另行核对。',
    image.illustrative && '仅作示意，尺寸参数以原始规格资料为准。',
    image.kind === 'case' && '案例插图不能单独证明设备型号或实际采用情况。',
    qualities.includes('low') ? '清晰度较低，仅供参考。' :
      qualities.includes('unknown') && '图片质量尚待核验。',
  ].filter(Boolean).join(' ');
}

function Picture({ image, chat, index, compound }: {
  image: ImageReference;
  chat: string;
  index: number;
  compound: boolean;
}) {
  const [loaded, setLoaded] = useState<Loaded>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const tile = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(typeof IntersectionObserver === 'undefined');
  const title = labels[image.kind] + ' ' + index;

  useEffect(() => {
    if (visible || !tile.current) {
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setVisible(true);
      }
    }, { rootMargin: '240px' });
    observer.observe(tile.current);
    return () => observer.disconnect();
  }, [visible]);

  useEffect(() => {
    if (!visible) {
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let url: string | undefined;
    const cancel = schedule(async () => {
      timer = setTimeout(() => {
        controller.abort();
        setError('图片加载超时，请重试。');
      }, 30000);
      try {
        const result = await readImage(chat, { asset_id: image.asset_id, revision: image.revision }, signal);
        if (!signal.aborted) {
          url = URL.createObjectURL(result.blob);
          setLoaded({ url, quality: result.quality });
        }
      } catch (reason) {
        if (!signal.aborted) {
          setError(reason instanceof ImageFailure ? reason.message : '图片加载失败，请稍后重试。');
        }
      } finally {
        clearTimeout(timer);
      }
    });
    return () => {
      clearTimeout(timer);
      cancel();
      controller.abort();
      if (url) {
        URL.revokeObjectURL(url);
      }
    };
  }, [chat, image.asset_id, image.revision, attempt, visible]);

  const note = notes(image, loaded?.quality);
  return (
    <figure ref={tile} className="m-0 min-w-0 rounded-xl border border-border-light bg-surface-primary p-3">
      <figcaption className="mb-2 flex flex-wrap items-center justify-between gap-1 text-sm">
        <strong>{title}</strong>
        {compound && <span className="text-xs text-text-secondary">适用分项 {image.parts.join('、')}</span>}
      </figcaption>
      {error ? (
        <div role="status" className="py-4 text-sm">
          {error}
          <button type="button" className="ml-2 underline" onClick={() => {
            setError('');
            setLoaded(undefined);
            setAttempt((n) => n + 1);
          }}>重试</button>
        </div>
      ) : loaded ? (
        <>
          <button type="button" className="block w-full cursor-zoom-in rounded-lg bg-white p-2"
            aria-label={'查看大图：' + title} onClick={() => dialog.current?.showModal()}>
            <img src={loaded.url} alt={title} className="m-0 max-h-80 w-full object-contain"
              onError={() => {
                URL.revokeObjectURL(loaded.url);
                setLoaded(undefined);
                setError('图片无法显示，请重试。');
              }} />
            <span className="text-xs text-gray-600">查看大图</span>
          </button>
          <dialog ref={dialog} aria-label={title}
            className="m-auto max-h-[94vh] max-w-[96vw] rounded-xl bg-surface-primary p-3 text-text-primary backdrop:bg-black/60">
            <div className="mb-2 flex items-center justify-between gap-4">
              {title}
              <button type="button" className="rounded-lg border border-border-light px-3 py-1"
                onClick={() => dialog.current?.close()}>关闭</button>
            </div>
            <img src={loaded.url} alt={title + '大图'} className="m-0 max-h-[78vh] max-w-full bg-white object-contain" />
          </dialog>
        </>
      ) : <div role="status" className="py-8 text-center text-sm text-text-secondary">正在加载图片…</div>}
      {note && <p className="mb-0 mt-2 text-xs leading-5 text-text-secondary">{note}</p>}
    </figure>
  );
}

export const VisionImages = memo(function VisionImages({ part }: { part: unknown }) {
  const host = useMessagePartsHost();
  const user = host.useUser();
  const share = host.useShare();
  const { conversationId, messageId, partIndex } = host.useMessage();
  const parsed = useMemo(() => parseVisionImages(part), [part]);
  if (!user?.id?.trim() || share.isSharedConvo || share.shareId || !messageId?.trim() ||
      !conversationId || conversationId === 'new' || !/^[\w-][\w.:@-]{0,127}$/.test(conversationId) ||
      !parsed?.manifest.images.length) {
    return null;
  }
  const { callId, manifest } = parsed;
  const scope = JSON.stringify([user.id, conversationId, messageId, partIndex, callId, manifest]);
  return (
    <section key={scope} aria-label="检索图片" className="not-prose my-3 min-w-0 text-text-primary">
      <div className="mb-2 text-sm font-medium">检索图片 · {manifest.images.length} 张</div>
      <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(min(100%,16rem),1fr))' }}>
        {manifest.images.map((image, i) => (
          <Picture key={JSON.stringify([image.asset_id, image.revision])}
            image={image} index={i + 1} chat={conversationId} compound={manifest.parts.length > 1} />
        ))}
      </div>
    </section>
  );
});
