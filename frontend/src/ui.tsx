import { useState, type ReactNode } from 'react';
import {
  api,
  setToken,
  type AIResponse,
  type ApiErrorBody,
  type ApiResult,
  type LoginResponse,
  type User,
} from './api';

export interface Session {
  token: string;
  user: User;
}

export function useApi<T>() {
  const [res, setRes] = useState<ApiResult<T> | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (method: string, path: string, body?: unknown): Promise<ApiResult<T>> => {
    setBusy(true);
    try {
      const r = await api<T>(method, path, body);
      setRes(r);
      return r;
    } finally {
      setBusy(false);
    }
  };
  const reset = () => setRes(null);
  return { res, busy, run, reset };
}

export function ErrorAlert({ error, title }: { error: ApiErrorBody | null | undefined; title?: string }) {
  if (!error) return null;
  return (
    <div className="alert bad">
      <strong>{title ? `${title}: ` : ''}{error.code}</strong> — {error.message}
      <div className="small muted mono" style={{ marginTop: 4 }}>
        correlation_id: {error.correlation_id}
      </div>
    </div>
  );
}

export function OutcomeBadge({ outcome }: { outcome: string }) {
  let cls = 'badge';
  if (outcome === 'PASSED') cls = 'badge ok';
  else if (outcome.includes('BLOCKED') || outcome.includes('ERROR') || outcome === 'TOOL_DENIED') cls = 'badge bad';
  else if (outcome === 'ESCALATED' || outcome === 'NOT_FOUND' || outcome === 'CONTENT_FILTERED') cls = 'badge warn';
  else if (outcome.startsWith('REFUSED') || outcome === 'INPUT_REJECTED') cls = 'badge blue';
  return <span className={cls}>{outcome}</span>;
}

export function AIResponseCard({
  r,
  toolNote,
}: {
  r: AIResponse;
  toolNote?: string;
}) {
  const pct = Math.round(r.confidence * 100);
  return (
    <div className={`msg-bubble-ai ${r.escalated ? 'escalated' : ''}`}>
      {toolNote && (
        <div className="small" style={{ marginBottom: 8 }}>
          <span className="badge blue">{toolNote}</span>
        </div>
      )}
      <p className="ai-answer">{r.answer}</p>

      {r.sources.length > 0 && (
        <div className="sources-row">
          {r.sources.map((s) => (
            <span key={s.chunk_id} className="source-pill" title={s.chunk_id}>
              <strong>{s.document_name}</strong>
              <span className="muted">p.{s.page}</span>
              <span className="badge">{s.score.toFixed(3)}</span>
            </span>
          ))}
        </div>
      )}

      <div className="ai-meta">
        <span>
          Confidence: <strong>{pct}%</strong>
        </span>
        {r.escalated && <span className="badge warn">Escalated to Human</span>}
        <span>
          Tokens: <strong>{r.usage.total_tokens}</strong> ({r.usage.prompt_tokens} in / {r.usage.completion_tokens} out)
        </span>
      </div>
      <p className="disclaimer-line">{r.disclaimer}</p>
    </div>
  );
}

export function AuthScreen({
  onSession,
  initialMode = 'login',
  compact = false,
  note,
}: {
  onSession: (s: Session) => void;
  initialMode?: 'login' | 'register';
  compact?: boolean;
  note?: string;
}) {
  const [mode, setMode] = useState<'login' | 'register'>(initialMode);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [okMsg, setOkMsg] = useState('');
  const authCall = useApi<LoginResponse>();

  const submit = async () => {
    setOkMsg('');
    if (mode === 'register') {
      const reg = await authCall.run('POST', '/auth/register', { email, password });
      if (!reg.ok) return;
      setOkMsg('Account registered! Signing you in...');
    }
    const login = await authCall.run('POST', '/auth/login', { email, password });
    if (login.ok) {
      setToken(login.body.access_token);
      onSession({ token: login.body.access_token, user: login.body.user });
    }
  };

  const generateDemoUser = () => {
    const id = Math.floor(1000 + Math.random() * 9000);
    setMode('register');
    setEmail(`customer.${id}@example.com`);
    setPassword('Str0ng-Pass!');
    setOkMsg('Demo customer credentials filled — click Create & Sign In.');
  };

  const formCard = (
    <div className="card">
      <div className="card-header">
        <div>
          <h3 className="card-title">{mode === 'login' ? 'Sign In to Kestrel Bank' : 'Create Customer Account'}</h3>
          <p className="card-sub">{note || 'Use a customer account for banking/AI, or Admin credentials for policy docs & logs.'}</p>
        </div>
        <div className="segmented">
          <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => setMode('login')}>
            Sign In
          </button>
          <button type="button" className={mode === 'register' ? 'active' : ''} onClick={() => setMode('register')}>
            Register
          </button>
        </div>
      </div>

      <div className="stack">
        <div className="field">
          <label>Email address</label>
          <input
            type="email"
            placeholder="e.g. asha@example.com or admin@bank.example"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && submit()}
          />
        </div>
        <div className="field">
          <label>Password (8–72 characters)</label>
          <input
            type="password"
            placeholder="Enter password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && submit()}
          />
        </div>

        <div className="row">
          <button
            type="button"
            className="btn btn-primary"
            disabled={authCall.busy || !email.trim() || !password}
            onClick={submit}
          >
            {authCall.busy ? 'Please wait...' : mode === 'login' ? 'Sign In' : 'Create & Sign In'}
          </button>
          {!compact && (
            <button type="button" className="btn" onClick={generateDemoUser}>
              Generate Demo Customer
            </button>
          )}
        </div>

        {okMsg && <div className="alert info">{okMsg}</div>}
        <ErrorAlert error={authCall.res?.error} />
      </div>
    </div>
  );

  if (compact) return formCard;

  return (
    <div className="auth-shell">
      <div className="auth-hero">
        <div>
          <div className="badge" style={{ background: 'rgba(255,255,255,0.16)', color: '#fff', marginBottom: 14 }}>
            8-Microservice Retail Bank + GenAI
          </div>
          <h2>Modern Banking Meets Grounded AI</h2>
          <p>
            Manage accounts, execute idempotent transfers with real-time event notifications, and query policy documents
            through a guarded Azure OpenAI assistant.
          </p>
        </div>
        <ul className="feature-list">
          <li>✓ Isolated per-service PostgreSQL databases &amp; RabbitMQ events</li>
          <li>✓ Azure Blob Storage RAG with Qdrant vector citations</li>
          <li>✓ Live PII masking, prompt-injection blocking &amp; fail-closed audit logs</li>
          <li>✓ Read-only transaction explanation via verified tool calling</li>
        </ul>
      </div>
      {formCard}
    </div>
  );
}

export function Card({
  title,
  subtitle,
  right,
  children,
}: {
  title: string;
  subtitle?: string;
  right?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h3 className="card-title">{title}</h3>
          {subtitle && <p className="card-sub">{subtitle}</p>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}
