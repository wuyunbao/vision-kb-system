import { useCallback, useEffect, useState, type ChangeEvent } from 'react';
import {
  CheckCircle2,
  Database,
  Eye,
  FileUp,
  Network,
  RefreshCw,
  Trash2,
  Upload,
  XCircle,
} from 'lucide-react';
import { Button, Input, Spinner } from '@librechat/client';
import { cn } from '~/utils';
import { adminFetch, type KbStatusData, type KbUploadResult } from './api';
import {
  AdminCard,
  EmptyBlock,
  LoadingBlock,
  SELECT_CLASS,
  StatusBadge,
} from './ui';

const DEFAULT_CATEGORIES = [
  '通用基础/原理',
  '表面缺陷检测',
  '尺寸测量',
  '定位引导',
  '读码识别',
  '3D轮廓/拆垛',
  '现场排障',
];

export function KnowledgeBaseTab({
  token,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [status, setStatus] = useState<KbStatusData | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const [docType, setDocType] = useState('厂商手册/规格书');
  const [category, setCategory] = useState('通用基础/原理');
  const [customCategory, setCustomCategory] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [previewInfo, setPreviewInfo] = useState<{
    filename: string;
    chars: number;
    preview: string;
  } | null>(null);
  const [parsing, setParsing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [results, setResults] = useState<KbUploadResult[]>([]);

  const loadStatus = useCallback(
    async (silent = false) => {
      if (silent) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      try {
        const { data } = await adminFetch<KbStatusData>('/api/admin/kb/status', token);
        setStatus(data);
      } catch (err) {
        onNotify('error', err instanceof Error ? err.message : '获取知识库状态失败');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [token, onNotify],
  );

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const handleFilePick = (e: ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    if (picked.length === 0) return;
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`));
      const merged = [...prev];
      for (const f of picked) {
        if (!seen.has(`${f.name}:${f.size}`)) {
          merged.push(f);
        }
      }
      return merged;
    });
    setResults([]);
    e.target.value = '';
  };

  const handlePreview = async (target: File) => {
    setParsing(true);
    try {
      const fd = new FormData();
      fd.append('file', target);
      const { data } = await adminFetch<{ filename: string; chars: number; preview: string }>(
        '/api/admin/kb/parse',
        token,
        { method: 'POST', body: fd },
      );
      setPreviewInfo(data);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '文档解析预览失败');
    } finally {
      setParsing(false);
    }
  };

  const handleBatchUpload = async () => {
    if (files.length === 0) return;
    setUploading(true);
    setResults([]);
    try {
      const fd = new FormData();
      fd.append('doc_type', docType);
      fd.append('category', customCategory.trim() || category);
      for (const f of files) {
        fd.append('files', f);
      }
      const { data, message } = await adminFetch<{
        results: KbUploadResult[];
        succeeded: number;
        total: number;
      }>('/api/admin/kb/upload', token, { method: 'POST', body: fd });
      setResults(data.results);
      if (data.succeeded > 0) {
        onNotify('success', message);
        setFiles([]);
        setPreviewInfo(null);
        await loadStatus(true);
        onMutated();
      } else {
        onNotify('error', `${message}，请检查文件格式或扫描版 PDF 文本质量`);
      }
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '批量上传失败');
    } finally {
      setUploading(false);
    }
  };

  if (loading) {
    return <LoadingBlock text="正在连接 LightRAG 知识图谱服务..." />;
  }

  const sc = status?.status_counts ?? {};
  const processed = sc.processed ?? 0;
  const inQueue = (sc.pending ?? 0) + (sc.processing ?? 0) + (sc.analyzing ?? 0) + (sc.parsing ?? 0);
  const failed = sc.failed ?? 0;

  return (
    <div className="flex flex-col gap-4">
      <AdminCard className="flex flex-col gap-4">
        <div className="border-border-light flex flex-wrap items-center justify-between gap-3 border-b pb-3">
          <div className="flex items-center gap-2">
            <Database className="size-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-semibold">LightRAG 知识图谱实时状态</h2>
              <p className="text-text-secondary text-xs">
                嵌入模型：{status?.embedding_model || '—'} · 抽取模型：{status?.llm_model || '—'}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <StatusBadge
              label={status?.healthy ? '图谱引擎在线' : '图谱引擎异常'}
              variant={status?.healthy ? 'success' : 'danger'}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={refreshing}
              onClick={() => void loadStatus(true)}
              className="h-8 gap-1.5 text-xs"
            >
              <RefreshCw className={cn('size-3.5', refreshing && 'animate-spin')} />
              刷新队列
            </Button>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {[
            { label: '已入库文档', value: processed, tone: 'text-emerald-600 dark:text-emerald-400' },
            { label: '处理中队列', value: inQueue, tone: 'text-amber-600 dark:text-amber-400' },
            { label: '解析失败', value: failed, tone: failed > 0 ? 'text-red-600 dark:text-red-400' : '' },
            { label: '图谱实体节点', value: status?.node_count ?? 0, tone: 'text-blue-600 dark:text-blue-400' },
            { label: '图谱关系边', value: status?.edge_count ?? 0, tone: '' },
          ].map((stat) => (
            <div
              key={stat.label}
              className="bg-surface-tertiary border-border-light rounded-lg border p-3"
            >
              <div className="text-text-secondary text-xs">{stat.label}</div>
              <div className={cn('mt-1 text-xl font-semibold tabular-nums', stat.tone)}>
                {stat.value}
              </div>
            </div>
          ))}
        </div>

        {(status?.sample_entities?.length ?? 0) > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-text-secondary me-1 inline-flex items-center gap-1 text-xs">
              <Network className="size-3.5" aria-hidden="true" />
              图谱样例实体：
            </span>
            {status?.sample_entities.map((ent) => (
              <StatusBadge key={ent} label={ent} variant="neutral" />
            ))}
          </div>
        )}
      </AdminCard>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <AdminCard className="flex flex-col gap-4 lg:col-span-7">
          <div className="border-border-light border-b pb-3">
            <h2 className="text-sm font-semibold">上传文档至知识库（仅管理员）</h2>
            <p className="text-text-secondary mt-0.5 text-xs">
              支持批量上传厂商手册、选型规则、行业案例或 PPT 方案（.pdf / .docx / .pptx / .html / .md / .txt），系统自动提取文本并推送 LightRAG 建索引。
            </p>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-text-secondary">文档类型</span>
              <select
                value={docType}
                onChange={(e) => setDocType(e.target.value)}
                className={SELECT_CLASS}
              >
                {(status?.doc_types || ['厂商手册/规格书', '行业落地案例', '选型规则/FAQ']).map(
                  (dt) => (
                    <option key={dt} value={dt}>
                      {dt}
                    </option>
                  ),
                )}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-text-secondary">业务分类</span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className={SELECT_CLASS}
              >
                {DEFAULT_CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-text-secondary">自定义分类（可选）</span>
              <Input
                placeholder="如：锂电焊接/巴斯勒"
                value={customCategory}
                onChange={(e) => setCustomCategory(e.target.value)}
                className="h-9"
              />
            </label>
          </div>

          <label className="border-border-medium bg-surface-tertiary hover:border-border-heavy flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-7 text-center transition-colors">
            <FileUp className="text-text-secondary size-6" aria-hidden="true" />
            <div className="text-sm font-medium">点击选择一个或多个知识库文档</div>
            <div className="text-text-secondary text-xs">
              支持 .pdf / .docx / .pptx / .html / .md / .txt（扫描版 PDF 请先 OCR）
            </div>
            <input
              type="file"
              multiple
              accept=".pdf,.docx,.pptx,.html,.htm,.md,.txt"
              onChange={handleFilePick}
              className="hidden"
            />
          </label>

          {files.length > 0 && (
            <div className="border-border-light flex flex-col gap-2 rounded-xl border p-3">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium">待上传文件队列 ({files.length})</span>
                <button
                  type="button"
                  onClick={() => {
                    setFiles([]);
                    setPreviewInfo(null);
                  }}
                  className="text-text-secondary hover:text-text-primary text-xs"
                >
                  清空队列
                </button>
              </div>
              <div className="divide-border-light max-h-44 divide-y overflow-auto">
                {files.map((f, idx) => (
                  <div
                    key={`${f.name}-${idx}`}
                    className="flex items-center justify-between gap-2 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-medium">{f.name}</div>
                      <div className="text-text-secondary text-[11px]">
                        {(f.size / 1024).toFixed(1)} KB
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={parsing}
                        onClick={() => void handlePreview(f)}
                        className="h-7 gap-1 px-2 text-xs"
                      >
                        <Eye className="size-3" />
                        预览解析
                      </Button>
                      <button
                        type="button"
                        aria-label={`移除 ${f.name}`}
                        onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                        className="text-text-secondary hover:bg-surface-hover rounded p-1"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <Button
                type="button"
                size="sm"
                disabled={uploading}
                onClick={() => void handleBatchUpload()}
                className="bg-surface-inverted text-text-inverted hover:opacity-90 mt-1 h-9 gap-1.5"
              >
                {uploading ? <Spinner className="size-4" /> : <Upload className="size-4" />}
                批量解析并推送至 LightRAG 知识库 ({files.length} 份)
              </Button>
            </div>
          )}

          {previewInfo && (
            <div className="border-border-light bg-surface-tertiary rounded-xl border p-3">
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="font-semibold">解析预览：{previewInfo.filename}</span>
                <span className="text-text-secondary">共提取 {previewInfo.chars} 字</span>
              </div>
              <pre className="max-h-48 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
                {previewInfo.preview || '（未提取到有效文本）'}
              </pre>
            </div>
          )}

          {results.length > 0 && (
            <div className="border-border-light flex flex-col gap-1.5 rounded-xl border p-3 text-xs">
              <div className="font-semibold">本次批量入库结果</div>
              {results.map((r) => (
                <div key={r.filename} className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    {r.ok ? (
                      <CheckCircle2 className="size-3.5 shrink-0 text-emerald-500" />
                    ) : (
                      <XCircle className="size-3.5 shrink-0 text-red-500" />
                    )}
                    <span className="truncate font-medium">{r.filename}</span>
                  </div>
                  <span className="text-text-secondary shrink-0">
                    {r.chars > 0 ? `${r.chars} 字 · ` : ''}
                    {r.message}
                  </span>
                </div>
              ))}
            </div>
          )}
        </AdminCard>

        <AdminCard className="p-0 lg:col-span-5 overflow-hidden">
          <div className="border-border-light flex items-center justify-between border-b px-5 py-3.5">
            <h2 className="text-sm font-semibold">最近知识库入库留痕</h2>
            <span className="text-text-secondary text-xs">
              共 {status?.recent_uploads.length ?? 0} 条
            </span>
          </div>
          {(status?.recent_uploads.length ?? 0) === 0 ? (
            <EmptyBlock text="暂无后台上传入库记录" />
          ) : (
            <div className="divide-border-light max-h-[32rem] divide-y overflow-auto">
              {status?.recent_uploads.map((item) => (
                <div key={item.id} className="hover:bg-surface-hover px-4 py-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium">{item.target}</span>
                    <StatusBadge label={item.action} variant="info" />
                  </div>
                  <div className="text-text-secondary mt-1 flex items-center justify-between text-[11px]">
                    <span>操作人：{item.operator_email}</span>
                    <span className="tabular-nums">{item.created_at}</span>
                  </div>
                  {item.detail && Object.keys(item.detail).length > 0 && (
                    <div className="text-text-secondary mt-1 truncate font-mono text-[11px]">
                      {JSON.stringify(item.detail)}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </AdminCard>
      </div>
    </div>
  );
}
