import { useLocalize } from '~/hooks';
import { useEffect, useState } from 'react';
import type { ComponentProps } from 'react';
import { useAuthContext } from '~/hooks';
import { exportPath } from './state';

async function fetchExport(url: string, token?: string, signal?: AbortSignal) {
  if (!token) {
    throw new Error('请先登录');
  }
  const path = exportPath(url);
  if (!path) {
    throw new Error('无效的导出文件名');
  }
  const response = await protectedRequest(path, token, signal);
  if (!response.ok) {
    throw new Error('导出文件不可用，请确认登录状态和访问权限');
  }
  return response;
}

export function protectedRequest(path: string, token: string, signal?: AbortSignal) {
  if (!/^\/(?:exports\/[\w-]+\.(?:html|docx|xlsx|pptx)|api\/v1\/vision\/(?:solutions\/\d+|solution-files\/[\w-]+\.html)\/quote)$/.test(path)) {
    throw new Error('无效的访问路径');
  }
  // 模型返回的链接只能提供文件名。凭证仅发送到本站配置的服务。
  const target = new URL(path, window.location.origin);
  if (['3080', '3090', '5173'].includes(window.location.port)) {
    target.port = '8000';
  }
  return fetch(target, {
    headers: { Authorization: 'Bearer ' + token },
    redirect: 'error',
    cache: 'no-store',
    signal,
  });
}

export function ExportButton({ href, ...props }: ComponentProps<'button'> & { href: string }) {
  const { token } = useAuthContext();
  const localize = useLocalize();
  const [failed, setFailed] = useState(false);
  async function download() {
    try {
      setFailed(false);
      const response = await fetchExport(href, token);
      const link = document.createElement('a');
      link.download = new URL(response.url).pathname.split('/').pop() ?? '';
      link.href = URL.createObjectURL(await response.blob());
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch {
      setFailed(true);
    }
  }
  return (
    <>
      <button {...props} type="button" onClick={download} />
      {failed && <span role="alert">{localize('com_vision_download_error')}</span>}
    </>
  );
}

export function ExportPreview({ src, title }: { src?: string; title: string }) {
  const { token } = useAuthContext();
  const [html, setHtml] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setHtml('');
    fetchExport(src ?? '', token, controller.signal)
      .then((res) => res.text())
      .then((content) => {
        if (!controller.signal.aborted) {
          setHtml(content);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setHtml('预览不可用，请检查登录和访问权限');
        }
      });
    return () => controller.abort();
  }, [src, token]);
  return (
    <iframe sandbox="" title={title} srcDoc={html} className="h-full w-full border-0 bg-white" />
  );
}
