jest.mock('~/Providers/MessagePartsHostContext', () => ({ useMessagePartsHost: () => mockHost }));
jest.mock('librechat-data-provider', () => ({
  request: { authenticatedFetch: jest.fn() },
  apiBaseUrl: () => '',
}));

import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { request } from 'librechat-data-provider';
import { VisionImages, visionImagesEnabled } from '../VisionImages';
import { readImage } from '../read';

// LibreChat 的默认 jsdom 观察器不发送事件。这里模拟图片进入可视区域。
const observer = Object.getOwnPropertyDescriptor(window, 'IntersectionObserver');
beforeAll(() => {
  Object.defineProperty(window, 'IntersectionObserver', {
    configurable: true,
    value: class {
      constructor(private notify: (entries: { isIntersecting: boolean }[]) => void) {}
      observe() {
        this.notify([{ isIntersecting: true }]);
      }
      disconnect() {}
    },
  });
});
afterAll(() => {
  if (observer) {
    Object.defineProperty(window, 'IntersectionObserver', observer);
  } else {
    Reflect.deleteProperty(window, 'IntersectionObserver');
  }
});

const mockHost = {
  useUser: () => ({ id: 'alice' }),
  useMessage: () => ({ conversationId: 'chat', messageId: 'message' }),
  useShare: () => ({ isSharedConvo: false }),
};

const fetchImage = request.authenticatedFetch as jest.Mock;
const image = {
  asset_id: 'drawing', revision: 'a', kind: 'dimension', parts: [1],
  shared: true, multiple_specs: true, illustrative: true, quality: 'unknown',
};
function part(images = [image], change = {}) {
  const intent = images[0].kind === 'dimension' ? 'drawing' : images[0].kind;
  const parts = images[0].parts.map(() => ({ intent, status: 'ok' }));
  const manifest = { version: 1, status: 'ok', parts, images };
  const summary = '图片检索 ok，检索成功。共 ' + images.length + ' 项图片引用，未读取图片。';
  return { type: 'tool_call', tool_call: {
    id: 'tool', name: 'search_vision_images_mcp_vision-kb', progress: 1,
    output: summary + '\nVISION_IMAGES:' + JSON.stringify(manifest), ...change,
  } };
}

function response(status = 200, code = '', type = 'image/png', quality = 'normal', length = 0) {
  const bytes = status === 200 ? [137, 80, 78, 71, 13, 10, 26, 10] :
    Array.from(JSON.stringify({ error_code: code, message: 'private' }), (c) => c.charCodeAt(0));
  const fields = new Map([['content-type', type], ['x-image-quality', quality], ['content-length', String(length)]]);
  const reader = {
    read: jest.fn().mockResolvedValueOnce({ value: new Uint8Array(bytes) }).mockResolvedValue({ done: true }),
    cancel: async () => undefined,
  };
  return { status, headers: fields, body: { getReader: () => reader, cancel: reader.cancel } };
}

