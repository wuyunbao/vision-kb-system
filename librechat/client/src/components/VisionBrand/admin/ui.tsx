import type { ReactNode } from 'react';
import { AlertCircle, CheckCircle2, X } from 'lucide-react';
import { Spinner } from '@librechat/client';
import { cn } from '~/utils';

export const SELECT_CLASS =
  'h-9 w-full rounded-lg border border-border-medium bg-surface-tertiary px-3 text-sm text-text-primary outline-none transition-colors hover:border-border-heavy focus:border-border-heavy';

export const TEXTAREA_CLASS =
  'w-full rounded-lg border border-border-medium bg-surface-tertiary p-3 text-sm text-text-primary outline-none transition-colors placeholder:text-text-secondary hover:border-border-heavy focus:border-border-heavy';

export function AdminCard({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={cn(
        'border-chart-widget-stroke bg-chart-widget-surface min-w-0 rounded-xl border p-5',
        className,
      )}
    >
      {children}
    </section>
  );
}

export function KpiStatCard({
  label,
  value,
  hint,
  icon,
  tone = 'neutral',
}: {
  label: string;
  value: number | string;
  hint?: string;
  icon: ReactNode;
  tone?: 'neutral' | 'blue' | 'amber' | 'emerald';
}) {
  const toneClass = {
    neutral: 'bg-surface-tertiary text-text-secondary',
    blue: 'bg-blue-500/10 text-blue-600 dark:text-blue-400',
    amber: 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
    emerald: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  }[tone];

  return (
    <AdminCard className="flex items-start justify-between gap-3 p-4">
      <div className="min-w-0">
        <div className="text-text-secondary text-xs font-medium">{label}</div>
        <div className="text-text-primary mt-1.5 text-2xl font-semibold tracking-tight tabular-nums">
          {value}
        </div>
        {hint && <div className="text-text-secondary mt-1 truncate text-xs">{hint}</div>}
      </div>
      <div className={cn('flex size-9 shrink-0 items-center justify-center rounded-lg', toneClass)}>
        {icon}
      </div>
    </AdminCard>
  );
}

export function StatusBadge({
  label,
  variant = 'neutral',
}: {
  label: string;
  variant?: 'neutral' | 'success' | 'warning' | 'danger' | 'info';
}) {
  const styles = {
    neutral: 'bg-surface-tertiary text-text-secondary border-border-light',
    success:
      'bg-emerald-500/10 text-emerald-700 border-emerald-500/20 dark:text-emerald-300',
    warning: 'bg-amber-500/10 text-amber-700 border-amber-500/20 dark:text-amber-300',
    danger: 'bg-red-500/10 text-red-700 border-red-500/20 dark:text-red-300',
    info: 'bg-blue-500/10 text-blue-700 border-blue-500/20 dark:text-blue-300',
  }[variant];

  return (
    <span
      className={cn(
        'inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap',
        styles,
      )}
    >
      {label}
    </span>
  );
}

export function ReviewStatusBadge({ status }: { status: string }) {
  if (status === 'approved') {
    return <StatusBadge label="已反哺" variant="success" />;
  }
  if (status === 'rejected') {
    return <StatusBadge label="已驳回" variant="danger" />;
  }
  return <StatusBadge label="待审核" variant="warning" />;
}

export function ToastBanner({
  toast,
  onClose,
}: {
  toast: { type: 'success' | 'error'; text: string } | null;
  onClose: () => void;
}) {
  if (!toast) {
    return null;
  }
  const isErr = toast.type === 'error';
  return (
    <div
      role="status"
      className={cn(
        'flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-sm',
        isErr
          ? 'border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300'
          : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
      )}
    >
      <div className="flex items-center gap-2">
        {isErr ? (
          <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
        ) : (
          <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
        )}
        <span>{toast.text}</span>
      </div>
      <button
        type="button"
        onClick={onClose}
        aria-label="关闭提示"
        className="hover:bg-surface-hover rounded p-1 transition-colors"
      >
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}

export function LoadingBlock({ text = '正在加载数据...' }: { text?: string }) {
  return (
    <AdminCard className="flex min-h-48 flex-col items-center justify-center gap-3">
      <Spinner tone="secondary" className="size-6" />
      <span className="text-text-secondary text-sm">{text}</span>
    </AdminCard>
  );
}

export function EmptyBlock({ text }: { text: string }) {
  return (
    <div className="text-text-secondary flex min-h-36 items-center justify-center text-sm">
      {text}
    </div>
  );
}
