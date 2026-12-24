import React, { memo, useMemo, type MutableRefObject } from 'react';
import { SandpackPreview, SandpackProvider } from '@codesandbox/sandpack-react/unstyled';
import type {
  SandpackProviderProps,
  SandpackPreviewRef,
} from '@codesandbox/sandpack-react/unstyled';
import type { SandpackStartupConfig } from '~/utils/artifacts';
import type { ArtifactFiles } from '~/common';
import { sharedFiles, buildSandpackOptions } from '~/utils/artifacts';

function extractStaticHtml(
  files: Record<string, string | { code: string } | undefined>,
): string | null {
  const entry = files['index.html'] ?? files['/index.html'];
  if (typeof entry === 'string') {
    return entry;
  }
  if (entry && typeof entry === 'object' && typeof entry.code === 'string') {
    return entry.code;
  }
  return null;
}

/**
 * Sandpack `static` 客户端会将 baseUrl 改写为 `<randomId>-<hostname>`（依赖泛域名 DNS）。
 * 在 localhost 或内网纯 IP（如 192.168.x.x）部署时该子域名必然无法解析导致白屏；
 * 此类环境下改为直接用隔离 iframe srcDoc 渲染静态 index.html，实现离线 0ms 秒开。
 */
function shouldUseDirectStaticIframe(staticBundlerURL?: string): boolean {
  if (!staticBundlerURL) {
    return false;
  }
  try {
    const host = new URL(staticBundlerURL).hostname;
    return host === 'localhost' || host === '127.0.0.1' || /^\d{1,3}(\.\d{1,3}){3}$/.test(host);
  } catch {
    return true;
  }
}

export const ArtifactPreview = memo(function ({
  files,
  fileKey,
  template,
  sharedProps,
  previewRef,
  currentCode,
  startupConfig,
}: {
  files: ArtifactFiles;
  fileKey: string;
  template: SandpackProviderProps['template'];
  sharedProps: Partial<SandpackProviderProps>;
  previewRef: MutableRefObject<SandpackPreviewRef>;
  currentCode?: string;
  startupConfig?: SandpackStartupConfig;
}) {
  const artifactFiles = useMemo(() => {
    if (Object.keys(files).length === 0) {
      return files;
    }
    const code = currentCode ?? '';
    if (!code) {
      return files;
    }
    return {
      ...files,
      [fileKey]: { code },
    };
  }, [currentCode, files, fileKey]);

  const options: SandpackProviderProps['options'] = useMemo(
    () => buildSandpackOptions(template, startupConfig),
    [startupConfig, template],
  );

  const staticHtml = useMemo(
    () => (template === 'static' ? extractStaticHtml(artifactFiles) : null),
    [artifactFiles, template],
  );

  if (Object.keys(artifactFiles).length === 0) {
    return null;
  }

  if (
    template === 'static' &&
    staticHtml != null &&
    shouldUseDirectStaticIframe(startupConfig?.staticBundlerURL)
  ) {
    return (
      <iframe
        title="Artifact Preview"
        srcDoc={staticHtml}
        sandbox="allow-scripts"
        className="h-full w-full border-0 bg-white"
        tabIndex={0}
      />
    );
  }

  return (
    <SandpackProvider
      files={{ ...artifactFiles, ...sharedFiles }}
      options={options}
      {...sharedProps}
      template={template}
    >
      <SandpackPreview
        showOpenInCodeSandbox={false}
        showRefreshButton={false}
        tabIndex={0}
        ref={previewRef}
      />
    </SandpackProvider>
  );
});
