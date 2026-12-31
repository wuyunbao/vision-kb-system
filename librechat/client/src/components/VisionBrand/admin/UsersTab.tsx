import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Lock, Shield, UserPlus, Users } from 'lucide-react';
import { Button, Input, Spinner } from '@librechat/client';
import { cn } from '~/utils';
import { adminFetch, type UserItem } from './api';
import { AdminCard, EmptyBlock, LoadingBlock, StatusBadge } from './ui';

interface UsersResponse {
  items: UserItem[];
}

function displayFixedUsername(u: UserItem): string {
  if (u.username && u.username.trim()) {
    return u.username.trim();
  }
  const e = (u.email || '').trim();
  return e.toLowerCase().endsWith('@visionkb.local') ? e.split('@')[0] : e || '—';
}

export function UsersTab({
  token,
  currentUserEmail,
  onNotify,
  onMutated,
}: {
  token: string | undefined;
  currentUserEmail: string;
  onNotify: (type: 'success' | 'error', text: string) => void;
  onMutated: () => void;
}) {
  const [users, setUsers] = useState<UserItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [busyEmail, setBusyEmail] = useState<string | null>(null);

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<'USER' | 'ADMIN'>('USER');

  const loadUsers = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await adminFetch<UsersResponse>('/api/admin/users', token);
      setUsers(data.items);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '加载用户列表失败');
    } finally {
      setLoading(false);
    }
  }, [token, onNotify]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = username.trim().toLowerCase();
    if (!/^[a-zA-Z0-9_.-]{3,32}$/.test(cleaned)) {
      onNotify('error', '用户名需为 3～32 位字母、数字、下划线(_)、点(.)或连字符(-)');
      return;
    }
    if (password.length < 8) {
      onNotify('error', '初始密码至少 8 位');
      return;
    }
    setSubmitting(true);
    try {
      const { message } = await adminFetch('/api/admin/users', token, {
        method: 'POST',
        body: JSON.stringify({
          username: cleaned,
          password,
          role,
        }),
      });
      onNotify('success', message);
      setUsername('');
      setPassword('');
      setRole('USER');
      await loadUsers();
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '创建用户失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleRole = async (target: UserItem) => {
    const nextRole = target.role === 'ADMIN' ? 'USER' : 'ADMIN';
    setBusyEmail(target.email);
    try {
      const { message } = await adminFetch('/api/admin/users/role', token, {
        method: 'PATCH',
        body: JSON.stringify({ email: target.email, role: nextRole }),
      });
      onNotify('success', message);
      await loadUsers();
      onMutated();
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : '更新角色失败');
    } finally {
      setBusyEmail(null);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <AdminCard className="overflow-hidden p-0 lg:col-span-8">
        <div className="border-border-light flex items-center justify-between border-b px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Users className="text-text-secondary size-4" aria-hidden="true" />
            <h2 className="text-sm font-semibold">系统账号列表 ({users.length})</h2>
          </div>
          <span className="text-text-secondary inline-flex items-center gap-1 text-xs">
            <Lock className="size-3" />
            固定唯一用户名管控 · 已关闭公开注册
          </span>
        </div>

        {loading ? (
          <LoadingBlock text="正在读取用户列表..." />
        ) : users.length === 0 ? (
          <EmptyBlock text="暂无系统用户" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-start text-sm">
              <thead className="border-border-medium text-text-secondary border-b text-xs">
                <tr>
                  <th className="px-5 py-2.5 font-medium">固定登录用户名</th>
                  <th className="px-3 py-2.5 font-medium">角色权限</th>
                  <th className="px-3 py-2.5 font-medium">创建时间</th>
                  <th className="px-5 py-2.5 text-end font-medium">权限操作</th>
                </tr>
              </thead>
              <tbody className="divide-border-light divide-y">
                {users.map((u) => {
                  const isSelf = u.email.toLowerCase() === currentUserEmail.toLowerCase();
                  const isAdmin = u.role === 'ADMIN';
                  const fixedName = displayFixedUsername(u);
                  const initial = fixedName.slice(0, 1).toUpperCase();
                  return (
                    <tr key={u.email} className="hover:bg-surface-hover">
                      <td className="px-5 py-3">
                        <div className="flex items-center gap-2.5">
                          <div className="bg-surface-tertiary border-border-light flex size-8 shrink-0 items-center justify-center rounded-full border font-mono text-xs font-semibold">
                            {initial}
                          </div>
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 font-mono text-xs font-semibold">
                              <span className="truncate">{fixedName}</span>
                              {isSelf && <StatusBadge label="当前账号" variant="info" />}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        <StatusBadge
                          label={isAdmin ? 'ADMIN 管理员' : 'USER 普通用户'}
                          variant={isAdmin ? 'info' : 'neutral'}
                        />
                      </td>
                      <td className="text-text-secondary px-3 py-3 text-xs whitespace-nowrap tabular-nums">
                        {u.created_at || '—'}
                      </td>
                      <td className="px-5 py-3 text-end">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busyEmail === u.email || isSelf}
                          onClick={() => handleToggleRole(u)}
                          className="h-8 text-xs"
                        >
                          {busyEmail === u.email ? (
                            <Spinner className="size-3.5" />
                          ) : isAdmin ? (
                            '降为普通用户'
                          ) : (
                            '设为管理员'
                          )}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </AdminCard>

      <AdminCard className="lg:col-span-4">
        <div className="border-border-light mb-4 flex items-center gap-2 border-b pb-3">
          <UserPlus className="text-text-secondary size-4" aria-hidden="true" />
          <h2 className="text-sm font-semibold">开通新成员账号</h2>
        </div>

        <form onSubmit={handleCreate} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-xs">
            <span className="text-text-secondary">固定登录用户名（创建后不可更改）*</span>
            <Input
              type="text"
              required
              placeholder="如 zhouzp 或 engineer01"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="h-9 font-mono text-xs"
            />
            <span className="text-text-tertiary text-[11px]">
              3～32 位字母、数字、下划线，全局唯一，无需填写姓名或邮箱
            </span>
          </label>
          <label className="flex flex-col gap-1 text-xs">
            <span className="text-text-secondary">初始登录密码（至少 8 位）*</span>
            <Input
              type="password"
              required
              minLength={8}
              placeholder="至少 8 位字符"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-9 text-xs"
            />
          </label>

          <div className="flex flex-col gap-1 text-xs">
            <span className="text-text-secondary">分配角色</span>
            <div className="border-border-medium bg-surface-tertiary grid grid-cols-2 rounded-lg border p-0.5">
              {(['USER', 'ADMIN'] as const).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRole(r)}
                  className={cn(
                    'flex items-center justify-center gap-1 rounded-md py-1.5 text-xs font-medium transition-colors',
                    role === r
                      ? 'bg-surface-active-alt text-text-primary shadow-xs'
                      : 'text-text-secondary hover:text-text-primary',
                  )}
                >
                  {r === 'ADMIN' && <Shield className="size-3.5" aria-hidden="true" />}
                  {r === 'ADMIN' ? '管理员 ADMIN' : '普通用户 USER'}
                </button>
              ))}
            </div>
          </div>

          <Button
            type="submit"
            size="sm"
            disabled={submitting}
            className="bg-surface-inverted text-text-inverted mt-2 h-9 gap-1.5 hover:opacity-90"
          >
            {submitting ? <Spinner className="size-4" /> : <UserPlus className="size-4" />}
            创建固定账号
          </Button>
        </form>
      </AdminCard>
    </div>
  );
}
