import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import { adminFetch, getAdminApiBase, type SolutionItem } from './api';

interface Snapshot {
  id: number;
  solution_json: unknown;
  requirement: unknown;
}

interface HistoryOptions {
  catFilter: string;
  issueFilter: string;
  userFilter: string;
  keyword: string;
  token: string | undefined;
  onNotify: (type: 'success' | 'error', text: string) => void;
  selectedId: number | null;
  setSelectedId: Dispatch<SetStateAction<number | null>>;
}

interface SolutionsResponse {
  items: SolutionItem[];
  has_more: boolean;
  categories: string[];
  issue_categories: string[];
}

export async function downloadCsv(filters: string, token?: string) {
  const resp = await fetch(`${getAdminApiBase()}/api/admin/solutions/export.csv?${filters}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: 'no-store',
  });
  if (!resp.ok || !resp.headers.get('Content-Type')?.includes('text/csv')) {
    throw new Error(String(resp.status));
  }
  const url = URL.createObjectURL(await resp.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = `vision_solutions_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function useHistoryPage(options: HistoryOptions) {
  const { catFilter, issueFilter, userFilter, keyword, token, onNotify, selectedId, setSelectedId } = options;
  const [loading, setLoading] = useState(true);
  const [issueCategories, setIssueCategories] = useState<string[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [items, setItems] = useState<SolutionItem[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [record, setRecord] = useState<Snapshot | null>(null);
  const request = useRef(0);
  const qs = new URLSearchParams();
  if (catFilter) qs.set('category', catFilter);
  if (issueFilter) qs.set('issue_category', issueFilter);
  if (userFilter.trim()) qs.set('user_email', userFilter.trim());
  if (keyword.trim()) qs.set('keyword', keyword.trim());
  const filters = qs.toString();

  const loadData = useCallback(async (before?: number) => {
    const seq = ++request.current;
    setLoading(true);
    try {
      const params = new URLSearchParams(filters);
      if (before) params.set('before_id', String(before));
      const { data } = await adminFetch<SolutionsResponse>(`/api/admin/solutions?${params}`, token);
      if (request.current !== seq) return;
      setHasMore(data.has_more);
      setItems((prev) => before ? [...prev, ...data.items] : data.items);
      setCategories(data.categories);
      setIssueCategories(data.issue_categories);
      if (!before) {
        setSelectedId((prev) => prev && data.items.some((item) => item.id === prev)
          ? prev : (data.items[0]?.id ?? null));
      }
    } catch (err) {
      if (request.current === seq) onNotify('error', err instanceof Error ? err.message : '加载失败');
    } finally {
      if (request.current === seq) setLoading(false);
    }
  }, [filters, token, onNotify, setSelectedId]);

  useEffect(() => {
    setItems([]);
    setSelectedId(null);
    setLoading(true);
    setHasMore(false);
    const timer = window.setTimeout(() => void loadData(), 200);
    return () => {
      request.current++;
      window.clearTimeout(timer);
    };
  }, [loadData, setSelectedId]);

  useEffect(() => {
    setRecord(null);
    if (!selectedId) return;
    const controller = new AbortController();
    adminFetch<Snapshot>(`/api/admin/solutions/${selectedId}`, token, { signal: controller.signal })
      .then(({ data }) => { if (!controller.signal.aborted) setRecord(data); })
      .catch((err) => { if (!controller.signal.aborted) onNotify('error', String(err)); });
    return () => controller.abort();
  }, [selectedId, token, onNotify]);

  return { items, categories, issueCategories, loading, hasMore, loadData, record, filters };
}
