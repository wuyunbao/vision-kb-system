import { act, fireEvent, render, screen } from '@testing-library/react';
import QuoteDetails from '../QuoteDetails';

let mockUser = { email: 'a@example.invalid', role: 'USER' };
const mockFetch = jest.fn();
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: mockUser, token: mockUser?.email }),
  useLocalize: () => (name: string) => name,
}));
jest.mock('librechat-data-provider', () => ({ ContentTypes: {} }));

const saved = global.fetch;
const open = () => fireEvent.click(screen.getByRole('button'));
const success = (model: string) => ({
  ok: true,
  json: async () => ({ code: 0, data: { status: 'partial', lines: [{ model, variant_id: model }] } }),
});

beforeEach(() => {
  global.fetch = mockFetch.mockReset();
  mockUser = { email: 'a@example.invalid', role: 'USER' };
});
afterEach(() => {
  global.fetch = saved;
});

test('按导出文件定位，收起并重新核验，拒绝后不显示旧报价', async () => {
  mockFetch.mockResolvedValueOnce(success('ALPHA')).mockResolvedValueOnce({ status: 403 });
  render(<QuoteDetails file="/exports/report.html" />);
  expect(mockFetch).not.toHaveBeenCalled();
  open();
  await screen.findByText(/ALPHA/);
  expect(mockFetch.mock.calls[0][0].pathname).toBe('/api/v1/vision/solution-files/report.html/quote');
  expect(mockFetch.mock.calls[0][1]).toMatchObject({ redirect: 'error', cache: 'no-store' });
  open();
  expect(screen.queryByText(/ALPHA/)).toBeNull();
  open();
  await screen.findByText('com_vision_quote_denied');
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(screen.queryByText(/ALPHA/)).toBeNull();
});

test('慢响应不能跨方案或账号，退出后移除入口', async () => {
  let finish!: (value: unknown) => void;
  mockFetch.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
  mockFetch.mockResolvedValueOnce(success('BETA'));
  const { rerender } = render(<QuoteDetails solutionId={1} />);
  open();
  rerender(<QuoteDetails solutionId={2} />);
  expect(mockFetch.mock.calls[0][1].signal.aborted).toBe(true);
  open();
  await screen.findByText(/BETA/);
  await act(async () => finish(success('ALPHA')));
  expect(screen.queryByText(/ALPHA/)).toBeNull();
  mockUser = { ...mockUser, email: 'b@example.invalid' };
  rerender(<QuoteDetails solutionId={2} />);
  expect(screen.queryByText(/BETA/)).toBeNull();
  mockUser = { ...mockUser, email: '' };
  rerender(<QuoteDetails solutionId={2} />);
  expect(screen.queryByRole('button')).toBeNull();
});

test('拒绝不可信路径，不向第三方发送令牌', async () => {
  render(<QuoteDetails file="/exports/../../external.html" />);
  expect(screen.queryByRole('button')).toBeNull();
  const { protectedRequest } = await import('../ProtectedExport');
  expect(() => protectedRequest('//untrusted.invalid', mockUser.email)).toThrow();
  expect(mockFetch).not.toHaveBeenCalled();
});
