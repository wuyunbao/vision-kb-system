import { useEffect, useState } from 'react';
import { useAuthContext, useLocalize } from '~/hooks';
import { protectedRequest } from './ProtectedExport';
import { exportPath } from './state';

interface Detail {
  as_of: string;
  tax_included: boolean;
  currency: string;
  status: 'complete' | 'partial' | 'unpriced';
  total: string | null;
  lines: {
    category: string;
    brand: string;
    model: string;
    variant_id: string;
    quantity: number;
    unit: string | null;
    unit_price: string | null;
    subtotal: string | null;
    reason: string;
  }[];
}

function Breakdown({ data }: { data: Detail }) {
  const t = useLocalize();
  return (
    <div className="mt-2 max-h-64 overflow-auto text-xs">
      <p className="font-semibold">
        {t('com_vision_quote_heading')} · {data.as_of} · {data.currency} ·{' '}
        {data.tax_included ? t('com_vision_quote_taxed') : t('com_vision_quote_untaxed')}
      </p>
      <p className="text-text-secondary my-1">{t('com_vision_quote_scope')}</p>
      <table className="w-full text-right tabular-nums">
        <thead>
          <tr>
            <th className="text-left">{t('com_vision_quote_item')}</th>
            <th>{t('com_vision_quote_qty')}</th>
            <th>{t('com_vision_quote_price')}</th>
            <th>{t('com_vision_quote_subtotal')}</th>
          </tr>
        </thead>
        <tbody>
          {data.lines.map((line) => (
            <tr key={line.variant_id} className="border-border-light border-b">
              <th className="py-2 text-left font-normal">
                {line.category} · {line.brand}
                <div className="break-all">{line.model} / {line.variant_id}</div>
                {line.reason && <span className="text-text-secondary">{line.reason}</span>}
              </th>
              <td>{line.quantity} {line.unit}</td>
              <td className="px-2">{line.unit_price ?? '—'}</td>
              <td>{line.subtotal ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-right font-semibold">
        {data.status === 'complete' && data.total != null
          ? t('com_vision_quote_total') + ' ' + data.currency + ' ' + data.total
          : data.status === 'partial' ? t('com_vision_quote_partial') : t('com_vision_quote_unpriced')}
      </p>
    </div>
  );
}

function Disclosure({ path, token }: { path: string; token: string }) {
  const t = useLocalize();
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<Detail>();
  const [error, setError] = useState<number>();
  useEffect(() => {
    if (!open) return;
    let controller: AbortController;
    const refresh = async () => {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      setDetail(undefined);
      setError(undefined);
      try {
        const response = await protectedRequest(path, token, signal);
        const result = response.ok ? await response.json() : undefined;
        if (signal.aborted) return;
        if (result?.code === 0 && Array.isArray(result.data?.lines) && result.data.lines.length) {
          setDetail(result.data);
        } else {
          setError(response.status);
        }
      } catch {
        if (!signal.aborted) setError(503);
      }
    };
    void refresh();
    window.addEventListener('focus', refresh);
    return () => {
      controller.abort();
      window.removeEventListener('focus', refresh);
    };
  }, [open, path, token]);

  return (
    <section className="bg-surface-primary border-border-light shrink-0 border-y p-3">
      <button
        type="button"
        aria-expanded={open}
        className="text-sm font-medium underline underline-offset-4"
        onClick={() => {
          setDetail(undefined);
          setError(undefined);
          setOpen(!open);
        }}>
        {open ? t('com_vision_quote_close') : t('com_vision_quote_open')}
      </button>
      {open && (detail ? <Breakdown data={detail} /> : (
        <p role="status" className="text-text-secondary mt-2 text-xs">
          {!error ? t('com_vision_quote_loading')
            : error === 401 || error === 403 ? t('com_vision_quote_denied')
            : error === 404 || error === 422 ? t('com_vision_quote_missing')
            : t('com_vision_quote_failed')}
        </p>
      ))}
    </section>
  );
}

export default function QuoteDetails({ solutionId, file }: { solutionId?: number; file?: string }) {
  const { user, token } = useAuthContext();
  if (!token || !user?.email) return null;
  const name = exportPath(file ?? '').split('/').pop();
  const target = solutionId != null ? 'solutions/' + solutionId
    : name?.endsWith('.html') ? 'solution-files/' + name : '';
  if (!target) return null;
  return (
    <Disclosure
      key={JSON.stringify([target, user.email, user.role, token])}
      path={'/api/v1/vision/' + target + '/quote'}
      token={token}
    />
  );
}
