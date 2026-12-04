import { useEffect, useState } from 'react';
import { onCall, setToken, type ApiResult } from './api';
import Admin from './Admin';
import Assistant from './Assistant';
import Banking from './Banking';
import { AuthScreen, type Session } from './ui';

type Tab = 'Banking' | 'AI Assistant' | 'Admin';

export default function App() {
  const [tab, setTab] = useState<Tab>('Banking');
  const [session, setSession] = useState<Session | null>(null);
  const [last, setLast] = useState<ApiResult | null>(null);
  const [selectedAccountId, setSelectedAccountId] = useState('');
  const [assistantMode, setAssistantMode] = useState<'chat' | 'explain'>('chat');
  const [copiedCid, setCopiedCid] = useState(false);

  useEffect(() => onCall(setLast), []);

  const handleSession = (s: Session | null) => {
    setSession(s);
    setSelectedAccountId('');
    if (!s) {
      setToken(null);
      setTab('Banking');
    } else if (s.user.role === 'ADMIN') {
      setTab('Admin');
    }
  };

  const explainAccount = (acctId: string) => {
    setSelectedAccountId(acctId);
    setAssistantMode('explain');
    setTab('AI Assistant');
  };

  const copyCid = (cid: string) => {
    void navigator.clipboard?.writeText(cid);
    setCopiedCid(true);
    setTimeout(() => setCopiedCid(false), 1200);
  };

  return (
    <div>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-logo">K</div>
            <div>
              <span className="brand-title">Kestrel Bank</span>
              <span className="brand-sub">Retail Microservices &amp; GenAI Assistant</span>
            </div>
          </div>

          <nav className="nav-pills" aria-label="Primary">
            {(['Banking', 'AI Assistant', 'Admin'] as Tab[]).map((t) => (
              <button
                key={t}
                type="button"
                className={`nav-pill ${tab === t ? 'active' : ''}`}
                onClick={() => setTab(t)}
              >
                {t}
              </button>
            ))}
          </nav>

          <div className="session-area">
            {session ? (
              <div className="user-chip">
                <span>{session.user.email}</span>
                <span className={`role-tag ${session.user.role.toLowerCase()}`}>{session.user.role}</span>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => handleSession(null)}>
                  Sign Out
                </button>
              </div>
            ) : (
              <span className="small" style={{ color: '#94a3b8' }}>
                Not signed in
              </span>
            )}
          </div>
        </div>
      </header>

      <main className="container">
        {last && (
          <div className={`telemetry ${last.ok ? 'ok' : 'bad'}`}>
            <span className={`badge ${last.ok ? 'ok' : 'bad'}`}>HTTP {last.status || 'ERR'}</span>
            <strong>
              {last.method} {last.path}
            </strong>
            <span className="muted">{last.durationMs} ms</span>
            <button
              type="button"
              className="cid-pill mono"
              title="Click to copy X-Correlation-ID for log tracing"
              onClick={() => copyCid(last.correlationId)}
            >
              {copiedCid ? 'Copied!' : `CID: ${last.correlationId}`}
            </button>
            {last.error && (
              <span style={{ color: 'var(--bad)' }}>
                <strong>{last.error.code}</strong>: {last.error.message}
              </span>
            )}
          </div>
        )}

        {!session && tab !== 'Admin' ? (
          <AuthScreen onSession={(s) => handleSession(s)} />
        ) : (
          <>
            {session && (
              <>
                <div hidden={tab !== 'Banking'}>
                  <Banking
                    session={session}
                    selectedAccountId={selectedAccountId}
                    onSelectAccount={setSelectedAccountId}
                    onExplainAccount={explainAccount}
                  />
                </div>
                <div hidden={tab !== 'AI Assistant'}>
                  <Assistant
                    session={session}
                    selectedAccountId={selectedAccountId}
                    initialMode={assistantMode}
                    active={tab === 'AI Assistant'}
                  />
                </div>
              </>
            )}
            <div hidden={tab !== 'Admin'}>
              <Admin session={session} onSession={(s) => handleSession(s)} />
            </div>
          </>
        )}
      </main>
    </div>
  );
}
