import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { atom, useAtom } from 'jotai';
import { Check, ChevronDown, Tag, X } from 'lucide-react';
import { cn } from '~/utils';

export const activeVisionCategoryAtom = atom<string>('');

export const VISION_SCENE_CATEGORIES = [
  { value: '', label: '自动识别', desc: '按提问内容与参数自动判断分类' },
  { value: '表面缺陷检测', label: '表面缺陷检测', desc: '划痕 / 脏污 / 崩边 / 外观检出' },
  { value: '尺寸测量', label: '尺寸测量', desc: '公差带 / F10 能力比 / 精密测量' },
  { value: '定位引导', label: '定位引导', desc: '对位纠偏 / 抓取引导 / 手眼定位' },
  { value: '读码识别', label: '读码识别', desc: '一维码 / 二维码 / OCR 字符识别' },
  { value: '3D轮廓/拆垛', label: '3D轮廓/拆垛', desc: '3D 线激光 / 结构光 / 拆码垛高度' },
  { value: '多工位复合方案', label: '多工位复合方案', desc: '多相机复合检测与多任务组合' },
  { value: '故障排查/知识问答', label: '故障排查/知识问答', desc: '丢帧排查 / 打光原理 / 术语手册问答' },
] as const;

export function applyVisionCategoryPrefix(text: string, category: string): string {
  const trimmedCat = category.trim();
  if (!trimmedCat || !text.trim()) {
    return text;
  }
  if (/【\s*(?:场景分类|业务分类|分类)\s*[:：]/.test(text)) {
    return text;
  }
  return `【场景分类：${trimmedCat}】\n${text}`;
}

interface MenuCoords {
  left: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
}

const MENU_WIDTH = 264;
const MENU_EST_HEIGHT = 340;

function VisionCategorySelector() {
  const [category, setCategory] = useAtom(activeVisionCategoryAtom);
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<MenuCoords | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const updatePosition = useCallback(() => {
    const btn = triggerRef.current;
    if (!btn || typeof window === 'undefined') {
      return;
    }
    const rect = btn.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const spaceAbove = rect.top - 12;
    const spaceBelow = vh - rect.bottom - 12;
    const left = Math.max(8, Math.min(rect.left, vw - MENU_WIDTH - 8));

    if (spaceAbove >= Math.min(MENU_EST_HEIGHT, spaceBelow)) {
      setCoords({
        left,
        bottom: vh - rect.top + 8,
        maxHeight: Math.max(180, Math.min(340, spaceAbove - 8)),
      });
    } else {
      setCoords({
        left,
        top: rect.bottom + 8,
        maxHeight: Math.max(180, Math.min(340, spaceBelow - 8)),
      });
    }
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }
    updatePosition();
    const handleOutside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    };
    const handleEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEsc);
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEsc);
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [open, updatePosition]);

  const active = Boolean(category);

  const menuPortal =
    open && coords && typeof document !== 'undefined'
      ? createPortal(
          <div
            ref={menuRef}
            role="listbox"
            aria-label="选择业务场景分类"
            style={{
              position: 'fixed',
              left: `${coords.left}px`,
              top: coords.top != null ? `${coords.top}px` : undefined,
              bottom: coords.bottom != null ? `${coords.bottom}px` : undefined,
              width: `${MENU_WIDTH}px`,
              zIndex: 200,
            }}
            className="border-border-medium bg-surface-dialog text-text-primary overflow-hidden rounded-xl border p-1.5 shadow-2xl"
          >
            <div className="text-text-tertiary px-2.5 py-1 text-[11px] font-medium">
              选择问答 / 选型业务分类（可选）
            </div>
            <div
              style={{ maxHeight: `${coords.maxHeight - 36}px` }}
              className="space-y-0.5 overflow-y-auto"
            >
              {VISION_SCENE_CATEGORIES.map((item) => {
                const selected = category === item.value;
                return (
                  <button
                    key={item.value || 'auto'}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    onClick={() => {
                      setCategory(item.value);
                      setOpen(false);
                    }}
                    className={cn(
                      'flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors',
                      selected
                        ? 'bg-link/15 text-link'
                        : 'text-text-primary hover:bg-surface-hover',
                    )}
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium">{item.label}</div>
                      <div className="text-text-secondary truncate text-[11px] opacity-85">
                        {item.desc}
                      </div>
                    </div>
                    {selected && <Check className="mt-0.5 size-3.5 shrink-0" />}
                  </button>
                );
              })}
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <div className="relative inline-flex shrink-0 items-center">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        data-testid="vision-category-selector-trigger"
        aria-expanded={open}
        aria-haspopup="listbox"
        title="可选：指定本次提问或选型的业务场景分类，便于精准路由与后台归类统计"
        className={cn(
          'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors',
          active
            ? 'border-link/50 bg-link/10 text-link hover:bg-link/15'
            : 'border-border-light bg-surface-secondary text-text-secondary hover:bg-surface-hover hover:text-text-primary',
        )}
      >
        <Tag className="size-3.5 shrink-0" aria-hidden="true" />
        <span className="max-w-[7.5rem] truncate">{active ? category : '场景：自动'}</span>
        {active ? (
          <span
            role="button"
            tabIndex={0}
            aria-label="重置为自动识别分类"
            onClick={(e) => {
              e.stopPropagation();
              setCategory('');
              setOpen(false);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                e.stopPropagation();
                setCategory('');
                setOpen(false);
              }
            }}
            className="hover:bg-link/20 -mr-0.5 rounded-full p-0.5 transition-colors"
          >
            <X className="size-3" />
          </span>
        ) : (
          <ChevronDown className="size-3.5 shrink-0 opacity-75" aria-hidden="true" />
        )}
      </button>
      {menuPortal}
    </div>
  );
}

export default memo(VisionCategorySelector);
