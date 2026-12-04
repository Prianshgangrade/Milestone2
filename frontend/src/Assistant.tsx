import { useState } from 'react';
import { money, type Account, type AIResponse, type ListResponse } from './api';
import { AIResponseView, Result, Section, useApi, type Session } from './ui';

export default function Assistant({ session }: { session: Session | null }) {
  const [question, setQuestion] = useState('What is the minimum balance for a savings account?');
  const chatCall = useApi<AIResponse>();
  const accountsCall = useApi<ListResponse<Account>>();
  const accounts = accountsCall.res?.ok ? accountsCall.res.body.items : [];
  const [accountId, setAccountId] = useState('');
  const [limit, setLimit] = useState(5);
  const [explainQ, setExplainQ] = useState('');
  const explainCall = useApi<AIResponse>();

  const explain = () => {
    const body: Record<string, unknown> = { account_id: accountId, limit };
    if (explainQ.trim()) body.question = explainQ;
    explainCall.run('POST', '/ai/explain-transactions', body);
  };

  return (
    <div className="grid">
      {!session && <p className="error">Log in on the Banking tab first.</p>}

      <Section title="Policy Q&A">
        <textarea rows={3} value={question} onChange={(e) => setQuestion(e.target.value)} />
        <div className="row">
          <button className="primary" disabled={chatCall.busy} onClick={() => chatCall.run('POST', '/ai/chat', { question })}>
            {chatCall.busy ? 'Thinking...' : 'Ask'}
          </button>
        </div>
        <Result res={chatCall.res}>{(r) => <AIResponseView r={r} />}</Result>
      </Section>

      <Section title="Explain my recent transactions">
        <div className="row">
          <button disabled={accountsCall.busy} onClick={() => accountsCall.run('GET', '/accounts')}>Load my accounts</button>
          <select value={accountId} onChange={(e) => setAccountId(e.target.value)}>
            <option value="">-- choose account --</option>
            {accounts.map((a) => (
              <option key={a.account_id} value={a.account_id}>
                {a.account_number} ({a.account_type}) {money(a.balance)}
              </option>
            ))}
          </select>
          <label>
            limit <input type="number" min={1} max={20} value={limit} onChange={(e) => setLimit(Number(e.target.value))} />
          </label>
        </div>
        <input className="full" placeholder="question (optional)" value={explainQ} onChange={(e) => setExplainQ(e.target.value)} />
        <div className="row">
          <button className="primary" disabled={explainCall.busy} onClick={explain}>
            {explainCall.busy ? 'Thinking...' : 'Explain'}
          </button>
        </div>
        {accountsCall.res && !accountsCall.res.ok && <Result res={accountsCall.res} />}
        <Result res={explainCall.res}>{(r) => <AIResponseView r={r} />}</Result>
      </Section>
    </div>
  );
}
