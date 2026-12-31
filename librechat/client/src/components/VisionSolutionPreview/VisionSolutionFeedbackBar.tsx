import { memo, useState } from 'react';
import { Check, MessageSquareWarning, Send, ThumbsDown, ThumbsUp } from 'lucide-react';
import { useAuthContext } from '~/hooks';
import { cn } from '~/utils';

const ISSUE_TAGS = ['参数有误', '硬件不兼容', '预算偏高', '图示待优化', '算法逻辑不细', '型号未收录'];

function getVisionApiBase(): string {
  if (typeof window === 'undefined') {
    return 'http://localhost:8000';
  }
  const { protocol, hostname, port } = window.location;
  if (['3080', '3090', '5173'].includes(port)) {
    return `${protocol}//${hostname}:8000`;
  }
  return '';
}

interface VisionSolutionFeedbackBarProps {
  solutionTitle: string;
  conversationId?: string | null;
}

const VisionSolutionFeedbackBar = memo(
  ({ solutionTitle, conversationId }: VisionSolutionFeedbackBarProps) => {
    const { token } = useAuthContext();
    const [submitted, setSubmitted] = useState<'up' | 'down' | null>(null);
    const [showDownForm, setShowDownForm] = useState(false);
    const [selectedTags, setSelectedTags] = useState<string[]>([]);
    const [comment, setComment] = useState('');
    const [sending, setSending] = useState(false);
    const [errorText, setErrorText] = useState('');

    const toggleTag = (tag: string) => {
      setSelectedTags((prev) =>
        prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag],
      );
    };

    const sendFeedback = async (rating: 'up' | 'down') => {
      if (!token || sending) {
        return;
      }
      setSending(true);
      setErrorText('');
      try {
        const resp = await fetch(`${getVisionApiBase()}/api/v1/vision/feedback`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            solution_title: solutionTitle,
            rating,
            issue_tags: rating === 'down' ? selectedTags : [],
            comment: rating === 'down' ? comment.trim() : '',
            conversation_id: conversationId ?? null,
          }),
        });
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status}`);
        }
        setSubmitted(rating);
        setShowDownForm(false);
      } catch {
        setErrorText('提交失败，请检查登录状态后重试');
      } finally {
        setSending(false);
      }
    };

    if (submitted) {
      return (
        <div className="border-border-light mt-2.5 flex items-center gap-1.5 border-t pt-2 text-[11px] text-emerald-700 dark:text-emerald-300">
          <Check className="size-3.5" />
          {submitted === 'up'
            ? '感谢认可！已记录至优质方案样本池'
            : '反馈已直达管理员「复核反哺」优化队列'}
        </div>
      );
    }

    return (
      <div className="border-border-light mt-2.5 border-t pt-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-text-tertiary text-[11px]">方案质量评价：</span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={sending}
              onClick={() => void sendFeedback('up')}
              className="border-border-medium bg-surface-primary text-text-secondary hover:border-emerald-500/50 hover:text-emerald-600 inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors"
            >
              <ThumbsUp className="size-3" />
              满意
            </button>
            <button
              type="button"
              disabled={sending}
              onClick={() => setShowDownForm((v) => !v)}
              className={cn(
                'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors',
                showDownForm
                  ? 'border-amber-500/60 bg-amber-500/10 text-amber-700 dark:text-amber-300'
                  : 'border-border-medium bg-surface-primary text-text-secondary hover:border-amber-500/50 hover:text-amber-600',
              )}
            >
              <ThumbsDown className="size-3" />
              反馈不足
            </button>
          </div>
        </div>

        {showDownForm && (
          <div className="border-border-medium bg-surface-primary mt-2 rounded-lg border p-2.5">
            <div className="text-text-secondary mb-1.5 flex items-center gap-1 text-[11px] font-medium">
              <MessageSquareWarning className="size-3.5 text-amber-600" />
              选择问题标签（将自动进入管理后台归因分析）：
            </div>
            <div className="flex flex-wrap gap-1.5">
              {ISSUE_TAGS.map((tag) => {
                const active = selectedTags.includes(tag);
                return (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => toggleTag(tag)}
                    className={cn(
                      'rounded-full border px-2.5 py-0.5 text-[11px] transition-colors',
                      active
                        ? 'border-amber-500 bg-amber-500/15 font-semibold text-amber-700 dark:text-amber-300'
                        : 'border-border-light bg-surface-secondary text-text-secondary hover:border-border-heavy',
                    )}
                  >
                    {tag}
                  </button>
                );
              })}
            </div>
            <div className="mt-2 flex items-center gap-2">
              <input
                type="text"
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="补充具体现象（可选，如：实际需要 M42 卡口或低角度暗场）"
                className="border-border-medium bg-surface-secondary text-text-primary placeholder:text-text-tertiary h-8 flex-1 rounded-md border px-2.5 text-xs outline-none focus:border-blue-500"
              />
              <button
                type="button"
                disabled={sending}
                onClick={() => void sendFeedback('down')}
                className="inline-flex h-8 items-center gap-1 rounded-md bg-amber-600 px-3 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50"
              >
                <Send className="size-3" />
                {sending ? '提交中' : '提交'}
              </button>
            </div>
            {errorText && <p className="mt-1 text-[11px] text-red-600">{errorText}</p>}
          </div>
        )}
      </div>
    );
  },
);

VisionSolutionFeedbackBar.displayName = 'VisionSolutionFeedbackBar';

export default VisionSolutionFeedbackBar;
