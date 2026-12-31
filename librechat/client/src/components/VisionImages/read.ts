import { apiBaseUrl, request } from 'librechat-data-provider';
import type { ImageReference } from './parse';

const limit = 16 * 1024 * 1024;
const messages: Record<string, string> = {
  login_required: '请重新登录后查看图片。',
  conversation_unavailable: '会话暂不可用，请在会话保存后重试。',
  access_denied: '无法确认会话访问权限。',
  image_denied: '图片无权访问或版本已失效。',
  image_unavailable: '图片暂不可用，请稍后重试。',
  identity_invalid: '暂时无法核验登录用户或会话。',
  chat_unavailable: '聊天服务暂不可用。',
  service_auth: '图片服务暂不可用。',
  confirmation_failed: '无法确认图片授权。',
  invalid_image: '图片格式无效或超出大小限制。',
  timeout: '图片加载超时，请重试。',
  internal: '图片加载失败，请稍后重试。',
};

export class ImageFailure extends Error {
  constructor(code: string) {
    super(Object.prototype.hasOwnProperty.call(messages, code) ? messages[code] : messages.internal);
  }
}

async function bounded(response: Response, max: number): Promise<Uint8Array<ArrayBuffer>[]> {
  const size = Number(response.headers.get('content-length'));
  const reader = response.body?.getReader();
  if (!reader) {
    throw new ImageFailure('invalid_image');
  }
  const chunks: Uint8Array<ArrayBuffer>[] = [];
  let total = 0;
  try {
    if (size > max) {
      throw new ImageFailure('invalid_image');
    }
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      total += value.length;
      if (total > max) {
        throw new ImageFailure('invalid_image');
      }
      chunks.push(new Uint8Array(value));
    }
    if (!total) {
      throw new ImageFailure('invalid_image');
    }
    return chunks;
  } finally {
    void reader.cancel().catch(() => undefined);
  }
}

async function failure(response: Response): Promise<ImageFailure> {
  if (response.status === 401) {
    return new ImageFailure('login_required');
  }
  try {
    const bytes = await bounded(response, 4096);
    const body = JSON.parse(bytes.map((b) => String.fromCharCode(...b)).join(''));
    return new ImageFailure(typeof body?.error_code === 'string' ? body.error_code : 'internal');
  } catch {
    return new ImageFailure('image_unavailable');
  }
}

export async function readImage(
  conversationId: string,
  { asset_id, revision }: Pick<ImageReference, 'asset_id' | 'revision'>,
  signal: AbortSignal,
): Promise<{ blob: Blob; quality: ImageReference['quality'] }> {
  const url = new URL(apiBaseUrl() + '/api/vision/images/read', window.location.origin);
  if (url.origin !== window.location.origin || url.search || url.hash || url.username || url.password) {
    throw new ImageFailure('invalid_image');
  }
  const response = await request.authenticatedFetch(url.href, {
    method: 'POST',
    signal,
    redirect: 'error',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ conversationId, asset_id, revision }),
  });
  if (response.status !== 200) {
    throw await failure(response);
  }
  const type = response.headers.get('content-type');
  const quality = response.headers.get('x-image-quality');
  if ((type !== 'image/png' && type !== 'image/jpeg') ||
      (quality !== 'normal' && quality !== 'low' && quality !== 'unknown')) {
    void response.body?.cancel().catch(() => undefined);
    throw new ImageFailure('invalid_image');
  }
  const chunks = await bounded(response, limit);
  const signature = type === 'image/png' ? [137, 80, 78, 71, 13, 10, 26, 10] : [255, 216, 255];
  const prefix = chunks.slice(0, signature.length).flatMap((block) => Array.from(block.subarray(0, 8)));
  if (!signature.every((byte, index) => prefix[index] === byte)) {
    throw new ImageFailure('invalid_image');
  }
  return { blob: new Blob(chunks, { type }), quality };
}

// 整个聊天窗口共享并发上限，不跨消息缓存授权结果。
const pending = new Set<() => void>();
let active = 0;

export function schedule(work: () => Promise<void>): () => void {
  function run() {
    if (active >= 4 || !pending.delete(run)) {
      return;
    }
    active++;
    void work().finally(() => {
      active--;
      pending.values().next().value?.();
    });
  }
  pending.add(run);
  queueMicrotask(run);
  return () => pending.delete(run);
}
