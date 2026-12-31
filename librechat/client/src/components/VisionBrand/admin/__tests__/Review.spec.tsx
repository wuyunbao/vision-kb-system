import { QueryClientProvider, QueryClient } from '@tanstack/react-query';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { adminFetch } from '../api';
import { Review } from '../Review';

jest.mock('~/hooks', () => ({ useLocalize: () => (k: string) => k }));
jest.mock('../api', () => ({ adminFetch: jest.fn() }));
jest.mock('@librechat/client', () => ({ Button: 'button', Input: 'input' }));
const send = jest.mocked(adminFetch);

test.each(['approve', 'reject', 'cancel'])(
  'review %s binds preview to the exact change',
  async (action) => {
    const done = jest.fn();
    send
      .mockReset()
      .mockResolvedValueOnce({
        message: 'ready',
        data: { ticket: 'server', current: 'before', proposed: 'after' },
      })
      .mockResolvedValueOnce({ message: 'complete', data: {} });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Review kind="weights" weights={{ fps: 0.5 }} onDone={done} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByText('com_review_preview'));
    expect(await screen.findByText('before')).toBeVisible();
    expect(screen.getByText('after')).toBeVisible();
    expect(done).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('com_review_' + action));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
    expect(JSON.parse(String(send.mock.calls[1][2]?.body))).toEqual({
      action,
      ticket: 'server',
      change: JSON.parse(String(send.mock.calls[0][2]?.body)).change,
    });
    expect(await screen.findByText('complete')).toBeVisible();
    expect(done).toHaveBeenCalledTimes(action === 'approve' ? 1 : 0);
  },
);

test('editing invalidates preview and permission loss fails closed', async () => {
  const done = jest.fn();
  send
    .mockReset()
    .mockResolvedValueOnce({
      message: 'ready',
      data: { ticket: 'old', current: 'before', proposed: 'after' },
    })
    .mockRejectedValueOnce(new Error('denied'));
  const client = new QueryClient();
  const editor = (fps: number) => (
    <QueryClientProvider client={client}>
      <Review kind="weights" weights={{ fps }} onDone={done} />
    </QueryClientProvider>
  );
  const view = render(editor(0.2));
  fireEvent.click(screen.getByText('com_review_preview'));
  await screen.findByText('before');
  view.rerender(editor(0.8));
  expect(screen.queryByText('com_review_approve')).toBeNull();
  fireEvent.click(screen.getByText('com_review_preview'));
  expect(await screen.findByText('denied')).toBeVisible();
  expect(done).not.toHaveBeenCalled();
});

test('a parsed draft and its destination survive either edit order, but not another record', async () => {
  send.mockReset().mockResolvedValue({ data: { documents: ['alpha', 'beta'] }, message: 'ready' });
  const client = new QueryClient();
  const form = (initial?: string, feedback?: number) => (
    <QueryClientProvider client={client}>
      <Review
        kind="knowledge"
        initial={initial}
        source="资料"
        feedback={feedback}
        onDone={jest.fn()}
      />
    </QueryClientProvider>
  );
  const view = render(form());
  const select = () => screen.getByLabelText('com_review_target');
  const body = () => screen.getByLabelText('com_review_knowledge');
  fireEvent.change(await screen.findByLabelText('com_review_target'), {
    target: { value: 'beta' },
  });
  view.rerender(form('镜头装调说明'));
  expect(select()).toHaveValue('beta');
  fireEvent.change(body(), { target: { value: '复核镜头方向' } });
  fireEvent.change(select(), { target: { value: 'alpha' } });
  expect(body()).toHaveValue('复核镜头方向');
  send.mockResolvedValueOnce({
    data: { ticket: 'first', current: '已发布', proposed: '复核镜头方向' },
    message: 'ok',
  });
  fireEvent.click(screen.getByText('com_review_preview'));
  await screen.findByText('com_review_approve');
  view.rerender(form('复核对焦'));
  expect(screen.queryByText('com_review_approve')).toBeNull();
  expect(body()).toHaveValue('复核对焦');
  view.rerender(form(undefined, 4));
  expect(body()).toHaveValue('');
  fireEvent.change(body(), { target: { value: '另一条标注' } });
  view.rerender(form(undefined, 5));
  expect(body()).toHaveValue('');
});
