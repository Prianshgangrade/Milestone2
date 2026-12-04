import { useEffect, useState } from 'react';
import { API_BASE, onCall, type ApiResult } from './api';
import Admin from './Admin';
import Assistant from './Assistant';
import Banking from './Banking';
import type { Session } from './ui';

const TABS = ['Banking', 'Admin', 'AI Assistant'] as const;
type Tab = (typeof TABS)[number];

export default function App() {
  const [tab, setTab] = useState<Tab>('Banking');
  const [session, setSession] = useState<Session | null>(null);
  const [last, setLast] = useState<ApiResult | null>(null);

  useEffect(() => onCall(setLast) as () => void, []);

  return (
    <div className="app">
      <header>
        <h1>Bank GenAI Demo</h1>
        <span className="muted">gateway: {API_BASE}</span>
        <span className="session">
          {session ? (
            <>
              {session.user.email} <span className="badge">{session.user.role}</span>
            </>
          ) : (
            'not signed in'
          )}
        </span>
      </header>

      <div className={'lastcall ' + (last ? (last.ok ? 'ok' : 'bad') : '')}>
        {last ? (
          <>
            Last call: <strong>{last.method} {last.path}</strong> · HTTP <strong>{last.status || 'network error'}</strong> ·
            correlation id <code>{last.correlationId}</code>
            {last.error && <> · <strong>{last.error.code}</strong>: {last.error.message}</>}
          </>
        ) : (
          'No calls yet.'
        )}
      </div>

      <nav>
        {TABS.map((t) => (
          <button key={t} className={t === tab ? 'tab active' : 'tab'} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </nav>

      <main>
        <div hidden={tab !== 'Banking'}><Banking session={session} onSession={setSession} /></div>
        <div hidden={tab !== 'Admin'}><Admin session={session} onSession={setSession} /></div>
        <div hidden={tab !== 'AI Assistant'}><Assistant session={session} /></div>
      </main>
    </div>
  );
}
