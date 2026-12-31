import { memo, useCallback, useEffect, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  BadgeDollarSign,
  Clock,
  Cpu,
  Database,
  FileCheck2,
  FolderKanban,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  Sliders,
  UploadCloud,
  Users,
} from 'lucide-react';
import { Button } from '@librechat/client';
import { SystemRoles } from 'librechat-data-provider';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import useDrawerViewport from '~/hooks/Nav/useDrawerViewport';
import { useAuthContext, useDocumentTitle } from '~/hooks';
import { cn } from '~/utils';
import { adminFetch, type OverviewMetrics } from './admin/api';
import { ConfigTab } from './admin/ConfigTab';
import { FeedbackTab } from './admin/FeedbackTab';
import { HardwareCatalogTab } from './admin/HardwareCatalogTab';
import { KnowledgeBaseTab } from './admin/KnowledgeBaseTab';
import { LogsTab } from './admin/LogsTab';
import { PricingTab } from './admin/PricingTab';
import { SolutionsTab } from './admin/SolutionsTab';
import { KpiStatCard, ToastBanner } from './admin/ui';
import { UsersTab } from './admin/UsersTab';

type AdminTabId = 'solutions' | 'catalog' | 'pricing' | 'kb' | 'users' | 'feedback' | 'config' | 'logs';

const NAV_TABS: Array<{ id: AdminTabId; label: string; Icon: typeof FolderKanban }> = [
  { id: 'solutions', label: '方案管理', Icon: FolderKanban },
  { id: 'catalog', label: '硬件参数库', Icon: Cpu },
  { id: 'pricing', label: '报价权限', Icon: BadgeDollarSign },
  { id: 'kb', label: '知识库', Icon: Database },
  { id: 'users', label: '用户权限', Icon: Users },
  { id: 'feedback', label: '复核反哺', Icon: UploadCloud },
  { id: 'config', label: '系统调优', Icon: Sliders },
  { id: 'logs', label: '审计日志', Icon: ScrollText },
];

function AdminPanelPage() {
  const { user, token } = useAuthContext();
  if (!token || !user) return null;
  if (user.role !== SystemRoles.ADMIN) return <Navigate to="/c/new" replace />;
  return <AdminWorkspace key={JSON.stringify([user.email, token])} />;
}

