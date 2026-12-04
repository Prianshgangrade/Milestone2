import { useEffect, useState } from 'react';
import {
  api,
  fmtTime,
  money,
  type Account,
  type CustomerProfile,
  type ListResponse,
  type Notification,
  type Statement,
  type TransferResponse,
} from './api';
import { Card, ErrorAlert, useApi, type Session } from './ui';

export default function Banking({
  session,
  selectedAccountId,
  onSelectAccount,
  onExplainAccount,
}: {
  session: Session;
  selectedAccountId: string;
  onSelectAccount: (id: string) => void;
  onExplainAccount: (id: string) => void;
}) {
  // ---- Profile (KYC) ----
  const [profile, setProfile] = useState<CustomerProfile | null>(null);
  const [profileChecked, setProfileChecked] = useState(false);
  const [profileForm, setProfileForm] = useState({
    full_name: '',
    date_of_birth: '',
    phone: '',
    address: '',
  });
  const profileCreate = useApi<CustomerProfile>();

  // ---- Accounts ----
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [showOpen, setShowOpen] = useState(false);
  const [newAcctType, setNewAcctType] = useState<'SAVINGS' | 'CURRENT'>('SAVINGS');
  const openCall = useApi<Account>();
  const [copiedAcct, setCopiedAcct] = useState('');

  // ---- Move Money (Deposit / Withdraw / Transfer) ----
  const [actionTab, setActionTab] = useState<'deposit' | 'withdraw' | 'transfer'>('deposit');
  const [amount, setAmount] = useState('');
  const [desc, setDesc] = useState('');
  const [toNumber, setToNumber] = useState('');
  const [requestId, setRequestId] = useState<string>(() => crypto.randomUUID());
  const [lastTransferReq, setLastTransferReq] = useState<{
    requestId: string;
    from_account_id: string;
    to_account_number: string;
    amount: number;
    description?: string;
  } | null>(null);
  const moveCall = useApi<unknown>();
  const transferCall = useApi<TransferResponse>();
  const [actionSuccess, setActionSuccess] = useState('');

  // ---- Activity (Statement / Notifications) ----
  const [activityTab, setActivityTab] = useState<'statement' | 'notifications'>('statement');
  const [stFrom, setStFrom] = useState('');
  const [stTo, setStTo] = useState('');
  const statementCall = useApi<Statement>();
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [notifTotal, setNotifTotal] = useState(0);
  const notifCall = useApi<ListResponse<Notification>>();

  const selectedAccount = accounts.find((a) => a.account_id === selectedAccountId) ?? accounts[0] ?? null;

  const loadAll = async () => {
    setProfileChecked(false);
    const [p, a, n] = await Promise.all([
      api<CustomerProfile>('GET', '/customers/me'),
      api<ListResponse<Account>>('GET', '/accounts'),
      api<ListResponse<Notification>>('GET', '/notifications?limit=50'),
    ]);
    setProfile(p.ok ? p.body : null);
    setProfileChecked(true);
    if (a.ok) {
      setAccounts(a.body.items);
      if (a.body.items.length > 0 && !a.body.items.some((x) => x.account_id === selectedAccountId)) {
        onSelectAccount(a.body.items[0].account_id);
      }
    } else {
      setAccounts([]);
    }
    if (n.ok) {
      setNotifications(n.body.items);
      setNotifTotal(n.body.total);
    }
  };

  useEffect(() => {
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.user.user_id]);

  const loadStatement = async (acctId: string, from = stFrom, to = stTo) => {
    if (!acctId) return;
    const q = new URLSearchParams();
    if (from) q.set('from', from);
    if (to) q.set('to', to);
    const qs = q.toString();
    await statementCall.run('GET', `/accounts/${encodeURIComponent(acctId)}/statement${qs ? '?' + qs : ''}`);
  };

  useEffect(() => {
    if (selectedAccount?.account_id) {
      void loadStatement(selectedAccount.account_id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedAccount?.account_id]);

  const refreshAccountsAndActivity = async () => {
    const [a, n] = await Promise.all([
      api<ListResponse<Account>>('GET', '/accounts'),
      api<ListResponse<Notification>>('GET', '/notifications?limit=50'),
    ]);
    if (a.ok) setAccounts(a.body.items);
    if (n.ok) {
      setNotifications(n.body.items);
      setNotifTotal(n.body.total);
    }
    if (selectedAccount?.account_id) {
      await loadStatement(selectedAccount.account_id);
    }
  };

  const createProfile = async () => {
    const r = await profileCreate.run('POST', '/customers', profileForm);
    if (r.ok) {
      setProfile(r.body);
      setShowOpen(true);
    }
  };

  const openAccount = async () => {
    const r = await openCall.run('POST', '/accounts', { account_type: newAcctType });
    if (r.ok) {
      setShowOpen(false);
      await refreshAccountsAndActivity();
      onSelectAccount(r.body.account_id);
    }
  };

  const submitMove = async () => {
    if (!selectedAccount) return;
    setActionSuccess('');
    const body: Record<string, unknown> = { account_id: selectedAccount.account_id, amount: Number(amount) };
    if (desc.trim()) body.description = desc.trim();
    const r = await moveCall.run('POST', `/transactions/${actionTab}`, body);
    if (r.ok) {
      setActionSuccess(
        `${actionTab === 'deposit' ? 'Deposited' : 'Withdrew'} INR ${money(Number(amount))} on ${selectedAccount.account_number}.`,
      );
      setAmount('');
      setDesc('');
      await refreshAccountsAndActivity();
    }
  };

  const sendTransfer = async (payload: {
    requestId: string;
    from_account_id: string;
    to_account_number: string;
    amount: number;
    description?: string;
  }) => {
    setActionSuccess('');
    setLastTransferReq(payload);
    const r = await transferCall.run('POST', '/transactions/transfer', payload);
    if (r.ok) {
      const t = r.body;
      setActionSuccess(
        t.idempotent_replay
          ? `Idempotent Replay (HTTP 200): No double-debit! Balance remains INR ${money(t.from_balance_after)}.`
          : `Transferred INR ${money(t.amount)} to ${t.to_account_number}. New balance: INR ${money(t.from_balance_after)}.`,
      );
      await refreshAccountsAndActivity();
    }
  };

  const submitNewTransfer = async () => {
    if (!selectedAccount) return;
    const payload: {
      requestId: string;
      from_account_id: string;
      to_account_number: string;
      amount: number;
      description?: string;
    } = {
      requestId,
      from_account_id: selectedAccount.account_id,
      to_account_number: toNumber.trim(),
      amount: Number(amount),
    };
    if (desc.trim()) payload.description = desc.trim();
    await sendTransfer(payload);
  };

  const copyAccountNumber = (num: string) => {
    void navigator.clipboard?.writeText(num);
    setCopiedAcct(num);
    setTimeout(() => setCopiedAcct(''), 1500);
  };

  const todayIso = new Date().toISOString().slice(0, 10);

  return (
    <div className="stack">
      {/* 1. KYC Profile Onboarding OR Verified Strip */}
      {profileChecked && !profile ? (
        <Card
          title="Step 1: Complete Your KYC Profile"
          subtitle="A verified customer profile is required before opening a bank account."
          right={
            <button
              type="button"
              className="btn btn-sm"
              onClick={() =>
                setProfileForm({
                  full_name: 'Asha Rao',
                  date_of_birth: '1994-05-17',
                  phone: '+91 98765 43210',
                  address: '12 MG Road, Pune 411001',
                })
              }
            >
              Fill Sample Details
            </button>
          }
        >
          <div className="form-row">
            <div className="field">
              <label>Full Name</label>
              <input
                placeholder="e.g. Asha Rao"
                value={profileForm.full_name}
                onChange={(e) => setProfileForm({ ...profileForm, full_name: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Date of Birth</label>
              <input
                type="date"
                value={profileForm.date_of_birth}
                onChange={(e) => setProfileForm({ ...profileForm, date_of_birth: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Phone Number</label>
              <input
                placeholder="+91 98765 43210"
                value={profileForm.phone}
                onChange={(e) => setProfileForm({ ...profileForm, phone: e.target.value })}
              />
            </div>
            <div className="field" style={{ flex: 1.5 }}>
              <label>Address</label>
              <input
                placeholder="12 MG Road, Pune 411001"
                value={profileForm.address}
                onChange={(e) => setProfileForm({ ...profileForm, address: e.target.value })}
              />
            </div>
          </div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={profileCreate.busy}
            onClick={createProfile}
          >
            {profileCreate.busy ? 'Saving...' : 'Create KYC Profile'}
          </button>
          <ErrorAlert error={profileCreate.res?.error} />
        </Card>
      ) : (
        profile && (
          <div className="card" style={{ padding: '12px 18px' }}>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <div className="row">
                <span className="badge ok">KYC {profile.kyc_status}</span>
                <strong>{profile.full_name}</strong>
                <span className="muted small">· {profile.phone} · {profile.address}</span>
              </div>
              <button type="button" className="btn btn-sm" onClick={loadAll}>
                Refresh All
              </button>
            </div>
          </div>
        )
      )}

      {/* 2. Accounts Strip */}
      <Card
        title="My Accounts"
        subtitle={
          accounts.length
            ? 'Click an account card to select it for transactions, statements, and AI explanations.'
            : 'Open a SAVINGS or CURRENT account to get started (initial balance: INR 0.00).'
        }
        right={
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setShowOpen(!showOpen)}>
            {showOpen ? 'Cancel' : '+ Open Account'}
          </button>
        }
      >
        {showOpen && (
          <div className="alert info" style={{ marginTop: 0, marginBottom: 14 }}>
            <div className="row">
              <strong>Open New Account:</strong>
              <select
                value={newAcctType}
                onChange={(e) => setNewAcctType(e.target.value as 'SAVINGS' | 'CURRENT')}
              >
                <option value="SAVINGS">SAVINGS Account</option>
                <option value="CURRENT">CURRENT Account</option>
              </select>
              <button type="button" className="btn btn-primary btn-sm" disabled={openCall.busy} onClick={openAccount}>
                {openCall.busy ? 'Opening...' : 'Confirm Open'}
              </button>
            </div>
            <ErrorAlert error={openCall.res?.error} />
          </div>
        )}

        {accounts.length > 0 ? (
          <div className="accounts-grid">
            {accounts.map((a) => {
              const selected = selectedAccount?.account_id === a.account_id;
              return (
                <div
                  key={a.account_id}
                  role="button"
                  tabIndex={0}
                  className={`acct-card ${selected ? 'selected' : ''}`}
                  onClick={() => onSelectAccount(a.account_id)}
                  onKeyDown={(e) => e.key === 'Enter' && onSelectAccount(a.account_id)}
                >
                  <div className="row" style={{ justifyContent: 'space-between' }}>
                    <span className="acct-type">{a.account_type}</span>
                    <span className="badge ok">{a.status}</span>
                  </div>
                  <div className="row" style={{ justifyContent: 'space-between', marginTop: 4 }}>
                    <span className="acct-num">{a.account_number}</span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ padding: '2px 7px', fontSize: 11 }}
                      onClick={(e) => {
                        e.stopPropagation();
                        copyAccountNumber(a.account_number);
                      }}
                    >
                      {copiedAcct === a.account_number ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  <div className="acct-bal">
                    {a.currency} {money(a.balance)}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          profileChecked && <p className="muted" style={{ margin: 0 }}>No accounts opened yet.</p>
        )}
      </Card>

      {/* 3. Main 2-Column Workspace: Move Money + Activity */}
      <div className="grid-2">
        {/* Left: Move Money */}
        <Card
          title="Move Money"
          subtitle={
            selectedAccount
              ? `Active account: ${selectedAccount.account_number} (${selectedAccount.currency} ${money(selectedAccount.balance)})`
              : 'Open or select an account above first'
          }
          right={
            <div className="segmented">
              {(['deposit', 'withdraw', 'transfer'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  className={actionTab === t ? 'active' : ''}
                  onClick={() => {
                    setActionTab(t);
                    setActionSuccess('');
                    moveCall.reset();
                    transferCall.reset();
                  }}
                >
                  {t[0].toUpperCase() + t.slice(1)}
                </button>
              ))}
            </div>
          }
        >
          <div className="stack">
            {actionTab === 'transfer' && (
              <div className="field">
                <label>Destination Account Number</label>
                <input
                  placeholder="e.g. BK0010000002"
                  value={toNumber}
                  onChange={(e) => setToNumber(e.target.value)}
                />
              </div>
            )}

            <div className="form-row" style={{ marginBottom: 0 }}>
              <div className="field">
                <label>Amount (INR)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  placeholder="e.g. 500"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Description (optional)</label>
                <input
                  placeholder={actionTab === 'deposit' ? 'salary' : actionTab === 'transfer' ? 'rent' : 'atm'}
                  value={desc}
                  onChange={(e) => setDesc(e.target.value)}
                />
              </div>
            </div>

            <div className="row">
              {['500', '1500', '5000'].map((preset) => (
                <button key={preset} type="button" className="chip" onClick={() => setAmount(preset)}>
                  + INR {preset}
                </button>
              ))}
              {actionTab === 'withdraw' && (
                <button type="button" className="chip danger" onClick={() => setAmount('999999')}>
                  Test Overdraft (999,999)
                </button>
              )}
            </div>

            {actionTab === 'transfer' && (
              <div className="field">
                <label>
                  Idempotency Key (<code>requestId</code>)
                </label>
                <div className="row">
                  <input
                    className="mono"
                    style={{ flex: 1, minWidth: 200 }}
                    value={requestId}
                    onChange={(e) => setRequestId(e.target.value)}
                  />
                  <button type="button" className="btn btn-sm" onClick={() => setRequestId(crypto.randomUUID())}>
                    New Key
                  </button>
                </div>
              </div>
            )}

            <div className="row">
              {actionTab !== 'transfer' ? (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!selectedAccount || !amount || moveCall.busy}
                  onClick={submitMove}
                >
                  {moveCall.busy
                    ? 'Processing...'
                    : actionTab === 'deposit'
                      ? 'Deposit Funds'
                      : 'Withdraw Funds'}
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={!selectedAccount || !toNumber.trim() || !amount || transferCall.busy}
                    onClick={submitNewTransfer}
                  >
                    {transferCall.busy ? 'Sending...' : 'Send Transfer'}
                  </button>
                  {lastTransferReq && (
                    <button
                      type="button"
                      className="btn"
                      disabled={transferCall.busy}
                      onClick={() => sendTransfer(lastTransferReq)}
                    >
                      Test Replay (Same requestId)
                    </button>
                  )}
                </>
              )}
            </div>

            {actionSuccess && <div className="alert ok">{actionSuccess}</div>}
            <ErrorAlert error={actionTab === 'transfer' ? transferCall.res?.error : moveCall.res?.error} />
          </div>
        </Card>

        {/* Right: Statement & Notifications */}
        <Card
          title={activityTab === 'statement' ? 'Account Statement' : `Notifications (${notifTotal})`}
          subtitle={
            activityTab === 'statement'
              ? 'Newest transactions first with exact running balance'
              : 'Asynchronous alerts delivered via RabbitMQ'
          }
          right={
            <div className="row">
              <div className="segmented">
                <button
                  type="button"
                  className={activityTab === 'statement' ? 'active' : ''}
                  onClick={() => setActivityTab('statement')}
                >
                  Statement
                </button>
                <button
                  type="button"
                  className={activityTab === 'notifications' ? 'active' : ''}
                  onClick={() => {
                    setActivityTab('notifications');
                    void refreshAccountsAndActivity();
                  }}
                >
                  Notifications ({notifTotal})
                </button>
              </div>
            </div>
          }
        >
          {activityTab === 'statement' ? (
            <div className="stack">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <div className="row">
                  <input type="date" aria-label="From date" value={stFrom} onChange={(e) => setStFrom(e.target.value)} />
                  <span className="muted small">to</span>
                  <input type="date" aria-label="To date" value={stTo} onChange={(e) => setStTo(e.target.value)} />
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!selectedAccount || statementCall.busy}
                    onClick={() => selectedAccount && loadStatement(selectedAccount.account_id)}
                  >
                    Filter
                  </button>
                  <button
                    type="button"
                    className="chip"
                    onClick={() => {
                      setStFrom(todayIso);
                      setStTo(todayIso);
                      if (selectedAccount) void loadStatement(selectedAccount.account_id, todayIso, todayIso);
                    }}
                  >
                    Today
                  </button>
                </div>
                {selectedAccount && (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => onExplainAccount(selectedAccount.account_id)}
                  >
                    Explain with AI
                  </button>
                )}
              </div>

              <ErrorAlert error={statementCall.res?.error} />

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Type</th>
                      <th className="num">Amount</th>
                      <th className="num">Balance</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    {statementCall.res?.ok && statementCall.res.body.items.length > 0 ? (
                      statementCall.res.body.items.map((t) => (
                        <tr key={t.transaction_id}>
                          <td className="small muted">{fmtTime(t.date)}</td>
                          <td>
                            <span className={`badge ${t.direction === 'CREDIT' ? 'ok' : 'warn'}`}>{t.type}</span>
                          </td>
                          <td className={`num ${t.direction === 'CREDIT' ? 'credit' : 'debit'}`}>
                            {t.direction === 'CREDIT' ? '+' : '-'}
                            {money(t.amount)}
                          </td>
                          <td className="num">{money(t.running_balance)}</td>
                          <td className="small">
                            {t.description || '-'}
                            {t.counterparty_account_number && (
                              <div className="muted mono">{t.counterparty_account_number}</div>
                            )}
                          </td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={5} className="muted">
                          {selectedAccount ? 'No completed transactions in this range.' : 'Select an account to view its statement.'}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="stack">
              <div className="row" style={{ justifyContent: 'flex-end' }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={notifCall.busy}
                  onClick={refreshAccountsAndActivity}
                >
                  Refresh Notifications
                </button>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>When</th>
                      <th>Event</th>
                      <th>Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {notifications.length > 0 ? (
                      notifications.map((n) => (
                        <tr key={n.notification_id}>
                          <td className="small muted">{fmtTime(n.created_at)}</td>
                          <td>
                            <span className={`badge ${n.type === 'TRANSFER_RECEIVED' ? 'ok' : 'blue'}`}>{n.type}</span>
                          </td>
                          <td>
                            {n.message}
                            <div className="small muted mono">{n.correlation_id}</div>
                          </td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={3} className="muted">
                          No notifications yet.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
