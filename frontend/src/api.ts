// Thin fetch wrapper: every call goes to the gateway only.
export const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/+$/, '');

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
}

// ---- shapes from context/02-api-contracts.md ----
export interface User { user_id: string; email: string; role: 'CUSTOMER' | 'ADMIN' }
export interface LoginResponse { access_token: string; token_type: string; expires_in: number; user: User }
export interface Account {
  account_id: string; account_number: string; account_type: string; balance: number;
  currency: string; status: string; created_at: string;
}
export interface ListResponse<T> { items: T[]; total: number }
export interface StatementItem {
  transaction_id: string; date: string; type: string; direction: string; amount: number;
  running_balance: number; description: string | null; counterparty_account_number: string | null;
}
export interface Statement {
  account_id: string; account_number: string; currency: string; from: string | null; to: string | null;
  count: number; items: StatementItem[];
}
export interface Notification { notification_id: string; type: string; message: string; created_at: string; correlation_id: string }
export interface DocumentInfo { name: string; blob_path: string; size_bytes: number; content_type: string; last_modified: string; etag: string; replaced?: boolean }
export interface Source { document_name: string; page: number; chunk_id: string; score: number }
export interface Usage { prompt_tokens: number; completion_tokens: number; total_tokens: number }
export interface AIResponse { answer: string; sources: Source[]; confidence: number; disclaimer: string; escalated: boolean; usage: Usage }
export interface IngestDoc { document_name: string; status: string; chunks: number; content_hash: string | null; error: string | null }
export interface IngestReport {
  started_at: string; finished_at: string; duration_ms: number; documents: IngestDoc[];
  totals: { documents: number; chunks_upserted: number; chunks_deleted: number; embedding_tokens: number };
  collection: { name: string; points_count: number };
}
export interface AiStats {
  generated_at: string; requests_total: number; requests_by_outcome: Record<string, number>;
  tokens: { prompt: number; completion: number; total: number; embedding: number };
  avg_tokens_per_answered_question: { prompt: number; completion: number; total: number };
  latency_ms_avg: number;
  cost_estimate: { currency: string; cost_per_1000_questions: number; prices_per_1k_tokens: Record<string, number> };
  vector_store: { collection: string; points_count: number; documents_count: number; chunks_per_document: Record<string, number> };
}
export interface AuditRow {
  audit_id: string; created_at: string; correlation_id: string; user_id: string | null; user_role: string | null;
  endpoint: string; masked_question: string | null; guardrail_outcome: string; total_tokens: number;
  embedding_tokens: number; retrieved_sources: Source[]; confidence: number | null; escalated: boolean;
  http_status: number; error_code: string | null; latency_ms: number;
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
  const correlationId = crypto.randomUUID();
  const headers: Record<string, string> = { 'X-Correlation-ID': correlationId };
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body; // browser sets multipart boundary
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }

  let result: ApiResult<T>;
  try {
    const res = await fetch(API_BASE + path, { method, headers, body: payload });
    const text = await res.text();
    let parsed: unknown = text;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      /* non-JSON body: keep text */
    }
    const errBody = (parsed as { error?: ApiErrorBody } | null)?.error;
    const cid = res.headers.get('X-Correlation-ID') || errBody?.correlation_id || correlationId;
    result = {
      ok: res.ok,
      status: res.status,
      body: parsed as T,
      error: res.ok ? null : errBody ?? { code: 'HTTP_' + res.status, message: String(text).slice(0, 300), correlation_id: cid },
      correlationId: cid,
      method,
      path,
    };
  } catch (e) {
    result = {
      ok: false,
      status: 0,
      body: null as T,
      error: { code: 'NETWORK_ERROR', message: `Cannot reach ${API_BASE}: ${(e as Error).message}`, correlation_id: correlationId },
      correlationId,
      method,
      path,
    };
  }
  listeners.forEach((fn) => fn(result as ApiResult));
  return result;
}

export const money = (n: number | null | undefined): string => (typeof n === 'number' ? n.toFixed(2) : '-');
