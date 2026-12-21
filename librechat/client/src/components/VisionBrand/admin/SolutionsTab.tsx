import { useCallback, useEffect, useState } from 'react';
import {
  Download,
  ExternalLink,
  FileSpreadsheet,
  FileText,
  Save,
  Search,
} from 'lucide-react';
import { Button, Input, Spinner } from '@librechat/client';
import { cn } from '~/utils';
import { adminFetch, type SolutionItem } from './api';
import {
  AdminCard,
  EmptyBlock,
  LoadingBlock,
  ReviewStatusBadge,
  SELECT_CLASS,
  StatusBadge,
  TEXTAREA_CLASS,
} from './ui';

interface SolutionsResponse {
  items: SolutionItem[];
  categories: string[];
  issue_categories: string[];
}

function downloadCsv(items: SolutionItem[]) {
  const headers = ['ID', '生成时间', '分类', '生成人', '方案标题', '问题标注', '审核状态', '备注'];
  const escape = (v: string) => `"${v.replace(/"/g, '""')}"`;
  const rows = items.map((s) =>
    [
      String(s.id),
      s.created_at,
      s.solution_category,
      s.user_email || '匿名/内网',
      s.title,
      s.issue_category || '—',
      s.review_status,
      s.review_note,
    ]
      .map(escape)
      .join(','),
  );
  const blob = new Blob([`\uFEFF${headers.join(',')}\n${rows.join('\n')}`], {
    type: 'text/csv;charset=utf-8;',
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `vision_solutions_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export function SolutionsTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [items, setItems] = useState<SolutionItem[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [issueCategories, setIssueCategories] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [catFilter, setCatFilter] = useState('');
  const [issueFilter, setIssueFilter] = useState('');
  const [userFilter, setUserFilter] = useState('');
  const [keyword, setKeyword] = useState('');

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [editCat, setEditCat] = useState('未分类');
  const [customCat, setCustomCat] = useState('');
  const [editIssue, setEditIssue] = useState('');
  const [editNote, setEditNote] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (catFilter) qs.set('category', catFilter);
      if (issueFilter) qs.set('issue_category', issueFilter);
      if (userFilter.trim()) qs.set('user_email', userFilter.trim());
      if (keyword.trim()) qs.set('keyword', keyword.trim());
      const { data } = await adminFetch<SolutionsResponse>(
        `/api/admin/solutions?${qs.toString()}`,
        token,
      );
      setItems(data.items);
      setCategories(data.categories);
      setIssueCategories(data.issue_categories);
      setSelectedId((prev) =>
        prev && data.items.some((item) => item.id === prev)
          ? prev
          : (data.items[0]?.id ?? null),
      );
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载方案列表失败');
    } finally {
      setLoading(false);
    }
  }, [catFilter, issueFilter, userFilter, keyword, token, onNotify]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadData();
    }, 200);
    return () => window.clearTimeout(timer);
  }, [loadData]);

  const selected = items.find((item) => item.id === selectedId) ?? null;

  useEffect(() => {
    if (!selected) return;
    setEditCat(selected.solution_category || '未分类');
    setCustomCat('');
    setEditIssue(selected.issue_category || '');
    setEditNote(selected.review_note || '');
  }, [selected]);

  const handleSave = async () => {
    if (!selected) return;
    setSaving(true);
    try {
      const finalCat = customCat.trim() || editCat || '未分类';
      const { message } = await adminFetch<{ id: number }>(
        `/api/admin/solutions/${selected.id}`,
        token,
        {
          method: 'PATCH',
          body: JSON.stringify({
            solution_category: finalCat,
            issue_category: editIssue,
            review_note: editNote,
          }),
        },
      );
      onNotify('success', message);
      await loadData();
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '保存失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <AdminCard className="p-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <select
            aria-label="方案分类筛选"
            value={catFilter}
            onChange={(e) => setCatFilter(e.target.value)}
            className={SELECT_CLASS}
          >
            <option value="">全部分类</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            aria-label="问题标注筛选"
            value={issueFilter}
            onChange={(e) => setIssueFilter(e.target.value)}
            className={SELECT_CLASS}
          >
            <option value="">全部问题标注</option>
            {issueCategories.filter(Boolean).map((ic) => (
              <option key={ic} value={ic}>
                {ic}
              </option>
            ))}
          </select>
          <Input
            placeholder="按生成人邮箱筛选"
            value={userFilter}
            onChange={(e) => setUserFilter(e.target.value)}
            className="h-9"
          />
          <div className="relative">
            <Search
              className="text-text-secondary pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2"
              aria-hidden="true"
            />
            <Input
              placeholder="搜索标题 / 需求 / 型号"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              className="h-9 pl-9"
            />
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-9 justify-center gap-1.5"
            disabled={items.length === 0}
            onClick={() => downloadCsv(items)}
          >
            <Download className="size-4" aria-hidden="true" />
            导出 CSV ({items.length})
          </Button>
        </div>
      </AdminCard>

      {loading ? (
        <LoadingBlock text="正在加载已生成方案..." />
      ) : items.length === 0 ? (
        <AdminCard>
          <EmptyBlock text="暂无符合筛选条件的生成方案记录" />
        </AdminCard>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <AdminCard className="p-0 lg:col-span-7 overflow-hidden">
            <div className="border-border-light flex items-center justify-between border-b px-5 py-3">
              <h2 className="text-sm font-semibold">方案记录列表</h2>
              <span className="text-text-secondary text-xs">共 {items.length} 份 · 点击行编辑</span>
            </div>
            <div className="max-h-[34rem] overflow-auto">
              <table className="w-full text-start text-sm">
                <thead className="border-border-medium bg-chart-widget-surface text-text-secondary sticky top-0 border-b text-xs">
                  <tr>
                    <th className="w-16 px-4 py-2.5 font-medium">ID</th>
                    <th className="px-3 py-2.5 font-medium">方案标题</th>
                    <th className="w-28 px-3 py-2.5 font-medium">分类</th>
                    <th className="w-24 px-3 py-2.5 font-medium">状态</th>
                    <th className="w-36 px-3 py-2.5 font-medium">生成时间</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light divide-y">
                  {items.map((item) => {
                    const active = item.id === selected?.id;
                    return (
                      <tr
                        key={item.id}
                        onClick={() => setSelectedId(item.id)}
                        className={cn(
                          'cursor-pointer transition-colors',
                          active ? 'bg-surface-active-alt' : 'hover:bg-surface-hover',
                        )}
                      >
                        <td className="text-text-secondary px-4 py-3 font-mono text-xs">
                          #{item.id}
                        </td>
                        <td className="px-3 py-3">
                          <div className="line-clamp-1 font-medium">{item.title}</div>
                          <div className="text-text-secondary mt-0.5 flex items-center gap-2 text-xs">
                            <span className="truncate">{item.user_email || '匿名/内网'}</span>
                            {item.issue_category && (
                              <StatusBadge
                                label={item.issue_category}
                                variant={
                                  item.issue_category === '已复核无问题' ? 'success' : 'danger'
                                }
                              />
                            )}
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <StatusBadge label={item.solution_category} variant="info" />
                        </td>
                        <td className="px-3 py-3">
                          <ReviewStatusBadge status={item.review_status} />
                        </td>
                        <td className="text-text-secondary px-3 py-3 text-xs whitespace-nowrap tabular-nums">
                          {item.created_at}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </AdminCard>

          <AdminCard className="flex flex-col gap-4 lg:col-span-5">
            {selected ? (
              <>
                <div className="border-border-light flex items-start justify-between gap-2 border-b pb-3">
                  <div className="min-w-0">
                    <div className="text-text-secondary text-xs">方案 #{selected.id}</div>
                    <h3 className="mt-0.5 text-base font-semibold">{selected.title}</h3>
                    <div className="text-text-secondary mt-1 text-xs">
                      生成人：{selected.user_email || '匿名/内网'} · {selected.created_at}
                    </div>
                  </div>
                  <ReviewStatusBadge status={selected.review_status} />
                </div>

                <div>
                  <div className="text-text-secondary mb-1 text-xs font-medium">需求概要</div>
                  <p className="bg-surface-tertiary border-border-light rounded-lg border p-3 text-xs leading-relaxed">
                    {selected.summary || '暂无概要描述'}
                  </p>
                </div>

                <div>
                  <div className="text-text-secondary mb-2 text-xs font-medium">离线方案导出</div>
                  <div className="grid grid-cols-3 gap-2">
                    {[
                      { url: selected.html_url, label: 'HTML 预览', Icon: ExternalLink },
                      { url: selected.docx_url, label: 'Word 方案', Icon: FileText },
                      { url: selected.xlsx_url, label: 'BOM 清单', Icon: FileSpreadsheet },
                    ].map(({ url, label, Icon }) =>
                      url ? (
                        <a
                          key={label}
                          href={url}
                          target="_blank"
                          rel="noreferrer"
                          className="border-border-medium bg-surface-tertiary hover:bg-surface-hover flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-2 text-xs font-medium transition-colors"
                        >
                          <Icon className="size-3.5 shrink-0" aria-hidden="true" />
                          <span>{label}</span>
                        </a>
                      ) : (
                        <div
                          key={label}
                          className="border-border-light text-text-secondary flex items-center justify-center rounded-lg border border-dashed px-2 py-2 text-xs opacity-60"
                        >
                          {label}未生成
                        </div>
                      ),
                    )}
                  </div>
                </div>

                <div className="border-border-light flex flex-col gap-3 border-t pt-3">
                  <div className="text-xs font-semibold">分类与人工问题标注</div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="flex flex-col gap-1 text-xs">
                      <span className="text-text-secondary">标准分类</span>
                      <select
                        value={editCat}
                        onChange={(e) => setEditCat(e.target.value)}
                        className={SELECT_CLASS}
                      >
                        {categories.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="flex flex-col gap-1 text-xs">
                      <span className="text-text-secondary">自定义分类（优先）</span>
                      <Input
                        placeholder="留空则采用左侧分类"
                        value={customCat}
                        onChange={(e) => setCustomCat(e.target.value)}
                        className="h-9"
                      />
                    </label>
                  </div>

                  <label className="flex flex-col gap-1 text-xs">
                    <span className="text-text-secondary">人工问题分类</span>
                    <select
                      value={editIssue}
                      onChange={(e) => setEditIssue(e.target.value)}
                      className={SELECT_CLASS}
                    >
                      <option value="">未标注</option>
                      {issueCategories.filter(Boolean).map((ic) => (
                        <option key={ic} value={ic}>
                          {ic}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className="flex flex-col gap-1 text-xs">
                    <span className="text-text-secondary">复核说明备注</span>
                    <textarea
                      rows={3}
                      value={editNote}
                      onChange={(e) => setEditNote(e.target.value)}
                      placeholder="记录型号偏差、光源调整或工艺边界说明..."
                      className={TEXTAREA_CLASS}
                    />
                  </label>

                  <Button
                    type="button"
                    size="sm"
                    disabled={saving}
                    onClick={handleSave}
                    className="bg-surface-inverted text-text-inverted hover:opacity-90 h-9 gap-1.5"
                  >
                    {saving ? <Spinner className="size-4" /> : <Save className="size-4" />}
                    保存分类与标注
                  </Button>
                </div>
              </>
            ) : (
              <EmptyBlock text="请在左侧选择一份方案查看详情" />
            )}
          </AdminCard>
        </div>
      )}
    </div>
  );
}
