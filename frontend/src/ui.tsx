import { useState, type ReactNode } from 'react';
import { api, setToken, type AIResponse, type ApiResult, type LoginResponse, type User } from './api';

export interface Session { token: string; user: User }

/** Runs API calls and remembers the last result for one section. */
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
  return { res, busy, run };
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

/** Status line + error box, or the success render (default: JSON). */
export function Result<T>({ res, children }: { res: ApiResult<T> | null; children?: (body: T) => ReactNode }) {
  if (!res) return null;
  return (
    <div className="result">
      <div className={res.ok ? 'status ok' : 'status bad'}>
        HTTP {res.status || 'network error'} · <code>{res.correlationId}</code>
      </div>
      {res.error ? (
        <div className="error">
          <strong>{res.error.code}</strong>: {res.error.message}
          <div className="muted">correlation_id: {res.error.correlation_id}</div>
        </div>
      ) : children ? (
        children(res.body)
      ) : (
        <pre>{JSON.stringify(res.body, null, 2)}</pre>
      )}
    </div>
  );
}

export function AuthPanel({ session, onSession, allowRegister }: {
  session: Session | null;
  onSession: (s: Session | null) => void;
  allowRegister: boolean;
}) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const reg = useApi<unknown>();
  const login = useApi<LoginResponse>();

  const doLogin = async () => {
    const r = await login.run('POST', '/auth/login', { email, password });
    if (r.ok) {
      setToken(r.body.access_token);
      onSession({ token: r.body.access_token, user: r.body.user });
    }
  };
  const logout = () => {
    setToken(null);
    onSession(null);
  };

  return (
    <Section title={allowRegister ? 'Register / Login' : 'Login'}>
      {session && (
        <p className="session">
          Signed in as <strong>{session.user.email}</strong> · role <span className="badge">{session.user.role}</span>{' '}
          <button onClick={logout}>Logout</button>
        </p>
      )}
      <div className="row">
        <input placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        <input placeholder="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
        {allowRegister && (
          <button disabled={reg.busy} onClick={() => reg.run('POST', '/auth/register', { email, password })}>
            Register
          </button>
        )}
        <button className="primary" disabled={login.busy} onClick={doLogin}>Login</button>
      </div>
      <Result res={reg.res} />
      <Result res={login.res}>
        {(b) => (
          <p>
            Logged in: {b.user.email} · role <span className="badge">{b.user.role}</span> · expires in {b.expires_in}s
          </p>
        )}
      </Result>
    </Section>
  );
}

export function AIResponseView({ r }: { r: AIResponse }) {
  return (
    <div className="ai">
      <p className="answer">{r.answer}</p>
      <div className="row muted">
        <span>confidence: <strong>{r.confidence}</strong></span>
        <span>escalated: <strong className={r.escalated ? 'warn' : ''}>{String(r.escalated)}</strong></span>
        <span>
          tokens: prompt {r.usage.prompt_tokens} · completion {r.usage.completion_tokens} · total {r.usage.total_tokens}
        </span>
      </div>
      {r.sources.length > 0 ? (
        <table>
          <thead><tr><th>Document</th><th>Page</th><th>Score</th><th>Chunk</th></tr></thead>
          <tbody>
            {r.sources.map((s) => (
              <tr key={s.chunk_id}>
                <td>{s.document_name}</td><td>{s.page}</td><td>{s.score.toFixed(4)}</td><td className="muted">{s.chunk_id}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">No citations.</p>
      )}
      <p className="disclaimer">{r.disclaimer}</p>
    </div>
  );
}
