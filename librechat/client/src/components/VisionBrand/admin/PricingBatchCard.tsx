import { useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, FileSpreadsheet, Upload } from 'lucide-react';
import { Button } from '@librechat/client';
import { adminFetch, getAdminApiBase } from './api';
import { AdminCard } from './ui';

interface BatchPreviewResult {
  ok: boolean;
  dry_run: boolean;
  message: string;
  total_rows?: number;
  valid_count?: number;
  imported_count?: number;
  error_count?: number;
  preview?: Array<{
    _row: number;
    model_raw: string;
    brand: string;
    unit_price: number;
    currency: string;
    min_qty: number;
    max_qty: number | null;
    valid_from: string;
    valid_to: string;
  }>;
  errors?: string[];
}

export function PricingBatchCard({
  token,
  onNotify,
  onImported,
}: {
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onImported: () => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<BatchPreviewResult | null>(null);

  const handleDownloadTemplate = async () => {
    try {
      const resp = await fetch(`${getAdminApiBase()}/api/admin/pricing/template`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) {
        throw new Error(`下载失败（HTTP ${resp.status}）`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'vision_pricing_template.csv';
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '模板下载失败');
    }
  };

  const runBatch = async (dryRun: boolean) => {
    if (!file) {
      onNotify('error', '请先选择 .xlsx 或 .csv 报价文件');
      return;
    }
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', file);
      form.append('dry_run', dryRun ? 'true' : 'false');
      const res = await adminFetch<BatchPreviewResult>('/api/admin/pricing/batch-import', token, {
        method: 'POST',
        body: form,
      });
      setPreview(res.data);
      onNotify('success', res.message);
      if (!dryRun) {
        setFile(null);
        if (inputRef.current) {
          inputRef.current.value = '';
        }
        onImported();
      }
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '批量处理失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <AdminCard className="p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <FileSpreadsheet className="size-4 text-emerald-600 dark:text-emerald-400" />
          批量导入报价单（支持 Excel .xlsx / .csv，自动预检区间冲突）
        </div>
        <Button type="button" size="sm" variant="outline" onClick={() => void handleDownloadTemplate()} className="h-8 text-xs">
          <Download className="mr-1 size-3.5" />
          下载标准模板
        </Button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2.5">
        <input
          ref={inputRef}
          type="file"
          accept=".xlsx,.csv"
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
            setPreview(null);
          }}
          className="hidden"
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => inputRef.current?.click()}
          className="h-8 text-xs"
        >
          <Upload className="mr-1.5 size-3.5 text-blue-600 dark:text-blue-400" />
          选择报价文件（.xlsx / .csv）
        </Button>
        <span className="border-border-light bg-surface-secondary text-text-secondary max-w-xs truncate rounded-md border px-2.5 py-1 text-xs">
          {file ? file.name : '未选择文件'}
        </span>
        <Button type="button" size="sm" variant="outline" disabled={!file || busy} onClick={() => void runBatch(true)} className="h-8 text-xs">
          {busy ? '处理中...' : '1. 预检冲突'}
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!file || busy || !preview?.dry_run || (preview.valid_count ?? 0) === 0}
          onClick={() => void runBatch(false)}
          className="h-8 bg-emerald-600 text-xs text-white hover:bg-emerald-700 disabled:opacity-50"
        >
          <CheckCircle2 className="mr-1 size-3.5" />
          2. 确认批量入库{preview?.valid_count ? `（${preview.valid_count} 条）` : ''}
        </Button>
      </div>

      {preview && (
        <div className="border-border-light bg-surface-secondary/50 mt-3 rounded-lg border p-3 text-xs">
          <div className="flex flex-wrap items-center gap-3 font-medium">
            <span>解析总计：{preview.total_rows ?? preview.imported_count ?? 0} 行</span>
            <span className="text-emerald-700 dark:text-emerald-300">
              {preview.dry_run ? `通过校验：${preview.valid_count ?? 0} 行` : `成功入库：${preview.imported_count ?? 0} 条`}
            </span>
            {(preview.error_count ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1 text-red-600 dark:text-red-400">
                <AlertTriangle className="size-3.5" />
                异常/冲突：{preview.error_count} 行
              </span>
            )}
          </div>
          {(preview.errors?.length ?? 0) > 0 && (
            <ul className="mt-2 max-h-28 space-y-1 overflow-auto rounded bg-red-500/8 p-2 text-[11px] text-red-600 dark:text-red-400">
              {preview.errors!.map((e, i) => (
                <li key={i}>• {e}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </AdminCard>
  );
}