beforeEach(() => {
  mockHost.useUser = () => ({ id: 'alice' });
  mockHost.useMessage = () => ({ messageId: 'message', conversationId: 'chat' });
  mockHost.useShare = () => ({ isSharedConvo: false });
  fetchImage.mockReset().mockResolvedValue(response());
  URL.createObjectURL = jest.fn(() => 'blob:local');
  URL.revokeObjectURL = jest.fn();
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
afterEach(cleanup);

test('默认关闭，显式挂载时仅发送资源定位，重复渲染不重读', async () => {
  expect(visionImagesEnabled).toBe(false);
  const view = () => <StrictMode><VisionImages part={part()} /></StrictMode>;
  const root = render(view());
  await screen.findByAltText('产品尺寸图 1');
  root.rerender(view());
  expect(fetchImage).toHaveBeenCalledTimes(1);
  const [url, options] = fetchImage.mock.calls[0];
  expect(url).toBe(location.origin + '/api/vision/images/read');
  expect(JSON.parse(options.body)).toEqual({ conversationId: 'chat', asset_id: 'drawing', revision: 'a' });
  expect(options.method).toBe('POST');
  for (const word of ['共享图片', '多个规格', '仅作示意', '质量尚待核验']) {
    expect(root.container.textContent).toContain(word);
  }
  fireEvent.click(screen.getByRole('button', { name: /查看大图/ }));
  fireEvent.click(screen.getByText('关闭'));
  expect(root.container.querySelector('dialog')?.open).toBe(false);
  root.unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:local');
});

test('拒绝未确认身份、分享、截断、失败与普通回答', async () => {
  const root = render(<VisionImages part={{ type: 'text', text: part().tool_call.output }} />);
  for (const change of [{ progress: 0 }, { isError: true }, { outputTruncated: true },
    { runStepStatus: 'cancelled' }, { serverName: 'other' }, { name: 'other' }]) {
    root.rerender(<VisionImages part={part([image], change)} />);
  }
  mockHost.useShare = () => ({ isSharedConvo: true });
  root.rerender(<VisionImages part={part()} />);
  mockHost.useShare = () => ({ isSharedConvo: false });
  mockHost.useMessage = () => ({ conversationId: 'new', messageId: 'm' });
  root.rerender(<VisionImages part={part()} />);
  await act(async () => {});
  expect(fetchImage).not.toHaveBeenCalled();
});

test('多版本、案例共图、局部失败及手动重试', async () => {
  fetchImage.mockResolvedValueOnce(response(403, 'image_denied')).mockResolvedValueOnce(response());
  const a = { ...image, kind: 'case' };
  render(<VisionImages part={part([a, { ...a, revision: 'b' }])} />);
  await screen.findByAltText('行业案例图 2');
  expect(screen.getAllByText(/案例插图/)).toHaveLength(2);
  expect(fetchImage).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByText('重试'));
  await screen.findByAltText('行业案例图 1');
  expect(fetchImage).toHaveBeenCalledTimes(3);
});

test('会话、用户切换、退出及过期响应隔离', async () => {
  let release!: (response: unknown) => void;
  fetchImage.mockReturnValueOnce(new Promise((resolve) => { release = resolve; }));
  const view = () => <VisionImages part={part([{ ...image, kind: 'manual', quality: 'low' }])} />;
  const root = render(view());
  await waitFor(() => expect(fetchImage).toHaveBeenCalledTimes(1));
  mockHost.useMessage = () => ({ messageId: 'message', conversationId: 'next' });
  root.rerender(view());
  expect(fetchImage.mock.calls[0][1].signal.aborted).toBe(true);
  await screen.findByAltText('手册图片 1');
  expect(root.container.textContent).toContain('清晰度较低');
  await act(async () => release(response()));
  expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  mockHost.useUser = () => ({ id: 'bob' });
  fetchImage.mockResolvedValueOnce(response());
  root.rerender(view());
  expect(root.container.querySelector('img')).toBeNull();
  await screen.findByAltText('手册图片 1');
  mockHost.useUser = () => ({ id: '' });
  root.rerender(view());
  expect(root.container.querySelector('img')).toBeNull();
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
});

test.each(['login_required', 'conversation_unavailable', 'image_denied', 'access_denied',
  'image_unavailable', 'identity_invalid', 'service_auth', 'confirmation_failed', 'invalid_image',
  'timeout', 'internal', 'not_deployed'])('失败脱敏、不自动重试 %s', async (code) => {
  fetchImage.mockResolvedValueOnce(response(code === 'login_required' ? 401 : 404, code));
  const root = render(<VisionImages part={part()} />);
  await screen.findByText('重试');
  expect(root.container.textContent).not.toContain('private');
  expect(fetchImage).toHaveBeenCalledTimes(1);
  expect(URL.createObjectURL).not.toHaveBeenCalled();
});

test.each(['image/svg+xml', 'text/html', 'application/json', 'image/jpeg', 'large', 'quality', 'empty'])(
  '非法图片 %s', async (kind) => {
    const reply = response(200, '', ['quality', 'empty', 'large'].includes(kind) ? 'image/png' : kind,
      kind === 'quality' ? 'fake' : 'normal', kind === 'large' ? 17000000 : 0);
    if (kind === 'empty') {
      reply.body.getReader().read.mockReset().mockResolvedValue({ done: true });
    }
    fetchImage.mockResolvedValueOnce(reply);
    await expect(readImage('chat', image, new AbortController().signal)).rejects.toThrow(/图片/);
  },
);

test('同图多个分项只读取一次，消息替换立即移除旧图', async () => {
  const view = () => <VisionImages part={part([{ ...image, parts: [1, 2] }])} />;
  const root = render(view());
  await screen.findByAltText('产品尺寸图 1');
  expect(screen.getByText('适用分项 1、2')).toBeTruthy();
  expect(fetchImage).toHaveBeenCalledTimes(1);
  mockHost.useMessage = () => ({ messageId: 'regenerated', conversationId: 'chat' });
  fetchImage.mockResolvedValueOnce(response());
  root.rerender(view());
  expect(root.container.querySelector('img')).toBeNull();
  await screen.findByAltText('产品尺寸图 1');
  root.rerender(<VisionImages part={part([image], { outputTruncated: true })} />);
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
});

test('并发上限及卸载时取消队列，迟到结果不创建 URL', async () => {
  const finish: (() => void)[] = [];
  fetchImage.mockImplementation(() => new Promise((resolve) => {
    finish.push(() => resolve(response()));
  }));
  const refs = Array.from({ length: 7 }, (_, i) => ({ ...image, revision: String(i) }));
  const root = render(<VisionImages part={part(refs)} />);
  await waitFor(() => expect(fetchImage).toHaveBeenCalledTimes(4));
  await act(async () => finish[2]());
  expect(fetchImage).toHaveBeenCalledTimes(5);
  expect(screen.getByAltText('产品尺寸图 3')).toBeTruthy();
  root.unmount();
  await act(async () => finish.forEach((end) => end()));
  expect(fetchImage).toHaveBeenCalledTimes(5);
  expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
});