function AdminWorkspace() {
  const { user, token } = useAuthContext();
  const [denied, setDenied] = useState(false);
  const navigate = useNavigate();
  const isSmallScreen = useDrawerViewport();

  const [activeTab, setActiveTab] = useState<AdminTabId>('solutions');
  const [overview, setOverview] = useState<OverviewMetrics | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [toast, setToast] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  useDocumentTitle('管理后台 | 机器视觉智能选型系统');

  const notify = useCallback((type: 'success' | 'error', text: string) => {
    setToast({ type, text });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 5000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const loadOverview = useCallback(async () => {
    if (!token) return;
    setRefreshing(true);
    try {
      const { data } = await adminFetch<OverviewMetrics>('/api/admin/overview', token);
      setOverview(data);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : '获取管理后台概览失败');
    } finally {
      setRefreshing(false);
    }
  }, [token, notify]);

  useEffect(() => {
    const deny = () => setDenied(true);
    window.addEventListener('vision-admin-denied', deny);
    window.addEventListener('focus', loadOverview);
    void loadOverview();
    return () => {
      window.removeEventListener('vision-admin-denied', deny);
      window.removeEventListener('focus', loadOverview);
    };
  }, [loadOverview]);

  if (denied) return <Navigate to="/c/new" replace />;
  if (!overview) return <div role="status">{toast?.text ?? '…'}</div>;

  const handleGlobalRefresh = () => {
    void loadOverview();
    setRefreshTick((n) => n + 1);
  };

  return (
    <div className="bg-presentation text-text-primary flex h-full w-full flex-col overflow-hidden">
      <header className="border-border-light bg-presentation flex flex-wrap items-center justify-between gap-3 border-b px-6 py-3">
        <div className="flex items-center gap-2.5">
          {isSmallScreen && <OpenSidebar />}
          <div className="bg-surface-tertiary border-border-light flex size-8 items-center justify-center rounded-lg border">
            <ShieldCheck className="size-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-sm font-semibold leading-tight">管理后台</h1>
            <p className="text-text-secondary text-xs">
              {user?.email ? `当前管理员：${user.email}` : '机器视觉知识库运营与审计控制台'}
            </p>
          </div>
        </div>

        <nav
          aria-label="管理后台模块导航"
          className="border-border-light inline-flex flex-wrap items-center rounded-lg border p-0.5"
        >
          {NAV_TABS.map(({ id, label, Icon }) => (
            <Button
              key={id}
              type="button"
              size="sm"
              variant="ghost"
              aria-pressed={activeTab === id}
              className={cn(
                'h-8 gap-1.5 rounded-md px-3 text-xs',
                activeTab === id && 'bg-surface-active-alt text-text-primary',
              )}
              onClick={() => setActiveTab(id)}
            >
              <Icon className="size-3.5" aria-hidden="true" />
              <span>{label}</span>
              {id === 'feedback' && (overview?.pending_reviews ?? 0) > 0 && (
                <span className="rounded-full bg-amber-500/15 px-1.5 text-[10px] font-semibold text-amber-600 dark:text-amber-400">
                  {overview?.pending_reviews}
                </span>
              )}
            </Button>
          ))}
        </nav>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 gap-1.5 text-xs"
            disabled={refreshing}
            onClick={handleGlobalRefresh}
          >
            <RefreshCw className={cn('size-3.5', refreshing && 'animate-spin')} aria-hidden="true" />
            刷新
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 gap-1.5 text-xs"
            onClick={() => navigate('/c/new')}
          >
            <ArrowLeft className="size-3.5" aria-hidden="true" />
            返回对话
          </Button>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
        <div className="mx-auto flex w-full max-w-[92rem] min-w-0 flex-col gap-4 px-6 py-5">
          <ToastBanner toast={toast} onClose={() => setToast(null)} />

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiStatCard
              label="已生成视觉方案"
              value={overview?.solutions_total ?? '—'}
              hint={
                overview?.category_breakdown?.length
                  ? `Top 分类：${overview.category_breakdown[0].category} (${overview.category_breakdown[0].count})`
                  : '支持分类、检索与离线导出'
              }
              icon={<FileCheck2 className="size-4" aria-hidden="true" />}
              tone="blue"
            />
            <KpiStatCard
              label="待审核复核记录"
              value={overview?.pending_reviews ?? '—'}
              hint={`累计工具调用审计 ${overview?.audit_total ?? 0} 条`}
              icon={<Clock className="size-4" aria-hidden="true" />}
              tone="amber"
            />
            <KpiStatCard
              label="人工问题标注"
              value={overview?.annotated_issues ?? '—'}
              hint={`后台配置操作留痕 ${overview?.op_logs_total ?? 0} 条`}
              icon={<AlertTriangle className="size-4" aria-hidden="true" />}
              tone="neutral"
            />
            <KpiStatCard
              label="注册用户数"
              value={overview?.users_total ?? '—'}
              hint="与 LibreChat 登录态与权限实时同步"
              icon={<Users className="size-4" aria-hidden="true" />}
              tone="emerald"
            />
          </div>

          <div key={`${activeTab}-${refreshTick}`}>
            {activeTab === 'solutions' && (
              <SolutionsTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
            {activeTab === 'catalog' && (
              <HardwareCatalogTab token={token} onNotify={notify} />
            )}
            {activeTab === 'pricing' && (
              <PricingTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
            {activeTab === 'kb' && (
              <KnowledgeBaseTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
            {activeTab === 'users' && (
              <UsersTab
                token={token}
                currentUserEmail={user?.email ?? ''}
                onNotify={notify}
                onMutated={loadOverview}
              />
            )}
            {activeTab === 'feedback' && (
              <FeedbackTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
            {activeTab === 'config' && (
              <ConfigTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
            {activeTab === 'logs' && (
              <LogsTab token={token} onNotify={notify} onMutated={loadOverview} />
            )}
          </div>
        </div>
      </main>
    </div>
  );
}

export default memo(AdminPanelPage);
