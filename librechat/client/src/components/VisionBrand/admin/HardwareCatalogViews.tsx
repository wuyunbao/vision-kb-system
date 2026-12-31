import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { Button, Input } from '@librechat/client';
import type {
  AccessoryRelationItem,
  CatalogSummaryData,
  CompatibilityRuleItem,
  PaginatedResult,
} from './api';
import { AdminCard, EmptyBlock, LoadingBlock, SELECT_CLASS, StatusBadge } from './ui';

export function matchVariant(status: string): 'success' | 'info' | 'warning' | 'danger' | 'neutral' {
  if (status === 'verified' || status === 'exact' || status === 'approved') return 'success';
  if (status === 'candidate' || status === 'series' || status === 'soft') return 'info';
  if (status === 'missing' || status === 'pending') return 'warning';
  if (status === 'excluded' || status === 'hard' || status === 'exclusive') return 'danger';
  return 'neutral';
}

export function AccessoriesSubView({
  summary,
  relType,
  setRelType,
  matchStatus,
  setMatchStatus,
  accKeyword,
  setAccKeyword,
  accPage,
  setAccPage,
  accData,
  loading,
}: {
  summary: CatalogSummaryData | null;
  relType: string;
  setRelType: (v: string) => void;
  matchStatus: string;
  setMatchStatus: (v: string) => void;
  accKeyword: string;
  setAccKeyword: (v: string) => void;
  accPage: number;
  setAccPage: (v: number | ((p: number) => number)) => void;
  accData: PaginatedResult<AccessoryRelationItem>;
  loading: boolean;
}) {
  const accTotalPages = Math.max(1, Math.ceil(accData.total / accData.page_size));
  return (
    <>
      <AdminCard className="p-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <select aria-label="按关联类型筛选" value={relType}
            onChange={(e) => { setRelType(e.target.value); setAccPage(1); }} className={SELECT_CLASS}>
            <option value="">全部关联类型</option>
            {(summary?.relation_types ?? []).map((r) => (
              <option key={r.relation_type} value={r.relation_type}>{r.relation_type} ({r.count})</option>
            ))}
          </select>
          <select aria-label="按匹配状态筛选" value={matchStatus}
            onChange={(e) => { setMatchStatus(e.target.value); setAccPage(1); }} className={SELECT_CLASS}>
            <option value="">全部匹配状态</option>
            {['verified', 'exact', 'series', 'candidate', 'missing', 'excluded'].map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <div className="relative">
            <Search className="text-text-secondary pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
            <Input placeholder="搜索源设备型号 / 目标配件 / 依据" value={accKeyword}
              onChange={(e) => { setAccKeyword(e.target.value); setAccPage(1); }} className="h-9 pl-9" />
          </div>
        </div>
      </AdminCard>

      <AdminCard className="overflow-hidden p-0">
        <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
          <span className="text-sm font-semibold">设备配件关联明细（vision.accessory_relation）</span>
          <span className="text-text-secondary text-xs">共 {accData.total} 条 · 第 {accData.page}/{accTotalPages} 页</span>
        </div>
        {loading ? (
          <LoadingBlock text="正在加载配件关联表..." />
        ) : accData.items.length === 0 ? (
          <EmptyBlock text="无匹配的配件关联记录" />
        ) : (
          <div className="max-h-[34rem] overflow-auto">
            <table className="w-full min-w-[56rem] text-start text-xs">
              <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
                <tr>
                  <th className="w-44 px-4 py-2.5 font-medium">源设备</th>
                  <th className="w-28 px-3 py-2.5 font-medium">关联类型</th>
                  <th className="w-24 px-3 py-2.5 font-medium">目标层级</th>
                  <th className="px-3 py-2.5 font-medium">目标配件 / 匹配型号</th>
                  <th className="w-24 px-3 py-2.5 font-medium">匹配状态</th>
                  <th className="w-56 px-3 py-2.5 font-medium">来源依据</th>
                </tr>
              </thead>
              <tbody className="divide-border-light divide-y">
                {accData.items.map((row) => (
                  <tr key={row.relation_id} className="hover:bg-surface-hover">
                    <td className="px-4 py-2.5">
                      <div className="font-mono font-medium">{row.source_model}</div>
                      <div className="text-text-secondary text-[11px]">{row.source_brand} · {row.source_category_zh}</div>
                    </td>
                    <td className="px-3 py-2.5 font-medium">{row.relation_type}</td>
                    <td className="text-text-secondary px-3 py-2.5 font-mono">{row.target_level}</td>
                    <td className="px-3 py-2.5">
                      <div className="font-medium">{row.target_raw}</div>
                      {row.target_model && (
                        <div className="text-text-secondary font-mono text-[11px]">
                          → {row.target_brand} {row.target_model}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge label={row.match_status} variant={matchVariant(row.match_status)} />
                    </td>
                    <td className="text-text-secondary max-w-xs truncate px-3 py-2.5" title={row.evidence}>
                      {row.evidence}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="border-border-light flex items-center justify-end gap-2 border-t px-5 py-2.5 text-xs">
          <Button type="button" size="sm" variant="outline" className="h-7 gap-1 text-xs"
            disabled={accPage <= 1} onClick={() => setAccPage((p) => Math.max(1, p - 1))}>
            <ChevronLeft className="size-3.5" /> 上一页
          </Button>
          <span className="tabular-nums">{accPage} / {accTotalPages}</span>
          <Button type="button" size="sm" variant="outline" className="h-7 gap-1 text-xs"
            disabled={accPage >= accTotalPages} onClick={() => setAccPage((p) => Math.min(accTotalPages, p + 1))}>
            下一页 <ChevronRight className="size-3.5" />
          </Button>
        </div>
      </AdminCard>
    </>
  );
}

export function RulesSubView({ rules, loading }: { rules: CompatibilityRuleItem[]; loading: boolean }) {
  return (
    <AdminCard className="overflow-hidden p-0">
      <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
        <span className="text-sm font-semibold">硬件兼容与互斥规则（vision.compatibility_rule）</span>
        <span className="text-text-secondary text-xs">共 {rules.length} 条规则</span>
      </div>
      {loading ? (
        <LoadingBlock text="正在加载兼容规则..." />
      ) : rules.length === 0 ? (
        <EmptyBlock text="暂无兼容规则记录" />
      ) : (
        <div className="max-h-[34rem] overflow-auto">
          <table className="w-full min-w-[54rem] text-start text-xs">
            <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
              <tr>
                <th className="w-24 px-4 py-2.5 font-medium">类型</th>
                <th className="w-36 px-3 py-2.5 font-medium">主体 → 客体</th>
                <th className="px-3 py-2.5 font-medium">规则说明</th>
                <th className="w-40 px-3 py-2.5 font-medium">表达式</th>
                <th className="w-24 px-3 py-2.5 font-medium">缺失动作</th>
                <th className="w-24 px-3 py-2.5 font-medium">状态</th>
              </tr>
            </thead>
            <tbody className="divide-border-light divide-y">
              {rules.map((r) => (
                <tr key={`${r.rule_id}-${r.version}`} className="hover:bg-surface-hover">
                  <td className="px-4 py-2.5"><StatusBadge label={r.rule_type} variant={matchVariant(r.rule_type)} /></td>
                  <td className="px-3 py-2.5 font-medium whitespace-nowrap">{r.subject_type} → {r.object_type}</td>
                  <td className="px-3 py-2.5">
                    <div className="font-medium">{r.description}</div>
                    {r.evidence && <div className="text-text-secondary mt-0.5 text-[11px]">{r.evidence}</div>}
                  </td>
                  <td className="text-text-secondary px-3 py-2.5 font-mono">
                    {[r.lhs, r.operator, r.rhs].filter(Boolean).join(' ') || '—'}
                  </td>
                  <td className="text-text-secondary px-3 py-2.5 font-mono">{r.missing_action}</td>
                  <td className="px-3 py-2.5"><StatusBadge label={r.status} variant={matchVariant(r.status)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </AdminCard>
  );
}
