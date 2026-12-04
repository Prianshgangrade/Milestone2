// Thin fetch wrapper: every call goes through api-gateway only.
// Default: the gateway on the same host the UI was loaded from (works for localhost and a
// remote server IP alike). Set VITE_API_BASE_URL at build time to override.
export const API_BASE = (
  import.meta.env.VITE_API_BASE_URL || `${window.location.protocol}//${window.location.hostname}:8000`
).replace(/\/+$/, '');

// crypto.randomUUID() exists only in secure contexts (HTTPS / localhost). When the UI is
// opened over plain http://<server-ip>, fall back to a v4 UUID built from getRandomValues,
// which is available everywhere.
export function uuid(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  correlation_id: string;
}

export interface ApiResult<T = unknown> {
  ok: boolean;
  status: number; // 0 = network failure
  body: T;
  error: ApiErrorBody | null;
  correlationId: string;
  method: string;
  path: string;
  durationMs: number;
}

// ---- shapes from context/02-api-contracts.md ----
export interface User {
  user_id: string;
  email: string;
  role: 'CUSTOMER' | 'ADMIN';
}
export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}
export interface CustomerProfile {
  customer_id: string;
  user_id: string;
  full_name: string;
  date_of_birth: string;
  phone: string;
  address: string;
  kyc_status: string;
  created_at: string;
}
export interface Account {
  account_id: string;
  account_number: string;
  account_type: string;
  balance: number;
  currency: string;
  status: string;
  created_at: string;
}
export interface ListResponse<T> {
  items: T[];
  total: number;
}
export interface TransferResponse {
  transaction_id: string;
  requestId: string;
  from_account_id: string;
  to_account_id: string;
  to_account_number: string;
  amount: number;
  currency: string;
  from_balance_after: number;
  status: string;
  description: string | null;
  created_at: string;
  idempotent_replay: boolean;
}
export interface StatementItem {
  transaction_id: string;
  date: string;
  type: string;
  direction: string;
  amount: number;
  running_balance: number;
  description: string | null;
  counterparty_account_number: string | null;
}
export interface Statement {
  account_id: string;
  account_number: string;
  currency: string;
  from: string | null;
  to: string | null;
  count: number;
  items: StatementItem[];
}
export interface Notification {
  notification_id: string;
  type: string;
  message: string;
  created_at: string;
  correlation_id: string;
}
export interface DocumentInfo {
  name: string;
  blob_path: string;
  size_bytes: number;
  content_type: string;
  last_modified: string;
  etag: string;
  replaced?: boolean;
}
export interface Source {
  document_name: string;
  page: number;
  chunk_id: string;
  score: number;
}
export interface Usage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}
export interface AIResponse {
  answer: string;
  sources: Source[];
  confidence: number;
  disclaimer: string;
  escalated: boolean;
  usage: Usage;
}
export interface IngestDoc {
  document_name: string;
  status: string;
  chunks: number;
  content_hash: string | null;
  error: string | null;
}
export interface IngestReport {
  started_at: string;
  finished_at: string;
  duration_ms: number;
  documents: IngestDoc[];
  totals: { documents: number; chunks_upserted: number; chunks_deleted: number; embedding_tokens: number };
  collection: { name: string; points_count: number };
}
export interface AiStats {
  generated_at: string;
  requests_total: number;
  requests_by_outcome: Record<string, number>;
  tokens: { prompt: number; completion: number; total: number; embedding: number };
  avg_tokens_per_answered_question: { prompt: number; completion: number; total: number };
  latency_ms_avg: number;
  cost_estimate: { currency: string; cost_per_1000_questions: number; prices_per_1k_tokens: Record<string, number> };
  vector_store: {
    collection: string;
    points_count: number;
    documents_count: number;
    chunks_per_document: Record<string, number>;
  };
}
export interface AuditToolCall {
  name: string;
  account_id: string | null;
  limit: number | null;
  allowed: boolean;
}
export interface AuditRow {
  audit_id: number | string;
  created_at: string;
  correlation_id: string;
  user_id: string | null;
  user_role: string | null;
  endpoint: string;
  masked_question: string | null;
  pii_types?: string[];
  prompt_template?: string | null;
  model_deployment?: string | null;
  guardrail_outcome: string;
  total_tokens: number;
  embedding_tokens: number;
  retrieved_sources: Source[];
  confidence: number | null;
  escalated: boolean;
  tools_called?: AuditToolCall[];
  http_status: number;
  error_code: string | null;
  latency_ms: number;
}

// ---- token + last-call listeners ----
let token: string | null = null;
export function setToken(t: string | null): void {
  token = t;
}

type Listener = (r: ApiResult) => void;
const listeners = new Set<Listener>();
export function onCall(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export async function api<T = unknown>(method: string, path: string, body?: unknown): Promise<ApiResult<T>> {
  const correlationId = uuid();
  const headers: Record<string, string> = { 'X-Correlation-ID': correlationId };
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }

  const t0 = performance.now();
  let result: ApiResult<T>;
  try {
    const res = await fetch(API_BASE + path, { method, headers, body: payload });
    const text = await res.text();
    let parsed: unknown = text;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      /* non-JSON body */
    }
    const errBody = (parsed as { error?: ApiErrorBody } | null)?.error;
    const cid = res.headers.get('X-Correlation-ID') || errBody?.correlation_id || correlationId;
    result = {
      ok: res.ok,
      status: res.status,
      body: parsed as T,
      error: res.ok
        ? null
        : errBody ?? { code: 'HTTP_' + res.status, message: String(text).slice(0, 300), correlation_id: cid },
      correlationId: cid,
      method,
      path,
      durationMs: Math.round(performance.now() - t0),
    };
  } catch (e) {
    result = {
      ok: false,
      status: 0,
      body: null as T,
      error: {
        code: 'NETWORK_ERROR',
        message: `Cannot reach ${API_BASE}: ${(e as Error).message}`,
        correlation_id: correlationId,
      },
      correlationId,
      method,
      path,
      durationMs: Math.round(performance.now() - t0),
    };
  }
  listeners.forEach((fn) => fn(result as ApiResult));
  return result;
}

export async function downloadDocument(name: string): Promise<void> {
  const correlationId = uuid();
  const headers: Record<string, string> = { 'X-Correlation-ID': correlationId };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}/documents/${encodeURIComponent(name)}`, { headers });
  if (!res.ok) return;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export const money = (n: number | null | undefined): string =>
  typeof n === 'number'
    ? n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '-';

export const fmtTime = (iso: string | null | undefined): string => {
  if (!iso) return '-';
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
};
