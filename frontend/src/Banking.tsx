import { useState, type ChangeEvent } from 'react';
import { money, type Account, type ListResponse, type Notification, type Statement } from './api';
import { AuthPanel, Result, Section, useApi, type Session } from './ui';

interface TransferBody {
  requestId: string;
  from_account_id: string;
  to_account_number: string;
  amount: number;
  description?: string;
}

function AccountSelect({ accounts, value, onChange }: { accounts: Account[]; value: string; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">-- choose account --</option>
      {accounts.map((a) => (
        <option key={a.account_id} value={a.account_id}>
          {a.account_number} ({a.account_type}) {money(a.balance)} {a.currency}
        </option>
      ))}
    </select>
  );
}

export default function Banking({ session, onSession }: { session: Session | null; onSession: (s: Session | null) => void }) {
  // profile
  const [profile, setProfile] = useState({ full_name: '', date_of_birth: '', phone: '', address: '' });
  const profileCall = useApi<unknown>();
  // accounts
  const [accountType, setAccountType] = useState('SAVINGS');
  const openCall = useApi<Account>();
  const listCall = useApi<ListResponse<Account>>();
  const accounts = listCall.res?.ok ? listCall.res.body.items : [];
  const refreshAccounts = () => listCall.run('GET', '/accounts');
  // deposit / withdraw
  const [moveAcct, setMoveAcct] = useState('');
  const [moveAmount, setMoveAmount] = useState('');
  const [moveDesc, setMoveDesc] = useState('');
  const moveCall = useApi<unknown>();
  // transfer
  const [fromAcct, setFromAcct] = useState('');
  const [toNumber, setToNumber] = useState('');
  const [tAmount, setTAmount] = useState('');
  const [tDesc, setTDesc] = useState('');
  const [requestId, setRequestId] = useState<string>(() => crypto.randomUUID());
  const [lastTransfer, setLastTransfer] = useState<TransferBody | null>(null);
  const transferCall = useApi<unknown>();
  // statement
  const [stAcct, setStAcct] = useState('');
  const [stFrom, setStFrom] = useState('');
  const [stTo, setStTo] = useState('');
  const statementCall = useApi<Statement>();
  // notifications
  const notifCall = useApi<ListResponse<Notification>>();

  const move = async (kind: 'deposit' | 'withdraw') => {
    const body: Record<string, unknown> = { account_id: moveAcct, amount: Number(moveAmount) };
    if (moveDesc) body.description = moveDesc;
    const r = await moveCall.run('POST', `/transactions/${kind}`, body);
    if (r.ok) refreshAccounts();
  };

  const sendTransfer = async (body: TransferBody) => {
    setLastTransfer(body);
    const r = await transferCall.run('POST', '/transactions/transfer', body);
    if (r.ok) refreshAccounts();
  };
  const transfer = () => {
    const body: TransferBody = { requestId, from_account_id: fromAcct, to_account_number: toNumber, amount: Number(tAmount) };
    if (tDesc) body.description = tDesc;
    sendTransfer(body);
  };

  const statement = () => {
    const q = new URLSearchParams();
    if (stFrom) q.set('from', stFrom);
    if (stTo) q.set('to', stTo);
    const qs = q.toString();
    statementCall.run('GET', `/accounts/${encodeURIComponent(stAcct)}/statement${qs ? '?' + qs : ''}`);
  };

  const pf = (k: keyof typeof profile) => (e: ChangeEvent<HTMLInputElement>) => setProfile({ ...profile, [k]: e.target.value });

  return (
    <div className="grid">
      <AuthPanel session={session} onSession={onSession} allowRegister />

      <Section title="Customer profile">
        <div className="row">
          <input placeholder="full_name" value={profile.full_name} onChange={pf('full_name')} />
          <input type="date" title="date_of_birth" value={profile.date_of_birth} onChange={pf('date_of_birth')} />
          <input placeholder="phone" value={profile.phone} onChange={pf('phone')} />
          <input placeholder="address" value={profile.address} onChange={pf('address')} />
        </div>
        <div className="row">
          <button className="primary" disabled={profileCall.busy} onClick={() => profileCall.run('POST', '/customers', profile)}>
            Create profile
          </button>
          <button disabled={profileCall.busy} onClick={() => profileCall.run('GET', '/customers/me')}>My profile</button>
        </div>
        <Result res={profileCall.res} />
      </Section>

      <Section title="Accounts">
        <div className="row">
          <select value={accountType} onChange={(e) => setAccountType(e.target.value)}>
            <option>SAVINGS</option>
            <option>CURRENT</option>
          </select>
          <button
            className="primary"
            disabled={openCall.busy}
            onClick={async () => {
              const r = await openCall.run('POST', '/accounts', { account_type: accountType });
              if (r.ok) refreshAccounts();
            }}
          >
            Open account
          </button>
          <button disabled={listCall.busy} onClick={refreshAccounts}>Refresh list</button>
        </div>
        <Result res={openCall.res} />
        <Result res={listCall.res}>
          {(b) => (
            <table>
              <thead><tr><th>Number</th><th>Type</th><th className="num">Balance</th><th>Status</th><th>account_id</th></tr></thead>
              <tbody>
                {b.items.map((a) => (
                  <tr key={a.account_id}>
                    <td>{a.account_number}</td><td>{a.account_type}</td>
                    <td className="num">{money(a.balance)} {a.currency}</td><td>{a.status}</td>
                    <td className="muted">{a.account_id}</td>
                  </tr>
                ))}
                {b.items.length === 0 && <tr><td colSpan={5} className="muted">No accounts yet.</td></tr>}
              </tbody>
            </table>
          )}
        </Result>
      </Section>

      <Section title="Deposit / Withdraw">
        <div className="row">
          <AccountSelect accounts={accounts} value={moveAcct} onChange={setMoveAcct} />
          <input placeholder="amount" type="number" step="0.01" value={moveAmount} onChange={(e) => setMoveAmount(e.target.value)} />
          <input placeholder="description (optional)" value={moveDesc} onChange={(e) => setMoveDesc(e.target.value)} />
        </div>
        <div className="row">
          <button className="primary" disabled={moveCall.busy} onClick={() => move('deposit')}>Deposit</button>
          <button disabled={moveCall.busy} onClick={() => move('withdraw')}>Withdraw</button>
        </div>
        <Result res={moveCall.res} />
      </Section>

      <Section title="Transfer (idempotent)">
        <div className="row">
          <AccountSelect accounts={accounts} value={fromAcct} onChange={setFromAcct} />
          <input placeholder="to_account_number e.g. BK0010000002" value={toNumber} onChange={(e) => setToNumber(e.target.value)} />
          <input placeholder="amount" type="number" step="0.01" value={tAmount} onChange={(e) => setTAmount(e.target.value)} />
          <input placeholder="description (optional)" value={tDesc} onChange={(e) => setTDesc(e.target.value)} />
        </div>
        <div className="row">
          <label>
            requestId <input className="wide" value={requestId} onChange={(e) => setRequestId(e.target.value)} />
          </label>
          <button onClick={() => setRequestId(crypto.randomUUID())}>New requestId</button>
        </div>
        <div className="row">
          <button className="primary" disabled={transferCall.busy} onClick={transfer}>Send transfer</button>
          <button disabled={transferCall.busy || !lastTransfer} onClick={() => lastTransfer && sendTransfer(lastTransfer)}>
            Resend same request
          </button>
          {lastTransfer && <span className="muted">last requestId: {lastTransfer.requestId}</span>}
        </div>
        <Result res={transferCall.res} />
      </Section>

      <Section title="Statement">
        <div className="row">
          <AccountSelect accounts={accounts} value={stAcct} onChange={setStAcct} />
          <label>from <input type="date" value={stFrom} onChange={(e) => setStFrom(e.target.value)} /></label>
          <label>to <input type="date" value={stTo} onChange={(e) => setStTo(e.target.value)} /></label>
          <button className="primary" disabled={statementCall.busy} onClick={statement}>Get statement</button>
        </div>
        <Result res={statementCall.res}>
          {(s) => (
            <>
              <p className="muted">
                {s.account_number} · {s.currency} · from {s.from ?? '-'} to {s.to ?? '-'} · {s.count} entries (newest first)
              </p>
              <table>
                <thead>
                  <tr><th>Date</th><th>Type</th><th>Dir</th><th className="num">Amount</th><th className="num">Running balance</th><th>Description</th><th>Counterparty</th></tr>
                </thead>
                <tbody>
                  {s.items.map((t) => (
                    <tr key={t.transaction_id}>
                      <td>{t.date}</td><td>{t.type}</td><td>{t.direction}</td>
                      <td className={'num ' + (t.direction === 'DEBIT' ? 'debit' : 'credit')}>{money(t.amount)}</td>
                      <td className="num">{money(t.running_balance)}</td>
                      <td>{t.description ?? ''}</td><td>{t.counterparty_account_number ?? ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Result>
      </Section>

      <Section title="Notifications">
        <button disabled={notifCall.busy} onClick={() => notifCall.run('GET', '/notifications')}>Refresh</button>
        <Result res={notifCall.res}>
          {(b) => (
            <table>
              <thead><tr><th>When</th><th>Type</th><th>Message</th><th>correlation_id</th></tr></thead>
              <tbody>
                {b.items.map((n) => (
                  <tr key={n.notification_id}>
                    <td>{n.created_at}</td><td>{n.type}</td><td>{n.message}</td><td className="muted">{n.correlation_id}</td>
                  </tr>
                ))}
                {b.items.length === 0 && <tr><td colSpan={4} className="muted">No notifications ({b.total}).</td></tr>}
              </tbody>
            </table>
          )}
        </Result>
      </Section>
    </div>
  );
}
