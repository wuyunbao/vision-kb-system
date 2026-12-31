export interface CategoryCount {
  category: string;
  count: number;
}

export interface OverviewMetrics {
  solutions_total: number;
  pending_reviews: number;
  annotated_issues: number;
  audit_total: number;
  users_total: number;
  op_logs_total: number;
  category_breakdown: CategoryCount[];
  categories: string[];
  issue_categories: string[];
}

export interface SolutionItem {
  id: number;
  created_at: string;
  solution_category: string;
  user_email: string;
  title: string;
  summary: string;
  issue_category: string;
  review_note: string;
  review_status: string;
  html_url: string;
  docx_url: string;
  xlsx_url: string;
  pptx_url: string;
  export_message?: string;
}

export interface UserItem {
  email: string;
  name: string;
  username: string;
  role: 'USER' | 'ADMIN' | string;
  created_at: string;
}

export interface AuditLogItem {
  id: number;
  created_at: string;
  user_email: string;
  solution_category: string;
  tool_name: string;
  question: string;
  missing_fields: string[];
  issue_category: string;
  review_note: string;
  result_summary: string;
  solution_preview: string;
  review_status: string;
  error_message: string;
}

export interface WeightItem {
  weight_key: string;
  weight_value: number;
  description: string;
  updated_at: string;
}

export interface BrandEntry {
  standard_name: string;
  aliases?: string[];
  chinese_name?: string;
  english_name?: string;
}

export interface TermEntry {
  standard_term: string;
  aliases: string[];
}

export interface TerminologyData {
  brands_count: number;
  terms_count: number;
  brands: BrandEntry[];
  terms: TermEntry[];
}

export interface SkillItem {
  path: string;
  size: number;
}

export interface OpLogItem {
  id: number;
  created_at: string;
  operator_email: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
}

export interface KbStatusData {
  healthy: boolean;
  embedding_model: string;
  llm_model: string;
  status_counts: Record<string, number>;
  node_count: number;
  edge_count: number;
  sample_entities: string[];
  doc_types: string[];
  allowed_extensions: string[];
  recent_uploads: OpLogItem[];
}

export interface KbUploadResult {
  filename: string;
  ok: boolean;
  chars: number;
  message: string;
}

interface ApiEnvelope<T> {
  code: number;
  message: string;
  data: T;
}

export function getAdminApiBase(): string {
  if (typeof window === 'undefined') {
    return 'http://localhost:8501';
  }
  const { protocol, hostname, port } = window.location;
  if (port === '3080' || port === '3090' || port === '5173') {
    return `${protocol}//${hostname}:8501`;
  }
  return '';
}

export async function adminFetch<T>(
  path: string,
  token: string | undefined,
  init: RequestInit = {},
): Promise<{ data: T; message: string }> {
  const headers = new Headers(init.headers);
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(`${getAdminApiBase()}${path}`, { ...init, headers, redirect: 'error', cache: 'no-store' });
  if (resp.status === 401 || resp.status === 403) {
    window.dispatchEvent(new Event('vision-admin-denied'));
  }
  let parsed: ApiEnvelope<T> | null = null;
  try {
    parsed = (await resp.json()) as ApiEnvelope<T>;
  } catch {
    throw new Error(`服务端响应异常（HTTP ${resp.status}）`);
  }
  if (!resp.ok || !parsed || parsed.code !== 0) {
    throw new Error(parsed?.message || `请求失败（HTTP ${resp.status}）`);
  }
  return { data: parsed.data, message: parsed.message };
}
