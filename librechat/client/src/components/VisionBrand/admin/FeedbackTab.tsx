import { useCallback, useEffect, useState, type ChangeEvent } from 'react';
import { Check, FileUp, Sparkles, Upload, XCircle } from 'lucide-react';
import { Button, Input, Spinner } from '@librechat/client';
import { cn } from '~/utils';
import { adminFetch, type AuditLogItem, type SolutionItem } from './api';
import {
  AdminCard,
  EmptyBlock,
  LoadingBlock,
  SELECT_CLASS,
  StatusBadge,
} from './ui';

interface PendingFeedbackResp {
  pending: AuditLogItem[];
  recent_solutions: SolutionItem[];
}

export function FeedbackTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [pending, setPending] = useState<AuditLogItem[]>([]);
  const [recentSolutions, setRecentSolutions] = useState<SolutionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedPendingId, setSelectedPendingId] = useState<number | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);

  const [refId, setRefId] = useState('0');
  const [categoryTag, setCategoryTag] = useState('表面缺陷检测');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState('');
  const [chars, setChars] = useState(0);
  const [uploadBusy, setUploadBusy] = useState<'parse' | 'ingest' | 'diff_advice' | null>(null);
  const [diffAdvice, setDiffAdvice] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await adminFetch<PendingFeedbackResp>('/api/admin/feedback/pending', token);
      setPending(data.pending);
      setRecentSolutions(data.recent_solutions);
      setSelectedPendingId((prev) =>
        prev && data.pending.some((item) => item.id === prev)
          ? prev
          : (data.pending[0]?.id ?? null),
      );
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载待复核数据失败');
    } finally {
      setLoading(false);
    }
  }, [token, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const callUpload = async (
    targetFile: File,
    action: 'parse' | 'ingest' | 'diff_advice',
  ) => {
    setUploadBusy(action);
    try {
      const fd = new FormData();
      fd.append('file', targetFile);
      fd.append('action', action);
      fd.append('category', categoryTag.trim() || '表面缺陷检测');
      fd.append('ref_id', refId);
      const { data, message } = await adminFetch<{
        preview?: string;
        chars?: number;
        advice?: string;
      }>('/api/admin/feedback/upload', token, {
        method: 'POST',
        body: fd,
      });
      if (action === 'parse') {
        setPreview(data.preview || '');
        setChars(data.chars || 0);
      } else if (action === 'ingest') {
        onNotify('success', message);
        onMutated();
      } else if (action === 'diff_advice') {
        setDiffAdvice(data.advice || '');
        onNotify('success', message);
        onMutated();
      }
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '操作失败');
    } finally {
      setUploadBusy(null);
    }
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const picked = e.target.files?.[0] ?? null;
    setFile(picked);
    setDiffAdvice('');
    if (picked) {
      void callUpload(picked, 'parse');
    } else {
      setPreview('');
      setChars(0);
    }
  };

  const handleReview = async (decision: 'approved' | 'rejected') => {
    if (!selectedPendingId) return;
    setReviewBusy(true);
    try {
      const { message } = await adminFetch(
        `/api/admin/feedback/${selectedPendingId}/review`,
        token,
        {
          method: 'POST',
          body: JSON.stringify({ decision }),
        },
      );
      onNotify('success', message);
      await loadData();
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '审核操作失败');
    } finally {
      setReviewBusy(false);
    }
  };

  const activePending = pending.find((item) => item.id === selectedPendingId) ?? null;

  return (
    <div className="flex flex-col gap-4">
      <AdminCard className="flex flex-col gap-4">
        <div className="border-border-light flex flex-wrap items-center justify-between gap-2 border-b pb-3">
          <div>
            <h2 className="text-sm font-semibold">1. 人工复核定稿方案上传与差异归因</h2>
            <p className="text-text-secondary mt-0.5 text-xs">
              上传甲方工程师修订后的定稿方案（.docx / .html / .md / .txt），可一键沉淀至 LightRAG 优质案例库或生成差异归因调优建议。
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <label className="flex flex-col gap-1 text-xs md:col-span-2">
            <span className="text-text-secondary">关联原生成方案（可选，用于差异归因对比）</span>
            <select
              value={refId}
              onChange={(e) => {
                const nextId = e.target.value;
                setRefId(nextId);
                const match = recentSolutions.find((s) => String(s.id) === nextId);
                if (match?.solution_category) {
                  setCategoryTag(match.solution_category);
                }
              }}
              className={SELECT_CLASS}
            >
              <option value="0">不关联原记录（直接作为新增优质案例入库）</option>
              {recentSolutions.map((s) => (
                <option key={s.id} value={String(s.id)}>
                  #{s.id} [{s.solution_category}] {s.title.slice(0, 48)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs">
            <span className="text-text-secondary">案例分类标签</span>
            <Input
              value={categoryTag}
              onChange={(e) => setCategoryTag(e.target.value)}
              className="h-9"
            />
          </label>
        </div>

        <label className="border-border-medium bg-surface-tertiary hover:border-border-heavy flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-6 text-center transition-colors">
          <FileUp className="text-text-secondary size-6" aria-hidden="true" />
          <div className="text-sm font-medium">
            {file ? `已选择：${file.name}（共 ${chars} 字）` : '点击选择人工复核定稿方案文件'}
          </div>
          <div className="text-text-secondary text-xs">
            支持 .pdf / .docx / .pptx / .html / .md / .txt
          </div>
          <input
            type="file"
            accept=".pdf,.docx,.pptx,.html,.htm,.md,.txt"
            onChange={handleFileChange}
            className="hidden"
          />
        </label>

        {preview && (
          <div className="flex flex-col gap-3">
            <div className="bg-surface-tertiary border-border-light max-h-48 overflow-auto rounded-lg border p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap">
              {preview}
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                disabled={!file || uploadBusy !== null}
                onClick={() => file && callUpload(file, 'ingest')}
                className="bg-surface-inverted text-text-inverted hover:opacity-90 h-9 gap-1.5"
              >
                {uploadBusy === 'ingest' ? (
                  <Spinner className="size-4" />
                ) : (
                  <Upload className="size-4" />
                )}
                写入 LightRAG 优质案例库
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!file || uploadBusy !== null}
                onClick={() => file && callUpload(file, 'diff_advice')}
                className="h-9 gap-1.5"
              >
                {uploadBusy === 'diff_advice' ? (
                  <Spinner className="size-4" />
                ) : (
                  <Sparkles className="size-4" />
                )}
                对比原方案生成差异归因建议
              </Button>
            </div>
          </div>
        )}

        {diffAdvice && (
          <div className="border-border-medium bg-surface-tertiary rounded-xl border p-4">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold">
              <Sparkles className="size-3.5 text-blue-500" aria-hidden="true" />
              差异归因与调优建议（请人工审核后在「系统调优」页签生效）
            </div>
            <div className="text-sm leading-relaxed whitespace-pre-wrap">{diffAdvice}</div>
          </div>
        )}
      </AdminCard>

      <AdminCard className="p-0 overflow-hidden">
        <div className="border-border-light flex items-center justify-between border-b px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold">
              2. 待审核历史记录逐条反哺 ({pending.length})
            </h2>
            <p className="text-text-secondary mt-0.5 text-xs">
              抽查工具调用与方案生成留痕，优质样本审核通过后自动推送 LightRAG 知识图谱。
            </p>
          </div>
        </div>

        {loading ? (
          <LoadingBlock text="正在加载待审核记录..." />
        ) : pending.length === 0 ? (
          <EmptyBlock text="当前所有记录均已审核完毕" />
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12">
            <div className="border-border-light max-h-96 divide-y overflow-auto lg:col-span-5 lg:border-e">
              {pending.map((row) => {
                const active = row.id === activePending?.id;
                return (
                  <button
                    key={row.id}
                    type="button"
                    onClick={() => setSelectedPendingId(row.id)}
                    className={cn(
                      'border-border-light flex w-full flex-col gap-1 px-4 py-3 text-start transition-colors',
                      active ? 'bg-surface-active-alt' : 'hover:bg-surface-hover',
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-medium">#{row.id}</span>
                      <StatusBadge label={row.tool_name} variant="neutral" />
                    </div>
                    <div className="line-clamp-2 text-xs">
                      {row.question || row.result_summary || '（无提问文本）'}
                    </div>
                    <div className="text-text-secondary text-[11px]">{row.created_at}</div>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-col gap-3 p-5 lg:col-span-7">
              {activePending ? (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold">记录 #{activePending.id}</span>
                      <StatusBadge label={activePending.solution_category} variant="info" />
                      {activePending.issue_category && (
                        <StatusBadge label={activePending.issue_category} variant="danger" />
                      )}
                    </div>
                    <span className="text-text-secondary text-xs">{activePending.created_at}</span>
                  </div>

                  <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                    <div className="bg-surface-tertiary border-border-light rounded-lg border p-2.5">
                      <div className="text-text-secondary mb-0.5">调用工具</div>
                      <div className="font-mono">{activePending.tool_name}</div>
                    </div>
                    <div className="bg-surface-tertiary border-border-light rounded-lg border p-2.5">
                      <div className="text-text-secondary mb-0.5">触发用户</div>
                      <div>{activePending.user_email || '匿名/内网'}</div>
                    </div>
                  </div>

                  <div className="bg-surface-tertiary border-border-light rounded-lg border p-3 text-xs">
                    <div className="text-text-secondary mb-1 font-medium">问题 / 摘要</div>
                    <div className="leading-relaxed whitespace-pre-wrap">
                      {activePending.question || '—'}
                    </div>
                    {activePending.result_summary && (
                      <div className="border-border-light mt-2 border-t pt-2">
                        <span className="text-text-secondary">执行结果：</span>
                        {activePending.result_summary}
                      </div>
                    )}
                    {activePending.solution_preview && (
                      <pre className="border-border-light text-text-secondary mt-2 max-h-40 overflow-auto border-t pt-2 font-mono text-[11px] whitespace-pre-wrap">
                        {activePending.solution_preview}
                      </pre>
                    )}
                  </div>

                  <div className="mt-auto flex flex-wrap gap-2 pt-2">
                    <Button
                      type="button"
                      size="sm"
                      disabled={reviewBusy}
                      onClick={() => handleReview('approved')}
                      className="bg-surface-inverted text-text-inverted hover:opacity-90 h-9 gap-1.5"
                    >
                      {reviewBusy ? <Spinner className="size-4" /> : <Check className="size-4" />}
                      审核通过并反哺 LightRAG
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={reviewBusy}
                      onClick={() => handleReview('rejected')}
                      className="h-9 gap-1.5 text-red-600 dark:text-red-400"
                    >
                      <XCircle className="size-4" />
                      标记驳回
                    </Button>
                  </div>
                </>
              ) : (
                <EmptyBlock text="选择左侧记录以查看审核详情" />
              )}
            </div>
          </div>
        )}
      </AdminCard>
    </div>
  );
}
