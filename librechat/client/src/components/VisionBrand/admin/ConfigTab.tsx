import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Button, Input, Spinner } from '@librechat/client';
import { BookOpen, FileCode2, Plus, Sliders } from 'lucide-react';
import { adminFetch, type TerminologyData, type WeightItem } from './api';
import { AdminCard, EmptyBlock, LoadingBlock, StatusBadge } from './ui';
import { useLocalize } from '~/hooks';
import { Review } from './Review';
import { cn } from '~/utils';

type ConfigSection = 'weights' | 'terminology' | 'skills';

export function ConfigTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [section, setSection] = useState<ConfigSection>('weights');
  const [loading, setLoading] = useState(true);

  const [weights, setWeights] = useState<WeightItem[]>([]);
  const [weightDraft, setWeightDraft] = useState<Record<string, number>>({});
  const t = useLocalize();

  const [terminology, setTerminology] = useState<TerminologyData | null>(null);
  const [termSearch, setTermSearch] = useState('');
  const [newTerm, setNewTerm] = useState('');
  const [newAliases, setNewAliases] = useState('');
  const [savingTerm, setSavingTerm] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [wRes, tRes] = await Promise.all([
        adminFetch<{ items: WeightItem[] }>('/api/admin/config/weights', token),
        adminFetch<TerminologyData>('/api/admin/config/terminology', token),
      ]);
      setWeights(wRes.data.items);
      const draft: Record<string, number> = {};
      for (const item of wRes.data.items) {
        draft[item.weight_key] = item.weight_value;
      }
      setWeightDraft(draft);
      setTerminology(tRes.data);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载配置数据失败');
    } finally {
      setLoading(false);
    }
  }, [token, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const weightTotal = Number(
    Object.values(weightDraft)
      .reduce((acc, v) => acc + (Number.isFinite(v) ? v : 0), 0)
      .toFixed(3),
  );

  const handleAddTerm = async (e: FormEvent) => {
    e.preventDefault();
    const aliases = newAliases
      .replace(/,/g, '、')
      .split('、')
      .map((s) => s.trim())
      .filter(Boolean);
    if (!newTerm.trim() || aliases.length === 0) {
      onNotify('error', '请填写标准术语和至少一个别名');
      return;
    }
    setSavingTerm(true);
    try {
      const { data, message } = await adminFetch<TerminologyData>(
        '/api/admin/config/terminology',
        token,
        {
          method: 'POST',
          body: JSON.stringify({ standard_term: newTerm.trim(), aliases }),
        },
      );
      setTerminology(data);
      setNewTerm('');
      setNewAliases('');
      onNotify('success', message);
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '新增术语失败');
    } finally {
      setSavingTerm(false);
    }
  };

  if (loading) {
    return <LoadingBlock text="正在加载权重、术语词表与持久化 Skill..." />;
  }

  const filteredTerms = (terminology?.terms || []).filter((t) => {
    if (!termSearch.trim()) return true;
    const kw = termSearch.trim().toLowerCase();
    return (
      t.standard_term.toLowerCase().includes(kw) ||
      t.aliases.some((a) => a.toLowerCase().includes(kw))
    );
  });

  return (
    <div className="flex flex-col gap-4">
      <div className="border-border-light bg-chart-widget-surface inline-flex w-fit rounded-lg border p-1">
        {[
          { id: 'weights' as const, label: t('com_review_rules'), Icon: Sliders },
          { id: 'terminology' as const, label: '品牌与术语词表', Icon: BookOpen },
          { id: 'skills' as const, label: t('com_review_section'), Icon: FileCode2 },
        ].map(({ id, label, Icon }) => (
          <button
            key={id}
            type="button"
            onClick={() => setSection(id)}
            className={cn(
              'flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-medium transition-colors',
              section === id
                ? 'bg-surface-active-alt text-text-primary'
                : 'text-text-secondary hover:text-text-primary',
            )}
          >
            <Icon className="size-3.5" aria-hidden="true" />
            {label}
          </button>
        ))}
      </div>

      {section === 'weights' && (
        <AdminCard className="flex flex-col gap-4">
          <div className="border-border-light flex flex-wrap items-center justify-between gap-3 border-b pb-3">
            <div>
              <h2 className="text-sm font-semibold">硬件选型加权评分配置（PostgreSQL）</h2>
              <p className="text-text-secondary mt-0.5 text-xs">
                实时影响 `selector.py` 选型候选排序，建议保持所有权重之和等于 1.000。
              </p>
            </div>
            <StatusBadge
              label={`当前权重合计：${weightTotal.toFixed(3)}`}
              variant={Math.abs(weightTotal - 1) < 0.002 ? 'success' : 'warning'}
            />
          </div>

          {weights.length === 0 ? (
            <EmptyBlock text="selection_weights 表暂无配置项" />
          ) : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {weights.map((item) => {
                const val = weightDraft[item.weight_key] ?? item.weight_value;
                return (
                  <div
                    key={item.weight_key}
                    className="bg-surface-tertiary border-border-light flex flex-col gap-2 rounded-xl border p-4"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="font-mono text-xs font-semibold">{item.weight_key}</div>
                        <div className="text-text-secondary text-xs">
                          {item.description || '选型打分维度'}
                        </div>
                      </div>
                      <Input
                        type="number"
                        step="0.05"
                        min="0"
                        max="1"
                        value={String(val)}
                        onChange={(e) => {
                          const parsed = Number.parseFloat(e.target.value);
                          setWeightDraft((prev) => ({
                            ...prev,
                            [item.weight_key]: Number.isFinite(parsed)
                              ? Math.max(0, Math.min(1, parsed))
                              : 0,
                          }));
                        }}
                        className="h-8 w-24 text-end font-mono text-xs"
                      />
                    </div>
                    <input
                      type="range"
                      min="0"
                      max="1"
                      step="0.05"
                      value={val}
                      onChange={(e) =>
                        setWeightDraft((prev) => ({
                          ...prev,
                          [item.weight_key]: Number.parseFloat(e.target.value),
                        }))
                      }
                      className="w-full accent-blue-600"
                    />
                  </div>
                );
              })}
            </div>
          )}

          <Review
            token={token}
            kind="weights"
            weights={weightDraft}
            onDone={(message) => {
              onNotify('success', message);
              void loadAll();
              onMutated();
            }}
          />
          <Review token={token} kind="exclusive" onDone={onMutated} />
        </AdminCard>
      )}

      {section === 'terminology' && terminology && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <AdminCard className="flex flex-col gap-4 lg:col-span-8">
            <div className="border-border-light flex flex-wrap items-center justify-between gap-3 border-b pb-3">
              <div>
                <h2 className="text-sm font-semibold">14 标准品牌与行业术语映射词表</h2>
                <p className="text-text-secondary mt-0.5 text-xs">
                  已收录 {terminology.brands_count} 个标准品牌、{terminology.terms_count} 个行业术语
                </p>
              </div>
              <Input
                placeholder="搜索术语或别名..."
                value={termSearch}
                onChange={(e) => setTermSearch(e.target.value)}
                className="h-8 w-52 text-xs"
              />
            </div>

            <div>
              <div className="text-text-secondary mb-2 text-xs font-medium">
                标准品牌白名单（14 品牌护栏）
              </div>
              <div className="flex flex-wrap gap-1.5">
                {terminology.brands.map((b) => (
                  <StatusBadge key={b.standard_name} label={b.standard_name} variant="info" />
                ))}
              </div>
            </div>

            <div className="border-border-light max-h-96 overflow-auto rounded-lg border">
              <table className="w-full text-start text-xs">
                <thead className="border-border-medium bg-surface-tertiary text-text-secondary sticky top-0 border-b">
                  <tr>
                    <th className="w-40 px-3 py-2 font-medium">标准术语</th>
                    <th className="px-3 py-2 font-medium">口语/简称别名</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light divide-y">
                  {filteredTerms.map((t) => (
                    <tr key={t.standard_term} className="hover:bg-surface-hover">
                      <td className="px-3 py-2.5 font-medium">{t.standard_term}</td>
                      <td className="text-text-secondary px-3 py-2.5">{t.aliases.join('、')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </AdminCard>

          <AdminCard className="lg:col-span-4">
            <div className="border-border-light mb-4 flex items-center gap-2 border-b pb-3">
              <Plus className="text-text-secondary size-4" aria-hidden="true" />
              <h2 className="text-sm font-semibold">新增行业术语映射</h2>
            </div>
            <form onSubmit={handleAddTerm} className="flex flex-col gap-3">
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-text-secondary">标准术语名称 *</span>
                <Input
                  required
                  placeholder="例如：远心镜头"
                  value={newTerm}
                  onChange={(e) => setNewTerm(e.target.value)}
                  className="h-9"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                <span className="text-text-secondary">口语/简称别名（用顿号或逗号分隔）*</span>
                <Input
                  required
                  placeholder="例如：双远心、测尺寸镜头、远心"
                  value={newAliases}
                  onChange={(e) => setNewAliases(e.target.value)}
                  className="h-9"
                />
              </label>
              <Button
                type="submit"
                size="sm"
                disabled={savingTerm}
                className="bg-surface-inverted text-text-inverted mt-1 h-9 gap-1.5 hover:opacity-90"
              >
                {savingTerm ? <Spinner className="size-4" /> : <Plus className="size-4" />}
                审核并写入词表
              </Button>
            </form>
          </AdminCard>
        </div>
      )}

      {section === 'skills' && (
        <AdminCard className="grid gap-4">
          <Review token={token} kind="skill" onDone={onMutated} />
          <Review token={token} kind="prompt" onDone={onMutated} />
        </AdminCard>
      )}
    </div>
  );
}
