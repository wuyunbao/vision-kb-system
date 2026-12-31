import { Fragment, useCallback, useEffect, useState } from 'react';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Cpu,
  Image as ImageIcon,
  Link2,
  Search,
  ShieldAlert,
} from 'lucide-react';
import { Button, Input } from '@librechat/client';
import { cn } from '~/utils';
import {
  adminFetch,
  type AccessoryRelationItem,
  type CatalogSummaryData,
  type CompatibilityRuleItem,
  type HardwareCatalogItem,
  type PaginatedResult,
} from './api';
import { AdminCard, EmptyBlock, LoadingBlock, SELECT_CLASS, StatusBadge } from './ui';
import { AccessoriesSubView, RulesSubView } from './HardwareCatalogViews';

type SubTabId = 'hardware' | 'accessories' | 'rules';

const SPEC_LABELS: Record<string, string> = {
  width_px: '水平像素', height_px: '垂直像素', pixel_um: '像元(μm)', sensor_format: '靶面',
  sensor_model: '芯片型号', fps: '帧率(fps)', line_rate_hz: '行频(Hz)', shutter: '快门',
  color: '颜色/黑白', focal_mm: '焦距(mm)', wd_min_mm: '最小WD(mm)', wd_max_mm: '最大WD(mm)',
  magnification: '倍率', resolution_mp: '分辨率(MP)', principle: '3D原理', laser_type: '激光类型',
  near_width_mm: '近端视宽(mm)', far_width_mm: '远端视宽(mm)', depth_range_mm: '景深/Z量程(mm)',
  accuracy_mm: '精度(mm)', x_resolution_mm: 'X分辨率(mm)', channels: '通道数',
  output_v: '输出电压(V)', driver_mode: '驱动模式', reads_per_s: '读码速率',
};

function summarizeSpec(spec: Record<string, unknown>): string {
  const parts: string[] = [];
  if (spec.width_px && spec.height_px) parts.push(`${spec.width_px}×${spec.height_px}px`);
  if (spec.fps) parts.push(`${spec.fps}fps`);
  if (spec.line_rate_hz) parts.push(`${spec.line_rate_hz}Hz`);
  if (spec.focal_mm) parts.push(`f=${spec.focal_mm}mm`);
  if (spec.magnification) parts.push(`${spec.magnification}×`);
  if (spec.sensor_format) parts.push(String(spec.sensor_format));
  if (spec.principle) parts.push(String(spec.principle));
  if (spec.depth_range_mm) parts.push(`Z=${spec.depth_range_mm}mm`);
  if (spec.accuracy_mm) parts.push(`精度${spec.accuracy_mm}mm`);
  if (spec.color) parts.push(String(spec.color));
  if (spec.channels) parts.push(`${spec.channels}通道`);
  if (spec.wd_min_mm || spec.wd_max_mm) {
    parts.push(`WD ${spec.wd_min_mm ?? ''}~${spec.wd_max_mm ?? ''}mm`);
  }
  return parts.slice(0, 4).join(' · ') || '点击展开查看详细参数';
}

