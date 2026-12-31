import { Lock } from 'lucide-react';
import { Label } from '@librechat/client';
import { useAuthContext } from '~/hooks';

export default function ChangeEmail() {
  const { user } = useAuthContext();
  const rawEmail = user?.email ?? '';
  const fixedUsername =
    user?.username?.trim() ||
    (rawEmail.toLowerCase().endsWith('@visionkb.local') ? rawEmail.split('@')[0] : rawEmail) ||
    '—';

  return (
    <div className="flex items-center justify-between gap-4">
      <div className="min-w-0">
        <Label id="fixed-username-label">登录用户名</Label>
        <p className="text-text-primary mt-0.5 truncate font-mono text-xs font-semibold">
          {fixedUsername}
        </p>
      </div>
      <span className="border-border-medium bg-surface-secondary text-text-secondary inline-flex shrink-0 items-center gap-1 rounded-md border px-2.5 py-1 text-xs">
        <Lock className="size-3" />
        固定不可修改
      </span>
    </div>
  );
}
