import { useLocalize } from '~/hooks';
import { useCallback, useEffect, useState } from 'react';
import { Button, Input, Spinner } from '@librechat/client';
import { History, ScrollText, Search, Sparkles } from 'lucide-react';
import {
  AdminCard,
  EmptyBlock,
  LoadingBlock,
  ReviewStatusBadge,
  SELECT_CLASS,
  StatusBadge,
} from './ui';
import { adminFetch, type AuditLogItem, type OpLogItem } from './api';
import { cn } from '~/utils';

export function LogsTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const t = useLocalize();
  const [more, setMore] = useState(false);
  const [subTab, setSubTab] = useState<'audit' | 'ops'>('audit');
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [opLogs, setOpLogs] = useState<OpLogItem[]>([]);
  const [loading, setLoading] = useState(true);

  const [toolFilter, setToolFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [categories, setCategories] = useState<string[]>([
    '表面缺陷检测',
    '尺寸测量',
    '定位引导',
    '读码识别',
    '3D轮廓/拆垛',
    '多工位复合方案',
    '故障排查/知识问答',
    '未分类',
  ]);
  const [reviewFilter, setReviewFilter] = useState('');
  const [keyword, setKeyword] = useState('');

  const [adviceLoading, setAdviceLoading] = useState(false);
  const [adviceText, setAdviceText] = useState('');

  const loadAuditLogs = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (toolFilter.trim()) qs.set('tool_name', toolFilter.trim());
      if (categoryFilter) qs.set('solution_category', categoryFilter);
      if (reviewFilter) qs.set('review_status', reviewFilter);
      if (keyword.trim()) qs.set('keyword', keyword.trim());
      const { data } = await adminFetch<{ items: AuditLogItem[]; categories?: string[] }>(
        `/api/admin/audit-logs?${qs.toString()}`,
        token,
      );
      setAuditLogs(data.items);
      if (Array.isArray(data.categories) && data.categories.length > 0) {
        setCategories(data.categories);
      }
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载审计日志失败');
    } finally {
      setLoading(false);
    }
  }, [toolFilter, categoryFilter, reviewFilter, keyword, token, onNotify]);

  const loadOpLogs = useCallback(async (before?: number) => {
    setLoading(true);
    try {
      const { data } = await adminFetch<{ items: OpLogItem[]; has_more: boolean }>(
        before ? `/api/admin/operation-logs?before_id=${before}` : '/api/admin/operation-logs',
        token,
      );
      setMore(data.has_more);
      setOpLogs((prev) => before ? [...prev, ...data.items] : data.items);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载后台操作日志失败');
    } finally {
      setLoading(false);
    }
  }, [token, onNotify]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (subTab === 'audit') {
        void loadAuditLogs();
      } else {
        void loadOpLogs();
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [subTab, loadAuditLogs, loadOpLogs]);

  const handleGenerateAdvice = async () => {
    setAdviceLoading(true);
    setAdviceText('');
    try {
      const { data, message } = await adminFetch<{ advice: string }>(
        '/api/admin/audit-logs/advice',
        token,
        { method: 'POST' },
      );
      setAdviceText(data.advice);
      onNotify('success', message);
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : 'AI 归因分析失败');
    } finally {
      setAdviceLoading(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="border-border-light bg-chart-widget-surface inline-flex rounded-lg border p-1">
          {[
            { id: 'audit' as const, label: 'MCP 调用审计日志', Icon: ScrollText },
            { id: 'ops' as const, label: '后台维护操作留痕', Icon: History },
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

        {subTab === 'audit' && (
          <Button
            type="button"
            size="sm"
            disabled={adviceLoading}
            onClick={handleGenerateAdvice}
            className="bg-surface-inverted text-text-inverted h-9 gap-1.5 text-xs hover:opacity-90"
          >
            {adviceLoading ? <Spinner className="size-3.5" /> : <Sparkles className="size-3.5" />}
            {t('com_review_analysis')}
          </Button>
        )}
      </div>

      {subTab === 'audit' && (
        <>
          <AdminCard className="p-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <select
                aria-label="按业务分类筛选"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className={SELECT_CLASS}
              >
                <option value="">全部业务分类</option>
                {categories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
              <select
                aria-label="按工具名筛选"
                value={toolFilter}
                onChange={(e) => setToolFilter(e.target.value)}
                className={SELECT_CLASS}
              >
                <option value="">全部 MCP 工具</option>
                <option value="evaluate_requirement_feasibility">evaluate_requirement_feasibility</option>
                <option value="calc_vision_formula">calc_vision_formula</option>
                <option value="query_hardware_sql">query_hardware_sql</option>
                <option value="search_knowledge_graph">search_knowledge_graph</option>
                <option value="render_and_export_solution">render_and_export_solution</option>
              </select>
              <select
                aria-label="审核状态筛选"
                value={reviewFilter}
                onChange={(e) => setReviewFilter(e.target.value)}
                className={SELECT_CLASS}
              >
                <option value="">全部审核状态</option>
                <option value="pending">待审核 (pending)</option>
                <option value="approved">已反哺 (approved)</option>
                <option value="rejected">已驳回 (rejected)</option>
              </select>
              <div className="relative">
                <Search
                  className="text-text-secondary pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2"
                  aria-hidden="true"
                />
                <Input
                  placeholder="搜索问题 / 方案关键词"
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  className="h-9 pl-9"
                />
              </div>
            </div>
          </AdminCard>

          {adviceText && (
            <AdminCard className="border-blue-500/30 bg-blue-500/5">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-blue-600 dark:text-blue-400">
                <Sparkles className="size-4" aria-hidden="true" />
                {t('com_review_report')}
              </div>
              <div className="text-sm leading-relaxed whitespace-pre-wrap">{adviceText}</div>
            </AdminCard>
          )}

          <AdminCard className="overflow-hidden p-0">
            <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
              <span className="text-sm font-semibold">调用留痕明细</span>
              <span className="text-text-secondary text-xs">共 {auditLogs.length} 条</span>
            </div>
            {loading ? (
              <LoadingBlock text="正在加载审计日志..." />
            ) : auditLogs.length === 0 ? (
              <EmptyBlock text="暂无匹配的审计日志记录" />
            ) : (
              <div className="max-h-[34rem] overflow-auto">
                <table className="w-full min-w-[52rem] text-start text-xs">
                  <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
                    <tr>
                      <th className="w-16 px-4 py-2.5 font-medium">ID</th>
                      <th className="w-36 px-3 py-2.5 font-medium">时间</th>
                      <th className="w-32 px-3 py-2.5 font-medium">业务分类</th>
                      <th className="w-40 px-3 py-2.5 font-medium">工具</th>
                      <th className="px-3 py-2.5 font-medium">问题 / 结果摘要</th>
                      <th className="w-28 px-3 py-2.5 font-medium">缺参 / 标注</th>
                      <th className="w-24 px-3 py-2.5 font-medium">状态</th>
                    </tr>
                  </thead>
                  <tbody className="divide-border-light divide-y">
                    {auditLogs.map((row) => (
                      <tr key={row.id} className="hover:bg-surface-hover">
                        <td className="text-text-secondary px-4 py-3 font-mono">#{row.id}</td>
                        <td className="text-text-secondary px-3 py-3 whitespace-nowrap tabular-nums">
                          {row.created_at}
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap">
                          <StatusBadge
                            label={row.solution_category || '未分类'}
                            variant={row.solution_category && row.solution_category !== '未分类' ? 'info' : 'neutral'}
                          />
                        </td>
                        <td className="px-3 py-3 font-mono text-[11px]">{row.tool_name}</td>
                        <td className="max-w-md px-3 py-3">
                          <div className="line-clamp-2 font-medium">
                            {row.question || '（无提问文本）'}
                          </div>
                          {row.result_summary && (
                            <div className="text-text-secondary mt-0.5 line-clamp-1">
                              {row.result_summary}
                            </div>
                          )}
                          {row.error_message && (
                            <div className="mt-1 text-red-600 dark:text-red-400">
                              异常：{row.error_message}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-3">
                          <div className="flex flex-wrap gap-1">
                            {row.missing_fields.length > 0 && (
                              <StatusBadge
                                label={`缺参 ${row.missing_fields.length}`}
                                variant="warning"
                              />
                            )}
                            {row.issue_category && (
                              <StatusBadge label={row.issue_category} variant="danger" />
                            )}
                            {row.missing_fields.length === 0 && !row.issue_category && (
                              <span className="text-text-secondary">—</span>
                            )}
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <ReviewStatusBadge status={row.review_status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </AdminCard>
        </>
      )}

      {subTab === 'ops' && (
        <AdminCard className="overflow-hidden p-0">
          <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
            <span className="text-sm font-semibold">管理员配置变更与操作留痕</span>
            <span className="text-text-secondary text-xs">{opLogs.length}</span>
          </div>
          {loading ? (
            <LoadingBlock text="正在加载操作留痕..." />
          ) : opLogs.length === 0 ? (
            <EmptyBlock text="暂无后台维护操作记录" />
          ) : (
            <div className="max-h-[34rem] overflow-auto">
              <table className="w-full min-w-[46rem] text-start text-xs">
                <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b">
                  <tr>
                    <th className="w-16 px-4 py-2.5 font-medium">ID</th>
                    <th className="w-36 px-3 py-2.5 font-medium">操作时间</th>
                    <th className="w-44 px-3 py-2.5 font-medium">操作人</th>
                    <th className="w-40 px-3 py-2.5 font-medium">动作</th>
                    <th className="w-40 px-3 py-2.5 font-medium">目标对象</th>
                    <th className="px-3 py-2.5 font-medium">变更明细</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light divide-y">
                  {opLogs.map((row) => (
                    <tr key={row.id} className="hover:bg-surface-hover">
                      <td className="text-text-secondary px-4 py-3 font-mono">#{row.id}</td>
                      <td className="text-text-secondary px-3 py-3 whitespace-nowrap tabular-nums">
                        {row.created_at}
                      </td>
                      <td className="px-3 py-3">{row.operator_email}</td>
                      <td className="px-3 py-3">
                        <StatusBadge label={row.action} variant="info" />
                      </td>
                      <td className="px-3 py-3 font-mono">{row.target || '—'}</td>
                      <td className="text-text-secondary max-w-sm break-all px-3 py-3 font-mono text-[11px]">
                        {JSON.stringify(row.detail)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {more && (
                <Button variant="outline" className="w-full" disabled={loading}
                  onClick={() => void loadOpLogs(opLogs[opLogs.length - 1].id)}>
                  {t('com_vision_more_records')}
                </Button>
              )}
            </div>
          )}
        </AdminCard>
      )}
    </div>
  );
}