export function HardwareCatalogTab({
  token,
  onNotify,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
}) {
  const [subTab, setSubTab] = useState<SubTabId>('hardware');
  const [summary, setSummary] = useState<CatalogSummaryData | null>(null);

  const [brandId, setBrandId] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [hwKeyword, setHwKeyword] = useState('');
  const [hwPage, setHwPage] = useState(1);
  const [hwData, setHwData] = useState<PaginatedResult<HardwareCatalogItem>>({
    items: [], total: 0, page: 1, page_size: 25,
  });
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const [relType, setRelType] = useState('');
  const [matchStatus, setMatchStatus] = useState('');
  const [accKeyword, setAccKeyword] = useState('');
  const [accPage, setAccPage] = useState(1);
  const [accData, setAccData] = useState<PaginatedResult<AccessoryRelationItem>>({
    items: [], total: 0, page: 1, page_size: 25,
  });

  const [rules, setRules] = useState<CompatibilityRuleItem[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    void adminFetch<CatalogSummaryData>('/api/admin/catalog/summary', token)
      .then(({ data }) => setSummary(data))
      .catch((err) => onNotify('error', err instanceof Error ? err.message : '加载参数库统计失败'));
  }, [token, onNotify]);

  const loadHardware = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams({ page: String(hwPage), page_size: '25' });
      if (brandId) qs.set('brand_id', brandId);
      if (categoryId) qs.set('category_id', categoryId);
      if (hwKeyword.trim()) qs.set('keyword', hwKeyword.trim());
      const { data } = await adminFetch<PaginatedResult<HardwareCatalogItem>>(
        `/api/admin/catalog/hardware?${qs.toString()}`,
        token,
      );
      setHwData(data);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载硬件参数列表失败');
    } finally {
      setLoading(false);
    }
  }, [brandId, categoryId, hwKeyword, hwPage, token, onNotify]);

  const loadAccessories = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams({ page: String(accPage), page_size: '25' });
      if (relType) qs.set('relation_type', relType);
      if (matchStatus) qs.set('match_status', matchStatus);
      if (accKeyword.trim()) qs.set('keyword', accKeyword.trim());
      const { data } = await adminFetch<PaginatedResult<AccessoryRelationItem>>(
        `/api/admin/catalog/accessories?${qs.toString()}`,
        token,
      );
      setAccData(data);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载配件关联表失败');
    } finally {
      setLoading(false);
    }
  }, [relType, matchStatus, accKeyword, accPage, token, onNotify]);

  const loadRules = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await adminFetch<{ items: CompatibilityRuleItem[] }>(
        '/api/admin/catalog/rules',
        token,
      );
      setRules(data.items);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载兼容规则表失败');
    } finally {
      setLoading(false);
    }
  }, [token, onNotify]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (subTab === 'hardware') void loadHardware();
      else if (subTab === 'accessories') void loadAccessories();
      else void loadRules();
    }, 150);
    return () => window.clearTimeout(timer);
  }, [subTab, loadHardware, loadAccessories, loadRules]);

  const jumpToModelAccessories = (model: string) => {
    setAccKeyword(model);
    setAccPage(1);
    setSubTab('accessories');
  };

  const c = summary?.counts;
  const hwTotalPages = Math.max(1, Math.ceil(hwData.total / hwData.page_size));
  const accTotalPages = Math.max(1, Math.ceil(accData.total / accData.page_size));

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <AdminCard className="p-3.5">
          <div className="text-text-secondary text-xs">已核准精确硬件规格</div>
          <div className="mt-1 text-xl font-semibold tabular-nums">{c?.published_total ?? '—'}</div>
          <div className="text-text-secondary mt-0.5 text-[11px]">
            覆盖 {c?.brands_total ?? 14} 品牌 × {c?.categories_total ?? 25} 品类（总规格 {c?.variants_total ?? 0}）
          </div>
        </AdminCard>
        <AdminCard className="p-3.5">
          <div className="text-text-secondary text-xs">设备配件关联记录</div>
          <div className="mt-1 text-xl font-semibold tabular-nums">{c?.accessories_total ?? '—'}</div>
          <div className="text-text-secondary mt-0.5 text-[11px]">vision.accessory_relation 有向关联</div>
        </AdminCard>
        <AdminCard className="p-3.5">
          <div className="text-text-secondary text-xs">合格尺寸图绑定</div>
          <div className="mt-1 text-xl font-semibold tabular-nums">{c?.dimensions_total ?? '—'}</div>
          <div className="text-text-secondary mt-0.5 text-[11px]">经 SHA-256 与像素分辨率验真</div>
        </AdminCard>
        <AdminCard className="p-3.5">
          <div className="text-text-secondary text-xs">兼容 / 互斥工程规则</div>
          <div className="mt-1 text-xl font-semibold tabular-nums">{c?.rules_total ?? '—'}</div>
          <div className="text-text-secondary mt-0.5 text-[11px]">vision.compatibility_rule 规则库</div>
        </AdminCard>
      </div>

      <div className="border-border-light bg-chart-widget-surface inline-flex w-fit flex-wrap rounded-lg border p-1">
        {[
          { id: 'hardware' as const, label: `硬件产品参数库 (${c?.published_total ?? 0})`, Icon: Cpu },
          { id: 'accessories' as const, label: `配件关联表 (${c?.accessories_total ?? 0})`, Icon: Link2 },
          { id: 'rules' as const, label: `兼容/互斥规则 (${c?.rules_total ?? 0})`, Icon: ShieldAlert },
        ].map(({ id, label, Icon }) => (
          <button
            key={id}
            type="button"
            onClick={() => setSubTab(id)}
            className={cn(
              'flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-medium transition-colors',
              subTab === id
                ? 'bg-surface-active-alt text-text-primary'
                : 'text-text-secondary hover:text-text-primary',
            )}
          >
            <Icon className="size-3.5" aria-hidden="true" />
            {label}
          </button>
        ))}
      </div>

      {subTab === 'hardware' && (
        <>
          <AdminCard className="p-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <select
                aria-label="按品牌筛选"
                value={brandId}
                onChange={(e) => { setBrandId(e.target.value); setHwPage(1); }}
                className={SELECT_CLASS}
              >
                <option value="">全部 14 个标准品牌</option>
                {(summary?.brands ?? []).map((b) => (
                  <option key={b.brand_id} value={b.brand_id}>{b.name} ({b.count})</option>
                ))}
              </select>
              <select
                aria-label="按品类筛选"
                value={categoryId}
                onChange={(e) => { setCategoryId(e.target.value); setHwPage(1); }}
                className={SELECT_CLASS}
              >
                <option value="">全部 25 个细分品类</option>
                {(summary?.categories ?? []).map((cat) => (
                  <option key={cat.category_id} value={cat.category_id}>
                    [{cat.family_label}] {cat.name_zh} ({cat.count})
                  </option>
                ))}
              </select>
              <div className="relative">
                <Search className="text-text-secondary pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                <Input
                  placeholder="搜索型号 / 系列 / 参数值（如 MV-CS / 蓝色 / 405nm）"
                  value={hwKeyword}
                  onChange={(e) => { setHwKeyword(e.target.value); setHwPage(1); }}
                  className="h-9 pl-9"
                />
              </div>
            </div>
          </AdminCard>

          <AdminCard className="overflow-hidden p-0">
            <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
              <span className="text-sm font-semibold">硬件参数明细（点击任意行展开完整参数）</span>
              <span className="text-text-secondary text-xs">共命中 {hwData.total} 款 · 第 {hwData.page}/{hwTotalPages} 页</span>
            </div>
            {loading ? (
              <LoadingBlock text="正在查询 PostgreSQL vision 参数库..." />
            ) : hwData.items.length === 0 ? (
              <EmptyBlock text="当前筛选条件下无匹配硬件记录" />
            ) : (
              <div className="max-h-[34rem] overflow-auto">
                <table className="w-full min-w-[58rem] text-start text-xs">
                  <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
                    <tr>
                      <th className="w-8 px-3 py-2.5" />
                      <th className="w-36 px-3 py-2.5 font-medium">标准品牌</th>
                      <th className="w-28 px-3 py-2.5 font-medium">细分品类</th>
                      <th className="w-44 px-3 py-2.5 font-medium">型号</th>
                      <th className="w-36 px-3 py-2.5 font-medium">接口 / 卡口</th>
                      <th className="px-3 py-2.5 font-medium">关键规格摘要</th>
                      <th className="w-28 px-3 py-2.5 font-medium">尺寸图 / 配件</th>
                    </tr>
                  </thead>
                  <tbody className="divide-border-light divide-y">
                    {hwData.items.map((item) => {
                      const isOpen = expandedId === item.variant_id;
                      return (
                        <Fragment key={item.variant_id}>
                          <tr
                            onClick={() => setExpandedId(isOpen ? null : item.variant_id)}
                            className="hover:bg-surface-hover cursor-pointer"
                          >
                            <td className="text-text-secondary px-3 py-2.5">
                              {isOpen ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                            </td>
                            <td className="px-3 py-2.5 font-medium whitespace-nowrap">{item.brand}</td>
                            <td className="px-3 py-2.5 whitespace-nowrap">
                              <StatusBadge label={item.category_zh} variant="info" />
                            </td>
                            <td className="px-3 py-2.5 font-mono font-medium">{item.model_raw}</td>
                            <td className="text-text-secondary px-3 py-2.5">
                              {[item.data_interface, item.lens_mount].filter(Boolean).join(' / ') || '—'}
                            </td>
                            <td className="text-text-secondary max-w-sm truncate px-3 py-2.5">
                              {summarizeSpec(item.spec)}
                            </td>
                            <td className="px-3 py-2.5 whitespace-nowrap">
                              <div className="flex items-center gap-1.5">
                                {item.drawing_path && (
                                  <span title={item.drawing_path} className="text-emerald-600 dark:text-emerald-400">
                                    <ImageIcon className="size-3.5" />
                                  </span>
                                )}
                                {item.accessory_count > 0 && (
                                  <button
                                    type="button"
                                    onClick={(e) => { e.stopPropagation(); jumpToModelAccessories(item.model_raw); }}
                                    className="rounded-md bg-blue-500/10 px-1.5 py-0.5 text-[11px] font-medium text-blue-600 hover:bg-blue-500/20 dark:text-blue-400"
                                  >
                                    {item.accessory_count} 配件
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                          {isOpen && (
                            <tr className="bg-surface-secondary/50">
                              <td colSpan={7} className="px-5 py-3">
                                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                                  {Object.entries({ ...item.spec, ...item.common_spec }).map(([k, v]) => (
                                    <div key={k} className="border-border-light bg-surface-primary rounded-lg border px-2.5 py-1.5">
                                      <div className="text-text-secondary text-[11px]">{SPEC_LABELS[k] ?? k}</div>
                                      <div className="mt-0.5 break-all text-xs font-medium">
                                        {Array.isArray(v) ? v.join('、') : String(v)}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                                {item.drawing_path && (
                                  <div className="text-text-secondary mt-2 text-[11px]">
                                    尺寸图索引：<span className="font-mono">{item.drawing_path}</span>
                                    {item.drawing_notice ? `（${item.drawing_notice}）` : ''}
                                  </div>
                                )}
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <div className="border-border-light flex items-center justify-between border-t px-5 py-2.5 text-xs">
              <span className="text-text-secondary">价格档位按业务红线隐藏具体单价，仅由报价视图受控管理</span>
              <div className="flex items-center gap-2">
                <Button type="button" size="sm" variant="outline" className="h-7 gap-1 text-xs"
                  disabled={hwPage <= 1} onClick={() => setHwPage((p) => Math.max(1, p - 1))}>
                  <ChevronLeft className="size-3.5" /> 上一页
                </Button>
                <span className="tabular-nums">{hwPage} / {hwTotalPages}</span>
                <Button type="button" size="sm" variant="outline" className="h-7 gap-1 text-xs"
                  disabled={hwPage >= hwTotalPages} onClick={() => setHwPage((p) => Math.min(hwTotalPages, p + 1))}>
                  下一页 <ChevronRight className="size-3.5" />
                </Button>
              </div>
            </div>
          </AdminCard>
        </>
      )}

      {subTab === 'accessories' && (
        <AccessoriesSubView
          summary={summary}
          relType={relType}
          setRelType={setRelType}
          matchStatus={matchStatus}
          setMatchStatus={setMatchStatus}
          accKeyword={accKeyword}
          setAccKeyword={setAccKeyword}
          accPage={accPage}
          setAccPage={setAccPage}
          accData={accData}
          loading={loading}
        />
      )}

      {subTab === 'rules' && <RulesSubView rules={rules} loading={loading} />}
    </div>
  );
}
