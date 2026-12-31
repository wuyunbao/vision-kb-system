import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, BadgeDollarSign, Plus, Search, ShieldCheck } from 'lucide-react';
import { Button, Input } from '@librechat/client';
import { adminFetch, type PricingOverviewData } from './api';
import { PricingBatchCard } from './PricingBatchCard';
import { AdminCard, EmptyBlock, LoadingBlock, SELECT_CLASS, StatusBadge } from './ui';

export function PricingTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [data, setData] = useState<PricingOverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [keyword, setKeyword] = useState('');

  const [modelRaw, setModelRaw] = useState('');
  const [customerRef, setCustomerRef] = useState('default');
  const [priceVersion, setPriceVersion] = useState('2026Q1');
  const [unitPrice, setUnitPrice] = useState('');
  const [currency, setCurrency] = useState('CNY');
  const [minQty, setMinQty] = useState('1');
  const [maxQty, setMaxQty] = useState('');
  const [validFrom, setValidFrom] = useState(new Date().toISOString().slice(0, 10));
  const [validTo, setValidTo] = useState('');
  const [evidence, setEvidence] = useState('客户确认报价单');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const qs = keyword.trim() ? `?keyword=${encodeURIComponent(keyword.trim())}` : '';
      const res = await adminFetch<PricingOverviewData>(`/api/admin/pricing${qs}`, token);
      setData(res.data);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载报价数据失败');
    } finally {
      setLoading(false);
    }
  }, [keyword, token, onNotify]);

  useEffect(() => {
    const t = window.setTimeout(() => void load(), 160);
    return () => window.clearTimeout(t);
  }, [load]);

  const handleAddPrice = async () => {
    if (!modelRaw.trim() || !unitPrice.trim()) {
      onNotify('error', '请填写产品型号与单价');
      return;
    }
    setSaving(true);
    try {
      const res = await adminFetch('/api/admin/pricing/prices', token, {
        method: 'POST',
        body: JSON.stringify({
          model_raw: modelRaw.trim(),
          customer_ref: customerRef.trim() || 'default',
          price_version: priceVersion.trim() || '2026Q1',
          unit_price: Number(unitPrice),
          currency,
          tax_included: true,
          tax_rate: 0.13,
          min_qty: Math.max(1, Number(minQty) || 1),
          max_qty: maxQty.trim() ? Number(maxQty) : null,
          valid_from: validFrom,
          valid_to: validTo.trim() || null,
          evidence: evidence.trim() || '管理员后台录入',
          approve: true,
        }),
      });
      onNotify('success', res.message);
      setModelRaw('');
      setUnitPrice('');
      onMutated();
      void load();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '保存报价失败');
    } finally {
      setSaving(false);
    }
  };

  const handleStatusChange = async (priceId: string, status: string) => {
    try {
      const res = await adminFetch(`/api/admin/pricing/prices/${priceId}/status`, token, {
        method: 'PATCH',
        body: JSON.stringify({ status }),
      });
      onNotify('success', res.message);
      onMutated();
      void load();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '更新状态失败');
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <AdminCard className="border-blue-500/30 bg-blue-500/5 p-3.5">
        <div className="flex items-start gap-2.5 text-xs">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-blue-600 dark:text-blue-400" />
          <div>
            <div className="font-semibold text-blue-700 dark:text-blue-300">
              单价权限隔离策略已生效（W3 核价 + W6 RBAC）
            </div>
            <p className="text-text-secondary mt-0.5">
              本页仅 ADMIN 管理员可见；普通用户在对话、统一接口与 HTML/Word/Excel/PPT 导出中一律隐藏具体单价，仅展示价格档位（经济/主流/高端）与预算合规提示。数据库自动拦截日期/数量段重叠冲突。
            </p>
          </div>
        </div>
      </AdminCard>

      {(data?.conflicts?.length ?? 0) > 0 && (
        <AdminCard className="border-red-500/40 bg-red-500/10 p-3 text-xs text-red-600 dark:text-red-400">
          <div className="flex items-center gap-1.5 font-semibold">
            <AlertTriangle className="size-4" />
            检测到 {data?.conflicts.length} 组生效区间冲突的报价记录，冲突行已自动从 v_quote_prices 排除
          </div>
        </AdminCard>
      )}

      <PricingBatchCard
        token={token}
        onNotify={onNotify}
        onImported={() => {
          onMutated();
          void load();
        }}
      />

      <AdminCard className="p-4">
        <div className="mb-3 flex items-center gap-1.5 text-sm font-semibold">
          <Plus className="size-4 text-blue-600 dark:text-blue-400" />
          录入并核准分段报价（写入 vision.product_price）
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
          <Input placeholder="精确型号（如 MV-CS050-10GM）" value={modelRaw} onChange={(e) => setModelRaw(e.target.value)} className="h-9 text-xs" />
          <Input type="number" min="0" step="any" placeholder="含税单价（元）" value={unitPrice} onChange={(e) => setUnitPrice(e.target.value)} className="h-9 text-xs" />
          <Input placeholder="客户口径（默认 default）" value={customerRef} onChange={(e) => setCustomerRef(e.target.value)} className="h-9 text-xs" />
          <Input placeholder="报价版本（如 2026Q1）" value={priceVersion} onChange={(e) => setPriceVersion(e.target.value)} className="h-9 text-xs" />
          <select value={currency} onChange={(e) => setCurrency(e.target.value)} className={SELECT_CLASS}>
            <option value="CNY">CNY (人民币)</option>
            <option value="USD">USD (美元)</option>
            <option value="EUR">EUR (欧元)</option>
          </select>
          <Input type="number" min="1" placeholder="最小数量 min_qty" value={minQty} onChange={(e) => setMinQty(e.target.value)} className="h-9 text-xs" />
          <Input type="number" min="1" placeholder="最大数量（留空不限）" value={maxQty} onChange={(e) => setMaxQty(e.target.value)} className="h-9 text-xs" />
          <Input type="date" value={validFrom} onChange={(e) => setValidFrom(e.target.value)} className="h-9 text-xs" />
          <Input type="date" value={validTo} onChange={(e) => setValidTo(e.target.value)} className="h-9 text-xs" />
          <Button type="button" size="sm" disabled={saving} onClick={handleAddPrice} className="bg-surface-inverted text-text-inverted h-9 text-xs">
            <BadgeDollarSign className="mr-1 size-3.5" />
            {saving ? '校验提交中...' : '录入并生效'}
          </Button>
        </div>
        <Input placeholder="报价依据说明（如：客户 2026Q1 框架协议）" value={evidence} onChange={(e) => setEvidence(e.target.value)} className="mt-2.5 h-8 text-xs" />
      </AdminCard>

      <AdminCard className="overflow-hidden p-0">
        <div className="border-border-light flex flex-wrap items-center justify-between gap-2 border-b px-5 py-3">
          <span className="text-sm font-semibold">已录入硬件报价清单（共 {data?.prices.length ?? 0} 条）</span>
          <div className="relative w-64">
            <Search className="text-text-secondary pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2" />
            <Input placeholder="按型号 / 客户 / 版本搜索" value={keyword} onChange={(e) => setKeyword(e.target.value)} className="h-8 pl-8 text-xs" />
          </div>
        </div>
        {loading ? (
          <LoadingBlock text="正在读取受控报价表..." />
        ) : !data?.prices.length ? (
          <EmptyBlock text="当前尚无已录入的客户报价记录（未录报价时系统严格展示“参数库未收录”）" />
        ) : (
          <div className="max-h-[30rem] overflow-auto">
            <table className="w-full min-w-[54rem] text-start text-xs">
              <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
                <tr>
                  <th className="px-4 py-2.5 font-medium">品牌 / 型号</th>
                  <th className="px-3 py-2.5 font-medium">客户 / 版本</th>
                  <th className="px-3 py-2.5 font-medium">含税单价</th>
                  <th className="px-3 py-2.5 font-medium">数量段</th>
                  <th className="px-3 py-2.5 font-medium">有效期</th>
                  <th className="px-3 py-2.5 font-medium">状态</th>
                  <th className="px-3 py-2.5 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-border-light divide-y">
                {data.prices.map((p) => (
                  <tr key={p.price_id} className="hover:bg-surface-hover">
                    <td className="px-4 py-2.5">
                      <div className="font-mono font-medium">{p.model_raw}</div>
                      <div className="text-text-secondary text-[11px]">{p.brand}</div>
                    </td>
                    <td className="px-3 py-2.5">{p.customer_ref} · {p.price_version}</td>
                    <td className="px-3 py-2.5 font-mono font-semibold tabular-nums">
                      {p.currency} {p.unit_price.toLocaleString()}
                    </td>
                    <td className="text-text-secondary px-3 py-2.5">{p.min_qty} ~ {p.max_qty ?? '∞'}</td>
                    <td className="text-text-secondary px-3 py-2.5">{p.valid_from} ~ {p.valid_to || '长期'}</td>
                    <td className="px-3 py-2.5">
                      <StatusBadge label={p.status} variant={p.status === 'approved' ? 'success' : p.status === 'retired' ? 'neutral' : 'warning'} />
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex gap-1.5">
                        {p.status !== 'approved' && (
                          <button type="button" onClick={() => void handleStatusChange(p.price_id, 'approved')} className="text-emerald-600 hover:underline dark:text-emerald-400">
                            启用
                          </button>
                        )}
                        {p.status !== 'retired' && (
                          <button type="button" onClick={() => void handleStatusChange(p.price_id, 'retired')} className="text-text-secondary hover:underline">
                            停用
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </AdminCard>
    </div>
  );
}
